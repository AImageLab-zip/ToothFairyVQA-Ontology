// Video of one mouth graph in the ToothFairy viewer's case view (anatomical layout, dental chart above, details panel
// on the right), rendered in headless Chrome. A cursor sways the view with a drag, points at the HOVERED nodes (names as
// the viewer shows them, e.g. "Caries 24", or node ids) for their tooltips, then clicks the CLICKED ones in turn, which
// the viewer selects as on a real click: the node's links light up, the details panel shows it, the view zooms in on it
// and back out before the next one. Usage:
//   node visualization/case_video.mjs CASE.ttl OUT.mp4 HOVERED... -- CLICKED...
// Anonymous, for blind review: the case is "Patient", no case name, file name or IRI on screen.
// Starts ontology_viz.py on a temporary folder holding only CASE.ttl, so the background SHACL check covers just that case.
// The page's clock is faked once it has settled, so every frame is 1/30 s of page time however slow the capture.
// SCALE=3 renders 3840x2160 (default 1.5: 1920x1080); BLACK=1 puts it on black instead of the viewer's navy;
// OUTRO=3.5 then deselects the last node and zooms back out to the whole graph, ending there after 3.5 s.
import { spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";

// seconds: still at first, the drag that sways the view, the cursor moving to a node and resting on it, zooming in on a
// clicked node, staying on it (the last one: HOLD), zooming back out
const FPS = 30, INTRO = 1, SWAY = 5, GLIDE = 1, DWELL = 1.2, ZOOM = 1.5, STAY = 4, HOLD = 6, OUT = 1.2;
const ELEVATION = 12, SWAY_DEG = 30;  // camera height above the occlusal plane; how far the drag turns the view each way
const FIT = 0.85, ZOOMED = 0.6;  // camera distance, as a share of the viewer's Fit; then of that, on a clicked node
const PARK = [1279, 719];  // the real pointer's rest, on the details panel: no stray tooltip from the graph
const OUTRO = Number(process.env.OUTRO ?? 0);
const args = process.argv.slice(2), dash = args.indexOf("--");
const [ttl, out, ...hovered] = args.slice(0, dash), clicked = args.slice(dash + 1);
if (dash < 2 || !clicked.length) throw new Error("usage: node case_video.mjs CASE.ttl OUT.mp4 HOVERED... -- CLICKED...");

const npx = path.join(os.homedir(), ".npm/_npx");  // playwright-core: $PLAYWRIGHT_CORE, else npx's cache, else node_modules
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE
  ?? fs.readdirSync(npx).map((d) => path.join(npx, d, "node_modules/playwright-core")).find(fs.existsSync) ?? "playwright-core");

const cases = fs.mkdtempSync(path.join(os.tmpdir(), "case-video-"));
fs.copyFileSync(ttl, path.join(cases, path.basename(ttl)));  // a copy: the server refuses paths that resolve out of the folder
const server = spawn("python", [path.join(import.meta.dirname, "ontology_viz.py"), "--cases", cases, "--port", "0"],
  { stdio: ["ignore", "pipe", "inherit"] });
let port;
for await (const chunk of server.stdout) if ((port = /127\.0\.0\.1:(\d+)/.exec(chunk)?.[1])) break;

const browser = await chromium.launch({ executablePath: "/usr/bin/google-chrome",
  args: ["--use-angle=vulkan", "--enable-features=Vulkan", "--ignore-gpu-blocklist", "--enable-gpu"] });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: Number(process.env.SCALE ?? 1.5) });
  page.on("pageerror", (e) => console.error(e));
  await page.addInitScript(() => localStorage.setItem("toothfairy-case-viewer", JSON.stringify({
    hiddenPreds: ["hasStructure", "fromSource"],  // provenance links: the details panel lists them
    hideIsolated: true,  // findings about a bone or canal only (hidden below) would float loose, far from the teeth
    hidden: { kind: ["SegmentedStructure", "Pulp", "ToothPosition", "SidePosition", "JawPosition",  // the viewer's defaults
      "Patient", "CBCT", "Metadata", "SegmentationMask", "TextReport",  // the records: linked to no finding now
      "Jawbone", "AlveolarCanal", "IncisiveCanal", "LingualCanal", "MaxillarySinus"] } })));  // only teeth and findings
  await page.route((url) => url.pathname === "/", async (route) => {
    let html = await (await route.fetch()).text();
    for (const [anchor, replacement] of [
      ["graph.scene().add(frame);", "graph.scene().add(frame); window.__graph = graph; window.__frame = frame;"],  // for the script
      ["${D.frame ? frameOverview(D.frame) : ''}", ""],  // the image-orientation check: for the dataset, not for an audience
      // blind review: no case name or file name; the IRI names the lab and the case
      ["<h2>${esc(D.case)}</h2><div class=\"sub\">${D.sources.map(esc).join(' + ')} · ", "<h2>Patient</h2><div class=\"sub\">"],
      ["[['IRI', n.iri], ", "["],
      [".linkDirectionalParticleSpeed(.006)", ".linkDirectionalParticleSpeed(.0013)"],  // the dots on a selected node's links
    ]) {
      if (html.split(anchor).length !== 2) throw new Error(`anchor not found exactly once in index.html: ${anchor}`);
      html = html.replace(anchor, () => replacement);
    }
    route.fulfill({ body: html, contentType: "text/html" });
  });
  await page.route((url) => url.pathname === "/api/case", async (route) => {  // one per lower tooth: crowds out the findings
    const data = await (await route.fetch()).json();
    const gone = new Set(data.nodes.filter((n) => n.kind === "ToothCanalDistance").map((n) => n.id));
    data.nodes = data.nodes.filter((n) => !gone.has(n.id));
    data.links = data.links.filter((l) => !gone.has(l.source) && !gone.has(l.target));
    route.fulfill({ json: data });
  });
  await page.goto(`http://127.0.0.1:${port}/?case=${encodeURIComponent(path.basename(ttl, ".ttl"))}`);
  await page.addStyleTag({ content: `header, #side, .bar { display: none !important; }
    #details > p:not([class]) { display: none; }  /* how to use the viewer: for its users, not for an audience */
    main { grid-template-columns: minmax(0, 1fr) 360px !important; height: 100vh !important; }
    ${process.env.BLACK ? ":root { --bg: #000; --panel: #000; }" : ""}` });
  await page.evaluate(() => document.body.insertAdjacentHTML("beforeend", `
    <svg id="cursor" width="24" height="24" viewBox="0 0 16 16" style="position:fixed;z-index:99;pointer-events:none;display:none">
      <path d="M1 1v12l3.4-3.1L7 15l2-.9-2.5-5.1H11z" fill="#fff" stroke="#000" stroke-width="1" stroke-linejoin="round"/></svg>
    <div id="ripple" style="position:fixed;z-index:98;pointer-events:none;border:3px solid #fff;border-radius:50%;display:none"></div>`));
  await page.waitForFunction(() => /SHACL validation(?!validating)/.test(document.getElementById("details").textContent),
    null, { timeout: 120000 });
  await page.waitForTimeout(7000);  // the force layout of the floating nodes, reheated by the SHACL results, cools in 6 s
  const view = await page.evaluate((black) => {
    window.__frame.visible = false;  // the image-origin arrows: a header check, not for an audience
    if (black) window.__graph.backgroundColor("#000");
    window.__graph.onNodeHover((n) => { window.__hover = n?.id; });  // the viewer sets none; tooltips are separate
    window.__graph.zoomToFit(0, 30);  // every node shown: the teeth, and the findings next to them
    const t = window.__graph.controls().target, c = window.__graph.camera().position;
    return { target: { x: t.x, y: t.y, z: t.z }, distance: c.distanceTo(t) };
  }, Boolean(process.env.BLACK));
  view.distance *= FIT;
  await page.clock.install();

  const ff = spawn("ffmpeg", ["-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", String(FPS), "-i", "-",
    "-c:v", "libx264", "-preset", "slow", "-crf", "32", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], { stdio: ["pipe", "inherit", "inherit"] });
  const tick = async () => {  // one frame of page time, captured
    await page.clock.runFor(1000 / FPS);
    if (!ff.stdin.write(await page.screenshot())) await once(ff.stdin, "drain");
  };
  const orbit = (az, target = view.target, distance = view.distance) => page.evaluate(({ t, d, az, el }) =>
    window.__graph.cameraPosition({ x: t.x + d * Math.sin(az) * Math.cos(el), y: t.y + d * Math.sin(el),
      z: t.z + d * Math.cos(az) * Math.cos(el) }, t, 0), { t: target, d: distance, az, el: (ELEVATION * Math.PI) / 180 });
  const ease = (s) => s * s * (3 - 2 * s);
  const lerp = (a, b, s) => Object.fromEntries(Object.keys(b).map((k) => [k, a[k] + (b[k] - a[k]) * s]));
  const pointer = (p) => page.evaluate(({ x, y, ring }) => {  // the drawn cursor (headless Chrome draws none) and click ripple
    Object.assign(document.getElementById("cursor").style, { display: x === null ? "none" : "", left: `${x - 2}px`, top: `${y - 2}px` });
    const r = document.getElementById("ripple").style, size = 12 + 50 * ring;
    Object.assign(r, { display: ring === null ? "none" : "", left: `${x - size / 2}px`, top: `${y - size / 2}px`,
      width: `${size}px`, height: `${size}px`, opacity: String(1 - ring) });
  }, { ring: null, ...p });
  let at;  // where the cursor is
  const glide = async (to, seconds) => {  // the real pointer too: the graph's hover tooltip and its drag rotation follow it
    const from = at, n = Math.round(seconds * FPS);
    for (let i = 1; i <= n; i++) {
      at = lerp(from, to, ease(i / n));
      await page.mouse.move(at.x, at.y);
      await pointer(at);
      await tick();
    }
  };
  const still = async (seconds) => { for (let i = 0; i < seconds * FPS; i++) await tick(); };
  const nodeOf = (key) => page.evaluate((key) => {  // a visible node by its name or id
    const n = window.__graph.graphData().nodes.find((n) => n.name === key || n.id === key);
    return n && { id: n.id, name: n.name, x: n.x, y: n.y, z: n.z };
  }, key);
  const nudges = [[0, 0], ...[3, 6, 9, 12].flatMap((r) => [...Array(8).keys()].map((a) =>
    [r * Math.cos((a * Math.PI) / 4), r * Math.sin((a * Math.PI) / 4)]))];
  const spotOf = async (key) => {  // on screen; a node can sit behind another: nudge until the graph's hover test picks it
    const n = await nodeOf(key);
    if (!n) throw new Error(`no visible node ${key}`);
    const spot = await page.evaluate(({ x, y, z }) => {
      const r = document.getElementById("graph").getBoundingClientRect(), p = window.__graph.graph2ScreenCoords(x, y, z);
      return { x: r.left + p.x, y: r.top + p.y };
    }, n);
    for (const [dx, dy] of nudges) {
      await page.mouse.move(spot.x + dx, spot.y + dy);
      await page.clock.runFor(1000 / FPS);  // the hover test runs once a frame; this one is not captured
      if (await page.evaluate(() => window.__hover) === n.id) return { x: spot.x + dx, y: spot.y + dy };
    }
    throw new Error(`${key} is hidden behind other nodes from the front`);
  };

  await orbit(0);
  await orbit(0);
  const box = await page.evaluate(() => {
    const r = document.getElementById("graph").getBoundingClientRect();
    return { left: r.left, top: r.top, width: r.width, height: r.height };
  });
  // the drag starts in an empty corner, not on a node (that would drag the node); a drag across the graph's height
  // turns the view a full circle
  at = { x: box.left + box.width * 0.85, y: box.top + box.height * 0.9 };
  await page.mouse.move(at.x, at.y);
  await pointer(at);
  await still(INTRO);
  const dx = (box.height * SWAY_DEG) / 360;
  await page.mouse.down();
  await glide({ x: at.x + dx, y: at.y }, SWAY / 4);
  await glide({ x: at.x - 2 * dx, y: at.y }, SWAY / 2);
  await glide({ x: at.x + dx, y: at.y }, SWAY / 4);
  await page.mouse.up();
  await orbit(0);  // back where it started, to the rounding

  for (const key of hovered) {
    const spot = await spotOf(key);
    await page.mouse.move(at.x, at.y);  // back where the drawn cursor is, before any frame
    await glide(spot, GLIDE);
    await still(DWELL);
  }
  let zoomedOn = null;
  for (const [k, key] of clicked.entries()) {
    for (let i = 1; zoomedOn && i <= OUT * FPS; i++) {  // back out to the whole mouth, the last node still selected
      const e = ease(i / (OUT * FPS));
      await orbit(0, lerp(zoomedOn, view.target, e), view.distance * (ZOOMED + (1 - ZOOMED) * e));
      await tick();
    }
    const spot = await spotOf(key), { name } = await nodeOf(key);
    await page.mouse.move(at.x, at.y);
    await glide(spot, GLIDE);
    await page.mouse.down();
    await page.mouse.up();
    // the viewer then flies to the node from outside the mouth, which for an upper tooth is from above, on a real-time
    // tween: let it end unseen, and zoom in from the front instead
    await page.waitForTimeout(1000);
    await page.clock.runFor(1000 / FPS);
    const shown = await page.evaluate(() => document.querySelector("#details h2")?.textContent);
    if (shown !== name) throw new Error(`the click on ${key} selected ${shown}`);
    const { x, y, z } = await nodeOf(key);
    zoomedOn = { x, y, z };
    for (let i = 0; i < (k === clicked.length - 1 ? HOLD : STAY) * FPS; i++) {
      const e = ease(Math.min(1, i / (ZOOM * FPS)));
      await orbit(0, lerp(view.target, zoomedOn, e), view.distance * (1 - (1 - ZOOMED) * e));
      if (i === 15) await page.mouse.move(...PARK);  // off the moving graph: no stray tooltip
      await pointer(i < 15 ? { ...spot, ring: i / 15 } : { x: null });
      await tick();
    }
  }
  if (OUTRO) await page.keyboard.press("Escape");  // the viewer's deselect: every node at full strength again
  for (let i = 0; i < OUTRO * FPS; i++) {
    const e = ease(Math.min(1, i / (ZOOM * FPS)));
    await orbit(0, lerp(zoomedOn, view.target, e), view.distance * (ZOOMED + (1 - ZOOMED) * e));
    await tick();
  }
  ff.stdin.end();
  const [code] = await once(ff, "exit");
  if (code) throw new Error(`ffmpeg exited with ${code}`);
} finally {
  await browser.close();
  server.kill();
  fs.rmSync(cases, { recursive: true });
}
