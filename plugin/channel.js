// dsh-pet-bridge — 输出通道：本机 TCP 长连接（换行分帧的 UTF-8 JSON）。
//
// 桌宠进程是 TCP 服务端（默认 127.0.0.1:47890），本插件是唯一客户端；
// 不再使用 UDP、状态文件或命令文件。连接与写入全部异步，桌宠未运行或
// 中途退出都不会阻塞 DSH；断线后按退避间隔自动重连，并由 index.js 的
// onConnect 重新同步当前状态（先同步快照，再按序 flush 排队消息）。
//
// 帧格式（每帧一个 JSON 对象 + "\n"）：
//   插件 → 桌宠：
//     {"v":2,"src":"dsh-pet-bridge","event":"UserPromptSubmit","detail":"..."}
//     {"v":2,"src":"dsh-pet-bridge","event":"action","detail":"...","status":"warn","kind":"action"}
//   桌宠 → 插件：
//     {"v":2,"src":"dsh-pet-bridge","command":"interrupt","ts":1730000000000}
import net from "node:net";

const PROTOCOL_VERSION = 2;
const SOURCE = "dsh-pet-bridge";
const DEFAULT_HOST = "127.0.0.1";
const DEFAULT_PORT = 47890;
const DEFAULT_QUEUE_LIMIT = 128;
const DEFAULT_RECONNECT_MS = 250;
const DEFAULT_MAX_RECONNECT_MS = 5000;
/** 单个入站帧（行）的字节上限：64 KiB。超长行丢弃，避免被异常对端拖垮。 */
const MAX_LINE_BYTES = 64 * 1024;
const EMPTY_BUFFER = Buffer.alloc(0);

export class PetChannel {
  /**
   * 构造函数不建立连接：必须显式调用 start()（可先 send()，消息进入有界队列）。
   * @param {object} [opts]
   * @param {number} [opts.port=47890] 桌宠 TCP 服务端口（pet_config.json 的 port）
   * @param {string} [opts.host='127.0.0.1'] 只连本机
   * @param {object} [opts.logger] 支持 debug/warn 的日志器（默认 console）
   * @param {(frame: {command: string, ts?: number}) => void} [opts.onCommand]
   *   收到合法反向命令帧（已解析）时回调；无效 JSON、错误 src、版本不符、
   *   超长行、没有字符串 command 的帧均被忽略。
   * @param {() => void} [opts.onConnect] 每次连接成功时回调（先于排队消息 flush）；
   *   index.js 用它发送当前状态快照。回调抛错只告警，不影响 flush。
   * @param {number} [opts.maxQueue=128] 离线/回压期间最多排队的消息数，超限丢最旧
   * @param {number} [opts.reconnectMs=250] 首次重连等待
   * @param {number} [opts.maxReconnectMs=5000] 退避上限
   */
  constructor(opts = {}) {
    this.host = opts.host ?? DEFAULT_HOST;
    this.port = opts.port ?? DEFAULT_PORT;
    this.logger = opts.logger ?? console;
    this.onCommand = typeof opts.onCommand === "function" ? opts.onCommand : null;
    this.onConnect = typeof opts.onConnect === "function" ? opts.onConnect : null;
    this.maxQueue = Math.max(0, Number.isFinite(opts.maxQueue) ? opts.maxQueue : DEFAULT_QUEUE_LIMIT);
    this.reconnectMs = Math.max(1, Number.isFinite(opts.reconnectMs) ? opts.reconnectMs : DEFAULT_RECONNECT_MS);
    this.maxReconnectMs = Math.max(
      this.reconnectMs,
      Number.isFinite(opts.maxReconnectMs) ? opts.maxReconnectMs : DEFAULT_MAX_RECONNECT_MS,
    );

    /** 待发送的完整行（含结尾换行）。 */
    this.queue = [];
    this.socket = null;
    this.started = false;
    this.closed = false;
    this.connected = false;
    this.connecting = false;
    /** 写缓冲已触发回压（socket.write 返回 false）：暂停写入，等 drain。 */
    this.blocked = false;
    this.reconnectTimer = null;
    this.reconnectDelay = this.reconnectMs;
    /** 入站半行缓冲。 */
    this._rx = EMPTY_BUFFER;
    /** 正在丢弃一条超长行（直到下一个换行）。 */
    this._discarding = false;
    this._downLogged = false;
    this._dropLogged = false;
    this.dropped = 0;
  }

  // ------------------------------------------------------------------ 对外 API

  /**
   * 开始连接（幂等）。连接失败/断开后自动重连；close() 之后调用无效。
   */
  start() {
    if (this.closed || this.started) return;
    this.started = true;
    this._connect();
  }

  /**
   * 推送一个事件给桌宠（与旧 UDP 协议同名同义）。已连接时直接写（回压时
   * 进入有界队列）；未连接时丢弃并返回 false，不会把离线期间的旧事件/旧
   * pet/quit 回放给下一次启动的桌宠——连接重建由 onConnect 的当前快照负责。
   * 不抛错、不阻塞、不写磁盘。
   * @param {string} event 事件名（UserPromptSubmit / PreToolUse / done / action 等）
   * @param {string} [detail] 详情文本（气泡标题/短语）
   * @param {string} [status] action 行状态（ok/warn/error）；ok 时省略字段
   * @param {string} [kind] action 行类型（action=动作行 / summary=AI 总结）
   * @returns {boolean} 是否已写入或进入连接中的回压队列
   */
  send(event, detail = "", status = "ok", kind = "action") {
    if (this.closed) return false;
    const payload = { v: PROTOCOL_VERSION, src: SOURCE, event, detail };
    if (status !== "ok") payload.status = status;
    if (event === "action") payload.kind = kind;
    const line = `${JSON.stringify(payload)}\n`;
    if (this._canWrite()) {
      this._write(line);
      return true;
    }
    if (this.connected) {
      this._enqueue(line);
      return true;
    }
    return false;
  }

  /** 彻底关闭：不再重连、清定时器、销毁 socket、丢弃队列与半行缓冲。 */
  close() {
    this.closed = true;
    this.started = false;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    const socket = this.socket;
    this.socket = null;
    this.connected = false;
    this.connecting = false;
    this.blocked = false;
    this.queue.length = 0;
    this._rx = EMPTY_BUFFER;
    this._discarding = false;
    if (socket) {
      try {
        socket.destroy();
      } catch {
        // 忽略销毁失败
      }
    }
  }

  // ------------------------------------------------------------------ 连接管理

  _connect() {
    if (this.closed || !this.started || this.connecting || this.connected) return;
    this.connecting = true;
    let socket;
    try {
      socket = net.createConnection({ host: this.host, port: this.port });
    } catch (err) {
      this.connecting = false;
      this._logDown(err);
      this._scheduleReconnect();
      return;
    }
    this.socket = socket;
    socket.setNoDelay?.(true);

    socket.on("connect", () => {
      if (this.socket !== socket) return;
      this.connecting = false;
      this.connected = true;
      this.blocked = false;
      this._downLogged = false;
      this.reconnectDelay = this.reconnectMs;
      this._rx = EMPTY_BUFFER;
      this._discarding = false;
      // 丢弃断线/回压期间遗留的旧消息：重连只信 onConnect 的当前状态快照，
      // 避免旧 pet/quit、旧 AgentStop/done 污染新连接或刚启动的桌宠。
      this.queue.length = 0;
      try {
        this.onConnect?.();
      } catch (err) {
        this.logger?.warn?.(`[dsh-pet-bridge] 连接同步回调失败: ${err?.message ?? err}`);
      }
      this._flushQueue();
    });

    socket.on("data", (chunk) => {
      if (this.socket !== socket) return;
      this._onData(chunk);
    });

    socket.on("drain", () => {
      if (this.socket !== socket) return;
      this.blocked = false;
      this._flushQueue();
    });

    socket.on("error", (err) => {
      if (this.socket !== socket) return;
      // 'close' 随后到达，由它统一清理并安排重连；这里只做一次降噪日志。
      this._logDown(err);
    });

    socket.on("close", () => {
      if (this.socket !== socket) return;
      this._handleClose(socket);
    });
  }

  _handleClose(socket) {
    if (this.socket !== socket) return;
    this.socket = null;
    this.connected = false;
    this.connecting = false;
    this.blocked = false;
    this._rx = EMPTY_BUFFER;
    this._discarding = false;
    // close() 主动关闭或尚未 start：不再重连。
    if (this.closed || !this.started) return;
    this._scheduleReconnect();
  }

  _scheduleReconnect() {
    if (this.closed || !this.started || this.reconnectTimer) return;
    const delay = this.reconnectDelay;
    this.reconnectDelay = Math.min(this.reconnectDelay * 2, this.maxReconnectMs);
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this._connect();
    }, delay);
    this.reconnectTimer.unref?.();
  }

  _logDown(err) {
    if (this._downLogged) return;
    this._downLogged = true;
    this.logger?.debug?.(
      `[dsh-pet-bridge] 桌宠 TCP 服务不可用，稍后自动重连: ${err?.code ?? err?.message ?? err}`,
    );
  }

  // ------------------------------------------------------------------ 发送 / 回压

  _canWrite() {
    return (
      this.connected &&
      !this.blocked &&
      this.socket !== null &&
      this.socket.destroyed !== true &&
      this.socket.writable !== false
    );
  }

  _write(line) {
    const socket = this.socket;
    if (!socket) return;
    let ok = true;
    try {
      ok = socket.write(line, "utf8");
    } catch (err) {
      this.logger?.debug?.(`[dsh-pet-bridge] 桌宠连接写入失败: ${err?.message ?? err}`);
      try {
        socket.destroy();
      } catch {
        // 忽略
      }
      this._handleClose(socket);
      return;
    }
    if (ok === false) this.blocked = true;
  }

  _enqueue(line) {
    if (this.maxQueue <= 0) return;
    if (this.queue.length >= this.maxQueue) {
      // 队列满：丢最旧消息，保证内存有界（写入与离线排队共用这一策略）。
      this.queue.shift();
      this.dropped += 1;
      if (!this._dropLogged) {
        this._dropLogged = true;
        this.logger?.debug?.("[dsh-pet-bridge] 桌宠消息队列已满，开始丢弃最旧消息");
      }
    }
    this.queue.push(line);
  }

  _flushQueue() {
    while (this.queue.length > 0 && this._canWrite()) {
      const line = this.queue.shift();
      this._write(line);
    }
    if (this.queue.length === 0) this._dropLogged = false;
  }

  // ------------------------------------------------------------------ 接收

  _onData(chunk) {
    const data = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    let buf = this._rx.length > 0 ? Buffer.concat([this._rx, data]) : data;
    while (buf.length > 0) {
      if (this._discarding) {
        // 丢弃超长行的剩余部分，直到遇到换行重新对齐帧边界。
        const nl = buf.indexOf(0x0a);
        if (nl === -1) {
          buf = EMPTY_BUFFER;
          break;
        }
        buf = buf.subarray(nl + 1);
        this._discarding = false;
        continue;
      }
      const nl = buf.indexOf(0x0a);
      if (nl === -1) {
        if (buf.length > MAX_LINE_BYTES) {
          // 尚无换行就已超限：整行丢弃（继续消费直到下一个换行）。
          this._discarding = true;
          buf = EMPTY_BUFFER;
        }
        break;
      }
      const line = buf.subarray(0, nl);
      buf = buf.subarray(nl + 1);
      if (line.length > MAX_LINE_BYTES) continue;
      this._handleLine(line);
    }
    this._rx = buf;
  }

  _handleLine(lineBytes) {
    const text = lineBytes.toString("utf8").trim();
    if (!text) return;
    let frame;
    try {
      frame = JSON.parse(text);
    } catch {
      return; // 忽略无效 JSON
    }
    if (!frame || typeof frame !== "object" || Array.isArray(frame)) return;
    if (frame.v !== PROTOCOL_VERSION || frame.src !== SOURCE) return;
    if (typeof frame.command !== "string" || frame.command.length === 0) return;
    try {
      this.onCommand?.(frame);
    } catch (err) {
      this.logger?.warn?.(`[dsh-pet-bridge] 反向命令处理失败: ${err?.message ?? err}`);
    }
  }
}

/** 新名字别名（便于新代码/新测试引用）。 */
export const PetLink = PetChannel;
