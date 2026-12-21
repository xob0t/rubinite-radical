// Rubinite PS Vita browser builder: the page. Flow after xob0t/t2d-radical's web/app.js (MIT, (c) 2026 xob0t).
// Needs Chrome / Edge (File System Access API) to stream the ~600 MB VPK to disk.
import { ZipStreamWriter } from './zip_stream.js';
import { readBaseChecked } from './pyrun.js?v=3';
import { readBaseManifest, writeVpk } from './vpk.js';

const el = Object.fromEntries([...document.querySelectorAll('[id]')].map((n) => [n.id, n]));
const DATA_DIR = 'Rubinite_Data';
const VPK_NAME = 'Rubinite.vpk';
// Folders of the install the Vita build never reads: not mounted, not scanned.
const SKIP_TOP = new Set(['monobleedingedge', 'd3d12']);
const CHROMIUM = typeof window.showSaveFilePicker === 'function';

const ui = {
  state: CHROMIUM ? 'idle' : 'unsupported',
  note: CHROMIUM ? null : ['err', 'This builder needs desktop Chrome or Edge to write the ~600 MB VPK to disk.'],
  step: [0, ''],
  started: 0,
  base: null,
  key: null, // the base's key (Uint8Array), derived from the player's managed DLLs by the worker's check
  files: null, // {relPath -> File} of the selected Rubinite folder
  result: null, // {summary, outputs: [[name, ArrayBuffer]], game: [[name, relPath]]}
  log: [],
};

const MB = (n) => `${(n / 1048576).toFixed(n >= 100 * 1048576 ? 0 : 1)} MB`;
function clock(ms) {
  const t = Math.max(0, Math.floor(ms / 1000));
  const mm = String(Math.floor(t / 60) % 60).padStart(2, '0');
  const ss = String(t % 60).padStart(2, '0');
  return `${Math.floor(t / 3600)}:${mm}:${ss}`;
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
  el.save.hidden = state !== 'ready' && state !== 'saved';
  el['save-label'].textContent = state === 'saved' ? 'Save another copy' : 'Save VPK';

  el.progress.hidden = !working;
  if (working) renderProgress();

  el['log-box'].hidden = ui.log.length === 0;
  el.log.textContent = ui.log.join('\n');
}

// --- the worker -----------------------------------------------------------------------------------------------------

let worker = null;
const waiting = new Map();
let lastId = 0;

function call(fn, ...args) {
  if (!worker) {
    worker = new Worker('worker.js?v=3', { type: 'module' });
    worker.addEventListener('message', ({ data }) => {
      if (data.event === 'line') ui.log.push(data.text);
      else if (data.event === 'step') ui.step = [data.fraction, data.text];
      else {
        const entry = waiting.get(data.id);
        waiting.delete(data.id);
        if ('failure' in data) entry.reject(new Error(data.failure));
        else entry.resolve(data.result);
        return;
      }
      render();
    });
    worker.addEventListener('error', (event) => {
      const reason = `The builder stopped (${event.message || 'out of memory?'}). Close other tabs and try again.`;
      for (const { reject } of waiting.values()) reject(new Error(reason));
      waiting.clear();
      worker.terminate();
      worker = null;
    });
  }
  const id = ++lastId;
  return new Promise((resolve, reject) => {
    waiting.set(id, { resolve, reject });
    worker.postMessage({ id, fn, args });
  });
}

// --- the folder -----------------------------------------------------------------------------------------------------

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

async function start(rootName, entries) {
  if (!entries || !entries.length || !accepting()) return;
  Object.assign(ui, {
    state: 'scanning', note: ['', `Checking "${rootName}". The first build also loads Pyodide (~30 MB).`],
    step: [0, ''], files: null, key: null, result: null, log: [],
  });
  render();
  let base;
  let picked;
  try {
    base = await loadBase();
    picked = scan(entries);
  } catch (e) {
    Object.assign(ui, { state: 'rejected', note: ['err', e.message] });
    render();
    return;
  }
  ui.log.push(`Vita base ${base.titleId} for ${base.build} (VPK ${base.vpkSha256.slice(0, 12)}...)`
    + (base.stale ? ' [test site: stale Radical sources]' : ''));
  let verdict;
  try {
    verdict = await call('check', picked.map(({ relPath, file }) => ({ relPath, file })), base.raw);
  } catch (e) {
    verdict = { ok: false, error: e.message };
  }
  if (!verdict.ok) {
    Object.assign(ui, { state: 'rejected', note: ['err', verdict.error] });
    render();
    return;
  }
  ui.base = base;
  ui.key = new Uint8Array(verdict.key);
  ui.files = new Map(picked.map((e) => [e.relPath, e.file]));
  ui.log.push(`${verdict.build}: checked`);
  Object.assign(ui, {
    state: 'building', note: ['ok', `${verdict.build} verified. Keep this tab open while textures are rebuilt.`],
    step: [0.01, 'Starting'], started: Date.now(),
  });
  const tick = setInterval(renderProgress, 500);
  render();
  try {
    ui.result = await call('build');
    const size = ui.result.outputs.reduce((n, [, b]) => n + b.byteLength, 0)
      + ui.result.game.reduce((n, [, rel]) => n + ui.files.get(rel).size, 0)
      + base.vpkEntries.reduce((n, [, rel]) => n + base.files[rel].size, 0);
    const left = ui.result.summary.left_out || [];
    ui.log.push(`Build verified (${ui.result.summary.texture_pack.textures} textures)`);
    Object.assign(ui, {
      state: 'ready', step: [1, 'Built'],
      note: ['ok', `${VPK_NAME} · About ${MB(size)}`
        + (left.length ? '. Tutorial video images are missing in this version.' : '')],
    });
  } catch (e) {
    Object.assign(ui, { state: 'failed', note: ['err', `${e.message} Select the folder again to retry.`] });
  } finally {
    clearInterval(tick);
    render();
  }
}

async function fetchBase(path) {
  const res = await fetch(`base/${path}`, { cache: 'no-cache' });
  if (!res.ok) throw new Error(`Could not download base/${path} (HTTP ${res.status}).`);
  return new Uint8Array(await res.arrayBuffer());
}

// A base file as the VPK gets it: checked, and decrypted with the key from the player's files when it is encrypted.
const readBase = (rel) => readBaseChecked(fetchBase, ui.base.files[rel], ui.key);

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
  let writable = null;
  try {
    writable = await handle.createWritable();
    const size = await writeVpk(new ZipStreamWriter(writable), {
      base: ui.base,
      readBase,
      outputs: ui.result.outputs.map(([n, b]) => [n, new Uint8Array(b)]),
      gameFiles: ui.result.game.map(([n, rel]) => [n, ui.files.get(rel)]),
      onStep: (fraction, text) => { ui.step = [fraction, text]; },
    });
    writable = null;
    ui.log.push(`Wrote ${handle.name}: ${MB(size)}`);
    Object.assign(ui, {
      state: 'saved', step: [1, 'Done'],
      note: ['ok', `${handle.name} saved (${MB(size)}). Copy it to ux0:VPK/ and install it with VitaShell.`],
    });
  } catch (e) {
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
  const picked = fromFileList(el['dir-input'].files);
  el['dir-input'].value = '';
  if (picked) await start(picked.rootName, picked.entries);
});
el.save.addEventListener('click', () => { save(); });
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
  const out = [];
  try {
    await walk(entry, '', out);
    await start(entry.name, out);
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
