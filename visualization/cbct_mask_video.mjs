// Turntable video of a CBCT + its mask, rendered by the ToothFairy NIfTI Viewer VS Code extension in headless Chrome;
// only the camera moves. Usage:
//   node cbct_mask_video.mjs CASE_DIR OUT.mp4 [reference|viewer] [--no-mask]   (default: reference, with the mask)
// CASE_DIR has cbct/volume.nii.gz and mask/mask.nii.gz. Looks:
//   reference: like docs/example.png: the viewer's attenuated MIP as a grey CBCT cylinder on white, see-through lit
//              labels in the example's colours (rust mandible, cyan maxilla, ...), near-level camera
//   viewer:    the viewer as it renders, on black: its attenuated MIP (soft tissue windowed out) and labels at 65%
// SCALE=2 renders twice the pixels; BLACK=1 puts the reference look on black.
import { spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";

const FRAMES = Number(process.env.FRAMES ?? 720), FPS = 30;  // 0.5 degree per frame: 24 s per turn
const SCALE = Number(process.env.SCALE ?? 1), BLACK = Boolean(process.env.BLACK);  // SCALE=2: twice the pixels; BLACK=1: on black
const noMask = process.argv.includes("--no-mask");
const [caseDir, out, lookName = "reference"] = process.argv.slice(2).filter((a) => a !== "--no-mask");
const LOOK = {
  // window: the viewer's level/window sliders in scan units (HU here), null = its own percentile window;
  // elevation: camera height in degrees, null = the viewer's; start: first frame's azimuth, 90 = facing the patient
  reference: { white: true, window: [-700, 2600], maskOpacity: 100, width: 1280, height: 900, zoom: 1.62, elevation: 6,
    start: 90 },
  viewer: { white: false, window: [650, 1900], maskOpacity: 65, width: 1080, height: 1080, zoom: 1.2, elevation: null, start: 90 },
}[lookName];
if (!LOOK) throw new Error(`unknown look ${lookName}: reference or viewer`);

// reference label colours, sampled from docs/example.png, and per-label opacity (pulps hidden, as in the example)
const PALETTE = new Uint8Array(256 * 4);
const paint = (labels, rgb, opacity) => labels.forEach((l) => PALETTE.set([...rgb, Math.round(opacity * 255)], l * 4));
const TEETH = [[148, 232, 59], [222, 220, 75], [83, 145, 124], [200, 221, 120], [227, 173, 123], [190, 170, 150],
  [58, 90, 229], [215, 230, 228], [224, 158, 79], [188, 112, 233], [170, 65, 95], [190, 90, 140], [235, 195, 230],
  [125, 80, 85], [191, 204, 100], [185, 135, 95], [160, 100, 70], [65, 115, 100], [115, 140, 100]];
for (let q = 1; q <= 4; q++) for (let n = 1; n <= 8; n++) paint([10 * q + n], TEETH[((q - 1) * 5 + n - 1) % TEETH.length], 0.9);
paint([1], [160, 75, 45], 0.75);  // lower jawbone: rust
paint([2], [130, 200, 220], 0.6);  // upper jawbone: cyan
paint([3, 4], [160, 90, 140], 0.7);  // inferior alveolar canals: mauve
paint([5, 6], [170, 210, 220], 0.35);  // maxillary sinuses
paint([7], [165, 200, 205], 0.6);  // pharynx: pale blue-grey
paint([8, 9, 10], [200, 200, 210], 0.9);  // bridge, crown, implant
paint([60], [240, 240, 140], 0.9);  // supernumerary tooth
paint([103, 104, 105], [140, 130, 220], 0.9);  // incisive and lingual canals: lilac

const npx = path.join(os.homedir(), ".npm/_npx");  // playwright-core: $PLAYWRIGHT_CORE, else npx's cache, else node_modules
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE
  ?? fs.readdirSync(npx).map((d) => path.join(npx, d, "node_modules/playwright-core")).find(fs.existsSync) ?? "playwright-core");
const extRoot = path.join(os.homedir(), ".vscode-server/extensions");
const ext = path.join(extRoot, fs.readdirSync(extRoot).filter((d) => d.startsWith("morelli01.toothfairy-nifti-viewer-"))
  .sort((a, b) => a.localeCompare(b, undefined, { numeric: true })).at(-1));

function patch(src, anchor, replacement) {  // a new extension version that moves an anchor fails here, not silently
  if (src.split(anchor).length !== 2) throw new Error(`patch anchor not found exactly once: ${anchor.slice(0, 70)}`);
  return src.replace(anchor, () => replacement);
}

// outward normal of the hit label itself, from a 5x5x5-voxel neighbourhood: smooth, and still defined where a tooth
// touches bone or another tooth (the viewer's +-1-voxel any-label gradient is zero there)
const LABEL_NORMAL = `
    vec3 label_normal(vec3 location, float label, vec3 voxel) {
      vec3 g = vec3(0.0);
      for (int x = -2; x <= 2; x++)
        for (int y = -2; y <= 2; y++)
          for (int z = -2; z <= 2; z++) {
            vec3 o = vec3(float(x), float(y), float(z));
            g -= o * (1.0 - step(0.001, abs(sample_mask(location + o * voxel) - label)));
          }
      return g;
    }
`;
// front-to-back compositing of the labels along the ray, each at most once (a jagged or porous label is entered many
// times and would turn opaque), with opacity = palette alpha, lit by a headlight raised toward +k (superior);
// replaces the viewer's first hit
const MASK_LOOP = `      vec4 acc = vec4(0.0);
      float previous = 0.0;
      float seen[8] = float[8](0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
      int nseen = 0;
      vec3 V = normalize(view_ray);
      vec3 L = normalize(V + vec3(0.0, 0.0, 0.6));
      for (int iter = 0; iter < MAX_STEPS; iter++) {
        if (iter >= nsteps) break;
        float label = sample_mask(location);
        if (label > 0.001 && abs(label - previous) > 0.001) {
          bool fresh = true;
          for (int k = 0; k < 8; k++) if (k < nseen && abs(seen[k] - label) < 0.001) fresh = false;
          vec4 color = texture2D(u_palette, vec2(label, 0.5));
          if (fresh && color.a > 0.001) {
            vec3 N = label_normal(location, label, derivative);
            N = length(N) > 0.01 ? normalize(N) * sign(dot(N, V)) : V;
            vec3 lit = color.rgb * (0.5 + 0.5 * max(dot(N, L), 0.0)) + 0.15 * pow(max(dot(N, V), 0.0), 24.0);
            acc.rgb += (1.0 - acc.a) * color.a * lit;
            acc.a += (1.0 - acc.a) * color.a;
            if (nseen < 8) {
              seen[nseen] = label;
              nseen++;
            }
            if (acc.a > 0.98) break;
          }
        }
        previous = label;
        location += step_ray;
      }
      if (acc.a < 0.001) discard;
      gl_FragColor = vec4(acc.rgb / acc.a, u_opacity * acc.a);
`;

let js = fs.readFileSync(`${ext}/dist/webview.js`, "utf8");
js = patch(js, "renderer.setClearColor(329741, 1);", `renderer.setClearColor(${LOOK.white && !BLACK ? 16777215 : 0}, 1);`);  // not navy
js = patch(js, "var MAX_TEXTURE_DIMENSION = 256;", "var MAX_TEXTURE_DIMENSION = 512;");  // full-res textures, offline
js = patch(js, "    controls.update();\n    requestRender();\n    return {\n",
  "    controls.update();\n    requestRender();\n    window.__tf = { camera, controls, originAxes, range: loaded.range };\n    return {\n");
if (lookName === "reference") {
  // (A)MIP: rays whose maximum stays below soft tissue (air, and the noisy rim of the scan's cylinder) are discarded,
  // so outside the cylinder is the white background
  js = patch(js, "      rampData[index * 4 + 3] = 255;", "      rampData[index * 4 + 3] = index < 40 ? 0 : 255;");
  js = patch(js, "new DataTexture(labelPalette(), 256, 1, RGBAFormat)", `new DataTexture(new Uint8Array([${PALETTE}]), 256, 1, RGBAFormat)`);
  // label visibility resets every shown label's alpha to 255 when the mask loads; keep the palette's opacity instead
  js = patch(js, "data[label * 4 + 3] = hidden.has(label) ? 0 : 255;", "data[label * 4 + 3] = hidden.has(label) ? 0 : data[label * 4 + 3];");
  js = patch(js, "      return texture(u_mask, location).r;\n    }\n", "      return texture(u_mask, location).r;\n    }\n" + LABEL_NORMAL);
  const maskShader = js.indexOf("function buildMaskFragmentShader()");
  const loopStart = js.indexOf("      for (int iter", maskShader), loopEnd = js.indexOf("      discard;\n", loopStart);
  if (maskShader < 0 || loopStart < 0 || loopEnd < 0) throw new Error("mask shader not found in the viewer bundle");
  js = js.slice(0, loopStart) + MASK_LOOP + js.slice(loopEnd + "      discard;\n".length);
}

// the page is the extension's own webview HTML, taken from its getHtml template
const extJs = fs.readFileSync(`${ext}/dist/extension.js`, "utf8");
const template = extJs.slice(extJs.indexOf("`<!doctype html>"), extJs.indexOf("</html>`;") + "</html>`".length);
const html = new Function("scriptUri", "styleUri", "volumeUri", "nonce", "cspSource", "filename", "options", "escapeHtml",
  `return ${template};`)("webview.js", "viewer.css", "volume.nii.gz", "", "'self'", path.basename(caseDir), { labelNames: null }, (s) => s);

const files = { "/": [html, "text/html"], "/webview.js": [js, "text/javascript"],
  "/viewer.css": [fs.readFileSync(`${ext}/media/viewer.css`), "text/css"] };
const volumes = { "/volume.nii.gz": `${caseDir}/cbct/volume.nii.gz`, "/mask.nii.gz": `${caseDir}/mask/mask.nii.gz` };
const server = http.createServer((req, res) => {
  if (volumes[req.url]) return fs.createReadStream(volumes[req.url]).pipe(res);
  if (!files[req.url]) return res.writeHead(404).end();
  res.writeHead(200, { "Content-Type": files[req.url][1] }).end(files[req.url][0]);
}).listen(0, "127.0.0.1");
await once(server, "listening");

const browser = await chromium.launch({ executablePath: "/usr/bin/google-chrome",
  args: ["--use-angle=vulkan", "--enable-features=Vulkan", "--ignore-gpu-blocklist", "--enable-gpu"] });
try {
  const page = await browser.newPage({ viewport: { width: LOOK.width, height: LOOK.height }, deviceScaleFactor: SCALE, bypassCSP: true });
  page.on("pageerror", (e) => console.error(e));
  page.on("console", (m) => m.type() === "error" && !m.text().includes("404") && console.error(m.text()));
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  await page.addStyleTag({ content: "#controls, #mask-legend { display: none !important; }" });
  await page.waitForFunction(() => window.__tf && document.getElementById("loading").hidden, null, { timeout: 0 });
  if (!noMask) {
    await page.evaluate(() => window.postMessage({ type: "maskSelected", uri: "mask.nii.gz", filename: "mask.nii.gz" }, "*"));
    await page.waitForFunction(() => document.getElementById("mask-name").textContent !== "No external mask", null, { timeout: 0 });
    await page.waitForFunction(() => document.getElementById("loading").hidden, null, { timeout: 0 });
    const status = await page.evaluate(() => document.getElementById("mask-name").textContent);
    if (!status.includes("labels")) throw new Error(`mask not loaded: ${status}`);
  }
  await page.evaluate(({ zoom, window: cbctWindow, maskOpacity, elevation }) => {
    const { camera, originAxes, range } = window.__tf;
    originAxes.visible = false;
    camera.zoom = zoom;
    camera.updateProjectionMatrix();
    if (elevation !== null) camera.position.z = Math.hypot(camera.position.x, camera.position.y) * Math.tan(elevation * Math.PI / 180);
    const sliders = [["mask-opacity", maskOpacity]];
    if (cbctWindow) {
      const [low, high] = cbctWindow, toSlider = (v) => Math.round((v / (range.max - range.min)) * 1000);
      sliders.push(["level", toSlider((low + high) / 2 - range.min)], ["window", toSlider(high - low)]);
    }
    for (const [id, value] of sliders) {
      const slider = document.getElementById(id);
      slider.value = value;
      slider.dispatchEvent(new Event("input"));
    }
  }, LOOK);

  const ff = spawn("ffmpeg", ["-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", String(FPS), "-i", "-",
    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", out], { stdio: ["pipe", "inherit", "inherit"] });
  for (let i = 0; i < FRAMES; i++) {  // turntable: the camera circles the vertical axis at a fixed height
    await page.evaluate((angle) => new Promise((done) => {
      const { camera, controls } = window.__tf;
      const radius = Math.hypot(camera.position.x, camera.position.y);
      camera.position.set(radius * Math.cos(angle), radius * Math.sin(angle), camera.position.z);
      controls.update();
      requestAnimationFrame(() => requestAnimationFrame(done));
    }), ((LOOK.start + (360 * i) / FRAMES) * Math.PI) / 180);
    if (!ff.stdin.write(await page.screenshot())) await once(ff.stdin, "drain");
  }
  ff.stdin.end();
  const [code] = await once(ff, "exit");
  if (code) throw new Error(`ffmpeg exited with ${code}`);
} finally {
  await browser.close();
  server.close();
}
