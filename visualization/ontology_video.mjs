// Video of the ontology (ontology/ontology.ttl) in the ToothFairy viewer's Ontology tab (3D graph, details panel on the
// right), rendered in headless Chrome. The view turns once around the graph, a cursor points at the HOVERED terms (local
// names, e.g. Tooth Implant) for their tooltips, then clicks the CLICKED ones in turn (e.g. Patient Modality Source), which
// the viewer selects as on a real click: the term's links light up, the details panel shows it. Between two terms the
// selection is cleared, the view zooms back out to the whole graph, turns it so the next term is on the near side, then
// moves over to that term. Usage:
//   node visualization/ontology_video.mjs OUT.mp4 HOVERED... -- CLICKED...
// Anonymous, for blind review: no IRIs on screen. Terms without links (attributes with no domain) are not drawn, but
// still counted in the overview.
// The page's clock is faked once the layout has settled, so every frame is 1/30 s of page time however slow the capture.
// SCALE=3 renders 3840x2160 (default 1.5: 1920x1080); BLACK=1 puts it on black instead of the viewer's navy. The layout
// is the same at any SCALE and on every run: the server's node order is fixed, the layout takes a fixed number of steps.
// SEED=n (default 0) picks another node order, and so another layout.
import { spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";

// seconds: still at first, one turn around the graph, the cursor moving to a term and resting on it; then per clicked
// term: zooming back out, the whole graph turning to the term (WHOLE, plus up to SWING for half a turn), moving over to
// the term, pushing in once clicked, staying (the last: HOLD)
const FPS = 30, INTRO = 1, TURN = 12, GLIDE = 1, DWELL = 1.5, OUT = 1.5, WHOLE = 1, SWING = 1.5, APPROACH = 1.5, ZOOM = 1.5,
  STAY = 4, HOLD = 8;
const ELEVATION = 15;  // degrees above the graph's horizontal plane
// camera distance, as a share of the viewer's Fit; then of that, moved over to a term and once it is clicked
const FIT = 0.8, NEAR = 0.75, CLOSE = 0.62;
const PARK = [1279, 719];  // the real pointer's rest, on the details panel: no stray tooltip from the graph
const args = process.argv.slice(2), dash = args.indexOf("--");
const [out, ...hovered] = args.slice(0, dash), clicked = args.slice(dash + 1);
if (dash < 1 || !clicked.length) throw new Error("usage: node ontology_video.mjs OUT.mp4 HOVERED... -- CLICKED...");

const npx = path.join(os.homedir(), ".npm/_npx");  // playwright-core: $PLAYWRIGHT_CORE, else npx's cache, else node_modules
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE
  ?? fs.readdirSync(npx).map((d) => path.join(npx, d, "node_modules/playwright-core")).find(fs.existsSync) ?? "playwright-core");

const noCases = fs.mkdtempSync(path.join(os.tmpdir(), "ontology-video-"));  // no mouth graphs: no Case tab, no background SHACL
const server = spawn("python", [path.join(import.meta.dirname, "ontology_viz.py"), path.join(import.meta.dirname, "../ontology/ontology.ttl"),
  "--cases", noCases, "--port", "0"], { stdio: ["ignore", "pipe", "inherit"], env: { ...process.env, PYTHONHASHSEED: process.env.SEED ?? "0" } });
let port;
for await (const chunk of server.stdout) if ((port = /127\.0\.0\.1:(\d+)/.exec(chunk)?.[1])) break;

const browser = await chromium.launch({ executablePath: "/usr/bin/google-chrome",
  args: ["--use-angle=vulkan", "--enable-features=Vulkan", "--ignore-gpu-blocklist", "--enable-gpu"] });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: Number(process.env.SCALE ?? 1.5) });
  page.on("pageerror", (e) => console.error(e));
  await page.addInitScript(() => localStorage.setItem("toothfairy-ontology-viewer",
    JSON.stringify({ labels: "all", hideIsolated: true })));
  await page.route((url) => url.pathname === "/", async (route) => {
    let html = await (await route.fetch()).text();
    for (const [anchor, replacement] of [
      ["graph.scene().add(frame);", "graph.scene().add(frame); window.__graph = graph;"],  // for the script
      // how to use the viewer: for its users, not for an audience
      ["Select a node in the graph, the table or with search to see its attributes and relations. The view reloads by itself when a TTL file changes.", ""],
      ["[[blank ? 'node' : 'IRI', blank ? 'blank node' : n.id], ['defined in'", "[['defined in'"],  // the IRI names the lab
      [".linkDirectionalParticleSpeed(.006)", ".linkDirectionalParticleSpeed(.0013)"],  // the dots on a selected term's links
      // the layout stops after 6 s, however many steps that took: a fixed number of steps instead, the same at any SCALE
      [".cooldownTime(6000)", ".cooldownTime(Infinity).cooldownTicks(300)"],
      ["graph.onEngineStop(() => {", "graph.onEngineStop(() => { window.__settled = true;"],
    ]) {
      if (html.split(anchor).length !== 2) throw new Error(`anchor not found exactly once in index.html: ${anchor}`);
      html = html.replace(anchor, () => replacement);
    }
    route.fulfill({ body: html, contentType: "text/html" });
  });
  await page.goto(`http://127.0.0.1:${port}/`);
  await page.addStyleTag({ content: `header, #side, .bar { display: none !important; }
    main { grid-template-columns: minmax(0, 1fr) 360px !important; height: 100vh !important; }
    ${process.env.BLACK ? ":root { --bg: #000; --panel: #000; }" : ""}` });
  await page.evaluate(() => document.body.insertAdjacentHTML("beforeend", `
    <svg id="cursor" width="24" height="24" viewBox="0 0 16 16" style="position:fixed;z-index:99;pointer-events:none;display:none">
      <path d="M1 1v12l3.4-3.1L7 15l2-.9-2.5-5.1H11z" fill="#fff" stroke="#000" stroke-width="1" stroke-linejoin="round"/></svg>
    <div id="ripple" style="position:fixed;z-index:98;pointer-events:none;border:3px solid #fff;border-radius:50%;display:none"></div>`));
  await page.waitForFunction(() => window.__settled, null, { timeout: 120000 });
  const view = await page.evaluate((black) => {
    if (black) window.__graph.backgroundColor("#000");
    window.__graph.zoomToFit(0, 30);
    window.__graph.onNodeHover((n) => { window.__hover = n?.name; });  // the viewer sets none; tooltips are separate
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
  const glide = async (to, seconds) => {  // the real pointer too: the graph's hover tooltip follows it
    const from = at, n = Math.round(seconds * FPS);
    for (let i = 1; i <= n; i++) {
      at = lerp(from, to, ease(i / n));
      await page.mouse.move(at.x, at.y);
      await pointer(at);
      await tick();
    }
  };
  const still = async (seconds) => { for (let i = 0; i < seconds * FPS; i++) await tick(); };
  const nodeAt = (name) => page.evaluate((name) => {
    const { x, y, z } = window.__graph.graphData().nodes.find((n) => n.name === name) ?? {};
    return x === undefined ? null : { x, y, z };
  }, name);
  const nudges = [[0, 0], ...[3, 6, 9, 12].flatMap((r) => [...Array(8).keys()].map((a) =>
    [r * Math.cos((a * Math.PI) / 4), r * Math.sin((a * Math.PI) / 4)]))];
  const spotOf = async (name) => {  // on screen; a node can sit behind another: nudge until the graph's hover test picks it
    const n = await nodeAt(name);
    if (!n) throw new Error(`no visible node ${name}`);
    const spot = await page.evaluate(({ x, y, z }) => {
      const r = document.getElementById("graph").getBoundingClientRect(), p = window.__graph.graph2ScreenCoords(x, y, z);
      return { x: r.left + p.x, y: r.top + p.y };
    }, n);
    for (const [dx, dy] of nudges) {
      await page.mouse.move(spot.x + dx, spot.y + dy);
      await page.clock.runFor(1000 / FPS);  // the hover test runs once a frame; this one is not captured
      if (await page.evaluate(() => window.__hover) === name) return { x: spot.x + dx, y: spot.y + dy };
    }
    throw new Error(`${name} is hidden behind other nodes from this side`);
  };

  await page.mouse.move(...PARK);
  await orbit(0);
  await still(INTRO);
  for (let i = 1; i <= TURN * FPS; i++) {
    await orbit(2 * Math.PI * ease(i / (TURN * FPS)));
    await tick();
  }
  await orbit(0);  // back where it started, to the rounding

  const box = await page.evaluate(() => {
    const r = document.getElementById("graph").getBoundingClientRect();
    return { left: r.left, top: r.top, width: r.width, height: r.height };
  });
  const rest = { x: box.left + box.width * 0.85, y: box.top + box.height * 0.9 };  // the cursor's corner, out of the way
  at = rest;
  for (const name of hovered) {
    const spot = await spotOf(name);
    await page.mouse.move(at.x, at.y);  // back where the drawn cursor is, before any frame
    await glide(spot, GLIDE);
    await still(DWELL);
  }
  let near = null, az = 0;  // the term the view is on, and the side it is seen from
  for (const [k, name] of clicked.entries()) {
    if (near) {  // out of the term's view, back to the whole graph
      await page.keyboard.press("Escape");
      for (let i = 1; i <= OUT * FPS; i++) {
        const e = ease(i / (OUT * FPS));
        await orbit(az, lerp(near, view.target, e), view.distance * (CLOSE + (1 - CLOSE) * e));
        await tick();
      }
    }
    await pointer(at);
    near = await nodeAt(name);
    // the whole graph turns, the short way round, until the term is on the side facing the camera
    const to = Math.atan2(near.x - view.target.x, near.z - view.target.z), turn = Math.atan2(Math.sin(to - az), Math.cos(to - az));
    const swing = Math.round((WHOLE + (SWING * Math.abs(turn)) / Math.PI) * FPS);
    for (let i = 1; i <= swing; i++) {
      await orbit(az + turn * ease(i / swing));
      await tick();
    }
    az = to;
    for (let i = 1; i <= APPROACH * FPS; i++) {  // over to the next term
      const e = ease(i / (APPROACH * FPS));
      await orbit(az, lerp(view.target, near, e), view.distance * (1 - (1 - NEAR) * e));
      await tick();
    }
    const spot = await spotOf(name);
    await page.mouse.move(at.x, at.y);
    await glide(spot, GLIDE);
    await page.mouse.down();
    await page.mouse.up();
    // the viewer then flies to the node on a real-time tween: let it end unseen, the script moves the camera instead
    await page.waitForTimeout(1000);
    await page.clock.runFor(1000 / FPS);
    const shown = await page.evaluate(() => document.querySelector("#details h2")?.textContent);
    if (shown !== name) throw new Error(`the click on ${name} selected ${shown}`);
    for (let i = 0; i < (k === clicked.length - 1 ? HOLD : STAY) * FPS; i++) {
      const e = ease(Math.min(1, i / (ZOOM * FPS)));
      await orbit(az, near, view.distance * (NEAR - (NEAR - CLOSE) * e));
      if (i === 15) await page.mouse.move(...PARK);  // off the moving graph: no stray tooltip
      at = lerp(spot, rest, ease(Math.min(1, Math.max(0, (i - 15) / FPS))));  // the click ripple, then back to the corner
      await pointer(i < 15 ? { ...spot, ring: i / 15 } : at);
      await tick();
    }
  }
  ff.stdin.end();
  const [code] = await once(ff, "exit");
  if (code) throw new Error(`ffmpeg exited with ${code}`);
} finally {
  await browser.close();
  server.kill();
  fs.rmSync(noCases, { recursive: true });
}
