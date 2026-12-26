// Rubinite browser builder: format-3 open-source base manifest validator and streaming VPK writer.
// Shared by web/app.js and tests. Nothing here touches the DOM.
'use strict';

const HEX64_RE = /^[0-9a-f]{64}$/;
const FLAT_CG_RE = /^cg\/[A-Za-z0-9_.-]+\.cg$/;
const FLAT_FW_RE = /^aot\/rub-aot-wasm\/_framework\/[A-Za-z0-9_.-]+\.(?:js|wasm)$/;
const FW_BASENAME_RE = /^[A-Za-z0-9_.-]+\.(?:js|wasm)$/;
const DOTNET_BOOT_JSON_RE = /\/\*json-start\*\/([\s\S]*?)\/\*json-end\*\//;
const REQUIRED_FW_SECTIONS = ['jsModuleNative', 'jsModuleRuntime', 'wasmNative', 'coreAssembly', 'assembly'];
const REQUIRED_FW_PATTERNS = [
  ['dotnet.js', /^dotnet\.js$/],
  ['dotnet.runtime.*.js', /^dotnet\.runtime(?:\.[A-Za-z0-9_-]+)?\.js$/],
  ['dotnet.native.*.js', /^dotnet\.native(?:\.[A-Za-z0-9_-]+)?\.js$/],
  ['dotnet.native.*.wasm', /^dotnet\.native(?:\.[A-Za-z0-9_-]+)?\.wasm$/],
  ['System.Private.CoreLib.*.wasm', /^System\.Private\.CoreLib(?:\.[A-Za-z0-9_-]+)?\.wasm$/],
  ['Microsoft.CodeAnalysis.CSharp.*.wasm', /^Microsoft\.CodeAnalysis\.CSharp(?:\.[A-Za-z0-9_-]+)?\.wasm$/],
  ['Microsoft.CodeAnalysis.*.wasm', /^Microsoft\.CodeAnalysis(?:\.[A-Za-z0-9_-]+)?\.wasm$/],
  ['dn2cpp.*.wasm', /^dn2cpp(?:\.[A-Za-z0-9_-]+)?\.wasm$/],
  ['Dn2Cpp.Runtime.*.wasm', /^Dn2Cpp\.Runtime(?:\.[A-Za-z0-9_-]+)?\.wasm$/],
  ['Dn2Cpp.Transpiler.*.wasm', /^Dn2Cpp\.Transpiler(?:\.[A-Za-z0-9_-]+)?\.wasm$/],
  ['Mono.Cecil.*.wasm', /^Mono\.Cecil(?:\.[A-Za-z0-9_-]+)?\.wasm$/],
];
const ALLOWED_STORE_PATHS = new Set([
  'store/capsule.jpg',
  'store/library.jpg',
  'store/hero.jpg',
  'store/logo_2x.png',
]);
const CG_KEYWORD_RE = /^[A-Za-z0-9_]{1,128}$/;
const CG_MAX_MANIFEST_BYTES = 1 << 20;
const CG_MAX_SOURCE_BYTES = 256 << 10;
const CG_MAX_PROGRAMS = 4096;
const CG_BLEND_FACTORS = new Set([
  'Zero', 'One', 'DstColor', 'SrcColor', 'OneMinusDstColor', 'SrcAlpha', 'OneMinusSrcColor',
  'DstAlpha', 'OneMinusDstAlpha', 'SrcAlphaSaturate', 'OneMinusSrcAlpha',
]);
const CG_BLEND_OPS = new Set(['Add', 'Subtract', 'ReverseSubtract', 'Min', 'Max']);

const BASE_FIXED = [
  ['sce_sys/param.sfo', 'param.sfo'],
  ['radical-game.txt', 'radical-game.txt'],
];

const REQUIRED_AOT_PATHS = [
  'aot/sources.tar.gz',
  'aot/bcl-win-11.tar.gz',
  'aot/headers.tar.gz',
  'aot/sdk.tar.gz',
  'aot/llvm.wasm.gz',
  'aot/vita-elf-create.wasm',
  'aot/rub-aot-wasm/_framework/dotnet.js',
];

const ALLOWED_EXACT_BASE_PATHS = new Set([
  'param.sfo',
  'radical-game.txt',
  'version.txt',
  'game-pack.json',
  'livearea.json',
  'trophies.json',
  'trophy_icons.zip',
  'first-use.txt',
  'builtin-cg.json',
  'cg/cg-programs.txt',
  'typetrees/6000.3.23f1.bin',
  ...REQUIRED_AOT_PATHS,
  ...ALLOWED_STORE_PATHS,
]);

const FORBIDDEN_BASENAMES = new Set([
  'eboot.bin',
  'eboot.bin.enc',
  'plan.json',
  'plan.json.enc',
  'cg-jobs.bin',
  'cg-jobs.bin.enc',
  'shader-cache.bin',
  'shader-cache.bin.enc',
]);

function validateCgBlendField(field) {
  const seen = new Set();
  for (const item of field.split(' ')) {
    const eq = item.indexOf('=');
    if (eq <= 0) return `bad blend item ${JSON.stringify(item)} (blend=, blend_alpha=, op= or op_alpha=)`;
    const k = item.slice(0, eq);
    const v = item.slice(eq + 1);
    if (k !== 'blend' && k !== 'blend_alpha' && k !== 'op' && k !== 'op_alpha') {
      return `bad blend item ${JSON.stringify(item)} (blend=, blend_alpha=, op= or op_alpha=)`;
    }
    if (seen.has(k)) return `${k} given twice`;
    seen.add(k);
    if (k.startsWith('blend')) {
      const colon = v.indexOf(':');
      const src = colon > 0 ? v.slice(0, colon) : '';
      const dst = colon > 0 ? v.slice(colon + 1) : '';
      if (colon <= 0 || !CG_BLEND_FACTORS.has(src) || !CG_BLEND_FACTORS.has(dst)) {
        return `bad ${k} ${JSON.stringify(v)}`;
      }
    } else if (!CG_BLEND_OPS.has(v)) {
      return `bad ${k} ${JSON.stringify(v)}`;
    }
  }
  if (!seen.has('blend')) return 'a blend field needs blend=<src>:<dst>';
  return null;
}

export function parseCgProgramsManifest(text) {
  const str = String(text);
  if (new TextEncoder().encode(str).byteLength > CG_MAX_MANIFEST_BYTES) {
    throw new Error('cg-programs.txt exceeds 1 MiB limit');
  }
  const declared = new Set();
  const seenPrograms = new Set();
  let sawHeader = false;
  let programs = 0;
  const lines = str.replace(/\r\n/g, '\n').split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i];
    if (!raw || raw.startsWith('#')) continue;
    for (let j = 0; j < raw.length; j += 1) {
      const code = raw.charCodeAt(j);
      if (code < 32 && code !== 9) {
        throw new Error(`cg-programs.txt line ${i + 1}: control character`);
      }
    }
    if (!sawHeader) {
      if (raw !== 'radical-cg-programs 1') {
        throw new Error(`cg-programs.txt line ${i + 1}: unexpected header`);
      }
      sawHeader = true;
      continue;
    }
    const cols = raw.split('\t');
    if ((cols.length !== 6 && cols.length !== 7) || cols[0] !== 'program') {
      throw new Error(`cg-programs.txt line ${i + 1}: malformed program row`);
    }
    if (cols.length === 7) {
      const why = validateCgBlendField(cols[6]);
      if (why) throw new Error(`cg-programs.txt line ${i + 1}: invalid blend (${why})`);
    }
    const shader = cols[1];
    const passStr = cols[2];
    const kwsStr = cols[3];
    if (!shader || shader.length > 256 || shader.startsWith(' ') || shader.endsWith(' ')) {
      throw new Error(`cg-programs.txt line ${i + 1}: bad shader name`);
    }
    if (!/^(?:0|[1-9][0-9]{0,2})$/.test(passStr) || Number(passStr) > 255) {
      throw new Error(`cg-programs.txt line ${i + 1}: bad pass index`);
    }
    let kwKey = '';
    if (kwsStr !== '-') {
      const kws = kwsStr.split(' ');
      const seenKw = new Set();
      for (const kw of kws) {
        if (!CG_KEYWORD_RE.test(kw) || seenKw.has(kw)) {
          throw new Error(`cg-programs.txt line ${i + 1}: bad keywords ${kwsStr}`);
        }
        seenKw.add(kw);
      }
      kwKey = [...seenKw].sort().join(' ');
    }
    const progKey = `${shader}\0${Number(passStr)}\0${kwKey}`;
    if (seenPrograms.has(progKey)) {
      throw new Error(`cg-programs.txt line ${i + 1}: duplicate program declaration`);
    }
    seenPrograms.add(progKey);
    for (const fname of [cols[4], cols[5]]) {
      const rel = `cg/${fname}`;
      if (!FLAT_CG_RE.test(rel) || fname.length > 200) {
        throw new Error(`cg-programs.txt line ${i + 1}: unsafe shader filename ${fname}`);
      }
      declared.add(rel);
    }
    programs += 1;
    if (programs > CG_MAX_PROGRAMS) {
      throw new Error(`cg-programs.txt exceeds ${CG_MAX_PROGRAMS} programs`);
    }
  }
  if (!sawHeader) throw new Error('cg-programs.txt missing header');
  if (seenPrograms.size === 0) throw new Error('cg-programs.txt declares zero shader programs');
  return declared;
}

export function parseDotnetBootResources(dotnetJsText) {
  const m = DOTNET_BOOT_JSON_RE.exec(String(dotnetJsText));
  if (!m) {
    throw new Error('base/aot/rub-aot-wasm/_framework/dotnet.js is missing embedded bootConfig.');
  }
  let cfg;
  try {
    cfg = JSON.parse(m[1]);
  } catch (err) {
    throw new Error(`base/aot/rub-aot-wasm/_framework/dotnet.js bootConfig is invalid JSON: ${err.message}`);
  }
  const resources = cfg && typeof cfg === 'object' ? cfg.resources : null;
  if (!resources || typeof resources !== 'object') {
    throw new Error('base/aot/rub-aot-wasm/_framework/dotnet.js bootConfig is missing resources.');
  }
  const declared = new Set(['dotnet.js']);
  for (const sec of REQUIRED_FW_SECTIONS) {
    const entries = resources[sec];
    // AOT builds may list every assembly in coreAssembly.
    if (!Array.isArray(entries) || (!entries.length && sec !== 'assembly')) {
      throw new Error(`dotnet.js bootConfig resources.${sec} has invalid inventory.`);
    }
    for (const item of entries) {
      const name = item && typeof item === 'object' ? item.name : null;
      if (typeof name !== 'string' || !FW_BASENAME_RE.test(name)) {
        throw new Error(`dotnet.js bootConfig resources.${sec} has invalid entry name.`);
      }
      declared.add(name);
    }
  }
  const missingCore = REQUIRED_FW_PATTERNS
    .filter(([, re]) => ![...declared].some((n) => re.test(n)))
    .map(([label]) => label);
  if (missingCore.length) {
    throw new Error(`dotnet.js bootConfig is missing required core files: ${missingCore.join(', ')}.`);
  }
  return declared;
}

export function validateDotnetBootInventory(dotnetJsText, manifestFiles) {
  const declared = parseDotnetBootResources(dotnetJsText);
  const fwPrefix = 'aot/rub-aot-wasm/_framework/';
  const keys = manifestFiles instanceof Map ? [...manifestFiles.keys()] : Object.keys(manifestFiles || {});
  const present = new Set(keys.filter((p) => p.startsWith(fwPrefix)).map((p) => p.slice(fwPrefix.length)));
  const missing = [...declared].filter((n) => !present.has(n)).sort();
  const extra = [...present].filter((n) => !declared.has(n)).sort();
  if (missing.length || extra.length) {
    throw new Error(
      `base-manifest.json .NET WASM framework inventory mismatch (missing=${missing.slice(0, 6).join(',')}, extra=${extra.slice(0, 6).join(',')}).`,
    );
  }
  return declared;
}

export function readBaseManifest(manifest) {
  const prov = manifest && manifest.provenance;
  const tc = manifest && manifest.aot_toolchain;
  const llvmUncomp = tc && tc.llvm_uncompressed;
  if (!manifest || manifest.format !== 3 || manifest.aot_mode !== 'browser'
    || manifest.encryption || !prov || typeof prov.radical_sources !== 'string'
    || !HEX64_RE.test(prov.radical_sources) || !Array.isArray(manifest.files)) {
    throw new Error('base/base-manifest.json is incomplete or not a format-3 open-source base.');
  }
  if (manifest.aot_backend !== 'dn2cpp' || manifest.layout !== 'app0' || manifest.title_id !== 'RUBI00001') {
    throw new Error('base/base-manifest.json is not a Rubinite dn2cpp/app0 base.');
  }
  if (!tc || tc.sdk_variant !== '2d' || !llvmUncomp
    || !Number.isSafeInteger(llvmUncomp.size) || llvmUncomp.size <= 0
    || typeof llvmUncomp.sha256 !== 'string' || !HEX64_RE.test(llvmUncomp.sha256)) {
    throw new Error('base/base-manifest.json is missing valid aot_toolchain metadata (sdk_variant=2d).');
  }

  const files = {};
  const seenLower = new Set();
  for (const e of manifest.files) {
    if (!e || typeof e.path !== 'string' || !Number.isSafeInteger(e.size) || e.size < 0
      || typeof e.sha256 !== 'string' || !HEX64_RE.test(e.sha256) || e.encrypted) {
      throw new Error('base/base-manifest.json has a malformed or encrypted file entry.');
    }
    const rel = e.path;
    const low = rel.toLowerCase();
    const bname = low.slice(low.lastIndexOf('/') + 1);
    if (seenLower.has(low) || rel.startsWith('/') || rel.includes('..') || rel.includes('\\')
      || low.endsWith('.enc') || low.startsWith('il2cpp_data/') || low.startsWith('shader-cache')
      || FORBIDDEN_BASENAMES.has(bname)) {
      throw new Error(`base/base-manifest.json contains forbidden or duplicate path: ${rel}`);
    }
    if (!ALLOWED_EXACT_BASE_PATHS.has(rel)
      && !FLAT_CG_RE.test(rel)
      && !FLAT_FW_RE.test(rel)) {
      throw new Error(`base/base-manifest.json contains unlisted path: ${rel}`);
    }
    seenLower.add(low);
    files[rel] = e;
  }

  for (const req of ALLOWED_EXACT_BASE_PATHS) {
    if (!files[req]) throw new Error(`base/base-manifest.json is missing required file ${req}.`);
  }
  const fwPrefix = 'aot/rub-aot-wasm/_framework/';
  const fwNames = Object.keys(files).filter((p) => p.startsWith(fwPrefix)).map((p) => p.slice(fwPrefix.length));
  const missingFw = REQUIRED_FW_PATTERNS
    .filter(([, re]) => !fwNames.some((n) => re.test(n)))
    .map(([label]) => label);
  if (missingFw.length) {
    throw new Error(`base/base-manifest.json is missing required .NET WASM framework files: ${missingFw.join(', ')}.`);
  }

  const extra = Object.keys(files)
    .filter((p) => p === 'cg/cg-programs.txt' || FLAT_CG_RE.test(p) || p.startsWith('typetrees/'))
    .sort()
    .map((p) => [p, p]);
  const vpkEntries = [...BASE_FIXED, ...extra];

  return {
    build: manifest.build,
    titleId: manifest.title_id,
    radicalSources: prov.radical_sources,
    version: (manifest.web && manifest.web.version) || '',
    vpkEntries,
    files,
    aotToolchain: tc,
    raw: manifest,
  };
}

// Streams the self-contained VPK: browser-compiled eboot.bin, plain base files, generated outputs, and game files.
export async function writeVpk(zip, { base, readBase, ebootBytes, outputs, gameFiles, onStep = () => {} }) {
  const eboot = ebootBytes instanceof Uint8Array ? ebootBytes : new Uint8Array(ebootBytes);
  if (!eboot.byteLength) throw new Error('Missing compiled eboot.bin bytes.');
  const total = eboot.byteLength
    + base.vpkEntries.reduce((n, [, rel]) => n + base.files[rel].size, 0)
    + outputs.reduce((n, [, b]) => n + b.byteLength, 0)
    + gameFiles.reduce((n, [, f]) => n + f.size, 0);
  let done = 0;
  const step = (text) => onStep(Math.min(0.99, done / Math.max(1, total)), text);

  step('Adding eboot.bin');
  await zip.addBytes('eboot.bin', eboot);
  done += eboot.byteLength;

  let cgManifestBytes = null;
  const stagedCg = new Set();
  for (const [dst, rel] of base.vpkEntries) {
    step(`Adding ${dst}`);
    const bytes = await readBase(rel);
    if (rel === 'cg/cg-programs.txt') {
      cgManifestBytes = bytes;
    } else if (FLAT_CG_RE.test(rel)) {
      if (bytes.byteLength === 0 || bytes.byteLength > CG_MAX_SOURCE_BYTES || bytes.includes(0)
        || !new TextDecoder('utf-8').decode(bytes).trim()) {
        throw new Error(`Invalid Cg shader source ${rel} (empty, NUL byte, or > 256 KiB).`);
      }
      stagedCg.add(rel);
    }
    await zip.addBytes(dst, bytes);
    done += bytes.byteLength;
  }
  if (cgManifestBytes) {
    const declared = parseCgProgramsManifest(new TextDecoder('utf-8').decode(cgManifestBytes));
    if (declared.size !== stagedCg.size || [...declared].some((p) => !stagedCg.has(p))) {
      throw new Error('base/cg/ files do not match cg/cg-programs.txt.');
    }
  }

  for (const [dst, bytes] of outputs) {
    step(`Adding ${dst}`);
    await zip.addBytes(dst, bytes);
    done += bytes.byteLength;
  }
  for (const [dst, file] of gameFiles) {
    let seen = 0;
    await zip.addBlob(dst, file, (_phase, n) => {
      seen += n / 2;
      onStep(Math.min(0.99, (done + seen) / Math.max(1, total)), `Adding ${dst}`);
    });
    done += file.size;
  }
  step('Finishing the VPK');
  return zip.finish();
}
