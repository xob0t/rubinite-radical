import { bindMonoWorker } from './mono_worker.js';
import { loadRubAotWasm } from './rub_aot_wasm.mjs?v=11';
import { validateDotnetBootInventory } from './vpk.js?v=11';

bindMonoWorker({
  load: loadRubAotWasm,
  fwPrefix: 'aot/rub-aot-wasm/_framework/',
  sourcePrefix: '',
  validateBoot: validateDotnetBootInventory,
});
