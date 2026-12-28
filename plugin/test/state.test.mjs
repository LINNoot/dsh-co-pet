// dsh-pet-bridge 状态机单测：node test/state.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { PetBridgeState } from "../state.js";
import { isRootSession } from "../index.js";

/** 可控假时钟 + 假定时器队列。 */
function makeHarness() {
  let now = 1_000_000;
  let timers = [];
  const schedule = (fn, ms) => {
    const entry = { at: now + ms, fn, cancelled: false };
    timers.push(entry);
    return () => {
      entry.cancelled = true;
    };
  };
  return {
    get now() {
      return now;
    },
    advance(ms) {
      now += ms;
      const due = timers.filter((t) => !t.cancelled && t.at <= now).sort((a, b) => a.at - b.at);
      timers = timers.filter((t) => t.at > now);
      for (const t of due) t.fn();
    },
    flush() {
      while (timers.some((t) => !t.cancelled && t.at <= now)) this.advance(0);
    },
    makeState(overrides = {}) {
      const events = [];
      const actions = [];
      const state = new PetBridgeState({
        now: () => now,
        schedule,
        onEvent: (event, detail) => events.push({ event, detail }),
        onAction: (text, status, kind) => actions.push({ text, status, kind }),
        ...overrides,
      });
      return { state, events, actions };
    },
  };
}

// 注意：必须与 DSH 真实结构一致——user/message 的 data 就是 UserMessage
// 本身（{ role, content, source }），没有 data.message 包装层。
const userMessage = (text) => ({
  type: "user/message",
  data: {
    role: "user",
    content: [{ type: "text", text }],
    source: { kind: "user" },
  },
});
const turnEnd = (kind, extra = {}) => ({
  type: "turn/end",
  data: { reason: { kind, ...extra } },
});
const goalChange = (operation, goal = {}) => ({
  type: "goal/change",
  data: { operation, goal },
});

test("启动时发送 SessionStart", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onBoot();
  assert.deepEqual(events, [{ event: "SessionStart", detail: "DSH 已启动" }]);
});

test("DSH 0.4 顶层会话 header.delegationDepth=0 仍识别为顶层", () => {
  // 真实 v4 会话头：顶层会话显式持久化 delegationDepth: 0，没有 origin。
  const rootHeader = {
    version: 4,
    id: "session-root",
    createdAt: 1792236436767,
    isSeeded: false,
    delegationDepth: 0,
    agentPreset: "standard",
  };
  assert.equal(isRootSession({ header: rootHeader }), true);
  assert.equal(
    isRootSession({
      header: { ...rootHeader, id: "session-child", delegationDepth: 1, origin: "subagent" },
    }),
    false,
    "子代理 depth>=1 不是顶层",
  );
  assert.equal(
    isRootSession({ header: { ...rootHeader, origin: "side", delegationDepth: 0 } }),
    false,
    "side 子会话不是顶层",
  );
  assert.equal(
    isRootSession({ header: { ...rootHeader, origin: "rewind" } }),
    false,
    "rewind 子会话不是顶层",
  );
  assert.equal(
    isRootSession({ header: { isSeeded: false } }),
    true,
    "旧版缺省 delegationDepth 的顶层会话仍兼容",
  );
  assert.equal(isRootSession(null), false);
});

test("用户消息 → UserPromptSubmit（running）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(userMessage("帮我重构这个模块"));
  assert.deepEqual(events.at(-1), { event: "UserPromptSubmit", detail: "帮我重构这个模块" });
});

test("会话标题：UserPromptSubmit 气泡第一行用标题（侧边栏标题）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionTitle("审查codex桌宠代码准备移植");
  state.onSessionEvent(userMessage("帮我重构这个模块"));
  assert.deepEqual(events.at(-1), { event: "UserPromptSubmit", detail: "审查codex桌宠代码准备移植" });
});

test("会话标题：标题变化时更新并主动推送 SessionTitle（桌宠气泡跟新标题）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionTitle("旧标题");
  state.onSessionEvent(userMessage("第一问"));
  assert.deepEqual(events.at(-1), { event: "UserPromptSubmit", detail: "旧标题" });
  // 标题就绪后：主动推 SessionTitle 事件（桌宠据此更新气泡第一行，
  // 解决"新任务开始瞬间拿到旧标题、之后永远不刷新"的问题）
  state.onSessionTitle("新标题：优化桌宠");
  assert.deepEqual(events.at(-1), { event: "SessionTitle", detail: "新标题：优化桌宠" });
  assert.equal(state.snapshot().taskTitle, "新标题：优化桌宠");
  // 标题未变化不重复推送
  const before = events.length;
  state.onSessionTitle("新标题：优化桌宠");
  assert.equal(events.length, before, "相同标题不重复推 SessionTitle");
  // 后续 user 事件仍用最新标题
  state.onSessionEvent(userMessage("第二问"));
  assert.deepEqual(events.at(-1), { event: "UserPromptSubmit", detail: "新标题：优化桌宠" });
});

test("工具调用与 diff → PreToolUse / patch_apply（review）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" } });
  assert.equal(events.at(-1).event, "PreToolUse");
  state.onSessionEvent({
    type: "tool/result",
    data: { meta: { diffs: [{ path: "a.py" }, { path: "b.py" }] } },
  });
  assert.equal(events.at(-1).event, "patch_apply");
  assert.equal(events.at(-1).detail, "已修改 2 个文件");
});

test("轮次结束（completed）→ 等待态；无 goal 时 8s 静默后触发完成展示", () => {
  // 原版语义：普通任务（无 active goal）完成后要有完成气泡/对勾圆圈。
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(turnEnd("completed"));
  assert.equal(events.at(-1).event, "AgentStop");
  assert.ok(!events.some((e) => e.event === "done"), "静默窗口内不触发完成");
  h.advance(8000);
  assert.deepEqual(events.at(-1), { event: "done", detail: "任务完成" });
});

test("有 active goal 时回合完成不庆祝（等 goal complete，避免每轮庆祝）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("create", { objective: "长期目标" }));
  state.onSessionEvent(turnEnd("completed"));
  h.advance(8000);
  assert.ok(!events.some((e) => e.event === "done"), "goal 进行中回合完成不应触发完成");
  // goal 完成后收尾回合 → 完成
  state.onSessionEvent(goalChange("complete", { objective: "长期目标" }));
  h.advance(8000);
  assert.deepEqual(events.at(-1), { event: "done", detail: "长期目标" });
});

test("goal complete 挂起中，收尾 turn/end 不重置完成计时", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  h.advance(3000);
  state.onSessionEvent(turnEnd("completed")); // 收尾回合（无重复 arm）
  h.advance(6000);
  assert.deepEqual(events.at(-1), { event: "done", detail: "X" });
});

test("轮次出错 → failed", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(turnEnd("error", { error: { message: "LLM 超时" } }));
  assert.deepEqual(events.at(-1), { event: "failed", detail: "LLM 超时" });
});

test("授权：asked → PermissionRequest；批准 → 继续；拒绝 → deny", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent({ type: "approval/asked", data: { toolName: "pwsh" } });
  assert.deepEqual(events.at(-1), { event: "PermissionRequest", detail: "pwsh" });
  state.onSessionEvent({ type: "approval/decided", data: { outcome: "allowed-once" } });
  assert.equal(events.at(-1).event, "agent_message");
  state.onSessionEvent({ type: "approval/asked", data: { toolName: "edit" } });
  state.onSessionEvent({ type: "approval/decided", data: { outcome: "rejected" } });
  assert.deepEqual(events.at(-1), { event: "deny", detail: "已拒绝授权" });
});

test("授权通过后恢复 running（防心跳停发致桌宠误判 idle）", () => {
  const h = makeHarness();
  const { state } = h.makeState();
  state.onSessionEvent({ type: "approval/asked", data: { toolName: "pwsh" } });
  assert.equal(state.mode, "waiting", "授权等待中");
  state.onSessionEvent({ type: "approval/decided", data: { outcome: "allowed-once" } });
  assert.equal(state.mode, "running", "授权通过 = 任务继续，必须恢复 running");
});

test("目标完成 + 静默去抖 → 触发 done（任务完成动画）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("complete", { objective: "移植桌宠" }));
  assert.ok(!events.some((e) => e.event === "done"), "去抖窗口内不应触发完成");
  h.advance(8000);
  assert.deepEqual(events.at(-1), { event: "done", detail: "移植桌宠" });
});

test("目标完成后的收尾 turn/end 不取消完成信号", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  state.onSessionEvent(turnEnd("completed")); // goal 完成后的回合收尾
  state.onAgentStatus("agent-1", "idle");
  h.advance(8000);
  assert.deepEqual(events.at(-1), { event: "done", detail: "X" });
});

test("目标完成时 agent 仍在收尾 → 空闲后才确认完成", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onAgentStatus("agent-1", "running"); // 回合进行中
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  h.advance(8000);
  assert.ok(!events.some((e) => e.event === "done"), "agent 未空闲不应触发完成");
  state.onAgentStatus("agent-1", "idle"); // 收尾结束
  h.advance(8000);
  assert.deepEqual(events.at(-1), { event: "done", detail: "X" });
});

test("目标完成后轮次失败 → 取消完成并报错", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  state.onSessionEvent(turnEnd("error", { error: { message: "构建失败" } }));
  h.advance(8000);
  assert.ok(!events.some((e) => e.event === "done"));
  assert.equal(events.at(-1).event, "failed");
});

test("目标完成但窗口内出现新活动 → 取消完成", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  h.advance(3000);
  state.onSessionEvent(userMessage("等等，还有补充"));
  h.advance(8000);
  assert.ok(!events.some((e) => e.event === "done"), "新活动必须取消挂起的完成");
});

test("目标完成但子代理仍在运行 → 不触发完成", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  state.onAgentStatus("agent-1", "running"); // 子代理活动
  h.advance(8000);
  assert.ok(!events.some((e) => e.event === "done"));
});

test("目标受阻 → failed", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("block", { blockedReason: "同一阻塞持续 3 轮" }));
  assert.equal(events.at(-1).event, "failed");
});

test("agent/status idle（无 turn/end）→ 立即 AgentStop，不再等 90s 兜底", () => {
  // 新架构核心：运行门闩由 agent/status 直接开合——agent 一空闲，
  // 展示态立即收为等待输入，而不是靠 90s 空闲兜底（旧行为：永久 running）。
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("agent-1", "running");
  state.onAgentStatus("agent-1", "idle");
  assert.equal(events.at(-1).event, "AgentStop");
  h.advance(95_000);
  state.onTick();
  assert.ok(!events.some((e) => e.event === "idle"), "agent 已空闲，不应触发兜底");
});

test("门闩开着但事件流完全中断 → 90s 兜底回 idle", () => {
  // 兜底只负责极端防御：gate 开着（turn/start/user 信号兜底打开）且
  // 90s 无任何活动（agent/status 与 turn/end 都没到）→ 显式回 idle。
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onSessionEvent(userMessage("开始")); // 开 gate，但 agent/status 从未到达
  h.advance(95_000);
  state.onTick();
  assert.deepEqual(events.at(-1), { event: "idle", detail: "长时间无活动" });
});

test("多轮任务：轮次间不庆祝，新消息直接继续", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(userMessage("第一轮"));
  state.onAgentStatus("agent-1", "running");
  state.onSessionEvent(turnEnd("completed"));
  state.onAgentStatus("agent-1", "idle");
  assert.equal(events.at(-1).event, "AgentStop");
  state.onSessionEvent(userMessage("第二轮"));
  assert.equal(events.at(-1).event, "UserPromptSubmit");
  h.advance(20_000);
  assert.ok(!events.some((e) => e.event === "done"), "多轮任务中途绝不能出现完成动画");
});

test("多 agent：一个空闲不影响其他 agent 的运行状态", () => {
  const h = makeHarness();
  const { state } = h.makeState();
  state.onAgentStatus("agent-1", "running"); // 主 agent
  state.onAgentStatus("agent-2", "running"); // 子代理
  state.onAgentStatus("agent-1", "idle"); // 主 agent 空闲（等待子代理）
  assert.ok(state.anyRunning, "子代理仍在运行，anyRunning 必须为 true");
  state.onAgentStatus("agent-2", "idle");
  assert.ok(!state.anyRunning, "全部空闲后 anyRunning 为 false");
});

test("子代理长时间运行期间不触发空闲兜底（有活动事件）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("agent-1", "running");
  state.onAgentStatus("agent-1", "idle"); // 主 agent 等待子代理
  state.onAgentStatus("agent-2", "running"); // 子代理在跑 → 门闩重开，展示回 running
  assert.equal(state.mode, "running", "子代理运行中展示态应回 running");
  for (let i = 0; i < 5; i++) {
    h.advance(20_000);
    state.onActivity("assistant/chunk"); // 子代理会话活动事件
    state.onTick();
  }
  assert.ok(!events.some((e) => e.event === "idle"), "子代理活动期间不应回 idle");
  // 子代理静默（事件流中断）且门闩仍开 → 兜底最终触发
  h.advance(95_000);
  state.onTick();
  assert.deepEqual(events.at(-1), { event: "idle", detail: "长时间无活动" });
});

test("长推理（assistant/chunk）持续刷新活动时间，不触发兜底", () => {
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onAgentStatus("agent-1", "running");
  state.onSessionEvent(userMessage("开始"));
  for (let i = 0; i < 5; i++) {
    h.advance(40_000);
    state.onSessionEvent({ type: "assistant/chunk", data: { chunk: {} } });
    state.onTick();
  }
  assert.ok(!events.some((e) => e.event === "idle"), "持续推理不应回 idle");
});

test("等待输入（waiting）不触发空闲兜底", () => {
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("agent-1", "running");
  state.onSessionEvent(turnEnd("completed")); // → waiting
  state.onAgentStatus("agent-1", "idle");
  h.advance(95_000);
  state.onTick();
  assert.ok(!events.some((e) => e.event === "idle"), "等待输入不应回 idle");
});

test("状态残留 running（无 idle 信号）且长时间无活动 → idle 兜底", () => {
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("agent-1", "running");
  // agent/status idle 事件丢失：门闩仍开、mode 仍 running，且无任何活动
  h.advance(95_000);
  state.onTick();
  assert.deepEqual(events.at(-1), { event: "idle", detail: "长时间无活动" });
});

test("todo 更新 → action 行", () => {
  const h = makeHarness();
  const { state, actions } = h.makeState();
  state.onSessionEvent({
    type: "todo/write",
    data: { todos: [{ content: "实现桥接插件", status: "in_progress" }] },
  });
  assert.deepEqual(actions.at(-1), { text: "实现桥接插件", status: "ok", kind: "action" });
});

test("活动心跳：running 期间发空事件保活桌宠端", () => {
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onSessionEvent(userMessage("长任务"));
  state.onAgentStatus("agent-1", "running");
  h.advance(30_000);
  state.heartbeat();
  assert.ok(events.some((e) => e.event === "agent_message" && e.detail === ""),
    "心跳应为空 detail 的 agent_message（不污染任务文本）");
});

test("心跳不刷新插件端计时器：卡 running + 心跳持续 → 90s 兜底仍触发", () => {
  // 核心回归：agent/status idle 事件丢失、anyRunning 卡 true 时，
  // 心跳只保活桌宠端，插件端 90s 兜底必须仍能触发，否则任务结束后永久 running。
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("agent-1", "running");
  // agent/status idle 事件丢失（anyRunning 卡 true），无任何会话活动，只有心跳
  for (let i = 0; i < 6; i++) {
    h.advance(20_000);
    state.heartbeat();
    state.onTick();
  }
  assert.ok(events.some((e) => e.event === "idle"), "卡 running 时必须能兜底回 idle");
});

test("agent 状态卡 running 但 30s 无任何活动 → 完成确认（done）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onAgentStatus("agent-1", "running"); // 回合进行中（goal 前已在跑）
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  // agent/status idle 事件丢失，状态卡 running，且无任何会话活动
  h.advance(35_000);
  assert.deepEqual(events.at(-1), { event: "done", detail: "X" });
});

test("思考态：assistant/chunk 每段推理流只提示一次'正在思考'", () => {
  const h = makeHarness();
  const { state, actions } = h.makeState();
  state.onSessionEvent({ type: "assistant/chunk", data: { chunk: {} } });
  state.onSessionEvent({ type: "assistant/chunk", data: { chunk: {} } });
  state.onSessionEvent({ type: "assistant/chunk", data: { chunk: {} } });
  const thinking = actions.filter((a) => a.text === "正在思考");
  assert.equal(thinking.length, 1, "同段推理流只提示一次");
  // 工具调用后重新进入推理 → 再次提示
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" } });
  state.onSessionEvent({ type: "assistant/chunk", data: { chunk: {} } });
  const thinking2 = actions.filter((a) => a.text === "正在思考");
  assert.equal(thinking2.length, 2, "工具后新推理流再次提示");
});

test("子代理活动事件（onActivity）保持运行且不产生桌宠事件", () => {
  const h = makeHarness();
  const { state, events } = h.makeState({ idleMs: 90000 });
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("agent-1", "running");
  state.onAgentStatus("agent-1", "idle"); // 主 agent 等待子代理
  // 子代理会话活动事件（index.js 路由到 onActivity）
  for (let i = 0; i < 5; i++) {
    h.advance(20_000);
    state.onActivity("assistant/chunk");
    state.onTick();
  }
  assert.ok(!events.some((e) => e.event === "idle"), "子代理活动期间不应回 idle");
  const before = events.length;
  state.onActivity("turn/start");
  assert.equal(events.length, before, "onActivity 不产生桌宠事件");
});

test("回合开始/推理事件把 mode 置为 running（防残留导致兜底误判）", () => {
  const h = makeHarness();
  const { state } = h.makeState();
  state.onSessionEvent({ type: "turn/start", data: { turn: 1 } });
  assert.equal(state.mode, "running");
  state.onSessionEvent({ type: "assistant/chunk", data: { chunk: {} } });
  assert.equal(state.mode, "running");
  state.onSessionEvent(turnEnd("completed"));
  assert.equal(state.mode, "waiting");
  // 收尾残留推理事件不应把 waiting 拉回 running（否则空闲兜底会误伤等待中的桌宠）
  state.onSessionEvent({ type: "assistant/chunk", data: { chunk: {} } });
  assert.equal(state.mode, "waiting");
  // 新一轮开始 → running
  state.onSessionEvent(userMessage("继续"));
  assert.equal(state.mode, "running");
});

test("兜底触发时输出日志（onLog）", () => {
  const h = makeHarness();
  const logs = [];
  const { state, events } = h.makeState({
    idleMs: 90000,
    onLog: (msg) => logs.push(msg),
  });
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("agent-1", "running"); // idle 事件丢失：门闩残留打开
  h.advance(95_000);
  state.onTick();
  assert.equal(events.at(-1).event, "idle");
  assert.ok(logs.some((l) => l.includes("空闲兜底触发")), `日志应有兜底记录: ${logs.join("|")}`);
});

test("模型完整回复 → AI 总结（kind=summary，20 字截断）", () => {
  const h = makeHarness();
  const { state, actions } = h.makeState();
  state.onSessionEvent({
    type: "assistant/message",
    data: { message: { content: [{ type: "text", text: "这个任务已经全部完成了，共修改了十二个文件并且通过了所有测试。" }] } },
  });
  const last = actions.at(-1);
  assert.equal(last.status, "ok");
  assert.equal(last.kind, "summary");
  assert.ok(last.text.length <= 23, `总结应截断到 20 字左右: ${last.text}`);
  assert.ok(last.text.endsWith("…") || last.text.endsWith("..."));
});

test("assistant/message 无文本（纯工具回合）不发总结", () => {
  const h = makeHarness();
  const { state, actions } = h.makeState();
  const before = actions.length;
  state.onSessionEvent({
    type: "assistant/message",
    data: { message: { content: [{ type: "reasoning", text: "思考..." }] } },
  });
  assert.equal(actions.length, before, "无文本不应发总结");
});

test("新指令：user/message 发'收到指令'动作行（原版语义）", () => {
  const h = makeHarness();
  const { state, actions } = h.makeState();
  state.onSessionEvent(userMessage("开始"));
  assert.deepEqual(actions.at(-1), { text: "收到指令", status: "ok", kind: "action" });
});

test("工具调用动作行为 kind=action（不锁定总结）", () => {
  const h = makeHarness();
  const { state, actions } = h.makeState();
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" } });
  assert.deepEqual(actions.at(-1), { text: "调用 edit", status: "ok", kind: "action" });
});

test("dispose 清理挂起完成信号", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  state.dispose();
  h.advance(8000);
  assert.ok(!events.some((e) => e.event === "done"));
});

test("快照：onTick 输出内部状态（mode/运行集合/历史）", () => {
  const h = makeHarness();
  const snaps = [];
  const { state } = h.makeState({ onSnapshot: (s) => snaps.push(s) });
  // 初始 tick：idle
  state.onTick();
  assert.equal(snaps.at(-1).mode, "idle");
  // 运行一段：工具调用 → running + history 记录
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" } });
  state.onTick();
  const snap = snaps.at(-1);
  assert.equal(snap.mode, "running");
  assert.ok(!snap.anyRunning, "无 agent/status 时 anyRunning 应为 false");
  assert.ok(Array.isArray(snap.runningAgents) && snap.runningAgents.length === 0);
  assert.ok(snap.history.some((e) => e.kind === "event" && e.name === "PreToolUse"));
  assert.ok(snap.history.some((e) => e.kind === "action" && e.text === "调用 edit"));
  assert.equal(snap.pendingComplete, false);
});

test("快照：agent/status 进入 runningAgents；完成挂起可见", () => {
  const h = makeHarness();
  const snaps = [];
  const { state } = h.makeState({ onSnapshot: (s) => snaps.push(s) });
  state.onAgentStatus("agent-1", "running");
  state.onTick();
  const snap = snaps.at(-1);
  assert.ok(snap.anyRunning);
  assert.deepEqual(snap.runningAgents, ["agent-1"]);
  assert.equal(snap.gateRunning, true);
  assert.equal(snap.gateSource, "agent/status");
  state.onAgentStatus("agent-1", "idle");
  state.onTick();
  assert.equal(snaps.at(-1).gateRunning, false);
  assert.equal(snaps.at(-1).gateSource, "agent/status");
  // 完成挂起（agent 重新运行，未空闲）
  state.onAgentStatus("agent-1", "running");
  state.onSessionEvent(goalChange("complete", { objective: "X" }));
  state.onTick();
  assert.equal(snaps.at(-1).pendingComplete, true);
  // agent 仍在 running：窗口到点后条件不满足，会重新挂起（不完成）
  h.advance(8000);
  state.onTick();
  assert.equal(snaps.at(-1).pendingComplete, true, "agent 未空闲时继续等待");
  // agent 空闲后窗口到点 → 完成
  state.onAgentStatus("agent-1", "idle");
  h.advance(8000);
  state.onTick(); // 快照只在 tick 输出
  assert.equal(snaps.at(-1).pendingComplete, false);
  assert.equal(snaps.at(-1).mode, "waiting");
});

test("快照：历史环形缓冲上限", () => {
  const h = makeHarness();
  const { state } = h.makeState();
  for (let i = 0; i < 60; i++) {
    state.onSessionEvent({ type: "tool/call", data: { name: `t${i}` } });
  }
  assert.ok(state.history.length <= 40, `history 应 ≤40，实际 ${state.history.length}`);
  assert.equal(state.snapshot().history.length, 20, "快照只带最近 20 条");
});

test("agents 轮询：running 补入（事件丢失兜底）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  // 事件从未到达，轮询先发现 agent running
  state.onAgentsSnapshot([{ id: "agent-1", status: "running" }]);
  assert.ok(state.anyRunning, "轮询补入 running agent");
  assert.equal(events.at(-1).event, "AgentStart");
  assert.equal(state.gateSource, "poll");
  // 轮询再次运行：幂等（不重复 AgentStart）
  const before = events.length;
  state.onAgentsSnapshot([{ id: "agent-1", status: "running" }]);
  assert.equal(events.length, before, "重复轮询不产生重复事件");
});

test("agents 轮询：idle 校正（卡 running 兜底）", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onAgentStatus("agent-1", "running"); // 事件说 running（idle 事件丢失）
  assert.ok(state.anyRunning);
  // 轮询发现其实已 idle → 校正移除
  state.onAgentsSnapshot([{ id: "agent-1", status: "idle" }]);
  assert.ok(!state.anyRunning, "轮询校正移除卡住的 running agent");
  assert.equal(events.at(-1).event, "AgentStop", "门闩关闭收为等待");
});

test("agents 轮询：消失的 agent 被移除", () => {
  const h = makeHarness();
  const { state } = h.makeState();
  state.onAgentStatus("agent-1", "running");
  state.onAgentsSnapshot([]); // 轮询列表为空
  assert.ok(!state.anyRunning);
});

test("agents 轮询：与事件状态一致时无副作用", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onAgentStatus("agent-1", "running");
  const before = events.length;
  state.onAgentsSnapshot([{ id: "agent-1", status: "running" }]);
  assert.equal(events.length, before);
  assert.ok(state.anyRunning);
});

test("顶层 agent 集合：setRootAgents + isRootSessionId", () => {
  const h = makeHarness();
  const { state } = h.makeState();
  state.setRootAgents(["session-root-1", "session-root-2", null]);
  assert.ok(state.isRootSessionId("session-root-1"));
  assert.ok(state.isRootSessionId("session-root-2"));
  assert.ok(!state.isRootSessionId("session-child-9"), "子代理会话不是顶层");
  assert.ok(!state.isRootSessionId("不存在的"), "未知会话不是顶层");
  // 空列表清空集合
  state.setRootAgents([]);
  assert.ok(!state.isRootSessionId("session-root-1"));
  // 快照可见
  state.setRootAgents(["session-root-1"]);
  assert.deepEqual(state.snapshot().rootAgentIds, ["session-root-1"]);
});

test("最近活动顶层会话：标题跟随用 getMostRecentRootId", () => {
  const h = makeHarness();
  const { state } = h.makeState();
  state.setRootAgents(["session-a", "session-b", "session-c"]);
  // 无活动 → undefined
  assert.equal(state.getMostRecentRootId(), undefined);
  // 会话 A 活动 → A
  state.onSessionEvent({ type: "assistant/chunk", data: {}, sessionId: "session-a" });
  h.advance(5000);
  state.onSessionEvent({ type: "assistant/chunk", data: {}, sessionId: "session-b" });
  assert.equal(state.getMostRecentRootId(), "session-b", "最新活动的会话");
  h.advance(5000);
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" }, sessionId: "session-a" });
  assert.equal(state.getMostRecentRootId(), "session-a", "A 再次活动后回到 A");
  // 不在顶层集合的会话不算
  state.onSessionEvent({ type: "assistant/chunk", data: {}, sessionId: "session-ghost" });
  assert.equal(state.getMostRecentRootId(), "session-a", "ghost 不在 rootAgentIds 不参与");
});

// ---------------------------------------------------------------------------
// DSH 0.4 迁移新增行为：session/title 实时更新、assistant-stream 实时流、
// goal/change 的 blockedReason 对象、onAgentDisposed、syncEvents 连接快照。
// ---------------------------------------------------------------------------

test("session/title：有 running 顶层会话时只跟随 running 顶层", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.setRootAgents(["root-a", "root-b"]);
  state.onAgentStatus("root-a", "running");
  // B 虽是最近有活动的顶层会话，但 A 正在运行 → B 的标题不得覆盖
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" }, sessionId: "root-b" });
  state.onSessionEvent({
    type: "session/title",
    data: { title: "后台标题", messageSeqs: [1], source: { kind: "fallback" } },
    sessionId: "root-b",
  });
  assert.equal(state.snapshot().taskTitle, "");
  assert.ok(!events.some((e) => e.event === "SessionTitle"), "running 根存在时不跟随后台根标题");
  // 正在运行的顶层会话 A 的标题实时更新并推送
  state.onSessionEvent({
    type: "session/title",
    data: { title: "前台标题", messageSeqs: [2], source: { kind: "fallback" } },
    sessionId: "root-a",
  });
  assert.equal(state.snapshot().taskTitle, "前台标题");
  assert.deepEqual(events.at(-1), { event: "SessionTitle", detail: "前台标题" });
});

test("session/title：无 running 顶层时跟随最近活动顶层，后台标题不覆盖当前", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.setRootAgents(["root-a", "root-b"]);
  // A 有活动 → 当前跟随 A
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" }, sessionId: "root-a" });
  state.onSessionEvent({
    type: "session/title",
    data: { title: "标题 A", messageSeqs: [1], source: { kind: "fallback" } },
    sessionId: "root-a",
  });
  assert.equal(state.snapshot().taskTitle, "标题 A");
  assert.deepEqual(events.at(-1), { event: "SessionTitle", detail: "标题 A" });
  // B 没有活动：标题事件不得把自己变成“最近活动”，也不得覆盖当前标题
  state.onSessionEvent({
    type: "session/title",
    data: { title: "标题 B", messageSeqs: [1], source: { kind: "fallback" } },
    sessionId: "root-b",
  });
  assert.equal(state.snapshot().taskTitle, "标题 A");
  assert.equal(state.getMostRecentRootId(), "root-a", "标题事件不更新 rootActivity");
  // 相同标题不重复推送
  const before = events.length;
  state.onSessionEvent({
    type: "session/title",
    data: { title: "标题 A", messageSeqs: [1], source: { kind: "fallback" } },
    sessionId: "root-a",
  });
  assert.equal(events.length, before, "相同标题不重复推 SessionTitle");
  // B 真正活动后成为最近活动顶层 → 跟随 B
  h.advance(1000);
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" }, sessionId: "root-b" });
  state.onSessionEvent({
    type: "session/title",
    data: { title: "标题 B", messageSeqs: [1], source: { kind: "fallback" } },
    sessionId: "root-b",
  });
  assert.equal(state.snapshot().taskTitle, "标题 B");
  assert.deepEqual(events.at(-1), { event: "SessionTitle", detail: "标题 B" });
});

test("agent/assistant-stream：text/reasoning delta 每段只出一次正在思考，不逐 token 写历史", () => {
  const h = makeHarness();
  const { state, actions } = h.makeState();
  state.setRootAgents(["root-1"]);
  state.onAgentStatus("root-1", "running");
  const delta = (type) => ({ type: "chunk", chunk: { type } });
  // start/end 与其他 chunk 类型忽略
  state.onStream("root-1", { type: "start", attemptId: "a1", revision: 1, turn: 1, step: 1 });
  state.onStream("root-1", { type: "end", attemptId: "a1", index: 0, outcome: { kind: "committed" } });
  state.onStream("root-1", delta("tool-call-delta"));
  state.onStream("root-1", { type: "chunk", chunk: { type: "usage" }, index: 0 });
  assert.equal(actions.filter((a) => a.text === "正在思考").length, 0, "非文本/推理 delta 不出思考行");
  // 首个文本 delta → 一次“正在思考”
  state.onStream("root-1", delta("text-delta"));
  assert.equal(actions.filter((a) => a.text === "正在思考").length, 1);
  const historyAfterFirst = state.history.length;
  for (let i = 0; i < 10; i += 1) {
    state.onStream("root-1", delta(i % 2 === 0 ? "reasoning-delta" : "text-delta"));
  }
  assert.equal(actions.filter((a) => a.text === "正在思考").length, 1, "同段流只提示一次");
  assert.equal(state.history.length, historyAfterFirst, "后续 token 不得写 history");
  // 工具调用后新一段流再次提示一次（thinking 由 tool/call 重置）
  state.onSessionEvent({ type: "tool/call", data: { name: "edit" }, sessionId: "root-1" });
  state.onStream("root-1", delta("text-delta"));
  state.onStream("root-1", delta("reasoning-delta"));
  assert.equal(actions.filter((a) => a.text === "正在思考").length, 2);
});

test("agent/assistant-stream：子代理流只刷新活动时间，不出事件", () => {
  const h = makeHarness();
  const { state, events, actions } = h.makeState({ idleMs: 90000 });
  state.setRootAgents(["root-1"]);
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("root-1", "running");
  h.advance(60000);
  const eventCount = events.length;
  const actionCount = actions.length;
  state.onStream("sub-1", { type: "chunk", chunk: { type: "text-delta" } });
  state.onStream("sub-1", { type: "chunk", chunk: { type: "reasoning-delta" } });
  state.onTick();
  assert.equal(events.length, eventCount, "子代理流不出桌宠事件");
  assert.equal(actions.length, actionCount, "子代理流不出动作行");
  h.advance(60000);
  state.onTick();
  assert.ok(!events.some((e) => e.event === "idle"), "子代理流刷新了活动时间，不应触发兜底");
  h.advance(40000);
  state.onTick();
  assert.equal(events.at(-1).event, "idle", "流停止后超过 idleMs 才触发极端兜底");
});

test("agent/assistant-stream：顶层新推理流会取消已挂起的完成信号", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.setRootAgents(["root-1"]);
  state.onAgentStatus("root-1", "running");
  state.onSessionEvent(turnEnd("completed"));
  assert.ok(!events.some((e) => e.event === "done"));
  h.advance(1000);
  // A new model stream is real activity, not just a heartbeat: it must
  // cancel the pending 8s celebration so an active root cannot finish early.
  state.onStream("root-1", { type: "chunk", chunk: { type: "text-delta" } });
  h.advance(8000);
  assert.ok(!events.some((e) => e.event === "done"), "新 token 流应取消完成去抖");
  assert.equal(state.snapshot().pendingComplete, false);
});

test("goal/change：blockedReason 对象取 message；旧字符串仍兼容", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent({
    type: "goal/change",
    data: {
      kind: "goal/change",
      version: 1,
      operation: "block",
      roundsStarted: 3,
      goal: {
        objective: "迁移桥接",
        phase: "blocked",
        blockedReason: { code: "same-blocker", message: "同一阻塞持续 3 轮" },
      },
    },
  });
  assert.deepEqual(events.at(-1), { event: "failed", detail: "同一阻塞持续 3 轮" });
  // 旧版字符串 blockedReason 兼容
  state.onSessionEvent(goalChange("block", { blockedReason: "旧版字符串原因" }));
  assert.deepEqual(events.at(-1), { event: "failed", detail: "旧版字符串原因" });
});

test("goal/change：0.4 结构（kind/version/roundsStarted）的 complete 仍触发完成", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent({
    type: "goal/change",
    data: {
      kind: "goal/change",
      version: 1,
      operation: "complete",
      roundsStarted: 2,
      goal: { id: "g1", objective: "0.4 目标", phase: "complete" },
    },
  });
  h.advance(8000);
  assert.deepEqual(events.at(-1), { event: "done", detail: "0.4 目标" });
});

test("onAgentDisposed：移除 running 集合，空时关闭门闩；未知 id 无副作用", () => {
  const h = makeHarness();
  const { state, events } = h.makeState();
  state.onSessionEvent(userMessage("开始"));
  state.onAgentStatus("a", "running");
  state.onAgentStatus("b", "running");
  assert.equal(events.filter((e) => e.event === "AgentStop").length, 0);
  state.onAgentDisposed("a");
  assert.ok(state.anyRunning, "b 仍在运行");
  assert.equal(state.gateRunning, true);
  assert.equal(events.filter((e) => e.event === "AgentStop").length, 0);
  state.onAgentDisposed("b");
  assert.ok(!state.anyRunning);
  assert.equal(state.gateRunning, false);
  assert.equal(events.at(-1).event, "AgentStop");
  const before = events.length;
  state.onAgentDisposed("unknown");
  assert.equal(events.length, before, "未知 id 无副作用");
  assert.equal(state.gateRunning, false);
});

test("syncEvents：纯快照（不写历史/不回调），按 mode 生成同步事件并重发标题", () => {
  const h = makeHarness();
  const { state, events, actions } = h.makeState();
  // 初始 idle：仅 SessionStart
  assert.deepEqual(state.syncEvents(), [{ event: "SessionStart", detail: "DSH 已启动" }]);
  assert.equal(events.length, 0);
  assert.equal(actions.length, 0);
  // running + 标题
  state.setRootAgents(["root-1"]);
  state.onAgentStatus("root-1", "running");
  state.onSessionTitle("迁移任务");
  events.length = 0;
  actions.length = 0;
  const historyBefore = state.history.length;
  assert.deepEqual(state.syncEvents(), [
    { event: "SessionStart", detail: "DSH 已启动" },
    { event: "AgentStart", detail: "任务进行中" },
    { event: "SessionTitle", detail: "迁移任务" },
  ]);
  assert.equal(events.length, 0, "syncEvents 不调用 onEvent");
  assert.equal(actions.length, 0, "syncEvents 不调用 onAction");
  assert.equal(state.history.length, historyBefore, "syncEvents 不写 history");
  // review：AgentStart + patch_apply（重放审阅态）
  state.onSessionEvent({
    type: "tool/result",
    data: { meta: { diffs: [{ path: "a.js" }] } },
    sessionId: "root-1",
  });
  assert.equal(state.mode, "review");
  const reviewSnap = state.syncEvents();
  assert.deepEqual(
    reviewSnap.map((e) => e.event),
    ["SessionStart", "AgentStart", "patch_apply", "SessionTitle"],
  );
  assert.equal(
    reviewSnap.find((e) => e.event === "patch_apply").detail,
    "已应用代码变更",
  );
  // waiting：SyncWaiting + SessionTitle（连接快照不能重新弹等待气泡）
  state.onSessionEvent(turnEnd("completed"));
  assert.equal(state.mode, "waiting");
  assert.deepEqual(
    state.syncEvents().map((e) => e.event),
    ["SessionStart", "SyncWaiting", "SessionTitle"],
  );
  // 无标题的新状态不包含 SessionTitle
  const h2 = makeHarness();
  const { state: state2 } = h2.makeState();
  state2.onSessionEvent(turnEnd("completed"));
  assert.deepEqual(
    state2.syncEvents().map((e) => e.event),
    ["SessionStart", "SyncWaiting"],
  );
});
