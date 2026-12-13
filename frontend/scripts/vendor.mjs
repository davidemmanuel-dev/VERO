// Copies the Mermaid bundle (and the ONNX runtime's wasm, below) into public/vendor so it is served from Vero's own origin.
// It is only ever run inside the sandboxed artifact frame (see components/ArtifactFrame.tsx),
// never in the app's own page. Runs before `next build` and `next dev`.
import { copyFileSync, mkdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const require = createRequire(import.meta.url);
const pkg = require.resolve("mermaid/package.json");
const version = JSON.parse(readFileSync(pkg, "utf8")).version;
const out = join(process.cwd(), "public", "vendor");
mkdirSync(out, { recursive: true });
copyFileSync(join(dirname(pkg), "dist", "mermaid.min.js"), join(out, "mermaid.min.js"));
console.log(`vendor: mermaid ${version} -> public/vendor/mermaid.min.js`);

// The ONNX runtime's WebAssembly for the on-device "Hey Vero" detector (lib/wake.ts),
// served from this origin too: the browser never loads it from a CDN.
const ortWasm = require.resolve("onnxruntime-web/ort-wasm-simd-threaded.wasm");
const ortVersion = JSON.parse(readFileSync(join(dirname(ortWasm), "..", "package.json"), "utf8")).version;
mkdirSync(join(out, "ort"), { recursive: true });
copyFileSync(ortWasm, join(out, "ort", "ort-wasm-simd-threaded.wasm"));
console.log(`vendor: onnxruntime-web ${ortVersion} -> public/vendor/ort/ort-wasm-simd-threaded.wasm`);
