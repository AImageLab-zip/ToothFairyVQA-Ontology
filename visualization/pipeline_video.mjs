// Demo videos of how case F020 becomes a mouth graph, following implant 25, in five clips, one per section: the sources
// (CBCT, mask, reports), the facts read from them, the ontology, the patient graph, the two viewers. Each clip ends on a
// still with the captions faded out, and the next one starts on it. Scenes 1-4 are pipeline_video.html, drawn from the
// case's files; scene 5 plays two clips recorded first by the other scripts (on black, at 2x; patient.ttl is F020.ttl
// with "F020" replaced by "patient", the name every scene shows for the case):
//   SCALE=2 BLACK=1 node visualization/cbct_mask_video.mjs data/ToothFairy4/F020 CBCT.mp4 reference
//   SCALE=3 BLACK=1 OUTRO=3.5 node visualization/case_video.mjs patient.ttl VIEWER.mp4 reportToothAbsence3 implant2
//   node visualization/pipeline_video.mjs CBCT.mp4 VIEWER.mp4 OUT
// Writes OUT-1.mp4 ... OUT-5.mp4 (3840x2160) and their narration, OUT-1.srt ... STILLS=5,20,40 writes OUT-<t>.png at
// those seconds of the page's timeline instead; CLIPS=5 renders only clip 5 (CLIPS=1,3: clips 1 and 3).
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";

const FPS = 30, SCALE = 2, HOLD = 2;  // HOLD: seconds of still at the end of each clip
// the clips, in seconds of the page's timeline: each ends where its section is complete, before the next one's transition
const CLIPS = [[4, 15], [15, 30.4], [30.4, 43.9], [43.9, 56.6], [56.6, 84.3]];
const CASE = "F020", ANON = "patient", ROOT = path.join(import.meta.dirname, "..");
const DIR = path.join(ROOT, "data/ToothFairy4", CASE), TTL = path.join(ROOT, "data/ttl_report", `${CASE}.ttl`);
const SLICES = [205, 281];  // sagittal slices shown: from the midline to the one through implant 25 (centroid i = 281.1)
const WINDOW = [-600, 2600];  // CBCT grey levels, HU
const CROP = { x: 20, y: 0, w: 300, h: 180 };  // of the slices: the jaws, without the spine and the chin's lower border
const NARRATION = [  // seconds; matches the scene times in pipeline_video.html
  [4.8, 11.6, "One patient, three kinds of source: a CBCT scan, its segmentation mask, and two independent radiology reports."],
  [15.6, 21.8, "Each source describes part of the same mouth. The mask locates an implant in the upper left jaw, and measures it."],
  [22.0, 30.6, "Both reports name it: an implant in position 25, with its prosthetic reconstruction. FDI tooth numbers are the shared key."],
  [32.0, 37.6, "The ontology supplies a shared vocabulary, reused for every case."],
  [37.8, 43.8, "This patient's facts become individuals and links in a graph of their own."],
  [44.6, 50.8, "The merge joins mask and report findings into one Turtle file per patient, and keeps every source as provenance."],
  [51.0, 56.8, "It names the mask and report files it came from, but contains neither the scan nor the mask."],
  [57.6, 63.6, "The imaging stays in its own files, rendered here in 3D."],
  [64.8, 70.8, "The case viewer reads the graph, and places each structure where the mask found it."],
  [73.2, 80.2, "Selecting implant 25 shows the slot it replaces, its crown, and the three sources behind it."],
];
const [cbctClip, viewerClip, out] = process.argv.slice(2);
if (!out) throw new Error("usage: node pipeline_video.mjs CBCT.mp4 VIEWER.mp4 OUT");

function nifti(file) {  // a gzipped little-endian NIfTI-1 volume: its size and a voxel reader
  const b = zlib.gunzipSync(fs.readFileSync(file));
  if (b.readInt32LE(0) !== 348) throw new Error(`${file}: not a little-endian NIfTI-1 file`);
  const [nx, ny, nz] = [1, 2, 3].map((d) => b.readInt16LE(40 + 2 * d));
  const [size, read] = { 2: [1, "readUInt8"], 4: [2, "readInt16LE"], 512: [2, "readUInt16LE"], 16: [4, "readFloatLE"],
    64: [8, "readDoubleLE"] }[b.readInt16LE(70)] ?? [];
  if (!read) throw new Error(`${file}: unsupported datatype ${b.readInt16LE(70)}`);
  const offset = b.readFloatLE(108), slope = b.readFloatLE(112) || 1, inter = b.readFloatLE(116) || 0;
  return { nx, ny, nz, at: (i, j, k) => b[read](offset + size * (i + nx * (j + ny * k))) * slope + inter };
}
// a sagittal slice, cropped, row-major, anterior on the left and superior up
const sagittal = (v, i, f) => {
  const a = new Uint8Array(CROP.w * CROP.h);
  for (let y = 0; y < CROP.h; y++) for (let x = 0; x < CROP.w; x++) a[y * CROP.w + x] = f(v.at(i, ...toVoxel(v, x, y)));
  return Buffer.from(a).toString("base64");
};
const toVoxel = (v, x, y) => [v.ny - 1 - CROP.x - x, v.nz - 1 - CROP.y - y];  // slice pixel -> voxel (j, k), and back:
const toView = (j, k) => [volume.ny - 1 - CROP.x - j, volume.nz - 1 - CROP.y - k];

const ttl = fs.readFileSync(TTL, "utf8");
const block = (subject) => ttl.match(new RegExp(`(?:^|\\n)(${subject} a [^]*?)(?=\\n\\n|\\n?$)`))?.[1]
  ?? (() => { throw new Error(`${subject} not in ${TTL}`); })();
const value = (b, p) => b.match(new RegExp(`:${p} "?([^";\\n]+?)"? *[;.]? *$`, "m"))[1];  // a one-line value
const comments = (b) => [...(b.match(/rdfs:comment ([^]*?) ;\n/)?.[1] ?? "").matchAll(/"([^"]*)"/g)].map((m) => m[1]);
const implant = block("case:implant2"), crown = block("case:crown3"), absence = block("case:reportToothAbsence3");
const metadata = block("case:metadata");

const volume = nifti(`${DIR}/cbct/volume.nii.gz`), mask = nifti(`${DIR}/mask/mask.nii.gz`);
const grey = (v) => Math.max(0, Math.min(255, Math.round(((v - WINDOW[0]) / (WINDOW[1] - WINDOW[0])) * 255)));
const slices = [];
for (let i = SLICES[0]; i <= SLICES[1]; i++) slices.push({ grey: sagittal(volume, i, grey), mask: sagittal(mask, i, (l) => l) });
const box = (b) => { const [, j0, k0, , j1, k1] = value(b, "boundingBox").split(" ").map(Number); return [...toView(j1, k1), ...toView(j0, k0)]; };
const at = (b) => { const [, j, k] = value(b, "centroid").split(" ").map(Number); return toView(j, k); };

// the reports, numbered as in the graph; the sentences behind implant 25, its crown and the absence of tooth 25
const reports = [1, 2].map((n) => {
  const file = value(block(`case:report${n}`), "filename");
  return { file: path.relative(CASE, file), text: fs.readFileSync(path.join(ROOT, "data/ToothFairy4", file), "utf8") };
});
const quotes = [...new Set([implant, crown, absence].flatMap(comments))].map((text) => {
  const report = reports.findIndex((r) => r.text.includes(text));
  if (report < 0) throw new Error(`no report has the sentence: ${text}`);
  return { text, report, at: reports[report].text.indexOf(text) };
}).sort((a, b) => a.report - b.report || a.at - b.at);
const quoted = (b) => comments(b).map((c) => quotes.findIndex((q) => q.text === c));

const turtle = [...ttl.split("\n").filter((l) => /^@prefix (:|case:|rdfs:) /.test(l)), "", implant, "", block("case:mask")]
  .join("\n").replaceAll(CASE, ANON);
const DATA = {
  w: CROP.w, h: CROP.h, i0: SLICES[0], slices, implantBox: box(implant), crownBox: box(crown), implantAt: at(implant),
  crownAt: at(crown), implant: { volume: value(implant, "volume"), centroid: value(implant, "centroid") },
  metadata: { spacing: value(metadata, "spacing"), orientationName: value(metadata, "orientationName") },
  reports, quotes, factQuotes: { implant: quoted(implant), crown: quoted(crown), absence: quoted(absence) }, turtle,
};

// the clips as numbered frames, served to the page
const work = fs.mkdtempSync(path.join(os.tmpdir(), "pipeline-video-"));
for (const [name, clip] of [["cbct", cbctClip], ["viewer", viewerClip]]) {
  fs.mkdirSync(path.join(work, name));
  execFileSync("ffmpeg", ["-loglevel", "error", "-i", clip, "-q:v", "2", path.join(work, name, "%04d.jpg")]);
}
DATA.viewerFrames = fs.readdirSync(path.join(work, "viewer")).length;
DATA.cbctFrames = fs.readdirSync(path.join(work, "cbct")).length;

const srt = (s) => new Date(s * 1000).toISOString().slice(11, 23).replace(".", ",");
CLIPS.forEach(([from, to], k) => fs.writeFileSync(`${out}-${k + 1}.srt`, NARRATION.filter(([a]) => a >= from && a < to)
  .map(([a, b, text], i) => `${i + 1}\n${srt(a - from)} --> ${srt(Math.min(b, to) - from)}\n${text}\n`).join("\n")));

const npx = path.join(os.homedir(), ".npm/_npx");  // playwright-core: $PLAYWRIGHT_CORE, else npx's cache, else node_modules
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE
  ?? fs.readdirSync(npx).map((d) => path.join(npx, d, "node_modules/playwright-core")).find(fs.existsSync) ?? "playwright-core");
const browser = await chromium.launch({ executablePath: "/usr/bin/google-chrome",
  args: ["--use-angle=vulkan", "--enable-features=Vulkan", "--ignore-gpu-blocklist", "--enable-gpu"] });
try {
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: SCALE });
  page.on("pageerror", (e) => { throw e; });
  await page.route("http://video.local/**", (route) => {
    const p = new URL(route.request().url()).pathname;
    route.fulfill({ path: p === "/" ? path.join(import.meta.dirname, "pipeline_video.html") : path.join(work, path.normalize(p)) });
  });
  await page.goto("http://video.local/");
  await page.evaluate((d) => window.init(d), DATA);
  await page.evaluate(() => document.fonts.ready);

  if (process.env.STILLS) {
    for (const t of process.env.STILLS.split(",").map(Number)) {
      await page.evaluate((t) => window.render(t), t);
      await page.screenshot({ path: `${out}-${t}.png` });
    }
  } else for (const [k, [from, to]] of CLIPS.entries()) {
    if (process.env.CLIPS && !process.env.CLIPS.split(",").includes(String(k + 1))) continue;
    const ff = spawn("ffmpeg", ["-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", String(FPS), "-i", "-",
      "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", `${out}-${k + 1}.mp4`],
      { stdio: ["pipe", "inherit", "inherit"] });
    const write = async (png) => { if (!ff.stdin.write(png)) await once(ff.stdin, "drain"); };
    let png;
    for (let f = 0; f <= Math.round((to - from) * FPS); f++) {
      await page.evaluate(([t, a, b]) => window.render(t, a, b), [from + f / FPS, from, to]);
      await write(png = await page.screenshot());
    }
    for (let f = 0; f < HOLD * FPS; f++) await write(png);
    ff.stdin.end();
    const [code] = await once(ff, "exit");
    if (code) throw new Error(`ffmpeg exited with ${code}`);
  }
} finally {
  await browser.close();
  fs.rmSync(work, { recursive: true });
}
