// Render every cursor of every pack:
//   node render.mjs <chromium> <mesh-dir> <three-dir> <out-dir>
// Needs puppeteer-core. <three-dir> is the npm "three" package.
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import puppeteer from "puppeteer-core";

const [chromium, meshes, three, out] = process.argv.slice(2);
const here = path.dirname(new URL(import.meta.url).pathname);
const page = `<script type="importmap">{"imports":{"three":"/three/build/three.module.js"}}</script><script type="module" src="/scene.js"></script>`;
const server = http.createServer((req, res) => {
  const [, top, ...rest] = req.url.split("/");
  if (!top) return res.setHeader("content-type", "text/html").end(page);
  const file = { mesh: path.join(meshes, ...rest), three: path.join(three, ...rest), "scene.js": path.join(here, "scene.js") }[top];
  if (!file || !fs.existsSync(file)) return res.writeHead(404).end();
  res.setHeader("content-type", file.endsWith(".js") ? "text/javascript" : "application/octet-stream");
  res.end(fs.readFileSync(file));
}).listen(0);
await new Promise((r) => server.once("listening", r));

// The floating cursors in the hero, and how each one is turned.
const HERO = {
  default: [-0.38, 0.52, 0.05], pointer: [-0.3, -0.5, 0.22], wait: [0.35, 0.55, 0.38],
  "not-allowed": [0.45, -0.65, 0], fleur: [-0.55, 0.45, 0.3], pencil: [0.4, 0.5, 0],
};
const browser = await puppeteer.launch({
  executablePath: chromium, headless: "shell", protocolTimeout: 600000,
  args: ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
});
const tab = await browser.newPage();
tab.on("pageerror", (e) => { throw e; });
await tab.goto(`http://localhost:${server.address().port}/`);
await tab.waitForFunction("window.packIds", { timeout: 60000 });
fs.mkdirSync(out, { recursive: true });
const { packs, roles } = await tab.evaluate(() => ({ packs: packIds, roles: Object.keys(cursorIndex) }));
const shoot = async (name, ...args) => {
  const url = await tab.evaluate((...a) => renderCursor(...a), ...args);
  fs.writeFileSync(path.join(out, `${name}.png`), Buffer.from(url.split(",")[1], "base64"));
};
for (const pack of packs) {
  for (const role of roles) await shoot(`${pack}-${role}`, pack, role, 672, null);
  for (const [role, pose] of Object.entries(HERO)) await shoot(`${pack}-hero-${role}`, pack, role, role === "default" ? 2000 : 1200, pose);
}
await browser.close();
server.close();
