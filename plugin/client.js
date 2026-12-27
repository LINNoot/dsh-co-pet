// dsh-pet-bridge — 浏览器端 bundle（client plugin）。
//
// 在 DSH Web GUI 侧边栏底部（sidebar.footer.action 插槽）注册桌宠开关：
// 点击后经同源 HTTP 调用插件宿主路由 /pet-bridge/toggle，控制桌宠开关；
// 图标/文案随状态切换，请求期间显示忙碌态，失败时显示错误反馈。
//
// 当前 DSH 禁止客户端直接 require 任何 Harness Client 包，因此这里只
// require 浏览器模块表自带的 "react"，自建无障碍按钮与样式；所有颜色都
// 取自 --dsw-alias-* 主题变量，自动跟随亮/暗主题。
window.__ModuleLoader__.load({
  id: "dsh-pet-bridge",
  factory(require) {
    const React = require("react");
    const h = React.createElement;

    /** `pet` namespace dictionaries: the Web power switch button. */
    const zh = {
      "toggle.on": "开启桌宠",
      "toggle.off": "关闭桌宠",
      "toggle.busy": "正在切换桌宠…",
      "toggle.unknown": "桌宠状态未知，点击切换",
      "toggle.failed": "操作失败，请重试",
      "toggle.readFailed": "读取桌宠状态失败",
    };
    const en = {
      "toggle.on": "Turn pet on",
      "toggle.off": "Turn pet off",
      "toggle.busy": "Switching pet…",
      "toggle.unknown": "Pet state unknown; click to toggle",
      "toggle.failed": "Action failed, try again",
      "toggle.readFailed": "Could not read pet state",
    };

    // 组件级样式：随组件挂载，卸载即移除。只使用 --dsw-alias-* 颜色变量。
    const STYLE = `
.dsh-pet-toggle-wrap{position:relative;display:inline-flex;align-items:center;justify-content:center;flex:none;color:var(--dsw-alias-label-secondary)}
.dsh-pet-toggle{position:relative;display:inline-flex;align-items:center;justify-content:center;flex:none;width:28px;height:28px;margin:0;padding:0;border:none;border-radius:6px;background:transparent;color:var(--dsw-alias-label-secondary);font:inherit;cursor:pointer;transition:background-color 120ms ease,color 120ms ease,opacity 120ms ease}
.dsh-pet-toggle[data-wide="false"]{width:36px;height:36px;border-radius:50%}
.dsh-pet-toggle:hover:not(:disabled){background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-primary)}
.dsh-pet-toggle:active:not(:disabled){background:var(--dsw-alias-bg-overlay)}
.dsh-pet-toggle:focus-visible{outline:2px solid var(--dsw-alias-brand-primary);outline-offset:1px}
.dsh-pet-toggle:disabled{cursor:progress;opacity:.72}
.dsh-pet-toggle[data-active="true"]{color:var(--dsw-alias-state-success-primary)}
.dsh-pet-toggle[data-error="true"]{color:var(--dsw-alias-state-error-primary)}
.dsh-pet-toggle-icon{display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px}
.dsh-pet-toggle-spin{animation:dsh-pet-bridge-spin .9s linear infinite}
.dsh-pet-toggle-dot{position:absolute;top:3px;right:3px;width:6px;height:6px;border-radius:50%;background:var(--dsw-alias-state-error-primary);box-shadow:0 0 0 1.5px var(--dsw-alias-bg-base)}
.dsh-pet-toggle-sr{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
@keyframes dsh-pet-bridge-spin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.dsh-pet-toggle-spin{animation:none}}
`;

    /**
     * 自绘电源图标：圆环 + 顶部竖线（currentColor，跟随主题/状态着色）；
     * 忙碌时改为旋转弧线（纯 SVG + CSS 动画，无外部资源）。
     */
    function PowerIcon({ active, busy }) {
      if (busy) {
        return h(
          "svg",
          {
            viewBox: "0 0 18 18",
            width: 18,
            height: 18,
            fill: "none",
            "aria-hidden": true,
            className: "dsh-pet-toggle-spin",
          },
          h("path", {
            d: "M9 2.6a6.4 6.4 0 1 0 6.4 6.4",
            stroke: "currentColor",
            strokeWidth: 1.8,
            strokeLinecap: "round",
          }),
        );
      }
      return h(
        "svg",
        {
          viewBox: "0 0 18 18",
          width: 18,
          height: 18,
          fill: "none",
          "aria-hidden": true,
        },
        h("path", {
          d: "M9 2.8v5.4",
          stroke: "currentColor",
          strokeWidth: 1.9,
          strokeLinecap: "round",
        }),
        h("path", {
          d: "M5.2 4.6a6.2 6.2 0 1 0 7.6 0",
          stroke: "currentColor",
          strokeWidth: 1.8,
          strokeLinecap: "round",
        }),
      );
    }

    /** 同源 JSON 请求：带 8 秒超时；非 2xx/网络错误/超时都转为异常。 */
    async function requestJson(url, init) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 8000);
      try {
        const res = await fetch(url, {
          cache: "no-store",
          ...init,
          signal: controller.signal,
        });
        const body = await res.json().catch(() => null);
        if (!res.ok) {
          throw new Error((body && body.error) || `HTTP ${res.status}`);
        }
        return body;
      } finally {
        clearTimeout(timeout);
      }
    }

    /**
     * 侧边栏底部桌宠开关（紧凑图标按钮，宽栏 28px / 折叠 36px 圆形，与
     * 同槽位的其他操作并排）：
     * - 挂载时读取 /pet-bridge/state（同源 HTTP）；失败时按“开启”乐观显示并给出错误反馈；
     * - 点击调用 POST /pet-bridge/toggle；请求期间 disabled + aria-busy + 旋转图标；
     * - 失败时按钮图标/红点显示错误色，title 给出“操作失败，请重试”，
     *   并用 role=alert 的视觉隐藏文本向读屏器播报；可再次点击重试。
     * 注册时携带 locale 命名空间，框架会注入 t；组件只读 owner prop `wide`。
     */
    function PetToggleButton(props) {
      const wide = props.wide !== false;
      const [visible, setVisible] = React.useState(null);
      const [busy, setBusy] = React.useState(false);
      const [errorKey, setErrorKey] = React.useState(null);
      const busyRef = React.useRef(false);
      const mountedRef = React.useRef(true);
      const t = (key) => props.t?.(key) ?? zh[key] ?? key;

      React.useEffect(() => {
        mountedRef.current = true;
        let cancelled = false;
        const refresh = () => {
          if (busyRef.current) return;
          requestJson("/pet-bridge/state")
            .then((state) => {
              if (cancelled || !mountedRef.current) return;
              if (state && typeof state.visible === "boolean") {
                setVisible(state.visible);
                setErrorKey(null);
              }
            })
            .catch(() => {
              if (cancelled || !mountedRef.current) return;
              // 读取失败不假装开启：保持“未知/上次已知”状态并显示错误。
              setErrorKey("toggle.readFailed");
            });
        };
        refresh();
        const onFocus = () => refresh();
        const onVisibility = () => {
          if (typeof document === "undefined" || document.visibilityState === "visible") {
            refresh();
          }
        };
        window.addEventListener("focus", onFocus);
        document.addEventListener("visibilitychange", onVisibility);
        return () => {
          cancelled = true;
          window.removeEventListener("focus", onFocus);
          document.removeEventListener("visibilitychange", onVisibility);
        };
      }, []);

      React.useEffect(
        () => () => {
          mountedRef.current = false;
        },
        [],
      );

      const toggle = () => {
        if (busyRef.current) return; // 防止双击/重复提交
        busyRef.current = true;
        setBusy(true);
        setErrorKey(null);
        requestJson("/pet-bridge/toggle", { method: "POST" })
          .then((state) => {
            if (!mountedRef.current) return;
            if (state && typeof state.visible === "boolean") {
              setVisible(state.visible);
              setErrorKey(null);
            }
          })
          .catch((err) => {
            if (!mountedRef.current) return;
            setErrorKey("toggle.failed");
            console.warn("[dsh-pet-bridge] toggle failed:", err?.message ?? err);
          })
          .finally(() => {
            busyRef.current = false;
            if (mountedRef.current) setBusy(false);
          });
      };

      const known = typeof visible === "boolean";
      const on = visible === true; // 只有确认开启才显示绿色
      const activeState = !known ? "unknown" : on ? "true" : "false";
      const label = busy
        ? t("toggle.busy")
        : !known
          ? t("toggle.unknown")
          : on
            ? t("toggle.off")
            : t("toggle.on");
      const errorText = errorKey ? t(errorKey) : null;
      const title = errorText ? `${label} · ${errorText}` : label;

      return h(
        React.Fragment,
        null,
        h("style", { key: "style" }, STYLE),
        h(
          "span",
          {
            key: "wrap",
            className: "dsh-pet-toggle-wrap",
            "data-wide": wide ? "true" : "false",
          },
          h(
            "button",
            {
              type: "button",
              className: "dsh-pet-toggle",
              "data-wide": wide ? "true" : "false",
              "data-active": activeState,
              "data-error": errorText ? "true" : undefined,
              role: "switch",
              "aria-checked": known ? (on ? "true" : "false") : "mixed",
              "aria-label": label,
              "aria-busy": busy ? "true" : "false",
              title,
              disabled: busy,
              onClick: toggle,
            },
            h(
              "span",
              { className: "dsh-pet-toggle-icon", "aria-hidden": true },
              h(PowerIcon, { active: on, busy }),
            ),
            errorText
              ? h("span", { className: "dsh-pet-toggle-dot", "aria-hidden": true })
              : null,
          ),
          errorText
            ? h(
                "span",
                {
                  key: "error",
                  className: "dsh-pet-toggle-sr",
                  role: "alert",
                },
                errorText,
              )
            : null,
        ),
      );
    }

    /** Required services: slots（插槽注册）and locale（文案/t 注入）。 */
    const inject = ["slots", "locale"];
    const NS = "pet";

    /** Register the footer switch and its dictionaries. */
    function apply(ctx) {
      ctx.effect(
        () => ctx.locale.register(NS, { zh, en }),
        "dsh-pet-bridge: dictionaries",
      );
      // 官方模式（对照 dsh-client-ui-sidebar）：等待 sidebar 声明
      // sidebar.footer.action 插槽后注册自己的条目（id 唯一，order 靠前）。
      ctx.slots.inject("sidebar.footer.action", () =>
        ctx.slots.register(
          {
            name: "sidebar.footer.action",
            id: "dsh-pet-toggle",
            order: -10,
            locale: NS,
          },
          PetToggleButton,
        ),
      );
    }

    return { inject, apply };
  },
});
