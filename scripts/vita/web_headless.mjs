// Runs the browser builder's build under Node, headless: the staged site's own Python (web/builder.py in Pyodide,
// the same Pyodide release the page loads), its own JS (web/pyrun.js, web/vpk.js) and Radical's zip_stream.js, on
// the install folder read-only (NODEFS instead of the page's WORKERFS). For checks and timings without a browser
// window (docs/web-builder.md, "Checking it").
//
//   npm install --prefix work/web-node pyodide@314.0.8          (once)
//   node scripts/vita/web_headless.mjs --site work/web-site --game "<Rubinite>" --out work/web-headless/Rubinite.vpk
//        [--pyodide work/web-node/node_modules/pyodide] [--store-art <folder of Steam's images by remote name>]
//        [--only-textures sharedassets1.assets,...] [--no-vpk]
//
// Prints one JSON line at the end: the build's summary, the time of each phase and the VPK's size.
import { openAsBlob } from 'node:fs';
import { open, readFile, mkdir } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';

const { values: a } = parseArgs({
  options: {
    site: { type: 'string', default: 'work/web-site' },
    game: { type: 'string', default: 'C:\\Program Files (x86)\\Steam\\steamapps\\common\\Rubinite' },
    out: { type: 'string', default: 'work/web-headless/Rubinite.vpk' },
    pyodide: { type: 'string', default: 'work/web-node/node_modules/pyodide' },
    'store-art': { type: 'string' },
    'only-textures': { type: 'string' },
    'no-vpk': { type: 'boolean', default: false },
  },
});
const web = resolve(a.site, 'web');
const t0 = Date.now();
const times = {};
const mark = (name, since) => { times[name] = +((Date.now() - since) / 1000).toFixed(1); return Date.now(); };
const log = (text) => console.log(text);

const { loadPyodide } = await import(pathToFileURL(join(resolve(a.pyodide), 'pyodide.mjs')).href);
const { PACKAGES, fetchStoreArt, installBase, installPython } = await import(pathToFileURL(join(web, 'pyrun.js')).href);
const { readBaseManifest, writeVpk } = await import(pathToFileURL(join(web, 'vpk.js')).href);
const { ZipStreamWriter } = await import(pathToFileURL(join(web, 'zip_stream.js')).href);

let t = Date.now();
const py = await loadPyodide({ indexURL: resolve(a.pyodide) + '/' });
await py.loadPackage(PACKAGES, { messageCallback() {} });
const fetchBytes = async (url) => new Uint8Array(await readFile(join(web, url)));
const versions = await installPython(py, fetchBytes);
const manifest = JSON.parse(await readFile(join(web, 'base', 'base-manifest.json'), 'utf8'));
const base = readBaseManifest(manifest);
await installBase(py, fetchBytes, manifest);
py.FS.mkdirTree('/game');
py.FS.mount(py.FS.filesystems.NODEFS, { root: resolve(a.game) }, '/game');
py.FS.mkdirTree('/out');
t = mark('pyodide_setup', t);

const builder = py.globals.get('builder');
const verdict = builder.inspect('/game', '/base/game-pack.json', '/base/plan.json').toJs({ dict_converter: Object.fromEntries });
if (!verdict.ok) {
  console.error(verdict.error);
  process.exit(2);
}
log(`checked: ${verdict.build}`);
t = mark('identity_check', t);

let storeArt = {};
const livearea = JSON.parse(await readFile(join(web, 'base', 'livearea.json'), 'utf8'));
if (a['store-art']) {
  for (const [name, [remote]] of Object.entries(livearea.sources)) {
    storeArt[name] = new Uint8Array(await readFile(join(a['store-art'], remote)));
  }
} else {
  storeArt = await fetchStoreArt(livearea, fetch, log);
}
t = mark('store_art', t);

let lastStep = '';
const progress = (fraction, text) => {
  const line = `${Math.round(fraction * 100)}% ${text}`;
  if (text !== lastStep) { lastStep = text; if (!text.startsWith('Textures:')) log(line); }
};
const only = a['only-textures'] ? py.toPy(a['only-textures'].split(',')) : undefined;
const art = py.toPy(storeArt);
const res = builder.build('/game', '/base', '/out', log, progress, art, only).toJs({ dict_converter: Object.fromEntries });
t = mark('build', t);

const outputs = [];
const gameFiles = [];
for (const [dst, kind, path] of res.entries) {
  if (kind === 'out') outputs.push([dst, py.FS.readFile(path)]);
  else gameFiles.push([dst, await openAsBlob(join(resolve(a.game), path))]);
}
let vpkSize = null;
if (!a['no-vpk']) {
  await mkdir(dirname(resolve(a.out)), { recursive: true });
  const fh = await open(resolve(a.out), 'w');
  const writable = {
    write: async (bytes) => { await fh.write(bytes); },
    close: async () => { await fh.close(); },
    abort: async () => { await fh.close(); },
  };
  const readBase = async (rel) => new Uint8Array(await readFile(join(web, 'base', rel)));
  vpkSize = await writeVpk(new ZipStreamWriter(writable), { base, readBase, outputs, gameFiles });
  t = mark('write_vpk', t);
}
times.total = +((Date.now() - t0) / 1000).toFixed(1);
const mem = process.memoryUsage();
console.log(JSON.stringify({
  build: verdict.build, vpk: a['no-vpk'] ? null : resolve(a.out), vpk_bytes: vpkSize, entries: res.entries.length,
  summary: res.summary, times, python: versions, wasm_heap_bytes: py._module.HEAP8.length, rss_bytes: mem.rss,
}));
