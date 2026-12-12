// Runs the browser builder's build under Node, headless: the staged site's own Python (web/builder.py in Pyodide,
// the same Pyodide release the page loads), its own JS (web/pyrun.js, web/vpk.js) and Radical's zip_stream.js, on
// the install folder read-only (NODEFS instead of the page's WORKERFS). The base's key comes from the install's
// managed DLLs, as on the page (pyrun.js checkInstall). For checks and timings without a browser window
// (docs/web-builder.md, "Checking it"). A refused install prints the player's message and exits 2.
//
//   npm install --prefix work/web-node pyodide@314.0.8          (once)
//   node scripts/vita/web_headless.mjs --site work/web-site --game "<Rubinite>" --out work/web-headless/Rubinite.vpk
//        [--pyodide work/web-node/node_modules/pyodide] [--only-textures sharedassets1.assets,...] [--no-vpk]
//
// Like the page, it reads the LiveArea art's sources only from the site (base/store/, staged by stage_web.py) and asks
// Steam for nothing. Prints one JSON line at the end: the build's summary, the time of each phase and the VPK's size.
import { openAsBlob } from 'node:fs';
import { open, readFile, mkdir, rename, rm } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';

const { values: a } = parseArgs({
  options: {
    site: { type: 'string', default: 'work/web-site' },
    game: { type: 'string', default: 'C:\\Program Files (x86)\\Steam\\steamapps\\common\\Rubinite' },
    out: { type: 'string', default: 'work/web-headless/Rubinite.vpk' },
    pyodide: { type: 'string', default: 'work/web-node/node_modules/pyodide' },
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
const { PACKAGES, checkInstall, installPython, readBaseChecked } = await import(
  pathToFileURL(join(web, 'pyrun.js')).href);
const { readBaseManifest, writeVpk } = await import(pathToFileURL(join(web, 'vpk.js')).href);
const { ZipStreamWriter } = await import(pathToFileURL(join(web, 'zip_stream.js')).href);

let t = Date.now();
const py = await loadPyodide({ indexURL: resolve(a.pyodide) + '/' });
await py.loadPackage(PACKAGES, { messageCallback() {} });
const fetchBytes = async (url) => new Uint8Array(await readFile(join(web, url)));
const versions = await installPython(py, fetchBytes);
const manifest = JSON.parse(await readFile(join(web, 'base', 'base-manifest.json'), 'utf8'));
const base = readBaseManifest(manifest);
py.FS.mkdirTree('/game');
py.FS.mount(py.FS.filesystems.NODEFS, { root: resolve(a.game) }, '/game');
py.FS.mkdirTree('/out');
t = mark('pyodide_setup', t);

const builder = py.globals.get('builder');
const verdict = await checkInstall(py, {
  fetchBytes,
  pinned: manifest,
  gameDir: '/game',
  readKeyFile: async (rel) => {
    try { return new Uint8Array(await readFile(join(resolve(a.game), rel))); } catch { return null; }
  },
});
if (!verdict.ok) {
  console.error(verdict.error);
  process.exit(2);
}
log(`checked: ${verdict.build}`);
t = mark('identity_check', t);

let lastStep = '';
const progress = (fraction, text) => {
  const line = `${Math.round(fraction * 100)}% ${text}`;
  if (text !== lastStep) { lastStep = text; if (!text.startsWith('Textures:')) log(line); }
};
const only = a['only-textures'] ? py.toPy(a['only-textures'].split(',')) : undefined;
const res = builder.build('/game', '/base', '/out', log, progress, only).toJs({ dict_converter: Object.fromEntries });
t = mark('build', t);

const outputs = [];
const gameFiles = [];
for (const [dst, kind, path] of res.entries) {
  if (kind === 'out') outputs.push([dst, py.FS.readFile(path)]);
  else gameFiles.push([dst, await openAsBlob(join(resolve(a.game), path))]);
}
let vpkSize = null;
if (!a['no-vpk']) {
  // Write next to the destination and rename only once the whole VPK is written, so a failure (a base file that
  // doesn't decrypt or verify) never leaves a partial VPK or truncates an earlier output.
  const dest = resolve(a.out);
  const part = `${dest}.part`;
  await mkdir(dirname(dest), { recursive: true });
  const fh = await open(part, 'w');
  let closed = false;
  const writable = {
    write: async (bytes) => { await fh.write(bytes); },
    close: async () => { closed = true; await fh.close(); },
    abort: async () => { if (!closed) { closed = true; await fh.close(); } },
  };
  const fetchBase = async (path) => new Uint8Array(await readFile(join(web, 'base', path)));
  const readBase = (rel) => readBaseChecked(fetchBase, base.files[rel], verdict.key);
  try {
    vpkSize = await writeVpk(new ZipStreamWriter(writable), { base, readBase, outputs, gameFiles });
  } catch (err) {
    await writable.abort();
    await rm(part, { force: true });
    throw err;
  }
  if (!closed) { closed = true; await fh.close(); }
  await rename(part, dest);
  t = mark('write_vpk', t);
}
times.total = +((Date.now() - t0) / 1000).toFixed(1);
const mem = process.memoryUsage();
console.log(JSON.stringify({
  build: verdict.build, vpk: a['no-vpk'] ? null : resolve(a.out), vpk_bytes: vpkSize, entries: res.entries.length,
  summary: res.summary, times, python: versions, wasm_heap_bytes: py._module.HEAP8.length, rss_bytes: mem.rss,
}));
