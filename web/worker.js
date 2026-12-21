// Rubinite browser builder: the Pyodide worker. The player's folder is mounted read-only (WORKERFS) at /game; the
// port's Python (web/builder.py and the port's build tools) makes the data in /out. Generic RPC from Radical's
// tools/web-builder/worker_helpers.js (staged beside this file). Parallel worker-pool flow after xob0t/mrb-radical's
// web/worker.js (MIT, (c) 2026 xob0t).
import { encode } from './dxt.js';
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs';
import { bindWorkerApi, downloadBytes } from './worker_helpers.js';
import { PACKAGES, checkInstall, installPython, runBuild } from './pyrun.js?v=3';

const HINT = 'Stage the site with python -I scripts/vita/stage_web.py.';
const fetchBytes = (url) => downloadBytes(url, HINT);
let pyPromise = null;
let mounted = false;
let verified = null;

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

// files: [{relPath, file}] of the Rubinite folder (relPath inside it, '/'-separated).
function mountGame(py, files) {
  if (mounted) {
    try { py.FS.unmount('/game'); } catch { /* not mounted */ }
  }
  py.FS.mkdirTree('/game');
  py.FS.mount(py.FS.filesystems.WORKERFS, { blobs: files.map(({ relPath, file }) => ({ name: relPath, data: file })) },
    '/game');
  mounted = true;
}

// Each helper needs its own Python heap. Leave room for the tab, the final pack
// and the rest of the system. Use the original serial build on small machines.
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

class BuildFailure extends Error {}

function spawnHelper(index, onLine, onStep) {
  const helper = new Worker(import.meta.url, { type: 'module' });
  let nextId = 0;
  const pending = new Map();
  let deadError = null;

  function failAll(error) {
    if (!deadError) deadError = error;
    for (const { reject } of pending.values()) reject(deadError);
    pending.clear();
  }

  helper.onerror = (event) => {
    event.preventDefault();
    failAll(new Error(event.message || 'Worker stopped'));
  };
  helper.onmessageerror = () => failAll(new Error('Could not read worker result'));
  helper.onmessage = ({ data }) => {
    if (data.event === 'line') {
      onLine(`Worker ${index + 1}: ${data.text}`);
    } else if (data.event === 'step') {
      onStep(data.fraction, data.text);
    } else {
      const entry = pending.get(data.id);
      if (!entry) return;
      pending.delete(data.id);
      if (data.result?.unavailable) {
        entry.reject(new Error(data.result.unavailable));
      } else if ('failure' in data) {
        // A rejected game file or failed texture check will also fail serially.
        entry.reject(new BuildFailure(data.failure));
      } else {
        entry.resolve(data.result);
      }
    }
  };

  return {
    call(fn, args) {
      if (deadError) return Promise.reject(deadError);
      const id = ++nextId;
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
        helper.postMessage({ id, fn, args });
      });
    },
    terminate() {
      failAll(new Error('Worker terminated'));
      helper.terminate();
    },
  };
}

async function prepareParts(py, files, log, progress) {
  const count = workerCount();
  if (count === 1) return 0;

  const helpers = [];
  const fractions = Array(count).fill(0);
  // Share the checked plan, never the decryption key. Game files are structured-cloned
  // File handles, not copies of the 3.9 GiB install.
  const base = [['plan.json', py.FS.readFile('/base/plan.json')]];
  log(`Rebuilding textures and tables with ${count} workers`);
  const start = performance.now();
  progress(0.08, 'Starting build workers');

  const builder = py.globals.get('builder');
  let planProxy = null;
  let merged = null;
  let auditsProxy = null;
  try {
    planProxy = builder.plan_audit_shards('/game', count, '/base');
    const { all_files: allFiles, shards } = planProxy.toJs({ dict_converter: Object.fromEntries });
    planProxy.destroy();
    planProxy = null;

    for (let i = 0; i < count; i++) {
      helpers.push(spawnHelper(i, log, (fraction) => {
        fractions[i] = fraction;
        const done = fractions.reduce((a, b) => a + b, 0);
        progress(0.18 + 0.70 * done / count, 'Packing textures and tables');
      }));
    }

    // Phase 1: sharded sprite audit pass 1 across all helpers (also boots Pyodide + WORKERFS once).
    progress(0.09, 'Auditing sprite textures (pass 1)');
    const p1Done = await Promise.all(helpers.map((h, i) => h.call('audit1', [files, base, scripts, shards[i]])));
    const p1Jsons = p1Done.map((r) => r.json);
    merged = builder.audit_merge_pass1(allFiles, p1Jsons);
    const queryJson = builder.audit_pass2_query(merged);

    // Phase 2: sharded sprite audit pass 2 raw-byte scans when candidates exist.
    let p2Jsons = [];
    if (queryJson) {
      progress(0.14, 'Auditing sprite textures (pass 2)');
      const p2Done = await Promise.all(helpers.map((h, i) => h.call('audit2', [shards[i], queryJson])));
      p2Jsons = p2Done.map((r) => r.json);
    }
    auditsProxy = builder.audit_finalize_parts(merged, p2Jsons, '/base', count);
    const workerAudits = auditsProxy.toJs();
    auditsProxy.destroy();
    auditsProxy = null;
    merged.destroy();
    merged = null;

    // Phase 3: parallel texture packing, inline stripping, and port tables.
    progress(0.18, 'Packing textures and tables');
    const parts = await Promise.all(helpers.map(async (h, i) => {
      const res = await h.call('part', [i, count, workerAudits[i]]);
      h.terminate();
      return res.outputs;
    }));
    // Drop each transferred buffer once the filesystem has its own copy.
    while (parts.length) {
      for (const [path, bytes] of parts.pop()) {
        py.FS.mkdirTree(path.slice(0, path.lastIndexOf('/')));
        py.FS.writeFile(path, bytes);
      }
    }
    log(`Packed textures and tables in ${((performance.now() - start) / 1000).toFixed(1)} s`);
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

bindWorkerApi({
  async audit1(files, base, sources, auditFiles) {
    try {
      const py = await python(sources);
      mountGame(py, files);
      py.FS.mkdirTree('/base');
      for (const [name, bytes] of base) py.FS.writeFile('/base/' + name, bytes);
      const builder = py.globals.get('builder');
      try {
        const json = builder.audit_pass1_part('/game', auditFiles);
        return { json };
      } finally {
        builder.destroy();
      }
    } catch (error) {
      if (error.type === 'Refused') throw error;
      return { unavailable: error.message || String(error) };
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
      if (error.type === 'Refused') throw error;
      return { unavailable: error.message || String(error) };
    }
  },

  async part(index, count, auditJson) {
    try {
      const py = await python();
      clearOutput(py);
      const builder = py.globals.get('builder');
      let pathsProxy = null;
      try {
        pathsProxy = builder.prepare_part('/game', '/base', '/out', index, count, auditJson, log, progress);
        const paths = pathsProxy.toJs();
        const outputs = paths.map((path) => [path, ownedBytes(py.FS.readFile(path))]);
        clearOutput(py);
        return { outputs, transfer: outputs.map(([, bytes]) => bytes.buffer) };
      } finally {
        pathsProxy?.destroy();
        builder.destroy();
      }
    } catch (error) {
      // Pyodide exposes the Python exception class as type. Refused means the
      // input failed validation. Resource failures can occur even after startup.
      if (error.type === 'Refused') throw error;
      return { unavailable: error.message || String(error) };
    }
  },

  async ping() {
    await python();
    return { ok: true };
  },

  // pyrun.js checkInstall: the pins, then the base's key from the player's managed DLLs. The key goes back to the
  // page, which decrypts the rest of the base with it when it writes the VPK.
  async check(files, pinned) {
    verified = null;
    const py = await python();
    mountGame(py, files);
    const byLower = new Map(files.map(({ relPath, file }) => [relPath.toLowerCase(), file]));
    const verdict = await checkInstall(py, {
      fetchBytes,
      pinned,
      gameDir: '/game',
      readKeyFile: async (rel) => {
        const file = byLower.get(rel.toLowerCase());
        return file ? new Uint8Array(await file.arrayBuffer()) : null;
      },
    });
    if (!verdict.ok) return verdict;
    verified = files;
    const key = verdict.key.slice().buffer;
    return { ...verdict, key, transfer: [key] };
  },

  async build() {
    if (!verified) throw new Error('Select and check the game folder first.');
    const py = await python();
    clearOutput(py);
    const res = await runBuild(py, {
      gameDir: '/game',
      log,
      progress,
      prepare: () => prepareParts(py, verified, log, progress),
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
    clearOutput(py);
    return { summary: res.summary, outputs, game, transfer };
  },
});
