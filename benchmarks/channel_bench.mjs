// Throughput of bridge.send(): old UDP + atomic state-file write per event vs
// new persistent loopback TCP.  Run one variant per invocation:
//   node benchmarks/channel_bench.mjs --root ../_baseline/dsh-co-pet --events 300
//   node benchmarks/channel_bench.mjs --root . --events 300
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { pathToFileURL } from "node:url";

const args = Object.fromEntries(
  process.argv.slice(2).reduce((pairs, value, index, all) => {
    if (value.startsWith("--")) pairs.push([value.slice(2), all[index + 1]]);
    return pairs;
  }, []),
);
const root = path.resolve(args.root ?? ".");
const events = Number(args.events ?? 300);
const runs = Number(args.runs ?? 5);
const modulePath = path.join(root, "plugin", "channel.js");
const { PetChannel } = await import(pathToFileURL(modulePath).href);
const work = path.resolve("benchmarks", ".tmp", `channel_${path.basename(root)}_${process.pid}`);
fs.rmSync(work, { recursive: true, force: true });
fs.mkdirSync(work, { recursive: true });

function median(values) {
  const ordered = [...values].sort((a, b) => a - b);
  return ordered[Math.floor((ordered.length - 1) / 2)];
}

async function runTcpOnce(index) {
  let received = 0;
  const server = net.createServer((socket) => {
    socket.setEncoding("utf8");
    let pending = "";
    socket.on("data", (chunk) => {
      pending += chunk;
      let newline = pending.indexOf("\n");
      while (newline >= 0) {
        received += 1;
        pending = pending.slice(newline + 1);
        newline = pending.indexOf("\n");
      }
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const port = server.address().port;
  let connectedResolve;
  const connected = new Promise((resolve) => { connectedResolve = resolve; });
  const channel = new PetChannel({
    port,
    reconnectMs: 10,
    onConnect: () => connectedResolve(),
    logger: { debug() {}, warn() {}, info() {} },
  });
  channel.start();
  await connected;
  // Warm the socket path with a couple of frames before timing.
  for (let i = 0; i < 5; i += 1) channel.send("PreToolUse", `warmup-${index}-${i}`);
  while (received < 5) await new Promise((resolve) => setTimeout(resolve, 1));
  const start = performance.now();
  for (let i = 0; i < events; i += 1) channel.send("PreToolUse", `event-${index}-${i}`);
  const deadline = performance.now() + 5000;
  while (received < events + 5 && performance.now() < deadline) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  const elapsed = performance.now() - start;
  channel.close();
  await new Promise((resolve) => server.close(resolve));
  if (received < events + 5) throw new Error(`receiver got ${received}, expected ${events + 5}`);
  return elapsed;
}

function runOldOnce(index) {
  const channel = new PetChannel({
    port: 47980 + (index % 10),
    stateFile: path.join(work, `state_${index}.json`),
    logger: { debug() {}, warn() {}, info() {} },
  });
  const start = performance.now();
  for (let i = 0; i < events; i += 1) channel.send("PreToolUse", `event-${index}-${i}`);
  const elapsed = performance.now() - start;
  channel.close();
  return elapsed;
}

const manifest = JSON.parse(fs.readFileSync(path.join(root, "plugin", "package.json"), "utf8"));
const isOld = manifest.version.startsWith("0.2.");
const samplesMs = [];
for (let index = 0; index < runs; index += 1) {
  samplesMs.push(isOld ? runOldOnce(index) : await runTcpOnce(index));
}
const medianMs = median(samplesMs);
const result = {
  variant: isOld ? "old_udp_statefile" : "new_tcp",
  events,
  runs,
  samples_ms: samplesMs.map((value) => Number(value.toFixed(3))),
  median_total_ms: Number(medianMs.toFixed(3)),
  events_per_second: Math.round(events / (medianMs / 1000)),
  us_per_event: Number(((medianMs * 1000) / events).toFixed(2)),
};
fs.rmSync(work, { recursive: true, force: true });
console.log(JSON.stringify(result));
