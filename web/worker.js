// Rubinite browser builder: Pyodide data-prep coordinator & helper worker (zero-encryption format-3).
import { prepareVideos } from './video.js';
import { encode } from './dxt.js';
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs';
import { bindWorkerApi, downloadBytes } from './worker_helpers.js';
import { BuildFailure, PACKAGES, attachHelperWorker, bufferWorkerReads, checkInstall, installPython, runBuild } from './pyrun.js?v=11';

const HINT = 'Stage the site with python -I scripts/vita/stage_web.py.';
const fetchBytes = (url) => downloadBytes(url, HINT);
let pyPromise = null;
let mounted = false;
let verified = null;
let metadata = null;
let verifiedBuild = null;
let helperBaseEntries = [];

const scripts = new Map();
function python(sources) {
  pyPromise ??= (async () => {
    const py = await loadPyodide();
    bufferWorkerReads(py.FS.filesystems.WORKERFS);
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

async function prepareParts(py, files, checkInputs, log, progress) {
  const count = workerCount();
  if (count === 1) return 0;

  const helpers = [];
  const fractions = Array(count).fill(0);
  log(`Rebuilding textures, shaders, and tables with ${count} workers`);
  const start = performance.now();
  progress(0.01, 'Starting build workers');

  const builder = py.globals.get('builder');
  let planProxy = null;
  let merged = null;
  let auditsProxy = null;
  let videoTask;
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

    const [p1Done, inputs] = await Promise.all([
      Promise.all(helpers.map((h, i) => h.call('audit1', [files, helperBaseEntries, scripts, shards[i]]))),
      Promise.resolve().then(() => {
        const plan = checkInputs();
        progress(0.09, 'Auditing sprite textures (pass 1)');
        builder.prepare_shader_jobs('/game', '/base', '/out', log);
        return plan;
      }),
    ]);
    log(`Sprite audit pass 1 complete (${((performance.now() - start) / 1000).toFixed(1)} s including startup)`);
    const p1Jsons = p1Done.map((r) => r.json);
    merged = builder.audit_merge_pass1(allFiles, p1Jsons);
    const queryJson = builder.audit_pass2_query(merged);

    let p2Jsons = [];
    if (queryJson) {
      const passStart = performance.now();
      progress(0.14, 'Auditing sprite textures (pass 2)');
      const p2Done = await Promise.all(helpers.map((h, i) => h.call('audit2', [shards[i], queryJson])));
      p2Jsons = p2Done.map((r) => r.json);
      log(`Sprite audit pass 2 complete (${((performance.now() - passStart) / 1000).toFixed(1)} s)`);
    }
    const workPlanJson = builder.worker_plan_json(inputs);
    auditsProxy = builder.audit_finalize_parts(merged, p2Jsons, workPlanJson, count);
    const workerAudits = auditsProxy.toJs();
    auditsProxy.destroy();
    auditsProxy = null;
    merged.destroy();
    merged = null;

    progress(0.18, 'Packing textures, shaders, and tables');
    videoTask = Promise.resolve().then(() => {
      builder.prepare_art(inputs, '/out', log);
      return prepareVideos(py, inputs, log);
    });
    const [parts] = await Promise.all([
      Promise.all(helpers.map(async (h, i) => {
        const res = await h.call('part', [i, count, workPlanJson, workerAudits[i]]);
        h.terminate();
        return res.outputs;
      })),
      videoTask,
    ]);
    while (parts.length) {
      for (const [path, bytes] of parts.pop()) {
        writeFsFile(py, path, bytes);
      }
    }
    log(`Packed textures, shaders, and tables in ${((performance.now() - start) / 1000).toFixed(1)} s`);
    return count;
  } catch (error) {
    // Release helper heaps before retrying. Let the coordinator finish any pending writes
    // before clearing /out, even when the coordinator itself ran out of memory.
    for (const h of helpers.splice(0)) h.terminate();
    const [coordinator] = await Promise.allSettled([videoTask]);
    for (const cause of [error, coordinator.reason]) {
      if (cause instanceof BuildFailure || cause?.type === 'Refused') throw cause;
    }
    log(`Parallel build stopped (${error.message}). Retrying with one worker.`);
    clearOutput(py);
    py.runPython('import gc; gc.collect()');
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
        pathsProxy = builder.prepare_part('/game', '/base', '/out', index, count, workPlanJson, auditJson, log, progress, true);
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
    metadata?.destroy();
    metadata = null;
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
    // installBase already authenticated the shader sources. Retain a copy
    // for writing the archive without a second trip to the server.
    return { ...verdict, cgEntries: helperBaseEntries.filter(([rel]) => rel.startsWith('cg/')) };
  },

  async scanMetadata() {
    if (!verified) throw new Error('Select and check the game folder first.');
    const py = await python();
    const builder = py.globals.get('builder');
    try {
      metadata?.destroy();
      metadata = builder.scan_metadata('/game', log, progress);
      const paths = builder.write_metadata(metadata, '/out');
      try {
        const pc = ownedBytes(py.FS.readFile(paths.get('persistent_calls')));
        const ec = ownedBytes(py.FS.readFile(paths.get('engine_classes')));
        return { persistentCallsBytes: pc.buffer, engineClassesBytes: ec.buffer, transfer: [pc.buffer, ec.buffer] };
      } finally {
        paths.destroy();
      }
    } finally {
      builder.destroy();
    }
  },

  async build() {
    if (!verified || !verifiedBuild) throw new Error('Select and check the game folder first.');
    const py = await python();
    clearOutput(py);
    try {
      const res = await runBuild(py, {
        gameDir: '/game',
        buildName: verifiedBuild,
        metadata: metadata ?? undefined,
        log,
        progress,
        prepare: async checkInputs => {
          const count = await prepareParts(py, verified, checkInputs, log, progress);
          if (!count) {
            const inputs = checkInputs();
            progress(0.08, 'Building tutorial videos');
            await prepareVideos(py, inputs, log);
          }
          return count;
        },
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
      metadata?.destroy();
      metadata = null;
      clearOutput(py);
    }
  },
});
