// Rubinite PS Vita zero-encryption in-browser VPK builder: the page.
// Builds textures, tables, cg-jobs.bin, LiveArea, and TROPHY.TRP in Pyodide, then compiles eboot.bin
// in-browser via .NET 11 WASM + llvm.wasm + sdk-2d + vita-elf-create.wasm + relpack.js + fself.js,
// and streams Rubinite.vpk directly to disk (Chrome / Edge File System Access API).
import { ZipStreamWriter } from './zip_stream.js';
import { attachCoordinatorWorker, readBaseChecked } from './pyrun.js?v=7';
import { readBaseManifest, writeVpk } from './vpk.js?v=7';

const el = Object.fromEntries([...document.querySelectorAll('[id]')].map((n) => [n.id, n]));
const DATA_DIR = 'Rubinite_Data';
const VPK_NAME = 'Rubinite.vpk';
const SKIP_TOP = new Set(['monobleedingedge', 'd3d12']);
const CHROMIUM = typeof window.showSaveFilePicker === 'function';

const ui = {
  state: CHROMIUM ? 'idle' : 'unsupported',
  note: CHROMIUM ? null : ['err', 'This builder needs desktop Chrome or Edge to write the ~600 MB VPK to disk.'],
  step: [0, ''],
  started: 0,
  base: null,
  files: null, // Map<relPath, File>
  result: null, // {summary, ebootBytes: Uint8Array, outputs: [[name, Uint8Array]], game: [[name, relPath]]}
  log: [],
};

const MB = (n) => `${(n / 1048576).toFixed(n >= 100 * 1048576 ? 0 : 1)} MB`;
function clock(ms) {
  const t = Math.max(0, Math.floor(ms / 1000));
  const mm = String(Math.floor(t / 60) % 60).padStart(2, '0');
  const ss = String(t % 60).padStart(2, '0');
  return `${Math.floor(t / 3600)}:${mm}:${ss}`;
}

function logLine(message) {
  const now = new Date();
  const stamp = now.toTimeString().slice(0, 8);
  for (const line of String(message).split(/\r?\n/)) ui.log.push(`[${stamp}] ${line}`);
}

function accepting() {
  return ['idle', 'rejected', 'failed', 'saved'].includes(ui.state);
}

function setNote(node, value) {
  node.hidden = !value;
  if (value) {
    node.classList.toggle('err', value[0] === 'err');
    if (node.textContent !== value[1]) node.textContent = value[1];
  }
}

function renderProgress() {
  el.meter.value = ui.step[0];
  el.step.textContent = ui.step[1];
  const percent = Math.floor(el.meter.value * 100);
  el.counter.textContent = `${percent}% · ${clock(Date.now() - ui.started)}`;
}

function render() {
  const { state } = ui;
  const working = state === 'building' || state === 'saving';
  el.heading.textContent = {
    unsupported: 'Open in a desktop browser',
    idle: 'Build your VPK',
    scanning: 'Checking game files',
    rejected: 'Check your game folder',
    building: 'Building your VPK',
    ready: 'Ready to save',
    saving: 'Saving your VPK',
    saved: 'VPK saved',
    failed: 'Build failed',
  }[state];
  el.hint.hidden = state !== 'idle';
  setNote(el.status, ui.note);

  el.drop.hidden = !accepting();
  el['drop-label'].textContent = state === 'saved' ? 'Select another folder' : 'Select game folder';
  el['drag-hint'].hidden = !accepting() || state === 'saved';
  if (el.cancel) el.cancel.hidden = state !== 'scanning' && state !== 'building';
  el.save.hidden = state !== 'ready' && state !== 'saved';
  el['save-label'].textContent = state === 'saved' ? 'Save another copy' : 'Save VPK';

  el.progress.hidden = !working;
  if (working) renderProgress();

  el['log-box'].hidden = ui.log.length === 0;
  el.log.textContent = ui.log.join('\n');
}

// --- workers --------------------------------------------------------------------------------------------------------

let workerClient = null;
let aotClientActive = null;
let buildSeq = 0;
let dataProgress = 0;
let compileProgress = 0;

function buildProgress(data, compile, text) {
  dataProgress = Math.max(dataProgress, data);
  compileProgress = Math.max(compileProgress, compile);
  ui.step = [dataProgress * 0.4 + compileProgress * 0.6, text];
  render();
}

function stopPyWorker() {
  if (workerClient) {
    try { workerClient.terminate(); } catch { /* ignore */ }
    workerClient = null;
  }
}

function stopAotWorker() {
  if (aotClientActive) {
    try { aotClientActive.terminate(); } catch { /* ignore */ }
    aotClientActive = null;
  }
}

function cancelBuild() {
  if (ui.state !== 'scanning' && ui.state !== 'building') return;
  buildSeq += 1;
  stopAotWorker();
  stopPyWorker();
  logLine('Build cancelled by user.');
  Object.assign(ui, {
    state: 'failed',
    step: [0, 'Cancelled'],
    note: ['err', 'Build cancelled. Select the folder again to retry.'],
  });
  render();
}

function callPy(fn, ...args) {
  if (!workerClient) {
    workerClient = attachCoordinatorWorker(new Worker('worker.js?v=7', { type: 'module' }), {
      onLine(text) {
        logLine(text);
        render();
      },
      onStep(fraction, text) {
        buildProgress(fraction, 0, text);
      },
      onDead() {
        workerClient = null;
      },
    });
  }
  return workerClient.call(fn, args);
}

async function readManagedDlls(seq, filesMap) {
  const managedPrefix = `${DATA_DIR.toLowerCase()}/managed/`;
  const managedEntries = [];
  for (const [rel, file] of filesMap.entries()) {
    const low = rel.toLowerCase();
    if (!low.startsWith(managedPrefix) || !low.endsWith('.dll')) continue;
    const rest = rel.slice(managedPrefix.length);
    if (rest.includes('/')) continue;
    managedEntries.push([rest, file]);
  }
  managedEntries.sort((a, b) => a[0].localeCompare(b[0]));
  if (managedEntries.length === 0) {
    throw new Error(`${DATA_DIR}/Managed/*.dll files are missing.`);
  }

  const managedDlls = [];
  // Bound the number of file requests and preserve sorted assembly order.
  for (let i = 0; i < managedEntries.length; i += 8) {
    if (seq !== buildSeq) return null;
    const batch = managedEntries.slice(i, i + 8);
    managedDlls.push(...await Promise.all(batch.map(async ([name, file]) => [name, await file.arrayBuffer()])));
  }
  return managedDlls;
}

function translateManaged({ seq, baseManifest, filesMap, roots }) {
  return withAotWorker(async client => {
    const [metadata, managedDlls] = await Promise.all([
      roots, readManagedDlls(seq, filesMap), client.call('prepareManaged', [baseManifest]),
    ]);
    if (seq !== buildSeq || !managedDlls) return null;
    const { persistentCallsBytes, engineClassesBytes } = metadata;
    const transfer = managedDlls.map(([, buf]) => buf);
    if (persistentCallsBytes) transfer.push(persistentCallsBytes);
    if (engineClassesBytes) transfer.push(engineClassesBytes);
    return client.call('buildManaged', [{ managedDlls, persistentCallsBytes, engineClassesBytes }], transfer);
  });
}

function compileSources(sources) {
  const { generatedH, cppFiles, headersGz, sdkGz, llvmGz, vecWasm } = sources;
  const buffers = [generatedH, ...cppFiles.values(), headersGz, sdkGz, llvmGz, vecWasm];
  return withAotWorker(client => client.call('buildEboot', [sources], buffers.map(b => b.buffer)));
}

async function withAotWorker(run) {
  const aotClient = attachCoordinatorWorker(new Worker('aot_rub_worker.js?v=8', { type: 'module' }), {
    onLine(text) {
      logLine(text);
      render();
    },
    onStep(fraction, text) {
      buildProgress(0, Math.max(0, Math.min(1, fraction || 0)), text);
    },
    onDead() {
      if (aotClientActive === aotClient) aotClientActive = null;
    },
  });
  aotClientActive = aotClient;
  try {
    return await run(aotClient);
  } finally {
    if (aotClientActive === aotClient) aotClientActive = null;
    aotClient.terminate();
  }
}

// --- folder selection -----------------------------------------------------------------------------------------------

function scan(entries) {
  const byLower = new Map(entries.map((e) => [e.relPath.toLowerCase(), e]));
  if (!byLower.has('rubinite.exe')) {
    if (byLower.has('globalgamemanagers')) {
      throw new Error(`You picked the ${DATA_DIR} folder. Pick the Rubinite folder that holds it and Rubinite.exe.`);
    }
    throw new Error('Rubinite.exe is not in this folder. Pick the game\'s folder (Steam: right-click Rubinite, '
      + 'Manage, Browse local files).');
  }
  if (!byLower.has(`${DATA_DIR.toLowerCase()}/globalgamemanagers`)) {
    throw new Error(`${DATA_DIR}/globalgamemanagers is missing: the install is incomplete.`);
  }
  return entries.filter((e) => !SKIP_TOP.has(e.relPath.split('/', 1)[0].toLowerCase()));
}

function fromFileList(list) {
  const files = [...list];
  if (!files.length) return null;
  const first = (files[0].webkitRelativePath || files[0].name).replace(/\\/g, '/');
  const rootName = first.includes('/') ? first.split('/', 1)[0] : 'the folder';
  const entries = files.map((file) => {
    const raw = (file.webkitRelativePath || file.name).replace(/\\/g, '/');
    return { relPath: raw.slice(raw.indexOf('/') + 1), file };
  }).filter((e) => e.relPath);
  return { rootName, entries };
}

function readEntries(reader) {
  return new Promise((resolve, reject) => {
    const out = [];
    const next = () => reader.readEntries((batch) => {
      if (!batch.length) resolve(out);
      else { out.push(...batch); next(); }
    }, reject);
    next();
  });
}

async function walk(dir, prefix, out) {
  for (const child of await readEntries(dir.createReader())) {
    const relPath = prefix ? `${prefix}/${child.name}` : child.name;
    if (child.isDirectory) await walk(child, relPath, out);
    else out.push({ relPath, file: await new Promise((res, rej) => child.file(res, rej)) });
  }
}

async function loadBase() {
  const res = await fetch('base/base-manifest.json', { cache: 'no-cache' });
  if (!res.ok) throw new Error(`The site has no base/base-manifest.json (HTTP ${res.status}).`);
  return readBaseManifest(await res.json());
}

// --- build and save -------------------------------------------------------------------------------------------------

async function start(rootName, entries, started = Date.now()) {
  if (!entries || !entries.length || !accepting()) return;
  const seq = ++buildSeq;
  stopAotWorker();
  stopPyWorker();
  Object.assign(ui, {
    state: 'scanning', note: ['', `Checking "${rootName}". The first build also loads Pyodide (~30 MB).`],
    step: [0, ''], files: null, result: null, log: [], started,
  });
  render();

  logLine('Checking game files');
  let base;
  let picked;
  try {
    base = await loadBase();
    if (seq !== buildSeq) return;
    picked = scan(entries);
  } catch (e) {
    if (seq !== buildSeq) return;
    logLine(e.message);
    Object.assign(ui, { state: 'rejected', note: ['err', e.message] });
    render();
    return;
  }
  logLine(`Open-source Vita base ${base.titleId} for ${base.build} (Radical ${base.radicalSources.slice(0, 12)}..., sdk-${base.aotToolchain.sdk_variant})`);

  let verdict;
  try {
    verdict = await callPy('check', picked.map(({ relPath, file }) => ({ relPath, file })), base.raw);
  } catch (e) {
    verdict = { ok: false, error: e.message };
  }
  if (seq !== buildSeq) return;
  if (!verdict.ok) {
    stopPyWorker();
    logLine(verdict.error);
    Object.assign(ui, { state: 'rejected', note: ['err', verdict.error] });
    render();
    return;
  }

  ui.base = base;
  ui.files = new Map(picked.map((e) => [e.relPath, e.file]));
  logLine(`${verdict.build}: checked`);
  Object.assign(ui, {
    state: 'building',
    note: ['ok', `${verdict.build} verified. Keep this tab open while assets and eboot.bin are built locally.`],
    step: [0.01, 'Starting'],
  });
  const tick = setInterval(renderProgress, 500);
  render();

  try {
    const archiveBase = new Map(verdict.cgEntries);
    await Promise.all(base.vpkEntries.map(async ([, rel]) => {
      if (!archiveBase.has(rel)) archiveBase.set(rel, await readBaseChecked(fetchBase, base.files[rel]));
    }));
    if (seq !== buildSeq) return;
    dataProgress = compileProgress = 0;
    const translate = roots => translateManaged({
      seq, baseManifest: base.raw, filesMap: ui.files, roots,
    });
    const pack = async () => {
      const data = await callPy('build');
      if (seq === buildSeq) {
        stopPyWorker();
        logLine(`Data built (${data.summary.texture_pack.textures} textures, cg-jobs ${(data.summary.cg_jobs_bytes / 1048576).toFixed(1)} MiB)`);
      }
      return data;
    };
    // Keep the sequential path on smaller machines. The two pipelines have
    // independent heaps and only share the two small root lists.
    let dataRes, sources;
    if (navigator.deviceMemory >= 8 && navigator.hardwareConcurrency >= 8) {
      const roots = callPy('scanMetadata');
      [dataRes, sources] = await Promise.all([
        roots.then(() => seq === buildSeq ? pack() : null),
        translate(roots),
      ]);
    } else {
      dataRes = await pack();
      if (seq !== buildSeq) return;
      sources = await translate(dataRes);
    }
    if (seq !== buildSeq || !sources) return;
    // Both Pyodide and .NET have exited before Clang allocates a PCH per worker.
    const aotRes = await compileSources(sources);
    if (seq !== buildSeq) return;
    const ebootBytes = new Uint8Array(aotRes.ebootBytes);
    const outputs = dataRes.outputs.map(([n, b]) => [n, new Uint8Array(b)]);

    ui.result = {
      archiveBase,
      summary: dataRes.summary,
      ebootBytes,
      outputs,
      game: dataRes.game,
    };

    const size = ebootBytes.byteLength
      + outputs.reduce((n, [, b]) => n + b.byteLength, 0)
      + dataRes.game.reduce((n, [, rel]) => n + ui.files.get(rel).size, 0)
      + base.vpkEntries.reduce((n, [, rel]) => n + base.files[rel].size, 0);

    logLine(`Build complete in ${clock(Date.now() - ui.started)}. Ready to save.`);
    Object.assign(ui, {
      state: 'ready', step: [1, 'Built'],
      note: ['ok', `${VPK_NAME} · About ${MB(size)} · Compiled 100% locally in your browser.`],
    });
  } catch (e) {
    if (seq !== buildSeq) return;
    // A sibling may still be awaiting file.arrayBuffer() without an active worker.
    ++buildSeq;
    stopAotWorker();
    stopPyWorker();
    logLine(`Build failed: ${e.message}`);
    Object.assign(ui, { state: 'failed', note: ['err', `${e.message} Select the folder again to retry.`] });
    render();
  } finally {
    clearInterval(tick);
    if (seq === buildSeq) render();
  }
}

async function fetchBase(path) {
  const res = await fetch(`base/${path}`, { cache: 'no-cache' });
  if (!res.ok) throw new Error(`Could not download base/${path} (HTTP ${res.status}).`);
  return new Uint8Array(await res.arrayBuffer());
}

async function save() {
  if (!ui.result || ui.state === 'saving') return;
  let handle;
  try {
    handle = await window.showSaveFilePicker({
      suggestedName: VPK_NAME,
      types: [{ description: 'PS Vita package (.vpk)', accept: { 'application/octet-stream': ['.vpk'] } }],
    });
  } catch (e) {
    if (e && e.name === 'AbortError') return;
    ui.note = ['err', `Could not open the save dialog: ${e.message}`];
    render();
    return;
  }
  Object.assign(ui, { state: 'saving', step: [0, ''], note: ['', `Writing ${VPK_NAME}…`], started: Date.now() });
  const tick = setInterval(renderProgress, 500);
  render();
  logLine(`Writing ${VPK_NAME}`);
  let writable = null;
  try {
    writable = await handle.createWritable();
    const size = await writeVpk(new ZipStreamWriter(writable), {
      base: ui.base,
      readBase: rel => ui.result.archiveBase.get(rel),
      ebootBytes: ui.result.ebootBytes,
      outputs: ui.result.outputs,
      gameFiles: ui.result.game.map(([n, rel]) => [n, ui.files.get(rel)]),
      onStep: (fraction, text) => { ui.step = [fraction, text]; },
    });
    writable = null;
    logLine(`Wrote ${handle.name} (${MB(size)}) in ${clock(Date.now() - ui.started)}`);
    Object.assign(ui, {
      state: 'saved', step: [1, 'Done'],
      note: ['ok', `${handle.name} saved (${MB(size)}). Copy it to ux0:VPK/ and install it with VitaShell. Install libshacccg.suprx before playing. The first launch prepares shaders.`],
    });
  } catch (e) {
    logLine(`Save failed: ${e.message}`);
    if (writable) {
      try { await writable.abort(); } catch { /* ignore */ }
    }
    Object.assign(ui, { state: 'ready', note: ['err', `Could not write the VPK: ${e.message}. Save again to retry.`] });
  } finally {
    clearInterval(tick);
    render();
  }
}

// --- events ---------------------------------------------------------------------------------------------------------

el.drop.addEventListener('click', () => { if (accepting()) el['dir-input'].click(); });
el['dir-input'].addEventListener('change', async () => {
  const started = Date.now();
  const picked = fromFileList(el['dir-input'].files);
  el['dir-input'].value = '';
  if (picked) await start(picked.rootName, picked.entries, started);
});
el.save.addEventListener('click', () => { save(); });
if (el.cancel) el.cancel.addEventListener('click', () => { cancelBuild(); });

let dragDepth = 0;
function setDragging(on) {
  document.body.classList.toggle('dragging', on);
}

document.addEventListener('dragenter', (e) => {
  if (!accepting() || ![...e.dataTransfer.types].includes('Files')) return;
  dragDepth += 1;
  setDragging(true);
});

document.addEventListener('dragleave', () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) setDragging(false);
});

document.addEventListener('dragover', (e) => e.preventDefault());

document.addEventListener('drop', async (e) => {
  e.preventDefault();
  dragDepth = 0;
  setDragging(false);
  if (!accepting()) return;
  const item = [...(e.dataTransfer.items || [])].find((it) => it.kind === 'file');
  const entry = item && item.webkitGetAsEntry ? item.webkitGetAsEntry() : null;
  if (!entry || !entry.isDirectory) {
    Object.assign(ui, { state: 'rejected', note: ['err', 'Drop the Rubinite folder itself.'] });
    render();
    return;
  }
  const started = Date.now();
  const out = [];
  try {
    await walk(entry, '', out);
    await start(entry.name, out, started);
  } catch (err) {
    Object.assign(ui, { state: 'rejected', note: ['err', err.message] });
    render();
  }
});

render();
loadBase().then((b) => {
  el.version.textContent = b.version && !b.version.startsWith('v') ? `Build ${b.version}` : b.version;
  el['steam-build'].textContent = b.build;
  el['steam-build'].hidden = !b.build;
}).catch(() => {});
