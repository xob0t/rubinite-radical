// Rubinite browser builder: what goes into Rubinite.vpk and in what order, shared by web/app.js and
// scripts/vita/web_headless.mjs. Nothing here touches the DOM.
'use strict';

// The base's files that go into the VPK as they are (Radical's tools/web-builder/export_base.py exported them from
// the command-line VPK): [VPK name, base path]. cg/ and the typetrees are added from base-manifest.json's list.
const BASE_FIXED = [
  ['eboot.bin', 'eboot.bin'],
  ['sce_sys/param.sfo', 'param.sfo'],
  ['radical-game.txt', 'radical-game.txt'],
];

export function readBaseManifest(manifest) {
  const prov = manifest && manifest.provenance;
  if (!manifest || manifest.format !== 2 || !manifest.encryption || !prov || !prov.vpk_sha256
    || !Array.isArray(manifest.files)) {
    throw new Error('base/base-manifest.json is incomplete or not encrypted; the site needs staging again '
      + '(scripts/vita/stage_web.py).');
  }
  if (manifest.aot_backend !== 'dn2cpp' || manifest.layout !== 'app0') {
    throw new Error('base/base-manifest.json is not a dn2cpp base with app0 data.');
  }
  const files = {};
  for (const e of manifest.files) {
    const served = e && (e.encrypted || e);
    if (!e || typeof e.path !== 'string' || typeof e.size !== 'number' || typeof e.sha256 !== 'string'
      || typeof served.path !== 'string' || typeof served.size !== 'number' || typeof served.sha256 !== 'string') {
      throw new Error('base/base-manifest.json has a malformed file entry.');
    }
    if (e.path === 'cg-jobs.bin' && !e.encrypted) throw new Error('The base serves cg-jobs.bin unencrypted.');
    files[e.path] = e;
  }
  const extra = Object.keys(files)
    .filter((p) => p.startsWith('cg/') || p.startsWith('typetrees/') || p === 'cg-jobs.bin' || p === 'shader-cache.bin'
      || p.startsWith('shader-cache/'))
    .sort()
    .map((p) => [p, p]);
  const vpkEntries = [...BASE_FIXED, ...extra];
  for (const [, rel] of vpkEntries) {
    if (!files[rel]) throw new Error(`base/base-manifest.json doesn't list ${rel}.`);
  }
  if (!files['eboot.bin'].encrypted) throw new Error('the base serves eboot.bin unencrypted; it needs staging again.');
  if (!files['cg/cg-programs.txt']) throw new Error("the base has no cg/cg-programs.txt (Rubinite's shaders).");
  if (!Object.keys(files).some((p) => p.startsWith('typetrees/'))) throw new Error('the base has no type-tree schema.');
  return {
    build: manifest.build,
    titleId: manifest.title_id,
    vpkSha256: prov.vpk_sha256,
    radicalSources: prov.radical_sources,
    version: (manifest.web && manifest.web.version) || '',
    stale: Boolean(manifest.web && manifest.web.stale_radical),
    vpkEntries,
    files,
    encryption: manifest.encryption,
    raw: manifest,
  };
}

// Streams the VPK: the base's files, then what the build made, then the player's own game files.
// readBase(rel) -> Uint8Array (checked against base.files and decrypted), outputs: [[VPK name, Uint8Array]], gameFiles:
// [[VPK name, Blob]]. onStep(fraction, text) reports progress.
export async function writeVpk(zip, { base, readBase, outputs, gameFiles, onStep = () => {} }) {
  const total = base.vpkEntries.reduce((n, [, rel]) => n + base.files[rel].size, 0)
    + outputs.reduce((n, [, b]) => n + b.byteLength, 0)
    + gameFiles.reduce((n, [, f]) => n + f.size, 0);
  let done = 0;
  const step = (text) => onStep(Math.min(0.99, done / Math.max(1, total)), text);
  for (const [dst, rel] of base.vpkEntries) {
    step(`Adding ${dst}`);
    const bytes = await readBase(rel);
    await zip.addBytes(dst, bytes);
    done += bytes.byteLength;
  }
  for (const [dst, bytes] of outputs) {
    step(`Adding ${dst}`);
    await zip.addBytes(dst, bytes);
    done += bytes.byteLength;
  }
  for (const [dst, file] of gameFiles) {
    // Each file is read twice: once for its CRC-32, once to write it.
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
