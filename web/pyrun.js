// Rubinite browser builder: Pyodide setup and worker RPC helpers (zero-encryption format-3).
// Shared by web/worker.js and tests. Nothing here touches the DOM.
'use strict';

export const PACKAGES = ['numpy', 'pillow', 'lz4', 'brotli', 'attrs', 'fsspec'];

export const PY_BASE_FILES = [
  'game-pack.json',
  'livearea.json',
  'trophies.json',
  'trophy_icons.zip',
  'first-use.txt',
  'builtin-cg.json',
  'cg/cg-programs.txt',
];
export const STORE_DIR = 'store/';
export const CG_DIR = 'cg/';

import { BuildFailure, checkedBytes, writeFsFile } from './py_runtime.js';
export {
  sha256Hex, checkedBytes, installPython, readBaseChecked, BuildFailure,
  attachHelperWorker, attachCoordinatorWorker, bufferWorkerReads,
} from './py_runtime.js';

export async function installBase(py, fetchBytes, pinned, { names = PY_BASE_FILES, store = true, cg = true } = {}) {
  py.FS.mkdirTree('/base');
  const files = Object.fromEntries((pinned.files || []).map((e) => [e.path, e]));
  const extra = [];
  if (cg) {
    const cgFiles = Object.keys(files).filter((rel) => rel.startsWith(CG_DIR) && rel !== 'cg/cg-programs.txt').sort();
    extra.push(...cgFiles);
  }
  const allNames = [...new Set([...names, ...extra])];
  const inputs = await Promise.all(allNames.map(async (rel) => {
    const spec = files[rel];
    if (!spec) throw new Error(`base-manifest.json doesn't list ${rel}; the site is incomplete.`);
    if (spec.encrypted) throw new Error(`base-manifest.json unexpectedly marks ${rel} encrypted.`);
    const bytes = await checkedBytes(await fetchBytes(`base/${rel}`), spec, `base/${rel}`);
    return [rel, bytes];
  }));
  const byRel = new Map(inputs);
  for (const [rel, bytes] of inputs) writeFsFile(py, `/base/${rel}`, bytes);

  if (store) {
    let liveareaBytes = byRel.get('livearea.json');
    if (!liveareaBytes) {
      const spec = files['livearea.json'];
      if (!spec) throw new Error("base-manifest.json doesn't list livearea.json.");
      liveareaBytes = await checkedBytes(await fetchBytes('base/livearea.json'), spec, 'base/livearea.json');
      writeFsFile(py, '/base/livearea.json', liveareaBytes);
      inputs.push(['livearea.json', liveareaBytes]);
    }
    const la = JSON.parse(new TextDecoder('utf-8').decode(liveareaBytes));
    const laSources = la && typeof la === 'object' && la.sources && typeof la.sources === 'object' ? la.sources : null;
    if (!laSources || Object.keys(laSources).length === 0) {
      throw new Error('base/livearea.json declares no store image sources.');
    }
    const wantStore = new Map();
    for (const [name, cfg] of Object.entries(laSources)) {
      const sha = Array.isArray(cfg) ? cfg[1] : (cfg && typeof cfg === 'object' ? cfg.sha256 : null);
      if (typeof name !== 'string' || !name || typeof sha !== 'string' || !/^[0-9a-f]{64}$/.test(sha)) {
        throw new Error(`base/livearea.json has malformed source entry for ${name}.`);
      }
      wantStore.set(`${STORE_DIR}${name}`, sha);
    }
    const manifestStore = Object.keys(files).filter((rel) => rel.startsWith(STORE_DIR)).sort();
    if (manifestStore.length !== wantStore.size || manifestStore.some((rel) => !wantStore.has(rel))) {
      throw new Error('base-manifest.json store/ entries do not match base/livearea.json sources.');
    }
    const storeInputs = await Promise.all([...wantStore.entries()].map(async ([rel, pinnedSha]) => {
      const spec = files[rel];
      if (!spec || spec.sha256 !== pinnedSha) {
        throw new Error(`base-manifest.json SHA-256 for ${rel} does not match base/livearea.json.`);
      }
      const bytes = await checkedBytes(await fetchBytes(`base/${rel}`), spec, `base/${rel}`);
      return [rel, bytes];
    }));
    for (const [rel, bytes] of storeInputs) {
      writeFsFile(py, `/base/${rel}`, bytes);
      inputs.push([rel, bytes]);
    }
  }
  return inputs;
}

export async function checkInstall(py, { fetchBytes, pinned, gameDir }) {
  const baseEntries = await installBase(py, fetchBytes, pinned, { names: PY_BASE_FILES, store: true, cg: true });
  const verdict = py.globals.get('builder').inspect(gameDir, '/base/game-pack.json', pinned.build)
    .toJs({ dict_converter: Object.fromEntries });
  return { verdict, baseEntries };
}

export async function runBuild(py, { gameDir, buildName, log, progress, prepare = () => 0, onlyTextures = undefined, metadata = undefined }) {
  const builder = py.globals.get('builder');
  let inputs, result;
  try {
    // The first sprite audit only needs the file list. Let helpers start it
    // before the coordinator scans the inventory, then share the same plan.
    const checkInputs = () => {
      try {
        inputs ??= builder.check_inputs(gameDir, '/base', buildName, log, progress, metadata);
        return inputs;
      } catch (error) {
        if (error?.type === 'Refused') throw new BuildFailure(error.message);
        throw error;
      }
    };
    const parts = onlyTextures ? 0 : await prepare(checkInputs);
    if (!inputs) checkInputs();
    const finishProgress = parts ? (f, text) => progress(0.88 + 0.12 * f, text) : progress;
    result = builder.finish_build(inputs, '/out', log, finishProgress, parts, onlyTextures);
    return result.toJs({ dict_converter: Object.fromEntries });
  } finally {
    result?.destroy();
    inputs?.destroy();
    builder.destroy();
  }
}
