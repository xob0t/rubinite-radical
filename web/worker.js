// Rubinite browser builder: the Pyodide worker. The player's folder is mounted read-only (WORKERFS) at /game; the
// port's Python (web/builder.py and the port's build tools) makes the data in /out. Generic RPC from Radical's
// tools/web-builder/worker_helpers.js (staged beside this file).
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs';
import { bindWorkerApi, downloadBytes } from './worker_helpers.js';
import { PACKAGES, fetchStoreArt, installBase, installPython, runBuild } from './pyrun.js';

const HINT = 'Stage the site with python -I scripts/vita/stage_web.py.';
const fetchBytes = (url) => downloadBytes(url, HINT);
let pyPromise = null;
let mounted = false;
let verified = null;

function python() {
  pyPromise ??= (async () => {
    const py = await loadPyodide();
    await py.loadPackage(PACKAGES, { messageCallback() {} });
    await installPython(py, fetchBytes);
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

bindWorkerApi({
  async ping() {
    await python();
    return { ok: true };
  },

  async check(files, pinned) {
    verified = null;
    const py = await python();
    await installBase(py, fetchBytes, pinned);
    mountGame(py, files);
    const verdict = py.globals.get('builder')
      .inspect('/game', '/base/game-pack.json', '/base/plan.json')
      .toJs({ dict_converter: Object.fromEntries });
    if (verdict.ok) verified = verdict.build;
    return verdict;
  },

  async build() {
    if (!verified) throw new Error('Select and check the game folder first.');
    const py = await python();
    const log = (text) => self.postMessage({ event: 'line', text });
    const livearea = JSON.parse(new TextDecoder().decode(py.FS.readFile('/base/livearea.json')));
    const storeArt = await fetchStoreArt(livearea, fetch, log);
    const res = runBuild(py, {
      gameDir: '/game',
      storeArt,
      log,
      progress: (fraction, text) => self.postMessage({ event: 'step', fraction, text }),
    });
    const outputs = [];
    const game = [];
    const transfer = [];
    for (const [dst, kind, path] of res.entries) {
      if (kind === 'out') {
        const bytes = py.FS.readFile(path);
        const copy = new Uint8Array(bytes.byteLength);
        copy.set(bytes);
        outputs.push([dst, copy.buffer]);
        transfer.push(copy.buffer);
      } else {
        game.push([dst, path]);
      }
    }
    py.runPython('import shutil\nshutil.rmtree("/out", ignore_errors=True)');
    py.FS.mkdirTree('/out');
    return { summary: res.summary, outputs, game, transfer };
  },
});
