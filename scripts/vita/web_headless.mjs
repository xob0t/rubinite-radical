// Runs the browser builder's data-prep build under Node, headless: the staged site's own Python (web/builder.py
// in Pyodide, the same Pyodide release the page loads), its own JS (web/pyrun.js, web/dxt.js, web/vpk.js) and
// Radical's browser_build.js, on the install folder read-only (NODEFS instead of the page's WORKERFS). Format-3
// zero-encryption open-source base: pass --eboot <eboot.bin> to assemble a full VPK, or --no-vpk to benchmark
// data preparation only. A refused install prints the player's message and exits 2.
//
//   Requires ffmpeg on PATH for tutorial stills (Node lacks WebCodecs).
//   npm install --prefix work/web-node pyodide@314.0.8          (once)
//   node scripts/vita/web_headless.mjs --site work/web-site --game "<Rubinite>" --out work/web-headless/Rubinite.vpk
//        [--eboot <eboot.bin>] [--pyodide work/web-node/node_modules/pyodide] [--workers N] [--no-js-dxt]
//        [--only-textures sharedassets1.assets,...] [--no-vpk]
//
// Like the page, it reads the LiveArea art's sources only from the site (base/store/, staged by stage_web.py) and asks
// Steam for nothing. Prints one JSON line at the end: the build's summary, the time of each phase and the VPK's size.
import { execFileSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { openAsBlob } from 'node:fs';
import { open, readFile, mkdir, mkdtemp, readdir, rename, rm } from 'node:fs/promises';
import { availableParallelism } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';

function ownedBytes(bytes) {
  return bytes.byteOffset === 0 && bytes.byteLength === bytes.buffer.byteLength
    ? bytes
    : bytes.slice();
}

function clearOutput(py) {
  py.runPython('import shutil\nshutil.rmtree("/out", ignore_errors=True)');
  py.FS.mkdirTree('/out');
}

function sha256Buf(buf) {
  return createHash('sha256').update(buf).digest('hex');
}

async function sha256File(path) {
  const hash = createHash('sha256');
  const fh = await open(path, 'r');
  try {
    const buf = Buffer.allocUnsafe(4 << 20);
    while (true) {
      const { bytesRead } = await fh.read(buf, 0, buf.length, null);
      if (!bytesRead) break;
      hash.update(buf.subarray(0, bytesRead));
    }
  } finally {
    await fh.close();
  }
  return hash.digest('hex');
}

function writeFsFile(py, fullPath, bytes) {
  const slash = fullPath.lastIndexOf('/');
  if (slash > 0) py.FS.mkdirTree(fullPath.slice(0, slash));
  py.FS.writeFile(fullPath, bytes);
}

export async function writeHeadlessVpk(web, dest, options) {
  const { parseCgProgramsManifest } = await import(pathToFileURL(join(web, 'vpk.js')).href);
  const { writeGamePackage } = await import(pathToFileURL(join(web, 'browser_build.js')).href);
  const part = `${dest}.${randomUUID()}.part`;
  const target = {
    async createWritable() {
      await mkdir(dirname(dest), { recursive: true });
      const fh = await open(part, 'wx');
      return {
        write: bytes => fh.writeFile(bytes),
        close: () => fh.close(),
        abort: () => fh.close(),
      };
    },
  };
  try {
    const size = await writeGamePackage(target, { ...options, parseCg: parseCgProgramsManifest });
    await rename(part, dest);
    return size;
  } catch (err) {
    await rm(part, { force: true });
    throw err;
  }
}

if (!isMainThread) {
  const { web, game, pyodide, useJsDxt, failWorker, workerIndex } = workerData;
  const { loadPyodide } = await import(pathToFileURL(join(pyodide, 'pyodide.mjs')).href);
  const { PACKAGES, installPython } = await import(pathToFileURL(join(web, 'pyrun.js')).href);
  const fetchBytes = async (url) => new Uint8Array(await readFile(join(web, url)));

  let pyPromise = null;
  function getPy(base) {
    pyPromise ??= (async () => {
      const py = await loadPyodide({ indexURL: pyodide + '/' });
      if (useJsDxt) {
        const { encode } = await import(pathToFileURL(join(web, 'dxt.js')).href);
        py.registerJsModule('rubinite_dxt', { encode });
      }
      await py.loadPackage(PACKAGES, { messageCallback() {} });
      await installPython(py, fetchBytes);
      py.FS.mkdirTree('/game');
      py.FS.mount(py.FS.filesystems.NODEFS, { root: game }, '/game');
      py.FS.mkdirTree('/base');
      for (const [name, bytes] of base) writeFsFile(py, '/base/' + name, bytes);
      py.FS.mkdirTree('/out');
      return py;
    })().catch((e) => {
      pyPromise = null;
      throw e;
    });
    return pyPromise;
  }

  const log = (text) => parentPort.postMessage({ event: 'line', text });
  const progress = (fraction, text) => parentPort.postMessage({ event: 'step', fraction, text });

  parentPort.on('messageerror', () => {
    parentPort.postMessage({ event: 'messageerror', error: 'Worker could not read request' });
  });

  parentPort.on('message', async ({ id, fn, args }) => {
    try {
      if (fn === 'audit1') {
        const [base, auditFiles] = args;
        const py = await getPy(base);
        const builder = py.globals.get('builder');
        try {
          const json = builder.audit_pass1_part('/game', auditFiles);
          parentPort.postMessage({ id, result: { json } });
        } finally {
          builder.destroy();
        }
      } else if (fn === 'audit2') {
        const [auditFiles, queryJson] = args;
        const py = await getPy();
        const builder = py.globals.get('builder');
        try {
          const json = builder.audit_pass2_part('/game', auditFiles, queryJson);
          parentPort.postMessage({ id, result: { json } });
        } finally {
          builder.destroy();
        }
      } else if (fn === 'part') {
        if (failWorker && workerIndex === 0) {
          parentPort.postMessage({ id, result: { unavailable: 'Simulated worker resource failure' } });
          return;
        }
        const [index, count, workPlanJson, auditJson] = args;
        const py = await getPy();
        clearOutput(py);
        const builder = py.globals.get('builder');
        let pathsProxy = null;
        try {
          pathsProxy = builder.prepare_part('/game', '/base', '/out', index, count, workPlanJson, auditJson, log, progress, true);
          const paths = pathsProxy.toJs();
          const outputs = paths.map((path) => [path, ownedBytes(py.FS.readFile(path))]);
          parentPort.postMessage({ id, result: { outputs } }, outputs.map(([, bytes]) => bytes.buffer));
        } finally {
          pathsProxy?.destroy();
          builder.destroy();
          clearOutput(py);
        }
      } else {
        throw new Error(`Unknown worker rpc: ${fn}`);
      }
    } catch (error) {
      if (error && error.type === 'Refused') {
        let refused = error.message || String(error);
        if (refused.includes('Traceback (most recent call last)')) {
          refused = refused.trim().split('\n').pop();
        }
        parentPort.postMessage({ id, result: { refused } });
      } else {
        parentPort.postMessage({ id, result: { unavailable: (error && error.message) || String(error) } });
      }
    }
  });
} else if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const defaultWorkers = Math.max(1, Math.min(4, Math.floor(availableParallelism() / 2)));
  const { values: a } = parseArgs({
    options: {
      site: { type: 'string', default: 'work/web-site' },
      game: { type: 'string', default: 'C:\\Program Files (x86)\\Steam\\steamapps\\common\\Rubinite' },
      out: { type: 'string', default: 'work/web-headless/Rubinite.vpk' },
      eboot: { type: 'string' },
      pyodide: { type: 'string', default: 'work/web-node/node_modules/pyodide' },
      workers: { type: 'string', default: String(defaultWorkers) },
      'no-js-dxt': { type: 'boolean', default: false },
      'fail-worker': { type: 'boolean', default: false },
      'only-textures': { type: 'string' },
      'no-vpk': { type: 'boolean', default: false },
    },
  });
  if (a['only-textures'] && !a['no-vpk']) {
    throw new Error('--only-textures requires --no-vpk (partial texture builds cannot produce a playable VPK).');
  }
  const web = resolve(a.site, 'web');
  const gameDirHost = resolve(a.game);
  const pyodideDir = resolve(a.pyodide);
  const requestedWorkers = Math.max(1, parseInt(a.workers, 10) || 1);
  const useJsDxt = !a['no-js-dxt'];
  const t0 = Date.now();
  const times = {};
  let peakRss = process.memoryUsage().rss;
  const sampleRss = () => {
    // Node/libuv process.resourceUsage().maxRSS is the OS high-water-mark RSS in KiB on all
    // platforms, capturing peaks even when synchronous Pyodide WASM blocks the JS event loop.
    const r = Math.max(process.memoryUsage().rss, process.resourceUsage().maxRSS * 1024);
    if (r > peakRss) peakRss = r;
  };
  sampleRss();
  const rssSampler = setInterval(sampleRss, 250);
  rssSampler.unref();
  const mark = (name, since) => { sampleRss(); times[name] = +((Date.now() - since) / 1000).toFixed(1); return Date.now(); };
  const log = (text) => console.log(text);

  try {
  const { loadPyodide } = await import(pathToFileURL(join(pyodideDir, 'pyodide.mjs')).href);
  const { BuildFailure, PACKAGES, checkInstall, installPython, readBaseChecked, runBuild } = await import(
    pathToFileURL(join(web, 'pyrun.js')).href);
  const { prepareVideos, packRvid } = await import(pathToFileURL(join(web, 'video.js')).href);
  async function decodeClip(bytes, { fps, outputWidth }) {
    const work = resolve('work');
    await mkdir(work, { recursive: true });
    const dir = await mkdtemp(join(work, 'frames-'));
    try {
      execFileSync('ffmpeg', ['-v', 'error', '-xerror', '-i', 'pipe:0', '-vf',
        `fps=${fps}:start_time=0:round=up,scale=${outputWidth}:-2:flags=area`,
        '-q:v', '6', join(dir, '%05d.jpg')], { input: bytes, windowsHide: true });
      const images = [];
      for (const name of (await readdir(dir)).sort()) images.push(await readFile(join(dir, name)));
      return packRvid(images);
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  }
  const { readBaseManifest } = await import(pathToFileURL(join(web, 'vpk.js')).href);

  let t = Date.now();
  const py = await loadPyodide({ indexURL: pyodideDir + '/' });
  if (useJsDxt) {
    const { encode } = await import(pathToFileURL(join(web, 'dxt.js')).href);
    py.registerJsModule('rubinite_dxt', { encode });
  }
  await py.loadPackage(PACKAGES, { messageCallback() {} });
  const fetchBytes = async (url) => new Uint8Array(await readFile(join(web, url)));
  const versions = await installPython(py, fetchBytes);
  const manifest = JSON.parse(await readFile(join(web, 'base', 'base-manifest.json'), 'utf8'));
  const base = readBaseManifest(manifest);
  py.FS.mkdirTree('/game');
  py.FS.mount(py.FS.filesystems.NODEFS, { root: gameDirHost }, '/game');
  py.FS.mkdirTree('/out');
  t = mark('pyodide_setup', t);

  const { verdict, baseEntries } = await checkInstall(py, {
    fetchBytes,
    pinned: manifest,
    gameDir: '/game',
  });
  if (!verdict.ok) {
    console.error(verdict.error);
    process.exit(2);
  }
  const helperBaseEntries = baseEntries.filter(([rel]) => rel === 'builtin-cg.json' || rel.startsWith('cg/'));
  log(`checked: ${verdict.build} (workers=${requestedWorkers}, js_dxt=${useJsDxt})`);
  t = mark('identity_check', t);

  let lastStep = '';
  const progress = (fraction, text) => {
    const line = `${Math.round(fraction * 100)}% ${text}`;
    if (text !== lastStep) { lastStep = text; if (!text.startsWith('Textures:')) log(line); }
  };

  const selfPath = fileURLToPath(import.meta.url);
  function spawnHelper(workerIndex) {
    const w = new Worker(selfPath, {
      workerData: { web, game: gameDirHost, pyodide: pyodideDir, useJsDxt, failWorker: a['fail-worker'], workerIndex },
    });
    let nextId = 0;
    const pending = new Map();
    let deadError = null;

    function failAll(error) {
      if (!deadError) deadError = error;
      for (const { reject } of pending.values()) reject(deadError);
      pending.clear();
    }

    w.on('error', (err) => failAll(err instanceof Error ? err : new Error(String(err))));
    w.on('messageerror', () => failAll(new Error('Could not read worker result')));
    w.on('exit', (code) => {
      if (pending.size) failAll(new Error(`Worker ${workerIndex + 1} exited (${code})`));
    });
    w.on('message', (data) => {
      if (data.event === 'line') {
        log(`Worker ${workerIndex + 1}: ${data.text}`);
      } else if (data.event === 'step') {
        // Per-worker progress is suppressed in headless log noise.
      } else if (data.event === 'messageerror') {
        failAll(new Error(data.error || 'Worker could not read request'));
      } else {
        const entry = pending.get(data.id);
        if (!entry) return;
        pending.delete(data.id);
        if (data.result?.refused) {
          entry.reject(new BuildFailure(data.result.refused));
        } else if (data.result?.unavailable) {
          entry.reject(new Error(data.result.unavailable));
        } else if ('failure' in data) {
          entry.reject(new Error(data.failure || 'Worker RPC failed'));
        } else {
          entry.resolve(data.result);
        }
      }
    });

    return {
      call(fn, args) {
        if (deadError) return Promise.reject(deadError);
        const id = ++nextId;
        return new Promise((resolve, reject) => {
          pending.set(id, { resolve, reject });
          try {
            w.postMessage({ id, fn, args });
          } catch (err) {
            pending.delete(id);
            reject(err instanceof Error ? err : new Error(String(err)));
          }
        });
      },
      terminate() {
        failAll(new Error('Worker terminated'));
        return w.terminate();
      },
    };
  }

  let usedWorkers = 1;
  async function prepareParts(checkInputs) {
    if (requestedWorkers <= 1) return 0;
    const count = requestedWorkers;
    const helpers = [];
    log(`Rebuilding textures, shaders, and tables with ${count} workers`);
    const builder = py.globals.get('builder');
    let planProxy = null;
    let merged = null;
    let auditsProxy = null;
    try {
      planProxy = builder.plan_audit_shards('/game', count);
      const { all_files: allFiles, shards } = planProxy.toJs({ dict_converter: Object.fromEntries });
      planProxy.destroy();
      planProxy = null;

      for (let i = 0; i < count; i++) helpers.push(spawnHelper(i));

      let tp = Date.now();
      const [p1Done, inputs] = await Promise.all([
        Promise.all(helpers.map((h, i) => h.call('audit1', [helperBaseEntries, shards[i]]))),
        Promise.resolve().then(() => {
          const plan = checkInputs();
          progress(0.09, 'Auditing sprite textures (pass 1)');
          builder.prepare_shader_jobs('/game', '/base', '/out', log);
          return plan;
        }),
      ]);
      const p1Jsons = p1Done.map((r) => r.json);
      merged = builder.audit_merge_pass1(allFiles, p1Jsons);
      const queryJson = builder.audit_pass2_query(merged);
      tp = mark('audit_pass1', tp);

      let p2Jsons = [];
      if (queryJson) {
        progress(0.14, 'Auditing sprite textures (pass 2)');
        const p2Done = await Promise.all(helpers.map((h, i) => h.call('audit2', [shards[i], queryJson])));
        p2Jsons = p2Done.map((r) => r.json);
      }
      const workPlanJson = builder.worker_plan_json(inputs);
      auditsProxy = builder.audit_finalize_parts(merged, p2Jsons, workPlanJson, count);
      const workerAudits = auditsProxy.toJs();
      auditsProxy.destroy();
      auditsProxy = null;
      merged.destroy();
      merged = null;
      tp = mark('audit_pass2', tp);

      progress(0.18, 'Packing textures, shaders, and tables');
      const [parts] = await Promise.all([
        Promise.all(helpers.map(async (h, i) => {
          const res = await h.call('part', [i, count, workPlanJson, workerAudits[i]]);
          await h.terminate();
          return res.outputs;
        })),
        Promise.resolve().then(() => builder.prepare_art(inputs, '/out', log)),
      ]);
      while (parts.length) {
        for (const [path, bytes] of parts.pop()) {
          writeFsFile(py, path, bytes);
        }
      }
      mark('parallel_parts', tp);
      usedWorkers = count;
      return count;
    } catch (error) {
      if (error instanceof BuildFailure || error?.type === 'Refused') throw error;
      log(`Parallel build stopped (${error.message}). Retrying with one worker.`);
      clearOutput(py);
      progress(0.08, 'Restarting build with one worker');
      usedWorkers = 1;
      return 0;
    } finally {
      auditsProxy?.destroy();
      merged?.destroy();
      planProxy?.destroy();
      builder.destroy();
      await Promise.all(helpers.map((h) => h.terminate()));
    }
  }

  const only = a['only-textures'] ? py.toPy(a['only-textures'].split(',')) : undefined;
  let res;
  try {
    res = await runBuild(py, {
      gameDir: '/game',
      buildName: verdict.build,
      log,
      progress,
      prepare: async checkInputs => {
        const count = await prepareParts(checkInputs);
        await prepareVideos(py, checkInputs(), log, decodeClip);
        return count;
      },
      onlyTextures: only,
    });
  } finally {
    only?.destroy();
  }
  t = mark('build', t);

  const outputs = [];
  const gameFiles = [];
  let manifestSha = null;
  let texturesBinSha = null;
  for (const [dst, kind, path] of res.entries) {
    if (kind === 'out') {
      const bytes = py.FS.readFile(path);
      if (dst === 'data/radical-textures/manifest.bin') manifestSha = sha256Buf(bytes);
      else if (dst === 'data/radical-textures/textures.bin') texturesBinSha = sha256Buf(bytes);
      outputs.push([dst, bytes]);
    } else {
      gameFiles.push([dst, await openAsBlob(join(gameDirHost, path))]);
    }
  }
  let vpkSize = null;
  let vpkSha = null;
  if (!a['no-vpk']) {
    if (!a.eboot) {
      throw new Error('--eboot <path> is required to write a VPK (or pass --no-vpk for data-prep only).');
    }
    const ebootBytes = new Uint8Array(await readFile(resolve(a.eboot)));
    const dest = resolve(a.out);
    const fetchBase = async (path) => new Uint8Array(await readFile(join(web, 'base', path)));
    const readBase = (rel) => readBaseChecked(fetchBase, base.files[rel]);
    vpkSize = await writeHeadlessVpk(web, dest, { base, readBase, ebootBytes, outputs, gameFiles });
    vpkSha = await sha256File(dest);
    t = mark('write_vpk', t);
  }
  times.total = +((Date.now() - t0) / 1000).toFixed(1);
  sampleRss();
  const mem = process.memoryUsage();
  console.log(JSON.stringify({
    build: verdict.build,
    workers: requestedWorkers,
    used_workers: usedWorkers,
    js_dxt: useJsDxt,
    vpk: a['no-vpk'] ? null : resolve(a.out),
    vpk_bytes: vpkSize,
    vpk_sha256: vpkSha,
    manifest_sha256: manifestSha,
    textures_bin_sha256: texturesBinSha,
    entries: res.entries.length,
    summary: res.summary,
    times,
    python: versions,
    wasm_heap_bytes: py._module.HEAP8.length,
    peak_rss_bytes: peakRss,
    end_rss_bytes: mem.rss,
    rss_bytes: peakRss,
  }));
  } finally {
    clearInterval(rssSampler);
  }
}
