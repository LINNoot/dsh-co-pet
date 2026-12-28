// dsh-pet-bridge — DeepSeek Harness 桌宠桥接插件（DSH 0.4.x）。
//
// 事件来源（DSH 进程内事件，不做任何轮询）：
//   agent/status、agent/created、agent/disposed、agent/error、
//   agent/assistant-stream（实时 token 流）、session/event（session/title、
//   goal/change、tool/call、approval/* 等）。
// 输出：PetBridgeState 状态机 → PetChannel 本机 TCP 长连接（换行分帧 JSON）
// → 桌宠进程。反向：桌宠进程经同一连接发送 {"command":"interrupt"} →
// 中断当前 running 的 agent。旧的 UDP、状态文件、命令文件、debug 快照与
// 30 秒保活心跳全部淘汰。
//
// Web GUI 控制：
//   - 插件自带浏览器端 client bundle（plugin/client.js），在侧边栏底部
//     注册桌宠开关按钮（sidebar.footer.action 插槽）；
//   - 按钮经同源 HTTP 调用本插件注册的 /pet-bridge/* 路由，控制桌宠开关
//     （PetVisibility：持久化 + pet/visibility 事件）。
//
// 安装：
//   dsh plugin --profile web add <本插件目录或包名>
// 配置（profile 的 cordis.patch.yml 或插件 config）：
//   port: 47890                桌宠进程本地 TCP 服务端口
//   visibilityFile: 开关意图持久化文件（默认 ~/.dsh/dsh-pet-visibility.json）
//   petPath: <DshPet.exe 路径>  随 DSH 启动桌宠（也可用环境变量 DSH_PET_PATH）
//   petArgs: []                启动桌宠的参数（开发模式传 pet_app.py 路径）
//   autoLaunch: true           是否随 DSH 自动拉起桌宠
//   completionQuietMs: 8000    目标完成后的静默去抖窗口
//   idleTimeoutMs: 300000      空闲兜底（极端防御，每 60s tick 检查一次）
import { spawn } from "node:child_process";
import os from "node:os";
import path from "node:path";
import { PetChannel } from "./channel.js";
import { PetBridgeState } from "./state.js";
import { PetVisibility } from "./visibility.js";

export const name = "dsh-pet-bridge";
// Cordis 4 服务依赖声明（模块级导出 = plugin.inject，loader 经
// Inject.resolve 解析进 fiber）：访问 ctx.webServer 前必须声明，
// 否则 cordis 的 ctx 代理会抛 "cannot get property without inject"，
// 且插件加载失败会拖垮整个 DSH（plugin tree failed to load）。
// 注意：这是硬依赖——若运行在无 webServer 服务的 profile（如纯
// headless），插件会加载失败；web/桌面 GUI profile 均自带该服务。
export const inject = ["webServer"];

// 子代理会话中同样代表“有工作在发生”的持久会话事件（只刷新活动时间，
// 不产生桌宠事件；实时 token 流另由 agent/assistant-stream 的 onStream 处理）。
const ACTIVITY_TYPES = new Set([
  "turn/start",
  "step/start",
  "step/end",
  "assistant/chunk", // DSH 旧持久事件：非核心，仅保留兼容处理
  "assistant/message",
  "request/header",
  "request/context",
  "tool/call",
  "tool/result",
  "todo/write",
]);

/**
 * 顶层会话判定。
 *
 * DSH 0.4 的真实 v4 SessionHeader 会显式写入 `delegationDepth: 0`（不是缺省
 * 字段）；子代理才有 depth >= 1，side / rewind 子会话有 origin。旧实现用
 * `delegationDepth === undefined` 会把所有真实顶层会话都误判为子会话，
 * 导致 user/message、工具事件、turn/end 全被过滤，气泡只剩 agent/status
 * 的泛化文案，也不会收到完成事件。
 */
export function isRootSession(session) {
  if (!session) return false;
  const header = session.header;
  if (!header) return true; // 兼容没有 header 的轻量测试替身
  return !header.origin && (header.delegationDepth ?? 0) === 0;
}

const expandHome = (p) => {
  if (p === "~") return os.homedir();
  if (p.startsWith("~/") || p.startsWith("~\\")) {
    return path.join(os.homedir(), p.slice(2));
  }
  return p;
};

export function apply(ctx, config = {}) {
  const logger = ctx.logger ?? console;

  // 顶层会话判定见模块级导出 isRootSession（DSH 0.4 顶层 depth=0）。
  const isRootAgent = (agent) => isRootSession(agent?.session);

  let bridge = null;
  let visibility = null;
  let agentsService = null;
  let titleService = null;
  let petProc = null;
  let disposing = false;

  // 顶层（根）agent id 集合：启动时用 agents.list() 一次性建立，之后由
  // agent/created、agent/disposed 维护（当前 DSH 已没有 agents.roots()）。
  // DSH 中 agent.id 与 session.id 相同，可直接用于 session/event 路由。
  const rootIds = new Set();
  const syncRoots = () => bridge?.setRootAgents([...rootIds]);

  /** 把新出现的顶层 agent 记入根集合。 */
  const rememberRoot = (agent) => {
    if (typeof agent?.id !== "string" || !agent.id || !isRootAgent(agent)) return;
    if (rootIds.has(agent.id)) return;
    rootIds.add(agent.id);
    syncRoots();
  };

  // —— 桌宠用户命令（反向 TCP 帧）——
  // 桌宠点击气泡右侧中断圆圈 → 经 TCP 发 {"command":"interrupt"} → 本插件
  // 立刻找 running 的 agent 调 cancel(keepInbox) 中断当前回合（保留输入）。
  // DSH 无真正的暂停/恢复 API（goal 暂停只停自动续跑），故仅提供中断。
  const runPetCommand = (cmd) => {
    if (cmd !== "interrupt") return;
    // agents 服务若在插件加载时尚未就绪，收到命令时再试一次（不阻塞、失败即忽略）。
    if (!agentsService) agentsService = getOptional("agents");
    let running;
    try {
      running = agentsService?.list?.()?.find((a) => a?.status === "running");
    } catch (err) {
      logger.debug?.(`[dsh-pet-bridge] 中断命令查询 agents 失败: ${err?.message ?? err}`);
      running = undefined;
    }
    if (!running) {
      logger.info?.("[dsh-pet-bridge] 中断命令：无运行中的 agent，忽略");
      return;
    }
    try {
      running.cancel?.({ kind: "user" }, { keepInbox: true });
      logger.info?.("[dsh-pet-bridge] 已中断当前回合（保留输入）");
    } catch (err) {
      logger.warn?.(`[dsh-pet-bridge] 回合中断失败: ${err?.message ?? err}`);
    }
  };

  // —— 桌宠进程生命周期（autoLaunch / Web 开关共用）——
  const petPath = config.petPath || process.env.DSH_PET_PATH;
  const launchPet = () => {
    if (!petPath || (petProc && !petProc.killed)) return petProc;
    try {
      const proc = spawn(path.resolve(petPath), config.petArgs ?? [], {
        stdio: "ignore",
        windowsHide: true,
        detached: false,
      });
      proc.on("error", (err) => {
        logger.warn?.(`[dsh-pet-bridge] 启动桌宠失败: ${err.message}`);
        if (petProc === proc) petProc = null;
        if (!disposing) visibility?.onPetExited();
      });
      proc.on("exit", () => {
        petProc = null;
        // 桌宠退出（手动退出/崩溃/被关闭）：同步 GUI 开关状态；
        // DSH 自身卸载时的 kill 除外（下次启动仍按上次意图恢复）。
        if (!disposing) visibility?.onPetExited();
      });
      petProc = proc;
      // 不再延迟发送快照：PetChannel 会在 TCP 连上（初次连接或重连）时
      // 调 onConnect，由 bridge.syncEvents() 统一 resync 当前状态。
      return proc;
    } catch (err) {
      logger.warn?.(`[dsh-pet-bridge] 启动桌宠失败: ${err.message}`);
      return null;
    }
  };

  // —— 输出通道（本机 TCP；非阻塞、自动重连、不写任何文件）——
  const channel = new PetChannel({
    port: config.port ?? 47890,
    logger,
    onConnect: () => {
      // 初次连接与每次重连都先重发当前状态快照（纯内存计算，不改状态）：
      // SessionStart → 按 bridge.mode 的 AgentStart/AgentStop/patch_apply →
      // 重发 taskTitle 的 SessionTitle。随后 PetChannel 按序 flush 排队消息。
      for (const item of bridge.syncEvents()) {
        channel.send(item.event, item.detail);
      }
    },
    onCommand: (frame) => {
      runPetCommand(typeof frame === "string" ? frame : frame?.command);
    },
  });

  // —— 桌宠开关（Web 按钮 + 持久化；开启=进程运行，关闭=进程退出）——
  visibility = new PetVisibility({
    file: config.visibilityFile
      ? path.resolve(expandHome(config.visibilityFile))
      : undefined,
    channel,
    spawn: launchPet,
    terminate: () => {
      if (petProc && !petProc.killed) {
        try {
          petProc.kill();
        } catch (err) {
          logger.warn?.(`[dsh-pet-bridge] 终止桌宠进程失败: ${err?.message ?? err}`);
        }
      }
    },
    onLog: (msg) => logger.info?.(`[dsh-pet-bridge] ${msg}`),
  });
  visibility.load();

  // —— 状态机（纯逻辑；不再传 onSnapshot，调试快照文件已废弃）——
  bridge = new PetBridgeState({
    quietMs: config.completionQuietMs ?? 8000,
    idleMs: config.idleTimeoutMs ?? 300000, // 5 分钟无活动才兜底（长静默任务不误判）
    onEvent: (event, detail) => {
      logger.debug?.(`[dsh-pet-bridge] → ${event} ${detail ? `"${detail.slice(0, 40)}"` : ""}`);
      channel.send(event, detail);
    },
    onAction: (text, status, kind) => {
      logger.debug?.(`[dsh-pet-bridge] → action ${kind} ${status} "${String(text).slice(0, 40)}"`);
      channel.send("action", text, status, kind);
    },
    onLog: (msg) => logger.info?.(`[dsh-pet-bridge] ${msg}`),
  });

  // —— 可选服务：没有 agents / sessionTitle 时也不能让插件加载失败 ——
  const getOptional = (serviceName) => {
    try {
      return ctx.get?.(serviceName) ?? null;
    } catch (err) {
      logger.debug?.(`[dsh-pet-bridge] 可选服务 ${serviceName} 不可用: ${err?.message ?? err}`);
      return null;
    }
  };
  agentsService = getOptional("agents");
  titleService = getOptional("sessionTitle");

  // —— 启动一次性初始化（替代旧的 1s agents 轮询 / 标题轮询）——
  let initialAgents = [];
  try {
    const list = agentsService?.list?.();
    if (Array.isArray(list)) initialAgents = list;
  } catch (err) {
    logger.debug?.(`[dsh-pet-bridge] 初始 agents.list() 失败: ${err?.message ?? err}`);
  }
  for (const a of initialAgents) {
    if (typeof a?.id === "string" && a.id && isRootAgent(a)) rootIds.add(a.id);
  }
  syncRoots();
  // running 初始集合静默建立（不产生排队事件）：连上桌宠后由 syncEvents()
  // 按当前 mode 发送 AgentStart/AgentStop/patch_apply，避免重复/陈旧事件。
  bridge.onAgentsSnapshot(
    initialAgents.map((a) => ({ id: a?.id, status: a?.status })),
    { silent: true },
  );
  // 当前 running 顶层会话的标题：只读一次 sessionTitle.get(session)；
  // 之后标题变化全部来自 session/title 事件（实时，不再每秒轮询）。
  const initialRunningRoot = initialAgents.find(
    (a) => a?.status === "running" && isRootAgent(a),
  );
  if (initialRunningRoot && typeof titleService?.get === "function") {
    try {
      const snap = titleService.get(initialRunningRoot.session);
      if (snap?.title) bridge.onSessionTitle(snap.title, { silent: true });
    } catch (err) {
      logger.debug?.(`[dsh-pet-bridge] 初始会话标题读取失败: ${err?.message ?? err}`);
    }
  }

  // —— 生命周期事件（进程内；agent/* 与 session/* 用 global 跳出 scoped 过滤）——

  // agent/created：新 agent 加入注册表；顶层会话纳入根集合。
  ctx.on(
    "agent/created",
    ({ agent } = {}) => {
      rememberRoot(agent);
    },
    { global: true },
  );

  // agent/disposed：agent 已移除；清 running 集合/空时关门闩，根集合同步移除。
  ctx.on(
    "agent/disposed",
    ({ agent } = {}) => {
      const id = agent?.id;
      if (typeof id !== "string" || !id) return;
      if (rootIds.delete(id)) syncRoots();
      bridge.onAgentDisposed(id);
    },
    { global: true },
  );

  // agent/status：任一 agent（含子代理）运行 ⇄ 空闲；运行门闩的权威信号。
  ctx.on(
    "agent/status",
    ({ agent, status } = {}) => {
      const agentId = agent?.id ?? "unknown";
      logger.debug?.(`[dsh-pet-bridge] agent/status ${agentId} → ${status}`);
      rememberRoot(agent);
      bridge.onAgentStatus(agentId, status);
    },
    { global: true },
  );

  // agent/error：步骤/轮次错误（与 turn/end(error) 双保险）。
  ctx.on(
    "agent/error",
    ({ error } = {}) => {
      if (error instanceof Error) {
        bridge.onFailure(error.message);
      } else if (error && typeof error === "object" && typeof error.message === "string") {
        bridge.onFailure(error.message);
      } else {
        bridge.onFailure(String(error));
      }
    },
    { global: true },
  );

  // agent/assistant-stream：进程内实时 token 流（start/chunk/end）。
  // 每个 token 只做内存内的活动时间刷新（O(1)、无历史/无日志）；仅顶层会话
  // 每段思考流首个 text-delta/reasoning-delta 出一次“正在思考”动作行；
  // 子代理的流只刷新活动时间、不出事件。
  ctx.on(
    "agent/assistant-stream",
    ({ agent, frame } = {}) => {
      const agentId = agent?.id;
      if (typeof agentId !== "string" || !agentId) return;
      rememberRoot(agent);
      bridge.onStream(agentId, frame);
    },
    { global: true },
  );

  // 会话日志事件（仅实时追加；重放/种子不触发）。
  // 顶层判定：根集合（启动快照 + agent/created|disposed 维护）优先；根集合
  // 尚未收录时用会话 header 兜底（并补录）。
  ctx.on(
    "session/event",
    (session, event) => {
      if (!event?.type) return;
      const type = event.type;
      const sessionId = session?.id ?? session?.header?.id ?? event.sessionId ?? String(session);
      let root = bridge.isRootSessionId(sessionId);
      if (!root && isRootSession(session)) {
        root = true;
        if (typeof sessionId === "string" && sessionId && !rootIds.has(sessionId)) {
          rootIds.add(sessionId);
          syncRoots();
        }
      }
      logger.debug?.(`[dsh-pet-bridge] session/event ${type} root=${root} session=${sessionId}`);
      if (root) {
        bridge.onSessionEvent({ type, data: event.data, sessionId });
      } else if (ACTIVITY_TYPES.has(type)) {
        // 子代理的活动事件：刷新活动时间与运行态，防止长任务期间
        // 空闲兜底误触发（不产生桌宠事件）。
        bridge.onActivity(type, sessionId);
      }
    },
    { global: true },
  );

  // —— 连接桌宠（显式 start；非阻塞、断线自动重连）——
  channel.start();

  // 极端空闲兜底：仅保留一个每 60 秒的防御性 tick。没有 agents 轮询、
  // 没有命令文件轮询、没有 debug 快照写盘、没有 30 秒心跳。
  const ticker = setInterval(() => bridge.onTick(), 60000);
  ticker.unref?.();

  // —— Web GUI 控制路由（同源 HTTP，由 client.js 按钮调用）——
  // inject 已声明 webServer（见文件头），此处防御性判断保留：即使将来
  // 有人把 inject 改为可选，也能降级为仅 TCP 控制而不至于加载失败。
  if (ctx.webServer) {
    ctx.effect?.(
      () => {
        // 注册失败（路由冲突等）只告警，绝不让插件加载失败拖垮 DSH。
        try {
          return ctx.webServer.register({
            kind: "prefix",
            path: "/pet-bridge",
            handler: (req, res) => {
              const respond = (code, body) => {
                // 状态接口不可缓存：按钮图标依赖实时可见性
                res.writeHead(code, {
                  "content-type": "application/json; charset=utf-8",
                  "cache-control": "no-store",
                });
                res.end(JSON.stringify(body));
              };
              const url = new URL(req.url ?? "/", "http://dsh.local");
              const p = url.pathname;
              try {
                if (req.method === "GET" && p === "/pet-bridge/state") {
                  respond(200, { visible: visibility.current() });
                  return;
                }
                if (req.method === "POST" && p === "/pet-bridge/toggle") {
                  respond(200, { visible: visibility.toggle() });
                  return;
                }
                if (req.method === "POST" && p === "/pet-bridge/show") {
                  respond(200, { visible: visibility.setEnabled(true) });
                  return;
                }
                if (req.method === "POST" && p === "/pet-bridge/hide") {
                  respond(200, { visible: visibility.setEnabled(false) });
                  return;
                }
                respond(404, { error: "not found" });
              } catch (err) {
                logger.warn?.(`[dsh-pet-bridge] /pet-bridge 处理失败: ${err?.message ?? err}`);
                respond(500, { error: String(err?.message ?? err) });
              }
            },
          });
        } catch (err) {
          logger.warn?.(`[dsh-pet-bridge] webServer 路由注册失败: ${err?.message ?? err}`);
          return () => {};
        }
      },
      "pet-bridge: web routes",
    );
  } else {
    logger.warn?.(
      "[dsh-pet-bridge] webServer 服务不可用，Web 开关按钮将无法工作（仅 TCP 控制可用）",
    );
  }

  // —— 随 DSH 启动桌宠（仅当上次开关状态为“开启”）——
  if (config.autoLaunch !== false && visibility.current()) {
    launchPet();
  }

  // 清理：cordis 4 没有 "dispose" 事件——插件卸载清理必须用 ctx.effect
  // 注册 disposer（ctx.on("dispose") 永远不会触发，会导致 socket/定时器/
  // 桌宠进程在热卸载时泄漏）。
  ctx.effect(
    () => () => {
      disposing = true; // 主动收尾：kill 桌宠不触发开关状态同步
      clearInterval(ticker);
      bridge.dispose();
      channel.close();
      if (petProc && !petProc.killed) {
        try {
          petProc.kill();
        } catch {
          // 忽略
        }
      }
    },
    "pet-bridge: cleanup",
  );
}
