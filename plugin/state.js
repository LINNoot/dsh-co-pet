// dsh-pet-bridge — 状态机（纯逻辑，无 I/O，可单测）
//
// 输入：DSH 事件（已在 index.js 归一化）→ 输出：桌宠事件（event/detail/action）。
//
// 架构（分层状态机）：
// - 运行门闩 gateRunning：只由 agent/status 开合（DSH 内核自己维护的
//   running⇄idle，进程内原子 emit，与内核实际状态永远一致）；turn/start
//   作为兜底打开（实证 agent/status 不可靠时自动降级为回合级信号）。
// - 展示态 mode（idle|running|review|waiting）：只由结论事件设置——
//   turn/end reason、approval 结果、goal/change 结论、失败信号。
// - 内容事件（chunk/step/tool/todo/user/request）只刷新活动时间 + 出气泡，
//   永不改写 mode——杜绝"内容事件把状态拉回 running"掩盖真实状态的问题。
// - “完成”只在 目标完成（goal complete）+ 静默去抖窗口（quietMs）内无任何新
//   活动时才触发；轮次结束只进入等待态，绝不中途“庆祝”。
// - 长时间无活动（idleMs）兜底是极端防御，触发即显式日志（暴露事件流漏洞）。

/**
 * 固定容量环形缓冲（历史诊断用）：push 为 O(1)，不会因 shift 搬移数组。
 * 对外仍提供 length / toArray / slice，snapshot() 返回最近 20 条相同形状。
 */
class RingBuffer {
  constructor(capacity) {
    this.capacity = capacity;
    this._items = new Array(capacity);
    this._start = 0;
    this.length = 0;
  }

  push(item) {
    const writeAt = (this._start + this.length) % this.capacity;
    this._items[writeAt] = item;
    if (this.length < this.capacity) {
      this.length += 1;
    } else {
      // 已满：覆盖最旧一项，并推进环起点。
      this._start = (this._start + 1) % this.capacity;
    }
  }

  at(index) {
    const i = index < 0 ? this.length + index : index;
    if (i < 0 || i >= this.length) return undefined;
    return this._items[(this._start + i) % this.capacity];
  }

  /** 返回最近 limit 条（按时间升序，与 Array#slice(-limit) 同形）。 */
  toArray(limit = this.length) {
    const n = Math.max(0, Math.min(limit, this.length));
    const out = new Array(n);
    const offset = this.length - n;
    for (let i = 0; i < n; i += 1) {
      out[i] = this._items[(this._start + offset + i) % this.capacity];
    }
    return out;
  }

  slice(start = 0, end = this.length) {
    return this.toArray().slice(start, end);
  }

  [Symbol.iterator]() {
    let i = 0;
    return {
      next: () =>
        i < this.length
          ? { value: this.at(i++), done: false }
          : { value: undefined, done: true },
    };
  }
}

const clampDetail = (text, max = 120) => {
  const s = String(text ?? "").replace(/\s+/g, " ").trim();
  return s.length > max ? s.slice(0, max) + "…" : s;
};

const firstText = (blocks) => {
  // 防御性读取：content 可能是 block 数组（text/reasoning/tool-call）、
  // 字符串、或空；text block 字段可能是 text/content 变体。
  if (typeof blocks === "string") return blocks.trim();
  if (!Array.isArray(blocks)) return "";
  for (const b of blocks) {
    if (!b || typeof b !== "object") continue;
    if (b.type === "text") {
      const t = typeof b.text === "string" ? b.text : typeof b.content === "string" ? b.content : "";
      if (t.trim()) return t.trim();
    }
  }
  return "";
};

export class PetBridgeState {
  /**
   * @param {object} opts
   * @param {number} [opts.quietMs=8000] 完成去抖窗口
   * @param {number} [opts.idleMs=90000] 空闲超时
   * @param {() => number} [opts.now]
   * @param {(fn: () => void, ms: number) => () => void} [opts.schedule]
   * @param {(event: string, detail: string) => void} [opts.onEvent]
   * @param {(text: string, status: string, kind: "action" | "summary") => void} [opts.onAction]
   *   kind: "action"=动作行（工具进度，不锁定）；"summary"=AI 总结（锁定显示）
   */
  constructor(opts = {}) {
    this.quietMs = opts.quietMs ?? 8000;
    this.idleMs = opts.idleMs ?? 90000;
    this.now = opts.now ?? (() => Date.now());
    this.schedule =
      opts.schedule ??
      ((fn, ms) => {
        const t = setTimeout(fn, ms);
        return () => clearTimeout(t);
      });
    this.onLog = opts.onLog ?? (() => {});

    // 事件/动作历史（固定容量环形缓冲，上限 40，O(1) 写入）：仅用于内存内
    // 诊断快照（snapshot()/onSnapshot）；插件不再把快照写入任何文件。
    // kind: "event"/"action"=发出（桌宠侧）；"in"=收到（agent/status、会话事件）。
    this.history = new RingBuffer(40);
    const push = (entry) => this.history.push(entry);
    this._pushIn = (name, detail = "") => push({ ts: this.now(), kind: "in", name, detail });
    this.onEvent = (event, detail) => {
      push({ ts: this.now(), kind: "event", name: event, detail });
      opts.onEvent?.(event, detail);
    };
    this.onAction = (text, status, kind) => {
      push({ ts: this.now(), kind: "action", text, status });
      opts.onAction?.(text, status, kind);
    };
    this.onSnapshot = opts.onSnapshot ?? (() => {});

    // —— 镜像状态 ——
    this.hadTurn = false; // 本轮会话是否出现过 turn
    this.mode = "idle"; // 展示态：idle | running | review | waiting
    this.gateRunning = false; // 运行门闩：由 agent/status 开合（turn/start 兜底开）
    this.gateSource = null; // 门闩最近一次变迁来源（诊断）
    this.lastActivityAt = this.now();
    this.pendingComplete = null; // 挂起的完成信号 { cancel, detail }
    this.completed = false; // 桌宠正处于完成展示
    this.runningAgents = new Set(); // 正在运行的 agent id 集合（含子代理）
    this.thinking = false; // 思考态节流：每段推理流只提示一次"正在思考"
    this.hasActiveGoal = false; // 会话是否有进行中的 goal（有则回合完成不庆祝）
    this.rootAgentIds = new Set(); // 顶层 agent id 集合（agents.roots()，路由判定用）
    this.taskTitle = ""; // 当前任务会话标题（sessionTitle 服务，气泡第一行黑体）
    this.rootActivity = new Map(); // 顶层会话最近活动时间（sessionId → ts，标题跟随用）
  }

  // ------------------------------------------------------------------ 工具

  /** 仅刷新活动时间戳（不取消挂起的完成信号）。 */
  _touch() {
    this.lastActivityAt = this.now();
  }

  /** 新活动：刷新时间戳并取消挂起的完成信号。 */
  _activity() {
    this._touch();
    this._cancelPendingComplete();
  }

  /** 打开运行门闩（有 agent 在工作）。 */
  _openGate(source) {
    const wasClosed = !this.gateRunning;
    this.gateRunning = true;
    this.gateSource = source;
    // 门闩从关到开的瞬间：任何非 review 展示态都回 running
    // （含 waiting——如主 agent 空闲等待期间子代理启动）。
    // 门闩保持打开时（如授权等待中）不动展示态。
    if (wasClosed && this.mode !== "review") {
      this.mode = "running";
    }
  }

  /** 关闭运行门闩（无 agent 在工作）。不改展示态——由结论事件设置。 */
  _closeGate(source) {
    if (!this.gateRunning) return;
    this.gateRunning = false;
    this.gateSource = source;
    // 若结论事件（turn/end 等）缺失，兜底把仍在 running/review 的展示态
    // 收为 waiting，避免"任务结束还显示运行中"。
    if (this.mode === "running" || this.mode === "review") {
      this.mode = "waiting";
      this.onEvent("AgentStop", "等待你的输入");
    }
  }

  /**
   * 内容事件的防御性恢复：仅当展示态卡在 idle/failed 时回到 running。
   * 正常情况下展示态由权威信号维护，此方法只在信号链断裂时兜底，
   * 绝不把 waiting/review（等待类展示）拉回 running。
   */
  _defensiveRunning() {
    if (this.mode === "idle" || this.mode === "failed") {
      this.mode = "running";
    }
  }

  _cancelPendingComplete() {
    if (this.pendingComplete) {
      this.pendingComplete.cancel();
      this.pendingComplete = null;
    }
  }

  _armComplete(detail) {
    this._cancelPendingComplete();
    const armedAt = this.now();
    const cancel = this.schedule(() => {
      this.pendingComplete = null;
      // 完成条件：静默窗口已过，且（agent 已空闲 或 更长时间内无任何实际活动）。
      // 第二项是关键兜底：agent/status idle 事件若丢失/状态卡住（anyRunning
      // 卡 true），只要 30s 内没有任何会话活动（chunk/工具/回合），
      // 也判定任务完成，避免"任务结束后永久 running"。
      const quiet = this.now() - armedAt >= this.quietMs;
      const stallMs = Math.max(this.quietMs, 30000);
      const noActivity = this.now() - this.lastActivityAt >= stallMs;
      if (quiet && (!this.anyRunning || noActivity)) {
        this.completed = true;
        this.mode = "waiting";
        this.onLog(`完成确认: anyRunning=${this.anyRunning}, 距上次活动 ${Math.round((this.now() - this.lastActivityAt) / 1000)}s`);
        this.onEvent("done", clampDetail(detail, 80));
      } else if (this.anyRunning) {
        // agent 仍在收尾且窗口内有活动（子代理/工具仍在运行）：继续等待
        this._armComplete(detail);
      }
    }, this.quietMs);
    this.pendingComplete = { cancel, detail };
  }

  // ------------------------------------------------------------------ 输入

  /**
   * 插件启动：通知桌宠进入空闲。保留以兼容旧调用/测试；index.js 改为在
   * 每次连接时用 syncEvents() 发送 SessionStart，不再单独调用 onBoot()。
   */
  onBoot() {
    this.onEvent("SessionStart", "DSH 已启动");
  }

  /**
   * agent/status：任一 agent（含子代理）运行/空闲。这是运行门闩的
   * 唯一权威信号（DSH 内核维护），展示态由结论事件负责。
   * @param {string} agentId agent 标识（agent.id / session id）
   * @param {string} status 'running' | 'idle'
   */
  onAgentStatus(agentId, status) {
    this._pushIn("agent/status", `${agentId} → ${status}`);
    if (status === "running") {
      const wasIdle = this.runningAgents.size === 0;
      this.runningAgents.add(agentId);
      this._activity();
      this._openGate("agent/status");
      if (wasIdle && !this.completed) {
        this.onEvent("AgentStart", "任务进行中");
      }
      return;
    }
    // idle：只移除该 agent；其他 agent 仍在运行则保持门闩打开
    this.runningAgents.delete(agentId);
    if (this.runningAgents.size === 0) {
      this._closeGate("agent/status");
    }
  }

  /** 是否有任一 agent（含子代理）正在运行。 */
  get anyRunning() {
    return this.runningAgents.size > 0;
  }

  /**
   * agent/disposed：agent 已从注册表移除。把它从 runningAgents 清掉；
   * 若因此没有任何 agent 在运行，则关闭运行门闩（展示态仍为 running/review
   * 时收为 waiting 并推 AgentStop）。根集合由 index.js 另行维护。
   * @param {string} agentId 被移除的 agent id
   */
  onAgentDisposed(agentId) {
    if (typeof agentId !== "string" || !agentId) return;
    if (this.runningAgents.delete(agentId)) {
      this._pushIn("agent/disposed", agentId);
    }
    if (this.runningAgents.size === 0) {
      this._closeGate("agent/disposed");
    }
  }

  /**
   * agent/assistant-stream（进程内实时 token 流）：只处理 chunk 帧里的
   * text-delta / reasoning-delta；start/end 与其他 chunk 类型一律忽略。
   *
   * - 每个 delta 只刷新 lastActivityAt（O(1)，不写 history、不打日志）——
   *   这正是旧版 30s 心跳/高频 session 事件保活想解决的问题；
   * - 仅顶层会话每段思考流第一次出现文本/推理 delta 时，推一次
   *   “正在思考”动作行（thinking 标志由 assistant/message、tool/call 等重置）；
   * - 子代理（非根会话）的流只刷新活动时间，不出事件。
   * @param {string} agentId agent.id（DSH 中与顶层会话 id 相同）
   * @param {object} frame AssistantStreamFrame（{type:'chunk', chunk:{type,...}}）
   */
  onStream(agentId, frame) {
    if (!frame || frame.type !== "chunk") return;
    const chunkType = frame.chunk?.type;
    if (chunkType !== "text-delta" && chunkType !== "reasoning-delta") return;
    // 根集合尚未建立（启动早期/直接调用）时按顶层处理；已建立则只认根会话。
    const isRoot = this.rootAgentIds.size === 0 || this.rootAgentIds.has(agentId);
    if (!isRoot) {
      // Subagent work keeps the safety timer alive, but does not cancel the
      // parent's pending completion signal (same rule as old onActivity).
      this._touch();
      return;
    }
    // A root model stream is real new activity: it refreshes the idle timer
    // AND cancels a pending completion, exactly like the legacy durable
    // assistant/chunk event did.
    this._activity();
    this._defensiveRunning();
    if (!this.thinking) {
      this.thinking = true;
      this.onAction("正在思考", "ok", "action");
    }
  }

  /**
   * agents 服务快照：按 list() 结果校正 runningAgents。
   *
   * 旧版 index.js 每秒轮询它作为权威状态源（弥补部分部署里
   * agent/status 事件丢失/卡 running）。DSH 0.4 的 agent/status 是可靠
   * 的进程内事件，新 index.js 只在启动时调用一次建立初始集合；这里保留
   * 该方法及其默认行为（发事件、记 history）供兼容与单测。
   * 校正规则：
   *   - 轮询 running 但集合没有 → 补入（事件丢失兜底）；
   *   - 轮询 idle 但集合有 → 移除（卡 running 兜底）；
   *   - 轮询未出现的 agent → 移除（已销毁/不可见）。
   * 新 index.js 只在启动时调用一次（不再轮询）；silent=true 表示静默初始化：
   * 建立 running 集合/门闩但不发桌宠事件、不记 history，由连接时的
   * syncEvents() 统一向桌宠同步。
   * @param {Array<{id?: string, status?: string}>} agents agents.list() 快照
   * @param {{silent?: boolean}} [options]
   */
  onAgentsSnapshot(agents, { silent = false } = {}) {
    if (!Array.isArray(agents)) return;
    const seen = new Set();
    for (const a of agents) {
      const id = a?.id;
      if (typeof id !== "string" || !id) continue;
      seen.add(id);
      const running = a?.status === "running";
      const inSet = this.runningAgents.has(id);
      if (running && !inSet) {
        const wasIdle = this.runningAgents.size === 0;
        this.runningAgents.add(id);
        if (!silent) this._pushIn("poll", `${id} running（轮询补入）`);
        this._activity();
        this._openGate(silent ? "init" : "poll");
        if (!silent && wasIdle && !this.completed) {
          this.onEvent("AgentStart", "任务进行中");
        }
      } else if (!running && inSet) {
        this.runningAgents.delete(id);
        if (!silent) this._pushIn("poll", `${id} idle（轮询校正）`);
        if (this.runningAgents.size === 0) {
          this._closeGate("poll");
        }
      }
    }
    // 轮询中不再出现的 agent（已销毁等）：从集合移除
    for (const id of [...this.runningAgents]) {
      if (!seen.has(id)) {
        this.runningAgents.delete(id);
        if (!silent) this._pushIn("poll", `${id} 消失（轮询移除）`);
        if (this.runningAgents.size === 0) {
          this._closeGate("poll");
        }
      }
    }
  }

  /**
   * 顶层 agent id 集合（index.js 在启动快照及 agent/created、agent/disposed
   * 时更新）。会话事件路由用它判定"是否顶层会话"；当前 DSH 没有 roots()
   * 运行时 API，index.js 用 header + agent 生命周期事件维护此集合。
   * @param {string[]} ids 顶层 agent id 列表
   */
  setRootAgents(ids) {
    this.rootAgentIds = new Set(
      Array.isArray(ids) ? ids.filter((x) => typeof x === "string" && x) : [],
    );
    // 清掉已不在根集合里的活动记录，避免长期运行后 Map 无界增长。
    for (const id of [...this.rootActivity.keys()]) {
      if (!this.rootAgentIds.has(id)) this.rootActivity.delete(id);
    }
  }

  /** 该会话 id 是否为顶层会话（运行时事实优先，header 判定由 index.js 兜底）。 */
  isRootSessionId(sessionId) {
    return this.rootAgentIds.has(sessionId);
  }

  /**
   * 最近活动的顶层会话 id（标题跟随用）：
   * 取 rootActivity 中时间最新的、且仍在 rootAgentIds 集合里的会话。
   * 返回 undefined 表示尚无记录。
   */
  getMostRecentRootId() {
    let best = undefined;
    let bestTs = -1;
    for (const [id, ts] of this.rootActivity) {
      if (ts > bestTs && this.rootAgentIds.has(id)) {
        best = id;
        bestTs = ts;
      }
    }
    return best;
  }

  /**
   * 该会话的标题事件是否应被跟随：
   * - 有 running 顶层会话时，只跟随 running 顶层会话；
   * - 否则跟随最近活动的顶层会话（getMostRecentRootId）；
   * - 根集合尚未建立时不做限制（启动早期/直接调用兼容）。
   * 注意：session/title 事件本身不算“活动”，不更新 rootActivity，否则后台
   * 根会话仅凭一次标题事件就能把自己变成最近活动并覆盖当前标题。
   * @param {string} [sessionId]
   */
  _shouldFollowTitle(sessionId) {
    if (this.rootAgentIds.size === 0) return true;
    if (typeof sessionId !== "string" || !sessionId) return false;
    let hasRunningRoot = false;
    for (const id of this.rootAgentIds) {
      if (this.runningAgents.has(id)) {
        hasRunningRoot = true;
        break;
      }
    }
    if (hasRunningRoot) {
      return this.rootAgentIds.has(sessionId) && this.runningAgents.has(sessionId);
    }
    return this.getMostRecentRootId() === sessionId;
  }

  /**
   * 会话标题更新。新流程由 session/title 事件实时驱动（onSessionEvent），
   * 仅启动时用 sessionTitle.get(session) 读一次初始标题。
   * 气泡第一行黑体显示任务会话标题（侧边栏那个），如
   * "审查codex桌宠代码准备移植"；无标题时回退用户消息文本。
   * 标题变化时主动推 `SessionTitle` 事件给桌宠——否则新任务开始时
   * 桌宠拿到的还是上一个任务的标题（UserPromptSubmit 携带的 taskTitle
   * 可能尚未刷新），之后标题即使正确了桌宠也不会再更新。
   * @param {string} title 归一化标题（空串表示尚无标题）
   * @param {{silent?: boolean}} [options] silent=true 时只更新内部标题，
   *   不推 SessionTitle 事件（启动初始化用；桌宠连接时由 syncEvents() 重发）。
   */
  onSessionTitle(title, { silent = false } = {}) {
    const t = String(title ?? "").trim();
    if (t && t !== this.taskTitle) {
      this.taskTitle = t;
      this._pushIn("session/title", t);
      if (!silent) this.onEvent("SessionTitle", t);
    }
  }

  /**
   * 连接同步快照（纯方法：不写 history、不调用 onEvent/onAction）。
   * index.js 在 PetChannel.onConnect（初次连接与每次重连）时逐条发送：
   *   1. SessionStart（idle 基准）；
   *   2. 按当前展示态：
   *        running → AgentStart；
   *        review  → AgentStart + patch_apply（恢复“已应用代码变更”的审阅态）；
   *        waiting → SyncWaiting（只恢复等待动作，不重新弹出等待气泡）；
   *   3. 重发 taskTitle（如有）→ SessionTitle。
   * @returns {Array<{event: string, detail: string}>}
   */
  syncEvents() {
    const out = [{ event: "SessionStart", detail: "DSH 已启动" }];
    if (this.mode === "running") {
      out.push({ event: "AgentStart", detail: "任务进行中" });
    } else if (this.mode === "review") {
      out.push({ event: "AgentStart", detail: "任务进行中" });
      out.push({ event: "patch_apply", detail: "已应用代码变更" });
    } else if (this.mode === "waiting") {
      // This is a connection snapshot, not a live AgentStop event. Sending
      // AgentStop here made a freshly restarted pet resurrect a waiting
      // bubble that had no timer to hide it. The pet treats SyncWaiting as
      // "restore animation only"; real AgentStop events still show the bubble.
      out.push({ event: "SyncWaiting", detail: "等待你的输入" });
    }
    if (this.taskTitle) {
      out.push({ event: "SessionTitle", detail: this.taskTitle });
    }
    return out;
  }

  /** agent/error / turn/end(error) 等失败信号。 */
  onFailure(message) {
    this._activity();
    this.completed = false;
    this.mode = "idle";
    this.onEvent("failed", clampDetail(message ?? "发生错误"));
  }

  /**
   * 任意会话的活动事件（含子代理）：只刷新活动时间，不产生任何桌宠事件、
   * 不改变状态。用于让长推理/子代理运行期间插件端空闲兜底（90s）不会误触发。
   * @param {string} type 会话事件类型（turn/start、step/start、assistant/chunk 等）
   * @param {string} [sessionId] 来源会话 id（诊断）
   */
  onActivity(type, sessionId = "") {
    this._pushIn(`activity:${type}`, sessionId);
    this._touch();
  }

  /**
   * 活动心跳（兼容保留；新 index.js 不再调用——实时 token 流
   * agent/assistant-stream 已通过 onStream 持续刷新活动时间，可靠 TCP
   * 也不再需要保活桌宠端空闲计时器）。
   *
   * 注意：心跳**不刷新插件端 lastActivityAt**——插件端兜底只认真实
   * 会话活动（chunk/工具/回合/子代理），否则"agent 状态卡 running 但
   * 实际已无活动"时心跳会无限保活，导致任务结束后永久 running。
   */
  heartbeat() {
    if (this.mode === "running" || this.mode === "review") {
      this.onEvent("agent_message", "");
    }
  }

  /** 会话事件（仅顶层会话；index.js 已按根集合/header 过滤后再传入）。 */
  onSessionEvent(event) {
    const { type, data } = event;
    if (type === "session/title") {
      // 标题事件只更新标题：不算活动、不记 rootActivity、不刷新 lastActivityAt。
      // 只有“应跟随”的会话（running 顶层优先，否则最近活动顶层）才能改标题，
      // 防止后台根会话的标题事件覆盖当前气泡标题。
      this._pushIn(
        "session/title",
        `${event.sessionId ?? ""} ${String(data?.title ?? "")}`.trim(),
      );
      if (this._shouldFollowTitle(event.sessionId)) {
        this.onSessionTitle(data?.title);
      }
      return;
    }
    this._pushIn(
      `session:${type}`,
      `${event.sessionId ?? ""} ${String(data?.reason?.kind ?? data?.name ?? data?.operation ?? "")}`.trim(),
    );
    // 记录顶层会话最近活动（标题跟随"正在跑/最近活动的会话"，
    // 避免多会话时取错标题）。
    if (event.sessionId) {
      this.rootActivity.set(event.sessionId, this.now());
    }
    // 任何会话事件都算活动信号：长推理（assistant/chunk）、子代理运行期间、
    // 工具长调用等场景都靠它防止空闲兜底误触发（90s 无活动才回 idle）。
    this._touch();
    switch (type) {
      case "turn/start": {
        this.hadTurn = true;
        this.thinking = false;
        this._activity();
        this.completed = false;
        // 新回合一定在工作：开运行门闩（agent/status 缺失时的兜底）+ 展示态
        this._openGate("turn/start");
        this.mode = "running";
        break;
      }
      case "step/start":
      case "assistant/chunk":
      case "request/header": {
        // 内容事件不改写展示态；仅当展示态卡在 idle/failed 时防御性恢复
        this._defensiveRunning();
        // 思考态动作行：每段推理流只提示一次"正在思考"（节流）
        if (type === "assistant/chunk" && !this.thinking) {
          this.thinking = true;
          this.onAction("正在思考", "ok", "action");
        }
        break;
      }
      case "assistant/message": {
        // 模型完整回复 → AI 总结（气泡第二行，kind=summary，锁定显示）
        this._defensiveRunning();
        this.thinking = false;
        const summary = firstText(data.message?.content);
        if (summary) {
          this.onAction(clampDetail(summary, 20), "ok", "summary");
        }
        break;
      }
      case "user/message": {
        // 注意：DSH 的 user/message 事件 data 本身就是 UserMessage
        // （{ role, content, source }），不存在 data.message 字段。
        if (data.source?.kind === "user") {
          this.hadTurn = true;
          this.thinking = false;
          this.completed = false;
          this._activity();
          // 用户发话：展示态回到运行
          this._openGate("user/message");
          this.mode = "running";
          // 气泡第一行黑体 = 会话标题（侧边栏显示的那个，如
          // "审查codex桌宠代码准备移植"）；标题未生成时回退消息文本。
          const promptText = firstText(data.content);
          this.onEvent("UserPromptSubmit", clampDetail(this.taskTitle || promptText));
          // 新指令：动作行"收到指令"并重置 AI 总结锁定（原版语义）
          this.onAction("收到指令", "ok", "action");
        }
        break;
      }
      case "tool/call": {
        this.thinking = false;
        this._activity();
        this.completed = false;
        this._defensiveRunning();
        this.onEvent("PreToolUse", `调用工具 ${data.name}`);
        this.onAction(`调用 ${data.name}`, "ok", "action");
        break;
      }
      case "tool/result": {
        this.thinking = false;
        this._activity();
        this.completed = false;
        if (data.error) {
          this._defensiveRunning();
          this.onEvent("PostToolUse", `工具出错 ${data.error.code ?? data.error.name ?? ""}`.trim());
          this.onAction(`工具出错：${data.error.code ?? data.error.name ?? ""}`, "error", "action");
          break;
        }
        const diffs = data.meta?.diffs;
        if (Array.isArray(diffs) && diffs.length > 0) {
          // 产出代码变更 → review（循环等待审阅）
          this.mode = "review";
          const files = diffs.map((d) => d.path).filter(Boolean);
          const detail = files.length > 0 ? `已修改 ${files.length} 个文件` : "已应用代码变更";
          this.onEvent("patch_apply", detail);
          this.onAction(detail, "ok", "action");
        } else {
          this._defensiveRunning();
          // ToolResultMessage.content 是 [ToolResultBlock]（无 name 字段），
          // 工具名已在 tool/call 显示过，这里统一用通用文案。
          this.onEvent("PostToolUse", "工具执行完成");
          this.onAction("工具执行完成", "ok", "action");
        }
        break;
      }
      case "turn/end": {
        const kind = data.reason?.kind;
        if (kind === "error") {
          const err = data.reason?.error;
          this.onFailure(err?.message ?? err?.code ?? "任务失败");
          break;
        }
        if (kind === "aborted") {
          this.completed = false;
          this._activity();
          this.mode = "idle";
          this.onEvent("idle", "已取消");
          break;
        }
        this.thinking = false;
        // completed / blocked / max-tokens / interrupted → 等待态
        this.hadTurn = true;
        // 仅刷新活动时间戳；不取消 goal 完成挂起的完成信号
        // （goal complete 通常先于收尾 turn/end 到达）
        this._touch();
        this.completed = false;
        this.mode = "waiting";
        const detail =
          kind === "blocked" ? "等待处理" : kind === "max-tokens" ? "已达输出上限" : "等待你的输入";
        this.onEvent("AgentStop", detail);
        // 普通任务完成：无 active goal 时，回合正常结束（completed）且没有
        // 已挂起的完成信号 → 8s 静默后触发完成展示（原版语义：任务完成后
        // 气泡第二行 AI 总结 + 对勾圆圈）。有 active goal 时只认 goal complete
        // （goal 是多轮任务，每轮都庆祝会变成"任务中途庆祝"）。
        if (kind === "completed" && !this.hasActiveGoal && !this.pendingComplete) {
          this._armComplete("任务完成");
        }
        break;
      }
      case "approval/asked": {
        this._activity();
        this.completed = false;
        this.mode = "waiting";
        this.onEvent("PermissionRequest", clampDetail(data.toolName ?? "需要授权", 60));
        this.onAction(`等待授权：${data.toolName ?? "工具"}`, "warn", "action");
        break;
      }
      case "approval/decided": {
        const outcome = data.outcome;
        if (outcome === "allowed-once") {
          this._activity();
          this.completed = false;
          // 授权通过 = 任务继续：显式恢复 running（approval/asked 置的
          // waiting 无法被 _defensiveRunning 恢复——否则心跳停发，
          // 桌宠端 120s 无事件会误判 idle）。
          this.mode = "running";
          this.onEvent("agent_message", "已授权，继续执行");
          this.onAction("已授权，继续执行", "ok", "action");
        } else if (outcome === "rejected") {
          this.completed = false;
          this.mode = "idle";
          this._closeGate("approval");
          this.onEvent("deny", "已拒绝授权");
        } else if (outcome === "cancelled") {
          this.completed = false;
          this.mode = "idle";
          this._closeGate("approval");
          this.onEvent("idle", "授权已取消");
        } else {
          // unavailable：无可用的回答者 → 保持等待
          this.mode = "waiting";
          this.onEvent("AgentStop", "等待授权");
        }
        break;
      }
      case "goal/change": {
        const operation = data.operation;
        const goal = data.goal;
        if (operation === "complete" || goal?.phase === "complete") {
          this.hasActiveGoal = false; // 目标完成：后续回合完成可正常庆祝
          this.hadTurn = true;
          this._activity();
          this._armComplete(goal?.objective ?? "目标完成");
        } else if (operation === "block" || goal?.phase === "blocked") {
          this.hasActiveGoal = false;
          // DSH 0.4：blockedReason 是 { code, message } 对象；旧版字符串仍兼容。
          const blockedReason = goal?.blockedReason;
          const blockedMessage =
            typeof blockedReason === "string"
              ? blockedReason
              : blockedReason?.message ?? "目标受阻";
          this.onFailure(blockedMessage);
        } else if (operation === "create") {
          this.hasActiveGoal = true;
          this._activity();
          this.completed = false;
          this._defensiveRunning();
          this.onEvent("agent_message", "目标已创建，开始执行");
          this.onAction(clampDetail(goal?.objective, 40), "ok", "action");
        } else if (operation === "edit") {
          this._activity();
          this.completed = false;
          this._defensiveRunning();
          this.onEvent("agent_message", "目标已更新");
        } else if (operation === "pause") {
          this.mode = "waiting";
          this.onEvent("AgentStop", "目标已暂停");
        } else if (operation === "resume") {
          this._activity();
          this.completed = false;
          this._defensiveRunning();
          this.onEvent("agent_message", "目标已恢复");
        } else if (operation === "clear") {
          this.hasActiveGoal = false;
        }
        break;
      }
      case "todo/write": {
        const item = (data.todos ?? []).find((t) => t.status === "in_progress");
        if (item) {
          this.onAction(clampDetail(item.content, 40), "ok", "action");
        }
        break;
      }
      default:
        break;
    }
  }

  /**
   * 周期兜底：index.js 只在极端防御场景每 60 秒调用一次（不再有 5 秒
   * 轮询/30 秒心跳）。长时间无活动时把 running/review 收回 idle 并记日志；
   * 末尾的 onSnapshot 仅面向内存内诊断与测试，插件不再写任何快照文件。
   */
  onTick() {
    if (this.mode === "running" || this.mode === "review") {
      if (this.now() - this.lastActivityAt > this.idleMs) {
        this.mode = "idle";
        // 极端防御：正常运行中 agent/status 与 turn/end 都会把状态收走，
        // 走到这里说明事件流有洞（快照 history 可回溯）。显式记录，不静默兜底。
        this.onLog(
          `空闲兜底触发(事件流异常): gate=${this.gateRunning}(src=${this.gateSource}), 距上次活动 ${Math.round((this.now() - this.lastActivityAt) / 1000)}s (>${this.idleMs / 1000}s), runningAgents=[${[...this.runningAgents].join(",")}]`,
        );
        this.onEvent("idle", "长时间无活动");
      }
    }
    // 内存内诊断快照输出（index.js 不传 onSnapshot，因此不会产生 I/O）。
    this.onSnapshot(this.snapshot());
  }

  /** 当前内部状态快照（诊断用）。 */
  snapshot() {
    const now = this.now();
    return {
      ts: now,
      mode: this.mode,
      gateRunning: this.gateRunning,
      gateSource: this.gateSource,
      hadTurn: this.hadTurn,
      completed: this.completed,
      thinking: this.thinking,
      anyRunning: this.anyRunning,
      runningAgents: [...this.runningAgents],
      rootAgentIds: [...this.rootAgentIds],
      taskTitle: this.taskTitle,
      lastActivityAgoMs: now - this.lastActivityAt,
      pendingComplete: Boolean(this.pendingComplete),
      history: this.history.toArray(20),
    };
  }

  /** 插件卸载：清理定时器。 */
  dispose() {
    this._cancelPendingComplete();
  }
}
