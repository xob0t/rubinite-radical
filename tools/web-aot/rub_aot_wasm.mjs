// Staged alongside Radical's shared .NET WASM loader.
import { loadMonoAotWasm } from './mono_aot.mjs';

export function loadRubAotWasm(url, options) {
  return loadMonoAotWasm(url, {
    ...options, exportClass: 'RubAotExports', exportMethod: 'RunFullRubManagedPipeline', sourceDir: 'repl',
  });
}
