// Video of one mouth graph in the ToothFairy clinical view (clinic.html: the mouth in 3D, dental chart above, findings
// panel on the right), rendered in headless Chrome. The view sways around the
// mouth from a little above, points at a tooth and selects it, then opens findings from the dental chart: a treatment,
// a lesion, a finding with a validation warning, a finding about a canal. Every finding marker is named. Usage:
//   node visualization/clinic_video.mjs CASE.ttl OUT.mp4
// The steps are the STORY below, written for data/ttl_report/F002.ttl; another case needs its own teeth and findings there.
// Anonymous, for blind review: the case is "Patient", no case name, file name or IRI on screen; the script stops if the
// page ever shows one of the IDENTIFYING words. The viewer's toolbar (views, bite opening, switches) is left out.
// Starts ontology_viz.py on a temporary folder holding only CASE.ttl, so the background SHACL check covers just that case.
// The page's clock is faked once it has settled, so every frame is 1/30 s of page time however slow the capture; the
// viewer's own camera flights are replaced by the script's, a frame at a time.
// SCALE=2.4 renders 3840x2160 (default 1.2: 1920x1080); BLACK=1 puts it on black instead of the viewer's navy;
// CAPTIONS=0 leaves out the line of text that says what each step shows.
import { spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";

const FPS = 30, GLIDE = 0.9, FLY = 1.4;  // seconds: the cursor moving to its next place, the camera to its next view
const IDENTIFYING = /unimore|ditto|toothfairy|https?:|nicola|morelli/i;
const ELEVATION = 20, OPEN = 9, UP = 20;  // UP: pixels the picture is moved up, clear of the caption; degrees the camera is raised above where the viewer puts it; the bite opening, in mm
const WIDE = 1.22;  // the camera this much further back than the viewer puts it: room for the markers' names
const PARK = [1500, 880];  // the real pointer's rest, on the findings panel: no stray tooltip from the 3D view
// [caption, ...steps]; a step is [what, argument, seconds to stay after it]. click: a CSS selector; hover and pick: a
// tooth in the 3D view, pointed at and clicked; mark: a CSS selector, pointed at and ringed; home: the camera back where it started
const STORY = [
  ["A patient's ontology graph drawn as a mouth: teeth, jaws and canals, and a marker for each finding",
    ["still", null, 1.5], ["sway", 40, 9]],
  ["Pointing at a tooth names it; a click selects it, and the panel shows only its findings",
    ["hover", 41, 1.6], ["pick", 41, 3.5]],
  ["A finding: its attributes, the report sentences it comes from, its relations",
    ["click", '.cell[data-fdi="41"] .badge[title^="EndodonticTreatment"]', 5.5]],
  ["Selecting in the dental chart turns the view to the tooth",
    ["click", '.cell[data-fdi="26"] .num', 3.5], ["click", '.cell[data-fdi="26"] .badge[title^="PeriapicalLesion"]', 5]],
  ["A warning sign marks the teeth and findings that break a validation rule; selecting one shows why",
    ["click", '.cell[data-fdi="25"] .badge[title^="Crown"]', 2.5], ["mark", "#panel .details .issue", 5.5],
    ["click", '.cell[data-fdi="47"] .num', 4.5], ["click", '.cell[data-fdi="47"] .badge[title^="Implant"]', 6]],
  ["Findings about a jaw or a canal light up that structure",
    ["click", '#chart .other .badge[title^="MandibularCanalCourse alveolarCanalRight"]', 5]],
  [null, ["key", "Escape", 0.5], ["home", null, 0.5], ["end", 25, 5]],
];
const [ttl, out] = process.argv.slice(2);
if (!out) throw new Error("usage: node clinic_video.mjs CASE.ttl OUT.mp4");

const npx = path.join(os.homedir(), ".npm/_npx");  // playwright-core: $PLAYWRIGHT_CORE, else npx's cache, else node_modules
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE
  ?? fs.readdirSync(npx).map((d) => path.join(npx, d, "node_modules/playwright-core")).find(fs.existsSync) ?? "playwright-core");

const cases = fs.mkdtempSync(path.join(os.tmpdir(), "clinic-video-"));
fs.copyFileSync(ttl, path.join(cases, path.basename(ttl)));  // a copy: the server refuses paths that resolve out of the folder
const server = spawn("python", [path.join(import.meta.dirname, "ontology_viz.py"), "--cases", cases, "--port", "0"],
  { stdio: ["ignore", "pipe", "inherit"] });
let port;
for await (const chunk of server.stdout) if ((port = /127\.0\.0\.1:(\d+)/.exec(chunk)?.[1])) break;

const browser = await chromium.launch({ executablePath: "/usr/bin/google-chrome",
  args: ["--use-angle=vulkan", "--enable-features=Vulkan", "--ignore-gpu-blocklist", "--enable-gpu"] });
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: Number(process.env.SCALE ?? 1.2) });
  page.on("pageerror", (e) => console.error(e));
  await page.route((url) => url.pathname === "/clinic.html", async (route) => {
    let html = await (await route.fetch()).text();
    const there = "CENTRE.clone().add(V3(d))";
    for (const [anchor, replacement] of [
      // for the script: the graph, and the viewer's camera flights handed over (window.__dest) instead of flown
      ["const renderer = graph.renderer(), scene = graph.scene();", `const renderer = graph.renderer(), scene = graph.scene();
        window.__graph = graph; window.__fly = (p, t) => { window.__dest = { p: { x: p.x, y: p.y, z: p.z }, t: { x: t.x, y: t.y, z: t.z } }; };`],
      [`graph.cameraPosition(${there}, CENTRE, ms);`, `ms ? window.__fly(${there}, CENTRE) : graph.cameraPosition(${there}, CENTRE, 0);`],
      ["graph.cameraPosition(c.clone()", "window.__fly(c.clone()"],
      // blind review: no case name; the IRI names the lab and the case
      ["<h2>${esc(D.case)}</h2>", "<h2>Patient</h2>"],
      ["<dt>IRI</dt><dd><code>${esc(f.iri)}</code></dd>", ""],
    ]) {
      if (html.split(anchor).length !== 2) throw new Error(`anchor not found exactly once in clinic.html: ${anchor}`);
      html = html.replace(anchor, () => replacement);
    }
    route.fulfill({ body: html, contentType: "text/html" });
  });
  await page.goto(`http://127.0.0.1:${port}/clinic.html?case=${encodeURIComponent(path.basename(ttl, ".ttl"))}`);
  await page.addStyleTag({ content: `header, #views { display: none !important; } main { height: 100vh !important; }
    #caption { position: absolute; left: 16px; right: 16px; bottom: 16px; z-index: 3; text-align: center; font-size: 17px; opacity: 0;
               text-shadow: 0 0 6px #000, 0 0 2px #000; pointer-events: none; }
    ${process.env.BLACK ? ":root { --bg: #000; --panel: #000; } #stage { background: #000 !important; }" : ""}` });
  await page.evaluate(() => {
    document.getElementById("stage").insertAdjacentHTML("beforeend", '<div id="caption"></div>');
    document.body.insertAdjacentHTML("beforeend", `
    <svg id="cursor" width="24" height="24" viewBox="0 0 16 16" style="position:fixed;z-index:99;pointer-events:none;display:none">
      <path d="M1 1v12l3.4-3.1L7 15l2-.9-2.5-5.1H11z" fill="#fff" stroke="#000" stroke-width="1" stroke-linejoin="round"/></svg>
    <div id="ripple" style="position:fixed;z-index:98;pointer-events:none;border:3px solid #fff;border-radius:50%;display:none"></div>`);
  });
  await page.waitForFunction(() => /\d+ \/ \d+/.test(document.querySelector("#status").textContent)
    && !document.getElementById("panel").textContent.includes("Checking the graph"), null, { timeout: 120000 });
  await page.evaluate(({ open, up }) => {
    document.getElementById("showLabels").click();  // every marker named
    const o = document.getElementById("open"); o.value = open; o.dispatchEvent(new Event("input"));
    const g = window.__graph, c = g.camera();
    c.setViewOffset(g.width(), g.height(), 0, up, g.width(), g.height()); c.updateProjectionMatrix();
  }, { open: OPEN, up: UP });
  await page.mouse.move(...PARK);
  await page.waitForTimeout(3000);  // shaders compiled, markers drawn
  await page.evaluate(() => window.__graph.onNodeHover((n) => { window.__hover = n?.fdi; }));  // the viewer sets none
  await page.clock.install();

  const ff = spawn("ffmpeg", ["-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", String(FPS), "-i", "-",
    "-c:v", "libx264", "-preset", "slow", "-crf", "32", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], { stdio: ["pipe", "inherit", "inherit"] });
  let caption = { text: null, opacity: 0 };  // fades out, changes, fades in: a step of .1 a frame
  const tick = async () => {  // one frame of page time, captured
    const shown = await page.evaluate(() => document.getElementById("caption").textContent);
    const wanted = process.env.CAPTIONS === "0" ? "" : caption.text ?? "";
    if (shown !== wanted && caption.opacity <= 0) await page.evaluate((t) => { document.getElementById("caption").textContent = t; }, wanted);
    const to = shown === wanted && wanted ? 1 : 0;
    if (caption.opacity !== to) {
      caption.opacity = Math.max(0, Math.min(1, caption.opacity + (to > caption.opacity ? 0.1 : -0.1)));
      await page.evaluate((o) => { document.getElementById("caption").style.opacity = o; }, caption.opacity);
    }
    await page.clock.runFor(1000 / FPS);
    if (!ff.stdin.write(await page.screenshot())) await once(ff.stdin, "drain");
  };
  const still = async (seconds) => { for (let i = 0; i < seconds * FPS; i++) await tick(); };
  const ease = (s) => s * s * (3 - 2 * s);
  const lerp = (a, b, s) => Object.fromEntries(Object.keys(b).map((k) => [k, a[k] + (b[k] - a[k]) * s]));

  // camera: where it is, put somewhere, moved somewhere (the way round, at an eased pace), turned about the vertical
  const camera = () => page.evaluate(() => {
    const c = window.__graph.camera().position, t = window.__graph.controls().target;
    return { p: { x: c.x, y: c.y, z: c.z }, t: { x: t.x, y: t.y, z: t.z } };
  });
  const put = ({ p, t }) => page.evaluate(({ p, t }) => window.__graph.cameraPosition(p, t, 0), { p, t });
  const len = (v) => Math.hypot(v.x, v.y, v.z), off = ({ p, t }) => ({ x: p.x - t.x, y: p.y - t.y, z: p.z - t.z });
  const fly = async (to, seconds = FLY) => {
    const from = await camera(), a = off(from), b = off(to), la = len(a), lb = len(b);
    const w = Math.acos(Math.max(-1, Math.min(1, (a.x * b.x + a.y * b.y + a.z * b.z) / (la * lb))));
    for (let i = 1; i <= seconds * FPS; i++) {
      const s = ease(i / (seconds * FPS)), t = lerp(from.t, to.t, s), d = la + (lb - la) * s;
      const ka = w < 1e-3 ? 1 - s : Math.sin((1 - s) * w) / Math.sin(w), kb = w < 1e-3 ? s : Math.sin(s * w) / Math.sin(w);
      const dir = { x: (ka * a.x) / la + (kb * b.x) / lb, y: (ka * a.y) / la + (kb * b.y) / lb, z: (ka * a.z) / la + (kb * b.z) / lb };
      await put({ p: { x: t.x + dir.x * d, y: t.y + dir.y * d, z: t.z + dir.z * d }, t });
      await tick();
    }
  };
  const wide = (cam) => {  // further back, and raised to look down a little
    const o = off(cam), d = len(o), h = Math.hypot(o.x, o.z) || 1e-9, e = Math.min(1.4, Math.asin(o.y / d) + (ELEVATION * Math.PI) / 180);
    const k = (d * WIDE * Math.cos(e)) / h;
    return { t: cam.t, p: { x: cam.t.x + o.x * k, y: cam.t.y + d * WIDE * Math.sin(e), z: cam.t.z + o.z * k } };
  };
  const turned = (base, degrees) => {
    const o = off(base), a = (degrees * Math.PI) / 180;
    return { t: base.t, p: { x: base.t.x + o.x * Math.cos(a) + o.z * Math.sin(a), y: base.p.y, z: base.t.z - o.x * Math.sin(a) + o.z * Math.cos(a) } };
  };

  // the drawn cursor (headless Chrome draws none) and click ripple; the real pointer goes with it
  const pointer = (p) => page.evaluate(({ x, y, ring }) => {
    Object.assign(document.getElementById("cursor").style, { display: x === null ? "none" : "", left: `${x - 2}px`, top: `${y - 2}px` });
    const r = document.getElementById("ripple").style, size = 12 + 50 * ring;
    Object.assign(r, { display: ring === null ? "none" : "", left: `${x - size / 2}px`, top: `${y - size / 2}px`,
      width: `${size}px`, height: `${size}px`, opacity: String(1 - ring) });
  }, { ring: null, ...p });
  let at = { x: 1100, y: 620 };
  const glide = async (to, seconds = GLIDE) => {
    const from = at, n = Math.round(seconds * FPS);
    await page.mouse.move(from.x, from.y);
    for (let i = 1; i <= n; i++) {
      at = lerp(from, to, ease(i / n));
      await page.mouse.move(at.x, at.y);
      await pointer(at);
      await tick();
    }
  };
  const press = async () => {  // a click where the cursor is; the viewer's camera flight, if it asks for one, flown here
    await page.evaluate(() => { window.__dest = null; });
    await page.mouse.down();
    await page.mouse.up();
    for (let i = 0; i < 8; i++) { await pointer({ ...at, ring: i / 8 }); await tick(); }
    await pointer(at);
    const dest = await page.evaluate(() => window.__dest);
    if (dest) await fly(wide(dest));
  };
  const centre = async (selector) => {
    const b = await page.locator(selector).first().boundingBox();
    if (!b) throw new Error(`nothing on the page for ${selector}`);
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  };
  const tooth = async (fdi) => {  // where a tooth is on screen: nudged until the viewer's hover test picks it
    const spot = await page.evaluate((fdi) => {
      const n = window.__graph.graphData().nodes.find((n) => n.fdi === fdi), r = document.getElementById("graph").getBoundingClientRect();
      const p = window.__graph.graph2ScreenCoords(n.x, n.y, n.z);
      return { x: r.left + p.x, y: r.top + p.y };
    }, fdi);
    for (const [dx, dy] of [[0, 0], [0, 8], [0, -8], [6, 0], [-6, 0], [0, 16], [0, -16]]) {
      await page.mouse.move(spot.x + dx, spot.y + dy);
      await page.clock.runFor(1000 / FPS);  // the hover test runs once a frame; this one is not captured
      if (await page.evaluate(() => window.__hover) === fdi) return { x: spot.x + dx, y: spot.y + dy };
    }
    throw new Error(`tooth ${fdi} is hidden behind something from here`);
  };

  const start = await camera(), lift = 7;  // looking at a point above the mouth's centre: seen from above, the mouth sits mid-frame
  const home = wide({ p: { ...start.p, y: start.p.y + lift }, t: { ...start.t, y: start.t.y + lift } }), anonymous = async () => {
    const text = await page.evaluate(() => document.body.innerText + [...document.querySelectorAll('.tip')].map((e) => e.textContent).join(' '));
    const found = IDENTIFYING.exec(text.replaceAll(path.basename(ttl, '.ttl'), 'https:'));  // the case name too
    if (found) throw new Error(`on screen, against blind review: ${found[0]}`);
  };
  await put(home);
  for (const [text, ...steps] of STORY) {
    caption.text = text;
    for (const [what, arg, stay] of steps) {
      if (what === "sway" || what === "end") {  // sway: out to one side, the other, and back; end: a slow turn, then a still
        const base = await camera(), n = (what === "sway" ? stay : stay - 2) * FPS;
        await pointer({ x: null });
        await page.mouse.move(...PARK);
        for (let i = 1; i <= n; i++) {
          await put(turned(base, arg * (what === "sway" ? Math.sin(2 * Math.PI * ease(i / n)) : ease(i / n))));
          await tick();
        }
        if (what === "end") await still(2);
        continue;
      }
      if (what === "click") { await glide(await centre(arg)); await press(); }
      if (what === "mark") {  // a part of the panel pointed at and ringed
        await glide(await centre(arg));
        await page.locator(arg).first().evaluate((e) => { e.style.boxShadow = "0 0 0 2px #f59e0b, 0 0 14px 2px #f59e0b"; });
      }
      if (what === "hover") await glide(await tooth(arg));
      if (what === "pick") { await glide(await tooth(arg), 0.2); await press(); }
      if (what === "key") await page.keyboard.press(arg);
      if (what === "home") await fly(home);
      await anonymous();
      await still(stay);
    }
  }
  ff.stdin.end();
  const [code] = await once(ff, "exit");
  if (code) throw new Error(`ffmpeg exited with ${code}`);
} finally {
  await browser.close();
  server.kill();
  fs.rmSync(cases, { recursive: true });
}
