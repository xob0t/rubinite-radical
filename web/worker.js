// Rubinite browser builder: Pyodide data-prep coordinator & helper worker (zero-encryption format-3).
import { encode } from './dxt.js';
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs';
import { bindWorkerApi, downloadBytes } from './worker_helpers.js';
import { BuildFailure, PACKAGES, attachHelperWorker, checkInstall, installPython, runBuild } from './pyrun.js?v=4';

const HINT = 'Stage the site with python -I scripts/vita/stage_web.py.';
const fetchBytes = (url) => downloadBytes(url, HINT);
let pyPromise = null;
let mounted = false;
let verified = null;
let verifiedBuild = null;
let helperBaseEntries = [];

const scripts = new Map();
function python(sources) {
  pyPromise ??= (async () => {
    const py = await loadPyodide();
    py.registerJsModule('rubinite_dxt', { encode });
    await py.loadPackage(PACKAGES, { messageCallback() {} });
    await installPython(py, async (url) => {
      if (sources) return sources.get(url);
      const bytes = await fetchBytes(url);
      scripts.set(url, bytes);
      return bytes;
    });
    py.FS.mkdirTree('/out');
    return py;
  })().catch((e) => {
    pyPromise = null;
    throw e;
  });
  return pyPromise;
}

function mountGame(py, files) {
  if (mounted) {
    try { py.FS.unmount('/game'); } catch { /* not mounted */ }
  }
  py.FS.mkdirTree('/game');
  py.FS.mount(
    py.FS.filesystems.WORKERFS,
    { blobs: files.map(({ relPath, file }) => ({ name: relPath, data: file })) },
    '/game',
  );
  mounted = true;
}

function workerCount() {
  const cores = navigator.hardwareConcurrency || 1;
  const memory = navigator.deviceMemory || 4;
  return Math.max(1, Math.min(4, Math.floor(cores / 2), Math.floor(memory / 2)));
}

function clearOutput(py) {
  py.runPython('import shutil\nshutil.rmtree("/out", ignore_errors=True)');
  py.FS.mkdirTree('/out');
}

function ownedBytes(bytes) {
  return bytes.byteOffset === 0 && bytes.byteLength === bytes.buffer.byteLength
    ? bytes
    : bytes.slice();
}

function writeFsFile(py, fullPath, bytes) {
  const slash = fullPath.lastIndexOf('/');
  if (slash > 0) py.FS.mkdirTree(fullPath.slice(0, slash));
  py.FS.writeFile(fullPath, bytes);
}

function workerErrorResult(error) {
  let msg = (error && error.message) || String(error);
  if (error && error.type === 'Refused') {
    if (msg.includes('Traceback (most recent call last)')) {
      self.postMessage({ event: 'line', text: msg });
      msg = msg.trim().split('\n').pop();
    }
    return { refused: msg };
  }
  return { unavailable: msg };
}

function spawnHelper(index, onLine, onStep) {
  return attachHelperWorker(new Worker(import.meta.url, { type: 'module' }), index, onLine, onStep);
}

async function prepareParts(py, files, workPlanJson, log, progress) {
  const count = workerCount();
  if (count === 1) return 0;

  const helpers = [];
  const fractions = Array(count).fill(0);
  log(`Rebuilding textures, shaders, and tables with ${count} workers`);
  const start = performance.now();
  progress(0.08, 'Starting build workers');

  const builder = py.globals.get('builder');
  let planProxy = null;
  let merged = null;
  let auditsProxy = null;
  try {
    planProxy = builder.plan_audit_shards('/game', count);
    const { all_files: allFiles, shards } = planProxy.toJs({ dict_converter: Object.fromEntries });
    planProxy.destroy();
    planProxy = null;

    for (let i = 0; i < count; i++) {
      helpers.push(spawnHelper(i, log, (fraction) => {
        fractions[i] = fraction;
        const done = fractions.reduce((a, b) => a + b, 0);
        progress(0.18 + 0.70 * done / count, 'Packing textures, shaders, and tables');
      }));
    }

    progress(0.09, 'Auditing sprite textures (pass 1)');
    const p1Done = await Promise.all(
      helpers.map((h, i) => h.call('audit1', [files, helperBaseEntries, scripts, shards[i]])),
    );
    const p1Jsons = p1Done.map((r) => r.json);
    merged = builder.audit_merge_pass1(allFiles, p1Jsons);
    const queryJson = builder.audit_pass2_query(merged);

    let p2Jsons = [];
    if (queryJson) {
      progress(0.14, 'Auditing sprite textures (pass 2)');
      const p2Done = await Promise.all(helpers.map((h, i) => h.call('audit2', [shards[i], queryJson])));
      p2Jsons = p2Done.map((r) => r.json);
    }
    auditsProxy = builder.audit_finalize_parts(merged, p2Jsons, workPlanJson, count);
    const workerAudits = auditsProxy.toJs();
    auditsProxy.destroy();
    auditsProxy = null;
    merged.destroy();
    merged = null;

    progress(0.18, 'Packing textures, shaders, and tables');
    const parts = await Promise.all(helpers.map(async (h, i) => {
      const res = await h.call('part', [i, count, workPlanJson, workerAudits[i]]);
      h.terminate();
      return res.outputs;
    }));
    while (parts.length) {
      for (const [path, bytes] of parts.pop()) {
        writeFsFile(py, path, bytes);
      }
    }
    log(`Packed textures, shaders, and tables in ${((performance.now() - start) / 1000).toFixed(1)} s`);
    return count;
  } catch (error) {
    if (error instanceof BuildFailure) throw error;
    log(`Parallel build stopped (${error.message}). Retrying with one worker.`);
    clearOutput(py);
    progress(0.08, 'Restarting build with one worker');
    return 0;
  } finally {
    auditsProxy?.destroy();
    merged?.destroy();
    planProxy?.destroy();
    builder.destroy();
    for (const h of helpers) h.terminate();
  }
}

const log = (text) => self.postMessage({ event: 'line', text });
const progress = (fraction, text) => self.postMessage({ event: 'step', fraction, text });

self.addEventListener('messageerror', () => {
  self.postMessage({ event: 'messageerror', error: 'Worker could not read request' });
});

bindWorkerApi({
  async audit1(files, base, sources, auditFiles) {
    try {
      const py = await python(sources);
      mountGame(py, files);
      py.FS.mkdirTree('/base');
      for (const [name, bytes] of base) writeFsFile(py, `/base/${name}`, bytes);
      const builder = py.globals.get('builder');
      try {
        const json = builder.audit_pass1_part('/game', auditFiles);
        return { json };
      } finally {
        builder.destroy();
      }
    } catch (error) {
      return workerErrorResult(error);
    }
  },

  async audit2(auditFiles, queryJson) {
    try {
      const py = await python();
      const builder = py.globals.get('builder');
      try {
        const json = builder.audit_pass2_part('/game', auditFiles, queryJson);
        return { json };
      } finally {
        builder.destroy();
      }
    } catch (error) {
      return workerErrorResult(error);
    }
  },

  async part(index, count, workPlanJson, auditJson) {
    try {
      const py = await python();
      clearOutput(py);
      const builder = py.globals.get('builder');
      let pathsProxy = null;
      try {
        pathsProxy = builder.prepare_part('/game', '/base', '/out', index, count, workPlanJson, auditJson, log, progress);
        const paths = pathsProxy.toJs();
        const outputs = paths.map((path) => [path, ownedBytes(py.FS.readFile(path))]);
        clearOutput(py);
        return { outputs, transfer: outputs.map(([, bytes]) => bytes.buffer) };
      } finally {
        pathsProxy?.destroy();
        builder.destroy();
      }
    } catch (error) {
      return workerErrorResult(error);
    }
  },

  async ping() {
    await python();
    return { ok: true };
  },

  async check(files, pinned) {
    verified = null;
    verifiedBuild = null;
    helperBaseEntries = [];
    const py = await python();
    mountGame(py, files);
    const { verdict, baseEntries } = await checkInstall(py, {
      fetchBytes,
      pinned,
      gameDir: '/game',
    });
    if (!verdict.ok) return verdict;
    verified = files;
    verifiedBuild = verdict.build;
    helperBaseEntries = baseEntries.filter(([rel]) => rel === 'builtin-cg.json' || rel.startsWith('cg/'));
    return verdict;
  },

  async build() {
    if (!verified || !verifiedBuild) throw new Error('Select and check the game folder first.');
    const py = await python();
    clearOutput(py);
    try {
      const res = await runBuild(py, {
        gameDir: '/game',
        buildName: verifiedBuild,
        log,
        progress,
        prepare: (workPlanJson) => prepareParts(py, verified, workPlanJson, log, progress),
      });
      const outputs = [];
      const game = [];
      const transfer = [];
      for (const [dst, kind, path] of res.entries) {
        if (kind === 'out') {
          const bytes = ownedBytes(py.FS.readFile(path));
          outputs.push([dst, bytes.buffer]);
          transfer.push(bytes.buffer);
        } else {
          game.push([dst, path]);
        }
      }
      const pcBytes = ownedBytes(py.FS.readFile(res.aot_metadata.persistent_calls));
      const ecBytes = ownedBytes(py.FS.readFile(res.aot_metadata.engine_classes));
      transfer.push(pcBytes.buffer, ecBytes.buffer);
      return {
        summary: res.summary,
        outputs,
        game,
        persistentCallsBytes: pcBytes.buffer,
        engineClassesBytes: ecBytes.buffer,
        transfer,
      };
    } finally {
      clearOutput(py);
    }
  },
});
