// Rubinite browser builder: the Python side's setup, shared by web/worker.js (the page) and
// scripts/vita/web_headless.mjs (the same build under Node, for checks). Nothing here touches the DOM.
'use strict';
import { BaseCryptoError, deriveBaseKey, readBaseFile } from './base_crypto.js';

export const PACKAGES = ['numpy', 'pillow', 'lz4', 'brotli', 'attrs', 'fsspec'];
// The base files the Python side reads, each checked against the pinned base-manifest.json; and every file under
// store/: the site's copies of Steam's store images the LiveArea art is cut from (scripts/vita/stage_web.py downloads
// them and checks them against recovered/livearea.json's pins when it stages the site; the page never asks Steam).
export const PY_BASE_FILES = [
  'plan.json', 'first-use.txt', 'livearea.json', 'game-pack.json', 'trophies.json', 'trophy_icons.zip',
];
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

function writeFsFile(py, fullPath, bytes) {
  const slash = fullPath.lastIndexOf('/');
  if (slash > 0) py.FS.mkdirTree(fullPath.slice(0, slash));
  py.FS.writeFile(fullPath, bytes);
}

// The port's Python (py/files.json lists each with its SHA-256) into /py, UnityPy's pure-Python reader unpacked
// beside it, then builder.setup(): texture_codecs.py stands in for etcpak and texture2ddecoder.
export async function installPython(py, fetchBytes) {
  const listing = JSON.parse(new TextDecoder().decode(await fetchBytes('py/files.json')));
  py.FS.mkdirTree('/py');
  await Promise.all(listing.files.map(async (f) => {
    const bytes = await checked(await fetchBytes(`py/${f.path}`), f, `py/${f.path}`);
    if (f.path === 'packages.zip') {
      py.unpackArchive(bytes, 'zip', { extractDir: '/py' });
    } else {
      writeFsFile(py, `/py/${f.path}`, bytes);
    }
  }));
  py.runPython('import sys\nsys.path.insert(0, "/py")\nimport builder\nbuilder.setup()');
  return listing.packages;
}

// The base files the Python side reads before the key is known: the game pack's pins, the LiveArea config,
// and the same-origin trophy metadata/icons (all plain). plan.json and first-use.txt are served encrypted
// (docs/web-builder.md, "Encrypted base").
export const PY_PLAIN_BASE_FILES = ['game-pack.json', 'livearea.json', 'trophies.json', 'trophy_icons.zip'];

// pinned: base-manifest.json as the server has it (files: [{path, size, sha256, encrypted?}]). Writes `names` into
// /base, each checked (and decrypted with `master`, the key from deriveBaseKey, when the base serves it encrypted).
// store: also every file under store/ (plain: Steam's store images are ours to serve).
export async function installBase(py, fetchBytes, pinned, { names = PY_BASE_FILES, master = null, store = false } = {}) {
  py.FS.mkdirTree('/base');
  const files = Object.fromEntries((pinned.files || []).map((e) => [e.path, e]));
  const storeFiles = store ? Object.keys(files).filter((rel) => rel.startsWith(STORE_DIR)).sort() : [];
  if (store && !storeFiles.length) {
    throw new Error(`base-manifest.json lists no ${STORE_DIR} images; the site is incomplete.`);
  }
  const inputs = await Promise.all([...names, ...storeFiles].map(async (rel) => {
    const spec = files[rel];
    if (!spec) throw new Error(`base-manifest.json doesn't list ${rel}; the site is incomplete.`);
    const bytes = spec.encrypted
      ? await readBaseFile((p) => fetchBytes(`base/${p}`), spec, master)
      : await checked(await fetchBytes(`base/${rel}`), spec, `base/${rel}`);
    return [rel, bytes];
  }));
  for (const [rel, bytes] of inputs) writeFsFile(py, `/base/${rel}`, bytes);
}

// Checks the install mounted at gameDir: first against the game pack's pins (builder.inspect names the first differing
// file), then derives the base's key from the install's managed DLLs (base-manifest.json's encryption.key_files;
// readKeyFile(rel) -> Uint8Array or null) and decrypts the base files Python reads into /base. Returns inspect's
// verdict plus, when it is ok, `key` (the 32-byte key the rest of the base decrypts with); a refusal has `error`, the
// message the player sees.
export async function checkInstall(py, { fetchBytes, pinned, gameDir, readKeyFile }) {
  await installBase(py, fetchBytes, pinned, { names: PY_PLAIN_BASE_FILES, store: true });
  // The site's build from base-manifest.json (plan.json, which names it too, is encrypted until the key is known).
  const verdict = py.globals.get('builder').inspect(gameDir, '/base/game-pack.json', pinned.build)
    .toJs({ dict_converter: Object.fromEntries });
  if (!verdict.ok) return verdict;
  try {
    const key = await deriveBaseKey(pinned.encryption, readKeyFile);
    await installBase(py, fetchBytes, pinned, {
      names: PY_BASE_FILES.filter((n) => !PY_PLAIN_BASE_FILES.includes(n)), master: key,
    });
    return { ...verdict, key };
  } catch (e) {
    if (e instanceof BaseCryptoError) return { ok: false, error: baseCryptoMessage(e) };
    throw e;
  }
}

// A base file as the VPK gets it (base_crypto.js readBaseFile), with the player's message on a decryption failure.
export async function readBaseChecked(fetchBase, entry, key) {
  try {
    return await readBaseFile(fetchBase, entry, key);
  } catch (e) {
    if (e instanceof BaseCryptoError) throw new Error(baseCryptoMessage(e));
    throw e;
  }
}

// What the player sees when the base doesn't decrypt (err: a BaseCryptoError, or its kind).
export function baseCryptoMessage(err) {
  const kind = typeof err === 'string' ? err : err && err.kind;
  if (kind === 'wrong-key') {
    return 'This site needs the current Steam build of Rubinite: your copy\'s game code doesn\'t unlock its Vita '
      + 'base (it is made from, and encrypted with, that build). Update the game in Steam, or wait for a site made '
      + 'from your build.';
  }
  return `The site's Vita base didn't decrypt (${(err && err.message) || err}): a file changed or got damaged on the `
    + 'server, or this site needs the current Steam build of Rubinite. Reload the page and try again.';
}

// A validation refusal from a helper worker (Refused in Python) that will also fail serially.
export class BuildFailure extends Error {}

// Attaches RPC + error handling to a browser helper Web Worker. Validation refusals (`{ refused }`)
// reject with BuildFailure (fail fast); transport, deserialization, crash, postMessage, and unexpected
// runtime/OOM failures reject with a plain Error so the coordinator falls back to a single worker.
export function attachHelperWorker(helper, index, onLine, onStep) {
  let nextId = 0;
  const pending = new Map();
  let deadError = null;

  function failAll(error) {
    if (!deadError) deadError = error;
    for (const { reject } of pending.values()) reject(deadError);
    pending.clear();
  }

  helper.onerror = (event) => {
    if (event && typeof event.preventDefault === 'function') event.preventDefault();
    failAll(new Error((event && event.message) || 'Worker stopped'));
  };
  helper.onmessageerror = () => failAll(new Error('Could not read worker result'));
  helper.onmessage = ({ data }) => {
    if (!data || typeof data !== 'object') {
      failAll(new Error('Malformed worker message'));
      return;
    }
    if (data.event === 'line') {
      onLine(`Worker ${index + 1}: ${data.text}`);
    } else if (data.event === 'step') {
      onStep(data.fraction, data.text);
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
        // Any uncaught bindWorkerApi / postMessage / transfer error is a retryable worker failure.
        entry.reject(new Error(data.failure || 'Worker RPC failed'));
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
        try {
          helper.postMessage({ id, fn, args });
        } catch (err) {
          pending.delete(id);
          reject(err instanceof Error ? err : new Error(String(err)));
        }
      });
    },
    terminate() {
      failAll(new Error('Worker terminated'));
      helper.terminate();
    },
  };
}

// Attaches RPC + crash/deserialization handling to the page's coordinator Web Worker.
// Rejects all pending calls and terminates/resets the worker on error, native messageerror,
// or an incoming `{ event: 'messageerror' }` sent by the worker's own messageerror listener.
export function attachCoordinatorWorker(worker, { onLine = () => {}, onStep = () => {}, onDead = () => {} } = {}) {
  const waiting = new Map();
  let lastId = 0;
  let dead = false;

  function failAll(reason) {
    if (dead) return;
    dead = true;
    const err = new Error(reason);
    for (const { reject } of waiting.values()) reject(err);
    waiting.clear();
    try { worker.terminate(); } catch { /* ignore */ }
    onDead();
  }

  worker.addEventListener('message', ({ data }) => {
    if (!data || typeof data !== 'object') {
      failAll('The builder received a malformed worker message. Close other tabs and try again.');
      return;
    }
    if (data.event === 'line') {
      onLine(data.text);
    } else if (data.event === 'step') {
      onStep(data.fraction, data.text);
    } else if (data.event === 'messageerror') {
      failAll(`The builder could not read the request (${data.error || 'messageerror'}). Close other tabs and try again.`);
    } else {
      const entry = waiting.get(data.id);
      if (!entry) return;
      waiting.delete(data.id);
      if ('failure' in data) entry.reject(new Error(data.failure));
      else entry.resolve(data.result);
    }
  });
  worker.addEventListener('messageerror', () => {
    failAll('The builder could not read the worker result. Close other tabs and try again.');
  });
  worker.addEventListener('error', (event) => {
    failAll(`The builder stopped (${(event && event.message) || 'out of memory?'}). Close other tabs and try again.`);
  });

  return {
    call(fn, args) {
      if (dead) return Promise.reject(new Error('The builder worker stopped. Try again.'));
      const id = ++lastId;
      return new Promise((resolve, reject) => {
        waiting.set(id, { resolve, reject });
        try {
          worker.postMessage({ id, fn, args });
        } catch (err) {
          waiting.delete(id);
          reject(err instanceof Error ? err : new Error(String(err)));
        }
      });
    },
    terminate() {
      failAll('The builder worker was stopped.');
    },
  };
}

// Keep the checked Python inputs alive while optional parallel helpers prepare worker parts.
export async function runBuild(py, { gameDir, log, progress, prepare = () => 0, onlyTextures = undefined }) {
  const builder = py.globals.get('builder');
  let inputs, result;
  try {
    inputs = builder.check_inputs(gameDir, '/base', log, progress);
    const parts = onlyTextures ? 0 : await prepare();
    const finishProgress = parts ? (f, text) => progress(0.88 + 0.12 * f, text) : progress;
    result = builder.finish_build(inputs, '/out', log, finishProgress, parts, onlyTextures);
    return result.toJs({ dict_converter: Object.fromEntries });
  } finally {
    result?.destroy();
    inputs?.destroy();
    builder.destroy();
  }
}
