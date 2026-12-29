const state = { loading: false, saving: false, ratioReady: false };
const PROJECT_HINT_CLOSED_KEY = "agent-manager-project-hint-closed";

const els = {
  meta: document.getElementById("meta"),
  status: document.getElementById("status"),
  cards: document.getElementById("cards"),
  compare: document.getElementById("compare"),
  refresh: document.getElementById("refresh"),
  countdown: document.getElementById("countdown"),
  aihotResets: document.getElementById("aihot-resets"),
  note: document.getElementById("note"),
  settingsOpen: document.getElementById("settings-open"),
  settingsClose: document.getElementById("settings-close"),
  settingsOverlay: document.getElementById("settings-overlay"),
  ratioForm: document.getElementById("ratio-form"),
  ratioFields: document.getElementById("ratio-fields"),
  planFields: document.getElementById("plan-fields"),
  ratioSave: document.getElementById("ratio-save"),
  ratioStatus: document.getElementById("ratio-status"),
  keepaliveForm: document.getElementById("keepalive-form"),
  keepalivePhase: document.getElementById("keepalive-phase"),
  keepaliveStatus: document.getElementById("keepalive-status"),
  keepaliveSim: document.getElementById("ka-sim"),
  kaDialog: document.getElementById("ka-dialog"),
  kaOpen: document.getElementById("ka-open"),
  kaClose: document.getElementById("ka-close"),
  kaResult: document.getElementById("ka-result"),
  kaNotice: document.getElementById("ka-notice"),
  kaAlert: document.getElementById("ka-alert"),
  kaControls: document.getElementById("ka-controls"),
  kaRevert: document.getElementById("ka-revert"),
  kaHint: document.getElementById("ka-hint"),
  kaEnabled: document.getElementById("ka-enabled"),
  kaGpt: document.getElementById("ka-gpt"),
  kaGemini: document.getElementById("ka-gemini"),
  kaModeChain: document.getElementById("ka-mode-chain"),
  kaModeOnce: document.getElementById("ka-mode-once"),
  kaFirst: document.getElementById("ka-first"),
  kaStop: document.getElementById("ka-stop"),
  kaWork: document.getElementById("ka-work"),
  kaReserve: document.getElementById("ka-reserve"),
  kaGptModel: document.getElementById("ka-gpt-model"),
  kaGeminiModel: document.getElementById("ka-gemini-model"),
  kaGeminiModels: document.getElementById("ka-gemini-models"),
  kaSuggest: document.getElementById("ka-suggest"),
  kaSimulate: document.getElementById("ka-simulate"),
  kaSave: document.getElementById("ka-save"),
};

const RATIO_FIELDS = [
  { provider: "glm", key: "week", label: "周 %" },
  { provider: "kimi", key: "month", label: "月 %" },
  { provider: "kimi", key: "week", label: "周 %" },
  { provider: "minimax", key: "week", label: "周 %" },
  { provider: "openai", key: "week", label: "周 %" },
  { provider: "antigravity", key: "geminiWeek", label: "周 %", model: "gemini", modelName: "Gemini" },
  { provider: "antigravity", key: "thirdWeek", label: "周 %", model: "third", modelName: "Claude/GPT" },
];

const PLAN_FIELDS = [
  { provider: "glm" },
  { provider: "kimi" },
  { provider: "minimax" },
  { provider: "antigravity" },
  { provider: "claude" },
];

const PROVIDER_NAMES = {
  cursor: "Cursor",
  glm: "智谱 GLM",
  kimi: "Kimi",
  minimax: "MiniMax",
  openai: "GPT",
  antigravity: "Antigravity",
  muse: "Muse",
  claude: "Claude",
  workbuddy: "WorkBuddy",
};

const PROVIDER_SHORT = {
  cursor: "Cursor",
  glm: "GLM",
  kimi: "Kimi",
  minimax: "MiniMax",
  openai: "GPT",
  antigravity: "Antigravity",
  muse: "Muse",
  claude: "Claude",
  workbuddy: "WorkBuddy",
};

function fmtNum(n) {
  return Number(n || 0).toLocaleString("zh-CN");
}

function fmtTokens(n) {
  const v = Number(n || 0);
  if (v >= 100000000) return `${(v / 100000000).toFixed(2)} 亿`;
  if (v >= 10000) return `${(v / 10000).toFixed(1)} 万`;
  return fmtNum(v);
}

function windowOf(provider, key) {
  const windows = (provider.quota && provider.quota.windows) || [];
  return windows.find((w) => w.key === key) || null;
}

function remainText(win) {
  if (!win || win.remainingPct == null) return "—";
  return `${Math.round(win.remainingPct)}%`;
}

const ICON_FILES = {
  cursor: "icons/cursor.png?v=official2",
  glm: "icons/glm.svg?v=official2",
  kimi: "icons/kimi.png?v=official2",
  minimax: "icons/minimax.png?v=official2",
  openai: "icons/openai.png?v=official2",
  antigravity: "icons/antigravity.png?v=official2",
  muse: "icons/muse.svg?v=official2",
  claude: "icons/claude.png?v=official2",
  workbuddy: "icons/workbuddy.png?v=official2",
  gemini: "icons/gemini.svg?v=official2",
  third: "icons/claude.png?v=official2",
};

function iconHtml(id, name, decorative = false) {
  const safeName = escapeHtml(name || id || "");
  const src = ICON_FILES[id] || ICON_FILES.workbuddy;
  if (decorative) {
    return `<img class="ico" src="${src}" alt="">`;
  }
  return `<img class="ico" src="${src}" alt="${safeName}" title="${safeName}">`;
}

function providerShortName(id, fallback) {
  return PROVIDER_SHORT[id] || fallback || PROVIDER_NAMES[id] || id || "";
}

function providerIcon(provider) {
  return iconHtml(provider.id, provider.name || PROVIDER_NAMES[provider.id] || provider.id);
}

function providerLabel(provider) {
  const name = providerShortName(provider.id, provider.name);
  return `${iconHtml(provider.id, name, true)}<span class="name">${escapeHtml(name)}</span>`;
}

function shortWindow(win) {
  const key = String(win.key || "");
  if (key.startsWith("gemini_")) {
    return { icon: "gemini", name: "Gemini", text: key.includes("5h") ? "5h" : "周" };
  }
  if (key.startsWith("third_")) {
    return { icon: "antigravity", name: "Antigravity", text: key.includes("5h") ? "5h" : "周" };
  }
  if (key === "cursor_api" || key === "api") {
    return { icon: "cursor", name: "Cursor", text: "API" };
  }
  if (key === "5h" || key.endsWith("_5h")) return { text: "5h" };
  if (key === "week" || key.endsWith("_week")) return { text: "周" };
  if (key === "extra") return { text: "额外" };
  if (win.label === "周期" || key === "cycle") return { text: "周期" };
  if (key === "month") return { text: "月" };
  if (key === "auto") return { text: "Auto" };
  if (key === "api") return { text: "API" };
  return { text: win.label || key };
}

function windowLabelHtml(win, showIcon = true) {
  const info = shortWindow(win);
  const icon = showIcon && info.icon ? iconHtml(info.icon, info.name) : "";
  const label = info.text === "周" ? "周额度" : info.text;
  return `${icon}<span>${escapeHtml(label)}</span>`;
}

function fiveHourWindow(provider) {
  return (
    ((provider.quota && provider.quota.windows) || []).find(
      (w) => String(w.key || "").includes("5h") && w.remainingPct != null
    ) || null
  );
}

function longEmptyWindow(provider) {
  return (
    ((provider.quota && provider.quota.windows) || []).find(
      (w) => !String(w.key || "").includes("5h") && w.remainingPct != null && w.remainingPct <= 0
    ) || null
  );
}

function compareResetText(win) {
  return win && win.resetAt ? `${win.resetAt} 重置` : "重置未知";
}

// 对照卡：主要看 5h 可用情况；周/月/API 已耗尽的优先报不可用
function compareInfo(provider) {
  const longEmpty = longEmptyWindow(provider);
  if (longEmpty) {
    return {
      level: "danger",
      main: `${shortWindow(longEmpty).text.replace(/^([周月])$/, "$1额度")}已用完`,
      subRight: compareResetText(longEmpty),
    };
  }
  const down = fiveHourEmptyWindow(provider);
  if (down) {
    return { level: "danger", main: "5h 已用完", subRight: compareResetText(down) };
  }
  const five = fiveHourWindow(provider);
  if (five) {
    const pct = Math.round(five.remainingPct);
    return {
      level: pct <= 35 ? "warn" : "ok",
      main: `${pct}%`,
      subLeft: "5h 剩余",
      subRight: compareResetText(five),
    };
  }
  const item = provider.forecast && provider.forecast.binding;
  if (item && item.remainingPct != null) {
    const pct = Math.round(item.remainingPct);
    if (pct <= 0 || item.status === "empty") {
      return {
        level: "danger",
        main: "周期已用完",
        subRight: item.resetAt ? `${item.resetAt} 重置` : "重置未知",
      };
    }
    return {
      level: pct <= 35 ? "warn" : "ok",
      main: `${pct}%`,
      subLeft: "周期剩余",
      subRight: item.resetAt ? `${item.resetAt} 重置` : "重置未知",
    };
  }
  return null;
}

function barClass(pct) {
  if (pct == null) return "";
  if (pct <= 20) return "is-danger";
  if (pct <= 35) return "is-warning";
  return "";
}

function hasFiveHourWindow(provider) {
  return ((provider.quota && provider.quota.windows) || []).some((w) => String(w.key || "").includes("5h"));
}

function fiveHourEmptyWindow(provider) {
  return (
    ((provider.quota && provider.quota.windows) || []).find(
      (w) => String(w.key || "").includes("5h") && w.remainingPct != null && w.remainingPct <= 0
    ) || null
  );
}

function noFiveHourPlan(provider) {
  return Boolean(provider.forecast && provider.forecast.binding && !hasFiveHourWindow(provider));
}

function forecastLevel(item) {
  if (!item) return "info";
  if (item.status === "empty") return "danger";
  if (item.status === "lasts_until_reset") return "warn";
  if (item.status === "exhaust_before_reset") return "ok";
  return "info";
}

function forecastHeadline(provider) {
  const item = provider.forecast && provider.forecast.binding;
  if (!item) return { label: "套餐", value: "暂无" };
  if (item.status === "empty") {
    const label = item.key === "cursor_api" || item.key === "api" ? "API" : item.key === "third_week" ? "Antigravity 周额度" : "额度";
    return { label, value: "已用完" };
  }
  if (noFiveHourPlan(provider)) {
    return { label: "周期剩余", value: `${Math.round(item.remainingPct)}%` };
  }
  if (item.hoursNeededText && item.status !== "need_ratio") {
    return { label: "最快用完", value: item.hoursNeededText };
  }
  return { label: "剩余", value: `${Math.round(item.remainingPct)}%` };
}

// 后端旧进程仍在跑时会返回中文时长(天/小时/分钟),这里统一规范成单位
function unitize(text) {
  return String(text || "")
    .replace(/(\d+)\s*天/g, "$1d")
    .replace(/(\d+)\s*小时/g, "$1h")
    .replace(/(\d+)\s*分钟/g, "$1min")
    .replace(/不到\s*1\s*分钟/g, "<1min");
}

// 时长串渲染:单位弱化(小号浅灰),段间加细空隙
function durHtml(text) {
  return escapeHtml(unitize(text))
    .replace(/(\d+)(d|h|min)/g, '$1<span class="u">$2</span> ')
    .replace(/ $/, "");
}

function fmtDur(hours) {
  if (hours == null || !Number.isFinite(hours)) return "—";
  const h = Math.max(0, hours);
  if (h >= 24) {
    const d = Math.floor(h / 24);
    const rest = Math.round(h % 24);
    return rest ? `${d}d${rest}h` : `${d}d`;
  }
  if (h >= 1) {
    const hh = Math.floor(h);
    const mm = Math.round((h - hh) * 60);
    if (mm === 60) return `${hh + 1}h`;
    return mm ? `${hh}h${mm}min` : `${hh}h`;
  }
  return `${Math.max(1, Math.round(h * 60))}min`;
}

function forecastDetailsHtml(item) {
  const row = (label, valueHtml) =>
    `<div class="forecast-detail"><span>${label}</span><span>${valueHtml}</span></div>`;
  const rows = [];
  if (item.resetInText && item.resetInText !== "—") {
    rows.push(row("距重置", durHtml(item.resetInText)));
  } else if (item.status === "unknown_reset") {
    rows.push(row("距重置", "未知"));
  }
  if (item.hoursToReset != null && item.hoursNeeded != null) {
    if (item.status === "exhaust_before_reset") {
      rows.push(row("缓冲时间", durHtml(fmtDur(item.hoursToReset - item.hoursNeeded))));
    } else if (item.status === "lasts_until_reset") {
      rows.push(row("时间缺口", durHtml(fmtDur(item.hoursNeeded - item.hoursToReset))));
    }
  }
  if (item.status === "need_ratio" || item.status === "need_sample") {
    rows.push('<div class="forecast-detail">设置扣费比例后可估算</div>');
  }
  return rows.join("");
}

function forecastHtml(provider) {
  const forecast = provider.forecast;
  if (!forecast || !forecast.binding) return "";
  const item = forecast.binding;
  const head = forecastHeadline(provider);
  return `
    <div class="forecast ${forecastLevel(item)}">
      <div class="forecast-main">
        <span>${head.label}</span>
        <strong>${durHtml(head.value)}</strong>
      </div>
      ${forecastDetailsHtml(item)}
    </div>`;
}

function quotaOutputHtml(w) {
  if (w.credits && w.credits.total > 0) {
    return `<output class="is-credits">${fmtNum(Math.round(w.credits.remaining))}/${fmtNum(Math.round(w.credits.total))}</output>`;
  }
  if (w.valueText) {
    return `<output>${escapeHtml(w.valueText)}</output>`;
  }
  if (w.remainingPct != null && w.remainingPct <= 0) {
    return `<output class="is-empty">已用完</output>`;
  }
  return `<output>${remainText(w)}</output>`;
}

function quotaChipHtml(w, showIcon = true) {
  const pct = w.remainingPct;
  const cls = pct == null ? "" : pct <= 20 ? "is-danger" : pct <= 35 ? "is-warn" : "is-ok";
  let text;
  if (w.credits && w.credits.total > 0) {
    text = fmtNum(Math.round(w.credits.remaining));
  } else if (pct == null) {
    text = "—";
  } else {
    text = `${Math.round(pct)}%`;
  }
  return `<span class="quota-chip ${cls}">${windowLabelHtml(w, showIcon)}<b>${escapeHtml(text)}</b></span>`;
}

// Kimi 新套餐官方已取消周额度,旧接口字段会一直返回满额,有月桶时不再展示周行
function visibleWindows(provider) {
  const quota = provider.quota || {};
  if (!quota.available) return [];
  let windows = quota.windows || [];
  if (provider.id === "kimi" && windows.some((w) => w.key === "month")) {
    windows = windows.filter(
      (w) => !(w.key === "week" && w.remainingPct != null && w.remainingPct >= 99.9)
    );
  }
  // Claude 卡只留 API 行,Antigravity 渠道的 5h/周窗口不展示
  if (provider.id === "claude") {
    windows = windows.filter((w) => !String(w.key || "").startsWith("third_"));
  }
  return windows;
}

// 窗口行不显示来源图标的卡片(图标只留卡片头)
const NO_ICON_PROVIDERS = new Set(["claude", "antigravity"]);

function quotaHtml(provider) {
  const quota = provider.quota || {};
  if (!quota.available) {
    const err = quota.error || "";
    const msg = !err || err.includes("暂无套餐") ? "无套餐" : err;
    return `<p class="quota-empty">${escapeHtml(msg)}</p>`;
  }
  // Claude / Antigravity 卡窗口行不显示来源图标,只留文字标签
  const showIcon = !NO_ICON_PROVIDERS.has(provider.id);
  const visible = visibleWindows(provider).slice(0, 2);
  // 同一来源的额度统一先列 5 小时，再列周额度，保留原有的头部标签。
  if (visible[0]?.key === "gemini_week" && visible[1]?.key === "gemini_5h") visible.reverse();
  return `<div class="quota">${visible
    .map((w) => {
      const pct = w.remainingPct;
      const value = pct == null ? 0 : Math.max(0, Math.min(100, pct));
      const variant = pct == null ? "" : pct <= 20 ? "is-danger" : pct <= 35 ? "is-warning" : "";
      return `
        <div class="quota-row">
          <label id="lbl-${provider.id}-${w.key}">${windowLabelHtml(w, showIcon)}</label>
          <div class="nv-progress nv-progress-sm ${variant} is-in" style="--p:${value}%" role="progressbar" aria-labelledby="lbl-${provider.id}-${w.key}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${value}"><i></i></div>
          ${quotaOutputHtml(w)}
        </div>`;
    })
    .join("")}</div>`;
}

function cardHeadHtml(provider, isFirst, chipsHtml) {
  const plan = provider.quota?.plan;
  const planName = plan === "plus" ? "Plus" : plan;
  const down = fiveHourEmptyWindow(provider);
  const firstTag = isFirst && !down ? `<span class="tag-first">先用</span>` : "";
  const planTag = plan && !down && planName !== "免费版" ? `<span class="plan-tag">${escapeHtml(planName)}</span>` : "";
  const downTag = down ? `<span class="tag-down">暂不可用</span>` : "";
  return `
    <div class="card-top">
      <h3>${providerLabel(provider)}</h3>
      ${chipsHtml || ""}${firstTag}${planTag}${downTag}
    </div>`;
}

function downNoteHtml(provider) {
  const down = fiveHourEmptyWindow(provider);
  if (!down) return "";
  const resetText = down.resetAt ? `${down.resetAt} 恢复` : "重置后恢复";
  return `<div class="down-note"><strong>5h 额度已用完</strong><span>${escapeHtml(resetText)}</span></div>`;
}

function escapeHtml(text) {
  return String(text || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function ratioValue(config, provider, key) {
  const item = (((config || {}).providers || {})[provider] || {})[key] || {};
  return item.fullFiveHourCostPct;
}

function ratioSource(config, provider, key) {
  const item = (((config || {}).providers || {})[provider] || {})[key] || {};
  return item.source || "";
}

function planValue(config, provider) {
  return ((config || {}).plans || {})[provider] || "";
}

function renderPlanForm(config) {
  els.planFields.innerHTML = PLAN_FIELDS.map((field) => {
    const id = `plan-${field.provider}`;
    const providerName = providerShortName(field.provider);
    return `
      <div class="ratio-field">
        <label for="${id}">${iconHtml(field.provider, providerName, true)}<span>${escapeHtml(providerName)}</span></label>
        <input
          id="${id}"
          name="plan.${field.provider}"
          type="text"
          autocomplete="off"
          spellcheck="false"
          maxlength="24"
          placeholder="如 Pro / Max"
          value="${escapeHtml(planValue(config, field.provider))}"
          data-plan="${field.provider}"
        >
      </div>`;
  }).join("");
}

function renderRatioForm(config) {
  if (state.ratioReady && document.activeElement && els.ratioForm.contains(document.activeElement)) {
    return;
  }
  renderPlanForm(config);
  els.ratioFields.innerHTML = RATIO_FIELDS.map((field) => {
    const id = `ratio-${field.provider}-${field.key}`;
    const hintId = `${id}-hint`;
    const errorId = `${id}-error`;
    const value = ratioValue(config, field.provider, field.key);
    const shown = value == null ? "" : String(value);
    const providerName = providerShortName(field.provider);
    const modelIcon = field.model ? iconHtml(field.model, field.modelName, true) : "";
    const modelName = field.model ? `<span>${escapeHtml(field.modelName)}</span>` : "";
    return `
      <div class="ratio-field">
        <label for="${id}">${iconHtml(field.provider, providerName, true)}<span>${escapeHtml(providerName)}</span>${modelIcon}${modelName}<span>${field.label}</span></label>
        <p class="hint" id="${hintId}">${escapeHtml(ratioSource(config, field.provider, field.key))}</p>
        <input
          id="${id}"
          name="${field.provider}.${field.key}"
          type="text"
          inputmode="decimal"
          autocomplete="off"
          spellcheck="false"
          value="${shown}"
          aria-describedby="${hintId}"
          data-error="${errorId}"
          data-provider="${field.provider}"
          data-key="${field.key}"
        >
        <p class="error-msg" id="${errorId}">填 0 到 100，或留空。</p>
      </div>`;
  }).join("");
  state.ratioReady = true;
}

function fieldNumber(input) {
  const text = input.value.trim();
  if (!text) return { ok: true, value: null };
  const num = Number(text);
  if (!Number.isFinite(num) || num <= 0 || num > 100) return { ok: false, value: null };
  return { ok: true, value: Math.round(num * 100) / 100 };
}

function setFieldError(input, invalid) {
  const errorId = input.dataset.error;
  const hintId = `${input.id}-hint`;
  input.setAttribute("aria-invalid", invalid ? "true" : "false");
  input.setAttribute("aria-describedby", invalid ? `${hintId} ${errorId}` : hintId);
  input.classList.toggle("is-invalid", invalid);
}

function collectRatioPayload() {
  const payload = { providers: {}, plans: {} };
  let firstInvalid = null;
  els.ratioForm.querySelectorAll("input[data-provider]").forEach((input) => {
    const parsed = fieldNumber(input);
    setFieldError(input, !parsed.ok);
    if (!parsed.ok && !firstInvalid) firstInvalid = input;
    const provider = input.dataset.provider;
    const key = input.dataset.key;
    payload.providers[provider] = payload.providers[provider] || {};
    payload.providers[provider][key] = parsed.value;
  });
  els.ratioForm.querySelectorAll("input[data-plan]").forEach((input) => {
    payload.plans[input.dataset.plan] = input.value.trim();
  });
  return { payload, firstInvalid };
}

function providerSlack(provider) {
  const item = provider.forecast && provider.forecast.binding;
  if (!item) return null;
  if (item.status === "cycle_remaining") return item.hoursToReset;
  if (item.hoursNeeded == null || item.hoursToReset == null) return null;
  return item.hoursToReset - item.hoursNeeded;
}

function providerRank(provider) {
  if (fiveHourEmptyWindow(provider)) return 2;
  const status = provider.forecast && provider.forecast.binding && provider.forecast.binding.status;
  if (status === "lasts_until_reset") return 0;
  if (status === "exhaust_before_reset" || status === "cycle_remaining") return 1;
  if (status === "empty") return 2;
  if (provider.forecast) return 3;
  return 4;
}

const AIHOT_FEEDS = [
  { id: "codex", icon: "openai", name: "GPT" },
  { id: "antigravity", icon: "antigravity", name: "Antigravity" },
  { id: "claude", icon: "claude", name: "Claude" },
  { id: "minimax", icon: "minimax", name: "MiniMax" },
];

const PHASE_TEXT = {
  announced: "已公布",
  in_progress: "进行中",
  mostly: "大部分到账",
  received: "已到账",
  completed: "已完成",
  unverified: "待确认",
};

const RESET_LABEL_TEXT = {
  "重置卡发放": "补发额度",
  "额度重置": "额度重置",
  "重置方式未说明": "额度重置",
};

function resetWhenText(event) {
  const schedule = String(event.scheduleLabel || "").replace(/^北京时间\s*/, "").trim();
  if (schedule) return schedule;
  const day = String(event.occurredOn || "").trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(day)) return `${Number(day.slice(5, 7))}月${Number(day.slice(8, 10))}日`;
  return "";
}

function resetRowHtml(feed, info) {
  const head = `${iconHtml(feed.icon, feed.name, true)}<span class="aihot-name">${escapeHtml(feed.name)}</span>`;
  if (!info || !info.available || !info.events || !info.events.length) {
    return `<div class="aihot-row">${head}<span class="aihot-dim">暂无动态</span></div>`;
  }
  // 接口按时间倒序返回,取最新一条;过期的「进行中」按已结束展示
  const event = info.events[0];
  const label = RESET_LABEL_TEXT[event.label] || event.label || "额度重置";
  const when = resetWhenText(event);
  const stale = event.expired && (event.phase === "in_progress" || event.phase === "announced");
  const phase = stale ? "已结束" : PHASE_TEXT[event.phase] || event.status || "";
  const main = event.url
    ? `<a class="aihot-link" href="${escapeHtml(event.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(label)}</a>`
    : `<span>${escapeHtml(label)}</span>`;
  return `
    <div class="aihot-row${event.expired ? " is-expired" : ""}">
      ${head}
      <span class="aihot-reset-main">${main}</span>
      ${phase ? `<span class="aihot-phase">${escapeHtml(phase)}</span>` : ""}
      ${when ? `<span class="aihot-dim">${escapeHtml(when)}</span>` : ""}
    </div>`;
}

function renderAihot(aihot) {
  const resets = (aihot || {}).resets || {};
  els.aihotResets.innerHTML = AIHOT_FEEDS.map((feed) => resetRowHtml(feed, resets[feed.id])).join("");
}

function hhmmToMin(text) {
  const match = String(text || "").match(/^(\d{1,2}):(\d{2})$/);
  if (!match) return null;
  return Number(match[1]) * 60 + Number(match[2]);
}

function collectKeepalivePayload() {
  return {
    enabled: els.kaEnabled.checked,
    mode: els.kaModeOnce.checked ? "once" : "chain",
    firstStart: els.kaFirst.value,
    stopAt: els.kaStop.value,
    workStart: els.kaWork.value,
    reserveHours: els.kaReserve.value,
    gpt: { enabled: els.kaGpt.checked, model: els.kaGptModel.value.trim() },
    gemini: { enabled: els.kaGemini.checked, model: els.kaGeminiModel.value.trim() },
  };
}

function fillKeepaliveForm(config) {
  if (!config) return;
  els.kaEnabled.checked = !!config.enabled;
  els.kaGpt.checked = !!(config.gpt && config.gpt.enabled);
  els.kaGemini.checked = !!(config.gemini && config.gemini.enabled);
  els.kaModeChain.checked = config.mode !== "once";
  els.kaModeOnce.checked = config.mode === "once";
  els.kaFirst.value = config.firstStart || "06:00";
  els.kaStop.value = config.stopAt || "02:00";
  els.kaWork.value = config.workStart || "09:00";
  els.kaReserve.value = config.reserveHours == null ? "2" : String(config.reserveHours);
  els.kaReserve.dispatchEvent(new Event("change"));
  els.kaGptModel.value = (config.gpt && config.gpt.model) || "";
  els.kaGeminiModel.value = (config.gemini && config.gemini.model) || "";
}

function renderGeminiModels(models) {
  const rows = Array.isArray(models) ? models : [];
  els.kaGeminiModels.innerHTML = rows
    .map((item) => `<option value="${escapeHtml(item.id)}">${escapeHtml(item.name || item.id)}</option>`)
    .join("");
}

const ka = { saved: null, dirty: false, timer: null, previewId: 0, saveId: 0, saving: false };

function renderKeepaliveSim(sim, target = els.keepaliveSim) {
  target.classList.remove("is-error");
  const windows = sim.windows;
  const work = hhmmToMin(sim.workStart);
  const remaining = Math.round(sim.workRemainHours * 60);
  const hours = Math.floor(remaining / 60);
  const duration = (hours ? hours + " 小时" : "") + (remaining % 60 ? " " + remaining % 60 + " 分钟" : "");
  const outcome = remaining ? `预计还剩 <strong>${duration}</strong>` : "预计没有进行中的窗口";
  const last = windows[windows.length - 1];
  const once = sim.mode === "once";
  const spans = windows.map((item, i) => {
    const offset = (work - item.startMin + 1440) % 1440;
    const covered = offset < item.durationMin && remaining === item.durationMin - offset;
    const nextDay = item.endMin < item.startMin ? "<small>次日</small>" : "";
    return `<li class="ka-window${covered ? " is-work" : ""}" style="flex-grow:${item.durationMin}">
      <span>${i ? "第 " + (i + 1) + " 轮" : "首轮"}</span>
      <b>${escapeHtml(item.start)} – ${nextDay}${escapeHtml(item.end)}</b>
      ${covered ? `<i style="left:${offset / item.durationMin * 100}%" aria-hidden="true"></i>` : ""}
    </li>`;
  });
  const gap = 1440 - windows.reduce((total, item) => total + item.durationMin, 0);
  if (gap > 0) {
    spans.push(`<li class="ka-window ka-idle" style="flex-grow:${gap}">
      <span>${once ? "不再续开" : sim.stopAligned ? "停发" : "等待首轮"}</span>
      <b>${escapeHtml(last.end)} – ${escapeHtml(sim.firstStart)}</b></li>`);
  }
  const details = [];
  if (!sim.stopAligned && (!once || (hhmmToMin(sim.stopAt) - windows[0].startMin + 1440) % 1440 < 300)) {
    details.push(`${sim.stopAt} 起停止开窗，最后一轮到 ${last.end} 结束。`);
  }
  if (gap < 0) details.push("最后一轮会跨过次日首轮开始时间，实际续开以窗口重置为准。");
  if (remaining !== Math.round(Number(sim.reserveHours) * 60)) {
    details.push(`预留目标为 ${sim.reserveHours} 小时，${Number(sim.reserveHours) === 0 ? "请留意上班时的续开时间" : "按目标推算的首轮开始时间为 " + sim.suggestedFirstStart}。`);
  }
  target.innerHTML = `
    <div class="ka-summary">
      <p><span class="ka-marker"></span>${escapeHtml(sim.workStart)} 上班时${outcome}</p>
      <span>模拟排程 · ${windows.length} 轮，每轮 5 小时</span>
    </div>
    <ol class="ka-track" aria-label="从首轮开始的模拟排程">${spans.join("")}</ol>
    ${details.length ? `<p class="ka-caution">${escapeHtml(details.join(" "))}</p>` : ""}`;
}

function keepaliveMessage(text, error = false) {
  els.keepaliveStatus.textContent = text;
  els.keepaliveStatus.classList.toggle("is-error", error);
}

function updateKeepaliveControls() {
  const enabled = els.kaEnabled.checked;
  const changed = enabled !== ka.saved.config.enabled;
  els.kaRevert.hidden = !ka.dirty;
  els.kaSave.disabled = !ka.dirty || ka.saving;
  els.kaSave.textContent = ka.saving ? "保存中…" : !changed ? "保存设置" : enabled ? "保存并启用" : "保存并关闭";
  els.kaHint.classList.toggle("is-warning", enabled);
  els.kaHint.textContent = enabled
    ? "启用后，自动开窗会发送真实请求并消耗额度。模拟不扣额度。"
    : changed ? "保存后才会停止保活，当前设置仍在生效。"
    : "模拟不消耗额度。启用并保存后，自动开窗会发送真实请求并消耗额度。";
}

function cancelPreview() {
  clearTimeout(ka.timer);
  ka.previewId++;
  els.kaSimulate.disabled = false;
  els.keepaliveSim.removeAttribute("aria-busy");
}

function restoreKeepalive() {
  cancelPreview();
  ka.dirty = false;
  fillKeepaliveForm(ka.saved.config);
  renderKeepaliveSim(ka.saved.simulation);
  updateKeepaliveControls();
  keepaliveMessage("");
}

function renderKeepalive(data) {
  if (!data?.config || !data.simulation) return;
  const status = data.status || {};
  els.kaOpen.disabled = false;
  renderKeepaliveSim(data.simulation, els.kaResult);
  const failures = [];
  els.keepalivePhase.textContent = status.phase === "off" ? "已关闭" : status.phaseText || "";
  els.keepalivePhase.classList.toggle("is-on", !!status.enabled);
  for (const key of ["gpt", "gemini"]) {
    const item = status.providers?.[key];
    const live = document.getElementById(`ka-${key}-live`);
    const error = item?.lastError || item?.quotaError;
    if (status.enabled && item?.enabled && error) failures.push((key === "gpt" ? "GPT" : "Gemini") + " " + error);
    live.classList.toggle("is-error", !!error);
    const actual = item?.resetAt ? "实际重置 " + item.resetAt : "当前窗口进行中";
    live.textContent = error || (item?.windowActive ? actual : "");
  }
  els.kaAlert.textContent = failures.join(" · ");
  renderGeminiModels(data.geminiModels);
  els.kaControls.disabled = false;
  ka.saved = data;
  if (!ka.dirty) restoreKeepalive();
  else updateKeepaliveControls();
}

async function simulateKeepalive(manual = false) {
  cancelPreview();
  if (!els.keepaliveForm.checkValidity()) {
    els.keepaliveSim.textContent = "请补全时间，再查看排程。";
    if (manual) els.keepaliveForm.reportValidity();
    return;
  }
  const id = ka.previewId;
  els.kaSimulate.disabled = true;
  els.keepaliveSim.setAttribute("aria-busy", "true");
  try {
    const res = await fetch("/api/keepalive/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectKeepalivePayload()),
    });
    const data = await res.json();
    if (id !== ka.previewId) return;
    if (!res.ok || data.error) throw new Error(data.error || "模拟失败");
    renderKeepaliveSim(data);
    keepaliveMessage(manual ? (ka.dirty ? "已模拟，尚未保存" : "已重新模拟") : ka.dirty ? "未保存" : "");
  } catch (err) {
    if (id !== ka.previewId) return;
    els.keepaliveSim.classList.add("is-error");
    els.keepaliveSim.textContent = err.message || "模拟失败，请重新模拟。";
    keepaliveMessage("模拟失败", true);
  } finally {
    if (id === ka.previewId) cancelPreview();
  }
}

function render(data, saveId) {
  renderRatioForm(data.ratioConfig);
  if (!ka.saving && saveId === ka.saveId) renderKeepalive(data.keepalive);
  renderAihot(data.aihot);
  els.meta.textContent = data.generatedAt ? "更新于 " + data.generatedAt : "";
  applyProjectHint(data.projectHint);

  const notes = [];
  if (!data.providers.some((p) => p.forecast && p.forecast.binding)) {
    notes.push("暂无套餐剩余。");
  }
  if (notes.length) {
    els.note.hidden = false;
    els.note.textContent = notes.join(" ");
  } else {
    els.note.hidden = true;
    els.note.textContent = "";
  }

  const providers = [...data.providers]
    .filter((p) => p.id !== "workbuddy")
    .sort((a, b) => {
    const rank = providerRank(a) - providerRank(b);
    if (rank !== 0) return rank;
    const slackA = providerSlack(a);
    const slackB = providerSlack(b);
    if (slackA != null && slackB != null && slackA !== slackB) return slackA - slackB;
    return b.requests - a.requests || b.tokens - a.tokens;
  });
  const firstUsable = providers.find((p) => {
    if (fiveHourEmptyWindow(p)) return false;
    const st = p.forecast && p.forecast.binding && p.forecast.binding.status;
    if (st === "exhaust_before_reset" || st === "lasts_until_reset") return true;
    if (st === "cycle_remaining") return (p.forecast.binding.remainingPct || 0) > 0;
    return false;
  });
  els.cards.innerHTML = providers
    .map((p) => {
      const down = fiveHourEmptyWindow(p);
      const windows = visibleWindows(p);
      const chips = windows.slice(2).map((w) => quotaChipHtml(w, !NO_ICON_PROVIDERS.has(p.id))).join("");
      return `
        <article class="card${down ? " is-down" : ""}">
          ${cardHeadHtml(p, p === firstUsable, chips)}
          ${down ? downNoteHtml(p) : forecastHtml(p)}
          ${quotaHtml(p)}
        </article>`;
    })
    .join("");

  els.compare.innerHTML = providers
    .map((p) => {
      const info = compareInfo(p);
      if (!info) return "";
      return `
        <article class="compare-card ${info.level}">
          <h3>${providerLabel(p)}</h3>
          <p class="compare-main">${escapeHtml(info.main)}${info.subLeft ? `<span>${escapeHtml(info.subLeft)}</span>` : ""}</p>
          <p class="compare-sub">${escapeHtml(info.subRight)}</p>
        </article>`;
    })
    .join("");
}

async function load() {
  if (state.loading) return;
  countdownLeft = REFRESH_SECONDS;
  renderCountdown();
  state.loading = true;
  const saveId = ka.saveId;
  els.refresh.disabled = true;
  els.status.textContent = "读取中";
  try {
    const res = await fetch("/api/overview", { cache: "no-store" });
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.error || "读取失败");
    render(data, saveId);
    els.status.textContent = "";
  } catch (err) {
    els.status.textContent = err.message || "读取失败";
  } finally {
    state.loading = false;
    els.refresh.disabled = false;
  }
}

function projectHintClosed() {
  try {
    return localStorage.getItem(PROJECT_HINT_CLOSED_KEY) === "1";
  } catch (err) {
    return false;
  }
}

function applyProjectHint(text) {
  const hint = document.getElementById("project-hint");
  const label = document.getElementById("project-hint-text");
  if (!hint) return;
  if (projectHintClosed()) {
    hint.hidden = true;
    return;
  }
  hint.hidden = false;
  if (text && label) label.textContent = text;
}

function closeProjectHint() {
  const hint = document.getElementById("project-hint");
  if (hint) hint.hidden = true;
  try {
    localStorage.setItem(PROJECT_HINT_CLOSED_KEY, "1");
  } catch (err) {
    /* 关不掉本地记录时，至少先藏起当前这条 */
  }
  if (els.refresh) els.refresh.focus();
}

els.refresh.addEventListener("click", load);
applyProjectHint();
const projectHintClose = document.getElementById("project-hint-close");
if (projectHintClose) projectHintClose.addEventListener("click", closeProjectHint);

function openSettings() {
  els.settingsOverlay.classList.add("is-open");
}

function closeSettings() {
  els.settingsOverlay.classList.remove("is-open");
}

els.settingsOpen.addEventListener("click", openSettings);
els.settingsClose.addEventListener("click", closeSettings);
els.settingsOverlay.addEventListener("click", (event) => {
  if (event.target === els.settingsOverlay) closeSettings();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && els.settingsOverlay.classList.contains("is-open")) {
    closeSettings();
  }
});

els.ratioForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (state.saving) return;
  const { payload, firstInvalid } = collectRatioPayload();
  if (firstInvalid) {
    els.ratioStatus.textContent = "比例不对，改完再保存。";
    firstInvalid.focus();
    return;
  }
  state.saving = true;
  els.ratioSave.disabled = true;
  els.ratioStatus.textContent = "保存中";
  try {
    const res = await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.error || "保存失败");
    state.ratioReady = false;
    els.ratioStatus.textContent = "已保存，重算中";
    await load();
    els.ratioStatus.textContent = "已保存";
  } catch (err) {
    els.ratioStatus.textContent = err.message || "保存失败";
  } finally {
    state.saving = false;
    els.ratioSave.disabled = false;
  }
});

function suggestFirstStart() {
  const work = hhmmToMin(els.kaWork.value);
  if (work == null) return;
  const start = (work - Math.round((5 - Number(els.kaReserve.value)) * 60) + 1440) % 1440;
  els.kaFirst.value = String(Math.floor(start / 60)).padStart(2, "0") + ":" + String(start % 60).padStart(2, "0");
}

function editKeepalive() {
  cancelPreview();
  const draft = collectKeepalivePayload();
  const saved = ka.saved.config;
  ka.dirty = ["enabled", "mode", "firstStart", "stopAt", "workStart"].some(key => draft[key] !== saved[key])
    || Number(draft.reserveHours) !== saved.reserveHours
    || ["gpt", "gemini"].some(key => draft[key].enabled !== saved[key].enabled || draft[key].model !== saved[key].model);
  updateKeepaliveControls();
  keepaliveMessage(ka.dirty ? "未保存" : "");
  if (!ka.dirty) {
    renderKeepaliveSim(ka.saved.simulation);
    return;
  }
  els.keepaliveSim.setAttribute("aria-busy", "true");
  ka.timer = setTimeout(() => simulateKeepalive(), 160);
}

function openKeepalive() {
  if (els.kaOpen.disabled || els.kaDialog.open) return;
  els.kaNotice.textContent = "";
  els.kaDialog.showModal();
  els.kaDialog.scrollTop = 0;
}

els.kaOpen.addEventListener("click", openKeepalive);
els.kaResult.addEventListener("click", openKeepalive);
els.kaClose.addEventListener("click", () => els.kaDialog.close());
els.kaDialog.addEventListener("cancel", event => {
  if (ka.saving) event.preventDefault();
});
els.kaDialog.addEventListener("close", () => {
  if (ka.dirty) els.kaNotice.textContent = "有未保存的修改";
  else if (ka.saved) restoreKeepalive();
  els.kaOpen.focus({ preventScroll: true });
});

els.keepaliveForm.addEventListener("input", (event) => {
  if (event.target === els.kaWork || event.target === els.kaReserve) suggestFirstStart();
  editKeepalive();
});
els.kaSuggest.addEventListener("click", () => {
  if (!els.kaWork.reportValidity()) return;
  suggestFirstStart();
  editKeepalive();
  keepaliveMessage(`推算首轮为 ${els.kaFirst.value}${ka.dirty ? "，未保存" : ""}`);
});
els.kaRevert.addEventListener("click", restoreKeepalive);
els.kaSimulate.addEventListener("click", () => simulateKeepalive(true));
els.keepaliveForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!ka.dirty || state.saving || !els.keepaliveForm.reportValidity()) return;
  cancelPreview();
  state.saving = ka.saving = true;
  ka.saveId++;
  els.kaControls.disabled = true;
  updateKeepaliveControls();
  keepaliveMessage("正在保存");
  try {
    const res = await fetch("/api/keepalive", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectKeepalivePayload()),
    });
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.error || "保存失败");
    ka.dirty = false;
    renderKeepalive(data);
    els.kaDialog.close();
    els.kaNotice.textContent = "已保存";
    setTimeout(() => {
      if (els.kaNotice.textContent === "已保存") els.kaNotice.textContent = "";
    }, 3000);
  } catch (err) {
    keepaliveMessage(err.message || "保存失败", true);
  } finally {
    state.saving = ka.saving = false;
    els.kaControls.disabled = false;
    updateKeepaliveControls();
  }
});

els.ratioForm.addEventListener("input", (event) => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || !input.dataset.provider) return;
  if (input.classList.contains("is-invalid") && fieldNumber(input).ok) {
    setFieldError(input, false);
  }
});

els.ratioForm.addEventListener("blur", (event) => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || !input.dataset.provider) return;
  if (input.value.trim() === "") {
    setFieldError(input, false);
    return;
  }
  setFieldError(input, !fieldNumber(input).ok);
}, true);

const REFRESH_SECONDS = 60;
let countdownLeft = REFRESH_SECONDS;

function renderCountdown() {
  if (els.countdown) els.countdown.textContent = `${countdownLeft}s`;
}

setInterval(() => {
  countdownLeft -= 1;
  if (countdownLeft <= 0) {
    load();
  } else {
    renderCountdown();
  }
}, 1000);

renderCountdown();

load();
