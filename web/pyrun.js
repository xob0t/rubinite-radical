// Rubinite browser builder: the Python side's setup, shared by web/worker.js (the page) and
// scripts/vita/web_headless.mjs (the same build under Node, for checks). Nothing here touches the DOM.
'use strict';

export const PACKAGES = ['numpy', 'pillow', 'lz4', 'brotli', 'attrs', 'fsspec'];
// The base files the Python side reads, each checked against the pinned base-manifest.json; and every file under
// store/: the site's copies of Steam's store images the LiveArea art is cut from (scripts/vita/stage_web.py downloads
// them and checks them against recovered/livearea.json's pins when it stages the site; the page never asks Steam).
export const PY_BASE_FILES = ['plan.json', 'first-use.txt', 'livearea.json', 'game-pack.json'];
export const STORE_DIR = 'store/';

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
  const store = Object.keys(files).filter((rel) => rel.startsWith(STORE_DIR)).sort();
  if (!store.length) throw new Error(`base-manifest.json lists no ${STORE_DIR} images; the site is incomplete.`);
  py.FS.mkdirTree(`/base/${STORE_DIR}`);
  for (const rel of [...PY_BASE_FILES, ...store]) {
    const spec = files[rel];
    if (!spec) throw new Error(`base-manifest.json doesn't list ${rel}; the site is incomplete.`);
    py.FS.writeFile(`/base/${rel}`, await checked(await fetchBytes(`base/${rel}`), spec, `base/${rel}`));
  }
}

// builder.build() in Pyodide: returns {entries, summary}, entries [[vpk name, "game"|"out", path]].
export function runBuild(py, { gameDir, log, progress }) {
  const res = py.globals.get('builder').build(gameDir, '/base', '/out', log, progress);
  return res.toJs({ dict_converter: Object.fromEntries });
}
