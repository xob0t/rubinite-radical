// Rubinite browser builder: the Python side's setup, shared by web/worker.js (the page) and
// scripts/vita/web_headless.mjs (the same build under Node, for checks). Nothing here touches the DOM.
'use strict';

export const PACKAGES = ['numpy', 'pillow', 'lz4', 'brotli', 'attrs', 'fsspec'];
// The base files the Python side reads, each checked against the pinned base-manifest.json.
export const PY_BASE_FILES = ['plan.json', 'first-use.txt', 'livearea.json', 'game-pack.json'];
const STORE_CDNS = [
  'https://cdn.akamai.steamstatic.com/steam/apps/{app}/',
  'https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app}/',
];

export async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

async function checked(bytes, spec, what) {
  if (bytes.byteLength !== spec.size) {
    throw new Error(`${what} changed on the server (${bytes.byteLength} != ${spec.size} bytes). Reload the page.`);
  }
  const got = await sha256Hex(bytes);
  if (got !== spec.sha256) {
    throw new Error(`${what} SHA-256 ${got.slice(0, 12)}... isn't the pinned ${spec.sha256.slice(0, 12)}.... Reload the page.`);
  }
  return bytes;
}

// The port's Python (py/files.json lists each with its SHA-256) into /py, UnityPy's pure-Python reader unpacked
// beside it, then builder.setup(): texture_codecs.py stands in for etcpak and texture2ddecoder.
export async function installPython(py, fetchBytes) {
  const listing = JSON.parse(new TextDecoder().decode(await fetchBytes('py/files.json')));
  py.FS.mkdirTree('/py');
  for (const f of listing.files) {
    const bytes = await checked(await fetchBytes(`py/${f.path}`), f, `py/${f.path}`);
    if (f.path === 'packages.zip') {
      py.unpackArchive(bytes, 'zip', { extractDir: '/py' });
    } else {
      py.FS.writeFile(`/py/${f.path}`, bytes);
    }
  }
  py.runPython('import sys\nsys.path.insert(0, "/py")\nimport builder\nbuilder.setup()');
  return listing.packages;
}

// pinned: base-manifest.json as the server has it (files: [{path, size, sha256}]).
export async function installBase(py, fetchBytes, pinned) {
  py.FS.mkdirTree('/base');
  const files = Object.fromEntries((pinned.files || []).map((e) => [e.path, e]));
  for (const rel of PY_BASE_FILES) {
    const spec = files[rel];
    if (!spec) throw new Error(`base-manifest.json doesn't list ${rel}; the site is incomplete.`);
    py.FS.writeFile(`/base/${rel}`, await checked(await fetchBytes(`base/${rel}`), spec, `base/${rel}`));
  }
}

// Steam's store images the LiveArea art is cut from (recovered/livearea.json pins each by SHA-256). Steam's CDNs send
// Access-Control-Allow-Origin: *. Returns {source name: Uint8Array}; a missing one stops the build in builder.py.
export async function fetchStoreArt(livearea, fetchFn = fetch, log = () => {}) {
  const out = {};
  for (const [name, [remote]] of Object.entries(livearea.sources)) {
    for (const base of STORE_CDNS) {
      const url = base.replace('{app}', String(livearea.steam_app_id)) + remote;
      try {
        const resp = await fetchFn(url, { mode: 'cors' });
        if (resp.ok) {
          out[name] = new Uint8Array(await resp.arrayBuffer());
          break;
        }
      } catch {
        // the next CDN
      }
    }
    if (!out[name]) log(`could not download Steam's ${remote}`);
  }
  return out;
}

// builder.build() in Pyodide: returns {entries, summary}, entries [[vpk name, "game"|"out", path]].
export function runBuild(py, { gameDir, storeArt, log, progress }) {
  const builder = py.globals.get('builder');
  const art = storeArt ? py.toPy(storeArt) : undefined;  // undefined reaches Python as None (null is JsNull)
  try {
    const res = builder.build(gameDir, '/base', '/out', log, progress, art);
    return res.toJs({ dict_converter: Object.fromEntries });
  } finally {
    if (art) art.destroy();
  }
}
