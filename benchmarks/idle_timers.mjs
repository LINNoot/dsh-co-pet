// Count idle recurring timers installed by the real plugin apply().  The old
// version had ticker + agents poll + heartbeat + command poll; the new version
// keeps only one 60 s defensive ticker.  setInterval is stubbed so this finishes
// immediately and never touches the user's profile.
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { pathToFileURL } from "node:url";

const args = Object.fromEntries(
  process.argv.slice(2).reduce((pairs, value, index, all) => {
    if (value.startsWith("--")) pairs.push([value.slice(2), all[index + 1]]);
    return pairs;
  }, []),
);
const root = path.resolve(args.root ?? ".");
const intervals = [];
const originalSetInterval = globalThis.setInterval;
const originalClearInterval = globalThis.clearInterval;
globalThis.setInterval = (_fn, ms) => {
  intervals.push(Number(ms));
  return { unref() {}, ref() {} };
};
globalThis.clearInterval = () => {};

const disposers = [];
const ctx = {
  logger: { debug() {}, info() {}, warn() {} },
  webServer: { register() { return () => {}; } },
  on() { return () => {}; },
  get() { return null; },
  effect(fn) {
    const dispose = fn();
    if (typeof dispose === "function") disposers.push(dispose);
    return dispose;
  },
};

let server;
let port;
const manifest = JSON.parse(fs.readFileSync(path.join(root, "plugin", "package.json"), "utf8"));
if (manifest.version.startsWith("0.3.")) {
  server = net.createServer((socket) => { socket.resume(); });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  port = server.address().port;
} else {
  port = 47990;
}
const work = path.resolve("benchmarks", ".tmp", `idle_${path.basename(root)}_${process.pid}`);
fs.rmSync(work, { recursive: true, force: true });
fs.mkdirSync(work, { recursive: true });
const plugin = await import(pathToFileURL(path.join(root, "plugin", "index.js")).href);
try {
  await plugin.apply(ctx, {
    port,
    autoLaunch: false,
    petPath: "",
    visibilityFile: path.join(work, "visibility.json"),
    debugStateFile: path.join(work, "debug.json"),
  });
  await new Promise((resolve) => setTimeout(resolve, 80));
} finally {
  for (const dispose of disposers.reverse()) {
    try { await dispose(); } catch {}
  }
  globalThis.setInterval = originalSetInterval;
  globalThis.clearInterval = originalClearInterval;
  if (server) await new Promise((resolve) => server.close(resolve));
  fs.rmSync(work, { recursive: true, force: true });
}

const rates = intervals.map((ms) => 1000 / ms);
console.log(JSON.stringify({
  root,
  intervals_ms: intervals,
  callbacks_per_second: Number(rates.reduce((sum, value) => sum + value, 0).toFixed(4)),
}));
