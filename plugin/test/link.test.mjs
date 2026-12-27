// dsh-pet-bridge TCP 通道单测：node test/link.test.mjs
// 用真实本地 TCP server 验证：换行分帧、反向命令、离线旧事件/quit 不回放、
// 重连只信 onConnect 当前快照、断线自动重连、close 清理、回压有界。
import test from "node:test";
import assert from "node:assert/strict";
import net from "node:net";
import { PetChannel, PetLink } from "../channel.js";

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitFor(predicate, { timeout = 3000, interval = 10, label = "条件" } = {}) {
  const deadline = Date.now() + timeout;
  for (;;) {
    if (predicate()) return;
    if (Date.now() > deadline) throw new Error(`等待超时: ${label}`);
    await delay(interval);
  }
}

function makeLogger() {
  const logs = { debug: [], warn: [] };
  return {
    logs,
    debug: (msg) => logs.debug.push(msg),
    warn: (msg) => logs.warn.push(msg),
    info: () => {},
    error: (msg) => logs.warn.push(msg),
  };
}

/** 启动一个真实的本机 TCP 服务端（等价于桌宠进程），收集换行分帧的消息。 */
async function startServer(t, { onConnection } = {}) {
  const state = {
    port: 0,
    connections: 0,
    raw: "",
    messages: [],
    sockets: new Set(),
    server: null,
  };
  let buffer = "";
  state.send = (text) => {
    for (const socket of state.sockets) {
      if (!socket.destroyed) socket.write(text);
    }
  };
  state.close = () =>
    new Promise((resolve) => {
      for (const socket of state.sockets) socket.destroy();
      state.sockets.clear();
      try {
        state.server.close(() => resolve());
      } catch {
        resolve();
      }
    });
  state.server = net.createServer((socket) => {
    state.connections += 1;
    state.sockets.add(socket);
    socket.setEncoding("utf8");
    socket.on("data", (chunk) => {
      state.raw += chunk;
      buffer += chunk;
      let nl;
      while ((nl = buffer.indexOf("\n")) !== -1) {
        const line = buffer.slice(0, nl);
        buffer = buffer.slice(nl + 1);
        if (!line.trim()) continue;
        try {
          state.messages.push(JSON.parse(line));
        } catch {
          state.badLines = (state.badLines ?? 0) + 1;
        }
      }
    });
    socket.on("close", () => state.sockets.delete(socket));
    socket.on("error", () => {});
    onConnection?.(socket, state);
  });
  await new Promise((resolve, reject) => {
    state.server.once("error", reject);
    state.server.listen(0, "127.0.0.1", resolve);
  });
  state.port = state.server.address().port;
  t.after(async () => {
    await state.close();
  });
  return state;
}

test("PetLink 是 PetChannel 的别名；构造不自动连接，start 后按协议分帧发送", async (t) => {
  assert.equal(PetLink, PetChannel);
  const logger = makeLogger();
  const srv = await startServer(t);
  const channel = new PetChannel({ port: srv.port, logger });
  t.after(() => channel.close());

  await delay(320); // 超过一次重连间隔，确认不会自动连接
  assert.equal(srv.connections, 0, "构造函数不得自动连接");

  channel.start();
  await waitFor(() => srv.connections === 1, { label: "首次连接" });

  channel.send("UserPromptSubmit", "帮我重构模块");
  channel.send("action", "正在思考");
  channel.send("action", "工具出错：x", "error", "action");
  channel.send("action", "全部完成", "ok", "summary");
  channel.send("PreToolUse", "调用工具 edit", "warn");

  await waitFor(() => srv.messages.length >= 5, { label: "5 条消息" });
  assert.ok(srv.raw.endsWith("\n"), "每帧必须以换行结尾");
  assert.equal(srv.badLines, undefined, "所有帧都应是合法 JSON");
  assert.deepEqual(srv.messages.slice(0, 5), [
    { v: 2, src: "dsh-pet-bridge", event: "UserPromptSubmit", detail: "帮我重构模块" },
    { v: 2, src: "dsh-pet-bridge", event: "action", detail: "正在思考", kind: "action" },
    {
      v: 2,
      src: "dsh-pet-bridge",
      event: "action",
      detail: "工具出错：x",
      status: "error",
      kind: "action",
    },
    { v: 2, src: "dsh-pet-bridge", event: "action", detail: "全部完成", kind: "summary" },
    { v: 2, src: "dsh-pet-bridge", event: "PreToolUse", detail: "调用工具 edit", status: "warn" },
  ]);
});

test("未连接时的事件/旧 quit 不回放；连接后只建立当前状态快照", async (t) => {
  const srv = await startServer(t);
  let channel;
  channel = new PetChannel({
    port: srv.port,
    logger: makeLogger(),
    onConnect: () => {
      // 模拟 index.js：连接时发送当前状态快照（直接写入 socket）。
      channel.send("SessionStart", "DSH 已启动");
      channel.send("AgentStart", "任务进行中");
    },
  });
  t.after(() => channel.close());

  // 未连接时：普通事件和 quit 都不进入离线队列。
  assert.equal(channel.send("UserPromptSubmit", "旧任务"), false);
  assert.equal(channel.send("PreToolUse", "旧工具"), false);
  assert.equal(channel.send("pet/quit", ""), false);
  assert.equal(channel.queue.length, 0, "离线发送不得占用待发队列");
  channel.start();

  await waitFor(() => srv.messages.length >= 2, { label: "当前状态快照" });
  await delay(30);
  assert.deepEqual(
    srv.messages.map((m) => m.event),
    ["SessionStart", "AgentStart"],
    "新连接只收到 onConnect 当前快照，不能重放旧事件/旧 pet/quit",
  );
});

test("断线期间事件不回放：重连只由 onConnect 重新同步当前状态", async (t) => {
  const srv = await startServer(t);
  let connections = 0;
  let channel;
  channel = new PetChannel({
    port: srv.port,
    logger: makeLogger(),
    reconnectMs: 20,
    onConnect: () => {
      channel.send("SessionStart", `同步-${connections + 1}`);
    },
  });
  t.after(() => channel.close());
  channel.start();
  await waitFor(() => srv.messages.length >= 1, { label: "首次快照" });
  connections = 1;
  channel.send("PreToolUse", "旧连接事件");
  await waitFor(() => srv.messages.some((m) => m.detail === "旧连接事件"), { label: "旧连接事件送达" });
  // 服务端主动断开当前连接，模拟桌宠退出/重启。
  for (const socket of srv.sockets) socket.destroy();
  await waitFor(() => channel.connected === false, { label: "连接断开" });
  // 断线窗口内产生的事件（包括 quit）不能被下个连接回放。
  assert.equal(channel.send("done", "断线期间旧完成"), false);
  assert.equal(channel.send("pet/quit", ""), false);
  await waitFor(() => srv.connections >= 2, { label: "自动重连" });
  await waitFor(
    () => srv.messages.filter((m) => m.event === "SessionStart").length >= 2,
    { label: "第二次快照" },
  );
  await delay(50);
  assert.equal(srv.messages.at(-1).detail, "同步-2", "第二次连接由 onConnect 快照收尾");
  assert.ok(
    !srv.messages.some((m) => m.detail === "断线期间旧完成"),
    "断线期间的旧 done 不得回放",
  );
  assert.ok(!srv.messages.some((m) => m.event === "pet/quit"), "旧 quit 不得回放");
});

test("反向命令：合法帧回调 onCommand；忽略错误 src、无效 JSON、版本不符与超长行", async (t) => {
  const srv = await startServer(t);
  const commands = [];
  const channel = new PetChannel({
    port: srv.port,
    logger: makeLogger(),
    onCommand: (frame) => commands.push(frame),
  });
  t.after(() => channel.close());

  channel.start();
  await waitFor(() => srv.connections === 1, { label: "连接" });

  const good = (ts) =>
    `${JSON.stringify({ v: 2, src: "dsh-pet-bridge", command: "interrupt", ts })}\n`;

  srv.send(good(1700000000000));
  srv.send(`${JSON.stringify({ v: 2, src: "someone-else", command: "interrupt", ts: 1 })}\n`);
  srv.send("not json at all\n");
  srv.send(`${JSON.stringify({ v: 1, src: "dsh-pet-bridge", command: "interrupt", ts: 2 })}\n`);
  srv.send(`${JSON.stringify({ v: 2, src: "dsh-pet-bridge", command: 42, ts: 3 })}\n`);
  // 字段正确但整行超过 64 KiB：必须按长度上限丢弃（不得触发 interrupt）
  srv.send(
    `${JSON.stringify({
      v: 2,
      src: "dsh-pet-bridge",
      command: "interrupt",
      ts: 4,
      pad: "x".repeat(70 * 1024),
    })}\n`,
  );
  srv.send(good(1700000001000));
  // 半帧分两次到达：必须按行缓冲，拼完整后才回调
  const split = good(1700000002000);
  srv.send(split.slice(0, 12));
  await delay(20);
  srv.send(split.slice(12));

  await waitFor(() => commands.length >= 3, { label: "3 条合法命令" });
  await delay(80);
  assert.equal(commands.length, 3, "无效帧/超长行不得触发回调");
  assert.deepEqual(
    commands.map((c) => c.command),
    ["interrupt", "interrupt", "interrupt"],
  );
  assert.deepEqual(
    commands.map((c) => c.ts),
    [1700000000000, 1700000001000, 1700000002000],
  );
});

test("断线后自动重连：每次连接都调用 onConnect，重连后消息继续送达", async (t) => {
  let onConnectionCalls = 0;
  const srv = await startServer(t, {
    onConnection: (socket, state) => {
      onConnectionCalls += 1;
      if (onConnectionCalls === 1) {
        // 首个连接：收到第一条消息后由服务端主动断开，模拟桌宠进程重启。
        const timer = setInterval(() => {
          if (state.messages.length >= 1) {
            clearInterval(timer);
            socket.destroy();
          }
        }, 10);
        timer.unref?.();
      }
    },
  });
  let onConnectCalls = 0;
  const channel = new PetChannel({
    port: srv.port,
    logger: makeLogger(),
    onConnect: () => {
      onConnectCalls += 1;
    },
  });
  t.after(() => channel.close());

  channel.start();
  await waitFor(() => srv.connections === 1, { label: "首次连接" });
  assert.equal(onConnectCalls, 1);

  channel.send("UserPromptSubmit", "第一条");
  await waitFor(() => srv.messages.length >= 1, { label: "首条消息" });

  await waitFor(() => srv.connections >= 2, { timeout: 4000, label: "重连" });
  await waitFor(() => onConnectCalls >= 2, { label: "重连触发 onConnect" });

  channel.send("PreToolUse", "重连后的消息");
  await waitFor(
    () => srv.messages.some((m) => m.detail === "重连后的消息"),
    { label: "重连后消息送达" },
  );
});

test("close() 后不再重连、销毁 socket、清空队列；close 幂等", async (t) => {
  const srv = await startServer(t);
  const channel = new PetChannel({ port: srv.port, logger: makeLogger() });
  channel.start();
  await waitFor(() => srv.connections === 1, { label: "连接" });

  channel.close();
  await delay(700);
  assert.equal(srv.connections, 1, "close 后不得重连或新建连接");
  assert.equal(channel.closed, true);
  assert.equal(channel.connected, false);
  assert.equal(channel.socket, null);

  channel.send("UserPromptSubmit", "关闭后不应发送");
  await delay(50);
  assert.ok(!srv.messages.some((m) => m.detail === "关闭后不应发送"));
  assert.equal(channel.queue.length, 0);
  channel.close(); // 幂等
});

test("写缓冲回压时有界：blocked 期间排队，drain 后继续 flush", async (t) => {
  const srv = await startServer(t);
  const channel = new PetChannel({ port: srv.port, logger: makeLogger() });
  t.after(() => channel.close());
  channel.start();
  await waitFor(() => srv.connections === 1, { label: "连接" });

  const socket = channel.socket;
  const originalWrite = socket.write.bind(socket);
  let blockedWrites = 0;
  socket.write = () => {
    blockedWrites += 1;
    return false; // 模拟内核写缓冲已满
  };
  channel.send("action", "触发回压");
  await delay(20);
  assert.equal(channel.blocked, true, "write 返回 false 后进入回压状态");

  for (let i = 0; i < 200; i += 1) channel.send("action", `q${i}`);
  assert.equal(channel.queue.length, 128, "回压期间队列同样有界（丢最旧）");

  // 恢复真实写入并模拟 drain：队列应按序 flush 到服务端。
  socket.write = originalWrite;
  socket.emit("drain");
  await waitFor(() => srv.messages.some((m) => m.detail === "q199"), { label: "drain 后 flush" });
  assert.ok(blockedWrites >= 1);
  assert.ok(srv.messages.some((m) => m.detail === "q72"), "保留的是最新 128 条");
  assert.ok(!srv.messages.some((m) => m.detail === "q0"), "最旧消息已被丢弃");
  assert.equal(channel.blocked, false);
});
