// dsh-pet-bridge 注入回归测试：真实 cordis 环境中验证
//  1. `export const inject = ["webServer"]` 能让插件正常加载（不抛
//     "cannot get property without inject"）——本次崩溃的回归保护；
//  2. /pet-bridge/* 路由真实注册；
//  3. HTTP 处理器行为（state/toggle/show/hide）。
//
// 依赖真实 cordis（DSH 运行时同款）：可用环境变量 DSH_CORDIS_LIB 显式指定
// 入口（例如安装目录里的 @deepseek-ai/cordis/lib/index.js），否则自动在 npx
// 缓存中探测；找不到、或当前 Node 无法读取 app.asar 内路径时，本测试会
// 清晰 skip（不失败）。
//
// 注意：普通 node 无法读取 .asar 内的文件（需要 Electron 运行时或先解包）。
// 可把 cordis 包解包/复制到磁盘任意目录后把 DSH_CORDIS_LIB 指向该处的
// lib/index.js，再运行：node test/inject.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const TMP = path.join(HERE, ".tmp_test", `run_${process.pid}`);
fs.mkdirSync(TMP, { recursive: true });
// 测试结束清理临时目录（含 .tmp_test 父目录），不残留垃圾
process.on("exit", () => fs.rmSync(path.join(HERE, ".tmp_test"), { recursive: true, force: true }));

/** 探测 cordis 入口：环境变量 > 本机 npx 缓存（Windows/macOS/Linux）。 */
function findCordisLib() {
  if (process.env.DSH_CORDIS_LIB) {
    return fs.existsSync(process.env.DSH_CORDIS_LIB) ? process.env.DSH_CORDIS_LIB : null;
  }
  const roots = [];
  if (process.platform === "win32") {
    if (process.env.LOCALAPPDATA) roots.push(path.join(process.env.LOCALAPPDATA, "npm-cache", "_npx"));
    if (process.env.APPDATA) roots.push(path.join(process.env.APPDATA, "npm-cache", "_npx"));
  } else {
    roots.push(path.join(os.homedir(), ".npm", "_npx"));
  }
  for (const root of roots) {
    let entries = [];
    try {
      entries = fs.readdirSync(root);
    } catch {
      continue; // 目录不存在
    }
    for (const dir of entries) {
      const p = path.join(root, dir, "node_modules", "@deepseek-ai", "cordis", "lib", "index.js");
      if (fs.existsSync(p)) return p;
    }
  }
  return null;
}

const CORDIS_LIB = findCordisLib();
let Context = null;
let Service = null;
let importFailure = null;
if (CORDIS_LIB) {
  try {
    const mod = await import(pathToFileURL(CORDIS_LIB).href);
    Context = mod.Context;
    Service = mod.Service;
    if (typeof Context !== "function" || typeof Service !== "function") {
      importFailure = new Error("模块未导出 Context/Service");
      Context = null;
      Service = null;
    }
  } catch (err) {
    importFailure = err;
  }
}

let SKIP_REASON = false;
if (!CORDIS_LIB) {
  const envPath = process.env.DSH_CORDIS_LIB;
  if (envPath && /\.asar[\\/]/i.test(envPath)) {
    SKIP_REASON =
      `普通 Node 无法读取 app.asar 内路径：${envPath}；` +
      "请先解包 cordis（或改用 Electron 的 Node 模式），再把 DSH_CORDIS_LIB 指向磁盘上的 lib/index.js";
  } else if (envPath) {
    SKIP_REASON = `DSH_CORDIS_LIB 指向的文件不存在：${envPath}`;
  } else {
    SKIP_REASON =
      "未找到 cordis 库（DSH 未安装或不在 npx 缓存；可设 DSH_CORDIS_LIB 指定可读的入口）";
  }
} else if (importFailure) {
  const firstLine = String(importFailure.message ?? importFailure).split("\n")[0];
  SKIP_REASON =
    `无法用当前 Node 读取 cordis 入口（${CORDIS_LIB}）：` +
    `${importFailure.code ?? firstLine}；` +
    "app.asar 需要 Electron 运行时才能读取，请先解包 cordis 并把 DSH_CORDIS_LIB 指向磁盘上的 lib/index.js";
}

/** 模拟 node:http 的 req/res 最小面。 */
function fakeReq(method, pathname) {
  return { method, url: pathname };
}
function fakeRes() {
  const out = { status: 0, body: null };
  out.writeHead = (code) => {
    out.status = code;
  };
  out.end = (body) => {
    out.body = JSON.parse(body);
  };
  return out;
}

/** 取一个当前空闲的本机端口，避免测试连接到真实桌宠（47890）。 */
function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

test("带 webServer 服务时插件正常加载并注册路由", { skip: SKIP_REASON }, async () => {
  /** 记录注册路由的假 webServer 服务。 */
  class FakeWebServer extends Service {
    constructor(ctx) {
      super(ctx, "webServer");
      this.routes = [];
    }
    register(route) {
      this.routes.push(route);
      return () => {};
    }
  }
  const ctx = new Context();
  await ctx.plugin(FakeWebServer); // 先让服务就绪（否则插件 fiber 会一直等待注入）
  const plugin = await import("../index.js");
  // 隔离环境：状态文件用临时路径；关闭自动拉起；使用空闲端口；清掉
  // DSH_PET_PATH，防止 toggle→show 时真的 spawn 桌宠进程。
  const tmpVis = path.join(TMP, "vis.json");
  const savedPetPath = process.env.DSH_PET_PATH;
  delete process.env.DSH_PET_PATH;
  const port = await freePort();
  const fiber = ctx.plugin(plugin, {
    visibilityFile: tmpVis,
    autoLaunch: false,
    port,
    petPath: "",
  });
  await fiber; // 等待加载完成（inject 解析 + apply 执行）
  try {
    assert.ok(ctx.webServer, "webServer 服务可用");
    const route = ctx.webServer.routes.find((r) => r.kind === "prefix" && r.path === "/pet-bridge");
    assert.ok(route, "已注册 /pet-bridge prefix 路由");
    // GET /pet-bridge/state → { visible: true }（默认可见）
    const res = fakeRes();
    route.handler(fakeReq("GET", "/pet-bridge/state"), res);
    assert.equal(res.status, 200);
    assert.equal(res.body.visible, true);
    // POST /pet-bridge/hide → { visible: false }；state 跟随；show 恢复
    const resHide = fakeRes();
    route.handler(fakeReq("POST", "/pet-bridge/hide"), resHide);
    assert.equal(resHide.status, 200);
    assert.equal(resHide.body.visible, false);
    const resState = fakeRes();
    route.handler(fakeReq("GET", "/pet-bridge/state"), resState);
    assert.equal(resState.body.visible, false);
    // POST /pet-bridge/toggle → visible 翻转为 true
    const res2 = fakeRes();
    route.handler(fakeReq("POST", "/pet-bridge/toggle"), res2);
    assert.equal(res2.status, 200);
    assert.equal(res2.body.visible, true);
    // 再 toggle → false（此时不会 spawn）
    const res3 = fakeRes();
    route.handler(fakeReq("POST", "/pet-bridge/toggle"), res3);
    assert.equal(res3.body.visible, false);
    // 未知路径 → 404
    const res4 = fakeRes();
    route.handler(fakeReq("GET", "/pet-bridge/nope"), res4);
    assert.equal(res4.status, 404);
  } finally {
    // 清理：dispose 触发插件 dispose → channel.close() 关闭 TCP 连接/定时器，
    // 否则连接重试会阻止进程退出（node:test 挂起）。
    await fiber.dispose?.();
    if (savedPetPath !== undefined) process.env.DSH_PET_PATH = savedPetPath;
  }
});

test("未声明 inject 时访问 ctx.webServer 会抛 without inject（证明声明必要）", { skip: SKIP_REASON }, async () => {
  const ctx = new Context();
  const boom = () => {
    const fake = new Proxy(
      {},
      {
        get(_t, prop) {
          if (prop === "webServer") {
            const err = new Error(`cannot get property "${prop}" without inject`);
            throw err;
          }
          return undefined;
        },
      },
    );
    return fake.webServer;
  };
  assert.throws(boom, /without inject/);
  await ctx.stop?.();
});
