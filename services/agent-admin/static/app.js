"use strict";
const $ = (id) => document.getElementById(id);
const paths = {
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  search: "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM16 16l5 5",
  key: "M14 13a6 6 0 1 0-3-3L3 18v4h4v-3h3v-3h2zM17 7h.01",
  code: "M8 6 2 12l6 6M16 6l6 6-6 6M14 3l-4 18",
  sliders: "M3 6h5m4 0h9M8 4v4h4V4zM3 17h10m4 0h4m-8-2v4h4v-4z",
  chart: "M4 20v-7m8 7V4m8 16V9",
  refresh:
    "M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5M4 14a8 8 0 0 0 14 4l3-3m0 5v-5h-5",
  external: "M14 3h7v7m0-7L10 14m0-10H4v16h16v-6",
  exit: "M10 3H4v18h6m-1-9h12l-5-5m5 5-5 5",
  eye: "M2 12Q12-4 22 12 12 28 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  hide: "M3 3l18 18M2 12q2-4 5-5m3-2q7-2 12 7l-3 4m-3 2Q8 22 2 12",
  check: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6",
  plus: "M12 4v16M4 12h16",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
};
const icon = (name) =>
  `<i><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg></i>`;
document
  .querySelectorAll("i[data-icon]")
  .forEach((el) => (el.outerHTML = icon(el.dataset.icon)));
const esc = (value) =>
  String(value).replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        ch
      ],
  );
const titles = {
  overview: "服务概览",
  provider: "搜索配置",
  tokens: "Token 管理",
  usage: "调用统计",
};
const names = {
  search: "联网搜索",
  sandbox: "独立沙箱",
  searxng: "SearXNG",
  tavily: "Tavily",
  fallback: "Tavily → SearXNG",
  python: "Python",
  node: "Node.js",
  gateway: "网关",
  failed: "执行失败",
  cancelled: "已取消",
  timed_out: "超时",
  error: "系统错误",
  success: "成功",
  succeeded: "成功",
};
const label = (k) => (Object.hasOwn(names, k) ? names[k] : esc(k));
const badge = (key, color = "") =>
  `<span class="badge ${color}">${icon(key)}</span>`;
const button = (action, text, cls = "") =>
  `<button type="button" class="${cls}" data-action="${action}">${text}</button>`;
const dateTime = (ts) =>
  ts
    ? new Date(ts * 1000)
        .toLocaleString("sv-SE", { timeZone: "Asia/Shanghai" })
        .slice(0, 16)
    : "—";
let data,
  days = 7,
  filter = "all",
  timer,
  serial = 0;
const page = () =>
  Object.hasOwn(titles, location.hash.slice(1))
    ? location.hash.slice(1)
    : "overview";
function art() {
  let html = "";
  for (let i = 0; i < 42; i++) {
    const y = 53 + i * 4;
    html += `<path d="M-10 ${y + 36} C100 ${y - 65 + i},185 ${y + 176 - i * 2},300 ${y + 24} S445 ${y - 30},500 ${y - 22}" fill="none" stroke="#5cf3d1" opacity="${0.72 - i * 0.013}"/>`;
  }
  $("terrain").innerHTML = html;
}
art();
function toast(text) {
  clearTimeout(timer);
  $("toast").textContent = text;
  $("toast").hidden = false;
  timer = setTimeout(() => ($("toast").hidden = true), 3500);
}
function showLogin() {
  data = null;
  serial++;
  $("shell").hidden = true;
  $("login").hidden = false;
  $("view").replaceChildren();
  $("modal").close();
  $("modal").replaceChildren();
  $("signin").reset();
  $("signin").elements.password.type = "password";
  const btn = $("signin").querySelector("[data-action=reveal]");
  btn.innerHTML = icon("eye");
  btn.setAttribute("aria-label", "显示密码");
}
async function api(path, body) {
  const r = await fetch("/api/" + path, {
    method: body ? "POST" : "GET",
    headers: { "X-Console": "1", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (r.status === 401 && path !== "login") showLogin();
  const json = await r.json().catch(() => ({}));
  if (!r.ok)
    throw Error(
      json.detail ||
        (r.status === 429 ? "操作频繁，请稍后重试" : "请求失败，请稍后重试"),
    );
  return json;
}
async function load() {
  const seq = ++serial;
  try {
    const state = await api("overview?days=" + days);
    if (serial !== seq) return;
    data = state;
    $("login").hidden = true;
    $("shell").hidden = false;
    $("updated").textContent =
      "更新于 " +
      new Date().toLocaleTimeString("zh-CN", {
        hour12: false,
        timeZone: "Asia/Shanghai",
      }) +
      " 北京时间";
    render();
  } catch (e) {
    if (!data) showLogin();
    if (seq === serial) toast(e.message);
  }
}
$("signin").onsubmit = async (e) => {
  e.preventDefault();
  const form = e.target,
    btn = form.querySelector(".primary");
  btn.disabled = true;
  $("login-error").textContent = "";
  try {
    await api("login", Object.fromEntries(new FormData(form)));
    form.reset();
    await load();
  } catch (err) {
    $("login-error").textContent = err.message;
  } finally {
    btn.disabled = false;
  }
};
const sum = (rows, key = "calls") => rows.reduce((n, r) => n + r[key], 0);
const good = (r) => ["success", "succeeded"].includes(r.outcome);
const rate = (rows) =>
  sum(rows)
    ? ((sum(rows.filter(good)) / sum(rows)) * 100).toFixed(1) + "%"
    : "—";
const avg = (rows) =>
  sum(rows)
    ? Math.round(sum(rows, "elapsed") / sum(rows)).toLocaleString() + " ms"
    : "—";
function segments(values, current, type) {
  return (
    '<div class="segments">' +
    values
      .map(([k, v]) =>
        button(
          type + ":" + k,
          v,
          String(current) === String(k) ? "selected" : "",
        ),
      )
      .join("") +
    "</div>"
  );
}
function range() {
  return segments(
    [
      [1, "今天"],
      [7, "近 7 天"],
      [30, "近 30 天"],
    ],
    days,
    "days",
  );
}
function head(title, sub = "", right = "") {
  return `<div class="heading"><div><h1>${title}</h1>${sub ? "<p>" + sub + "</p>" : ""}</div>${right}</div>`;
}
function cards(rows) {
  const count = (s) => sum(rows.filter((r) => r.service === s));
  const cards = [
    ["联网搜索", count("search"), "次搜索请求", "search", ""],
    ["独立沙箱", count("sandbox"), "个已结束任务", "code", "blue"],
    [
      "成功率",
      rate(rows),
      "成功 " + sum(rows.filter(good)) + " / 共 " + sum(rows) + " 次",
      "check",
      "purple",
    ],
    page() === "overview"
      ? [
          "有效 Token",
          data.tokens.length,
          "覆盖 " + new Set(data.tokens.map((k) => k.name)).size + " 个 Agent",
          "key",
          "gold",
        ]
      : ["平均耗时", avg(rows), "包含沙箱排队时间", "time", "gold"],
  ];
  return (
    '<div class="grid cards">' +
    cards
      .map(
        ([name, value, note, key, color]) =>
          `<section class="panel kpi"><div class="row">${name}${badge(key, color)}</div><strong>${value}</strong><small>${note}</small></section>`,
      )
      .join("") +
    "</div>"
  );
}
function chart(rows) {
  const labels = data.dates;
  const values = labels.map((d) =>
    ["search", "sandbox"].map((s) =>
      sum(rows.filter((r) => r.day === d && r.service === s)),
    ),
  );
  const top = Math.max(4, Math.ceil(Math.max(...values.flat()) / 4) * 4);
  const w = Math.max(
    260,
    Math.round(
      $("view").clientWidth *
        (page() === "overview" && innerWidth > 930 ? 0.54 : 0.9),
    ) - 35,
  );
  const step = (w - 36) / labels.length,
    bar = Math.min(35, step * 0.31);
  let svg = "";
  for (let i = 0; i < 5; i++)
    svg += `<line x1="30" y1="${12 + i * 41}" x2="${w}" y2="${12 + i * 41}"/><text x="24" text-anchor="end" y="${16 + i * 41}">${(top * (4 - i)) / 4}</text>`;
  values.forEach(([a, b], i) => {
    const x = 30 + step * (i + 0.5);
    const label = labels[i].slice(5).replace("-", "/");
    if (i % Math.max(1, Math.ceil(39 / step)) === 0)
      svg += `<text x="${Math.max(39, x)}" y="201" text-anchor="middle">${label}</text>`;
    [a, b].forEach((v, j) => {
      const height = (v * 164) / top;
      if (v)
        svg += `<rect x="${x + (j ? 1 : -bar - 1)}" y="${176 - height}" width="${bar}" height="${height}" rx="${Math.min(4, bar / 3)}" fill="${j ? "#6386ed" : "#11a38d"}"><title>${label} · ${j ? "沙箱" : "搜索"} ${v} 次</title></rect>`;
    });
  });
  if (!sum(rows))
    svg += `<text x="${w / 2}" y="74" text-anchor="middle">所选时段暂无调用</text>`;
  return `<section class="panel"><div class="row"><h2>调用趋势</h2><div class="legend"><span>搜索</span><span>沙箱</span></div></div><svg role="img" aria-label="按日统计搜索与沙箱调用次数" class="chart" viewBox="0 0 ${w} 210">${svg}</svg></section>`;
}
function health() {
  return `<section class="panel"><div class="row"><h2>服务状态</h2></div>${["search", "sandbox"].map((s) => `<a class="service" href="https://${s}.naturedao.tech/docs" target="_blank" rel="noopener">${s === "search" ? badge("search") : badge("code", "blue")}<div><h3>${names[s]}</h3><p>${s}.naturedao.tech</p></div><span class="dot ${data.services[s] ? "" : "bad"}">${data.services[s] ? "正常" : "不可用"}</span></a>`).join("")}<div class="foot"><span class="muted">搜索供应商　<strong>${label(data.config.provider)}</strong></span><a href="#provider">配置 →</a></div></section>`;
}
function table(headers, rows, empty = "暂无调用记录") {
  return `<div class="tablewrap"><table><thead><tr>${headers.map((h) => "<th>" + h + "</th>").join("")}</tr></thead><tbody>${rows.length ? rows.map((row) => "<tr>" + row.map((s) => "<td>" + s + "</td>").join("") + "</tr>").join("") : `<tr><td class="empty" colspan="${headers.length}">${empty}</td></tr>`}</tbody></table></div>`;
}
function groupRows(rows, detail = false) {
  const groups = new Map();
  for (const r of rows) {
    const key = JSON.stringify(
      detail
        ? [r.day, r.service, r.agent, r.backend, r.outcome]
        : [r.agent, r.service],
    );
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r);
  }
  const sets = [...groups.values()].sort(
    (a, b) =>
      Math.max(...b.map((r) => r.latest)) - Math.max(...a.map((r) => r.latest)),
  );
  return table(
    detail
      ? ["日期", "Agent", "服务", "供应商 / 环境", "结果", "次数", "平均耗时"]
      : [
          "Agent",
          "服务",
          "调用次数",
          "成功率",
          "平均耗时",
          "最近调用（北京时间）",
        ],
    sets.slice(0, detail ? sets.length : 6).map((rs) => {
      const r = rs[0];
      const shared = [esc(r.agent), label(r.service)];
      return detail
        ? [
            r.day,
            ...shared,
            label(r.backend),
            `<span class="${good(r) ? "" : "red"}">${label(r.outcome)}</span>`,
            sum(rs),
            avg(rs),
          ]
        : [
            ...shared,
            sum(rs),
            rate(rs),
            avg(rs),
            dateTime(Math.max(...rs.map((i) => i.latest))),
          ];
    }),
  );
}
function overview() {
  return (
    head("服务概览", "查看搜索与沙箱的运行情况", range()) +
    cards(data.rows) +
    '<div class="grid split">' +
    chart(data.rows) +
    health() +
    '</div><section class="panel"><div class="row"><h2>Agent 调用概况</h2><span class="grow"></span><a class="link" href="#usage">全部统计 →</a></div>' +
    groupRows(data.rows) +
    "</section>"
  );
}
function usage() {
  const rows = data.rows.filter(
    (r) => filter === "all" || r.service === filter,
  );
  return (
    head(
      "调用统计",
      "按北京时间汇总。搜索按已认证请求计数，沙箱按已结束任务计数。",
      range(),
    ) +
    cards(data.rows) +
    chart(data.rows) +
    `<section class="panel" style="margin-top:18px"><div class="row"><h2>调用明细</h2><span class="grow"></span>${segments(
      [
        ["all", "全部"],
        ["search", "搜索"],
        ["sandbox", "沙箱"],
      ],
      filter,
      "service",
    )}</div>${groupRows(rows, true)}<p class="help" style="margin-top:22px">从统计功能上线起记录。未认证请求、状态轮询与后台连接测试不计入。沙箱取消、超时和脚本失败均不计为成功。</p></section>`
  );
}
function tokenPage() {
  return (
    head(
      "Token 管理",
      "每个 Agent 按服务单独授权，密钥只在签发时显示。",
      button("issue", icon("plus") + "签发 Token", "primary"),
    ) +
    `<section class="panel"><div class="row"><h2>有效凭据 · ${data.tokens.length}</h2><span class="grow"></span>${segments(
      [
        ["all", "全部"],
        ["search", "搜索"],
        ["sandbox", "沙箱"],
      ],
      filter,
      "service",
    )}</div>${table(["Agent", "授权服务", "指纹", "签发时间（北京时间）", "操作"], data.tokens.map((t, i) => (filter === "all" || t.service === filter ? [esc(t.name), label(t.service), `<code>${esc(t.fingerprint)}</code>`, dateTime(t.created), button("rotate:" + i, "轮换", "text") + button("revoke:" + i, "撤销", "text red")] : null)).filter(Boolean), "暂无有效 Token")}</section><p class="help" style="margin-top:18px">请求头使用 <code>Authorization: Bearer &lt;Token&gt;</code>。轮换会使旧 Token 立即失效，请先取回未完成的沙箱任务结果。</p>`
  );
}
function provider() {
  const c = data.config;
  return (
    head(
      "搜索配置",
      "切换供应商后，所有 Agent 仍使用原来的搜索地址和 Token。",
    ) +
    `<div class="grid split"><form class="panel form" id="provider-form"><h2>默认搜索供应商</h2><div class="options">${[
      ["searxng", "自建搜索 · Bing"],
      ["tavily", "外部 API · 按量计费"],
    ]
      .map(
        ([s, h]) =>
          `<label class="option"><input type="radio" name="provider" value="${s}" ${s === c.provider ? "checked" : ""}><span>${label(s)}<small>${h}</small></span></label>`,
      )
      .join("")}</div>
 <div class="rule"></div><div class="row"><h3>Tavily 连接配置</h3><span class="grow"></span><small>${c.has_key ? "已保存加密密钥" : "尚未配置密钥"}</small></div>
 <label>API 地址<input name="url" type="url" value="${esc(c.url)}" required maxlength="512"><small>填写 HTTPS 根地址，服务自动追加 /search。</small></label>
 <label>API Key<input type="password" autocomplete="new-password" name="key" maxlength="512" placeholder="${c.has_key ? "留空保留原密钥，修改地址时请重新填写" : "tvly-…"}"></label>
 ${c.has_key ? '<label><input type="checkbox" name="clear"> 清除已保存的密钥</label>' : ""}
 <label><input type="checkbox" name="fallback" ${c.fallback ? "checked" : ""}> Tavily 不可用时转用 SearXNG<small>仅在 Tavily 模式生效。遇到超时、限流或服务错误时，会将同一查询发给备用引擎。</small></label>
 <div class="actions">${button("test", "测试连接")}<button class="primary">保存配置</button></div><div class="feedback" role="status" id="feedback"></div></form>
 <div><section class="panel help"><h2>当前生效</h2><div class="service">${badge("search")}<div><h3>${label(c.provider)}</h3><p>联网搜索</p></div></div><p>Agent 调用地址</p><code>https://search.naturedao.tech/<wbr>v1/search</code><div class="rule"></div><h3>测试说明</h3><p>测试使用当前选中的供应商和表单内容，发送固定英文查询「Python programming」，不会更改线上配置。</p><p>Tavily 测试会发起一次真实请求，可能消耗额度。仅将密钥提交给你信任的服务地址。</p></section></div></div>`
  );
}
function render() {
  if (!data) return;
  const current = page();
  $("crumb").textContent = titles[current];
  document
    .querySelectorAll("nav a")
    .forEach((a) => a.classList.toggle("active", a.hash === "#" + current));
  $("view").innerHTML = { overview, provider, tokens: tokenPage, usage }[
    current
  ]();
}
const modal = $("modal");
modal.onclose = () => modal.replaceChildren();
function tokenDialog(action, i) {
  const item = data.tokens[i],
    issue = action === "issue";
  const verb = { issue: "签发", rotate: "轮换", revoke: "撤销" }[action];
  modal.innerHTML = `<form id="token-form" class="form"><h2>${verb} Token</h2>${issue ? `<label>Agent 名称<input autofocus name="name" required pattern="[a-zA-Z0-9_\\-]{1,48}" maxlength="48" placeholder="例如 analyst"><small>最多 48 个英文字母、数字、下划线或短横线</small></label><label>授权服务<select name="service"><option value="search">联网搜索</option><option value="sandbox" ${filter === "sandbox" ? "selected" : ""}>独立沙箱</option></select></label>` : `<p>确认${verb} <strong>${esc(item.name)}</strong> 的「${label(item.service)}」凭据？旧 Token 会立即失效，已运行的任务不会被自动取消。</p>`}<div class="feedback red" role="alert"></div><div class="actions">${button("close", "取消")}<button class="${action === "revoke" ? "danger" : "primary"}">确认${verb}</button></div></form>`;
  modal.showModal();
  const form = $("token-form");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const body = issue
      ? Object.fromEntries(new FormData(form))
      : {
          name: item.name,
          service: item.service,
          fingerprint: item.fingerprint,
        };
    const buttons = form.querySelectorAll("button");
    buttons.forEach((b) => (b.disabled = true));
    try {
      const result = await api("tokens", { ...body, action });
      if (result.token) {
        modal.innerHTML = `<h2>Token 已${verb}</h2><p>${esc(body.name)} · ${label(body.service)}</p><p>请立即保存到密钥管理器，关闭后将无法再次查看。</p><code id="secret"></code><div class="actions">${button("close", "已保存，关闭")}${button("copy", "复制 Token", "primary")}</div>`;
        $("secret").textContent = result.token;
      } else {
        modal.close();
        toast("Token 已撤销");
      }
      await load();
    } catch (err) {
      form.querySelector(".feedback").textContent = err.message;
    } finally {
      buttons.forEach((b) => (b.disabled = false));
    }
  };
}
async function configure(test) {
  const form = $("provider-form"),
    note = $("feedback");
  if (!form.reportValidity()) return;
  const fields = Object.fromEntries(new FormData(form));
  const payload = {
    ...fields,
    clear: !!fields.clear,
    fallback: !!fields.fallback,
    revision: data.config.revision,
  };
  if (!test && payload.clear && !confirm("确认永久清除已保存的 Tavily 密钥？"))
    return;
  const controls = form.querySelectorAll("button,input");
  controls.forEach((c) => (c.disabled = true));
  note.className = "feedback";
  note.textContent = test
    ? "正在测试 " + label(fields.provider) + "…"
    : "正在保存…";
  try {
    const result = await api(test ? "test" : "provider", payload);
    if (test)
      note.textContent =
        label(fields.provider) + " 连接成功 · " + result.ms + " ms";
    else {
      data.config = result;
      render();
      toast("配置已保存，后续请求使用 " + label(result.provider));
    }
  } catch (e) {
    note.className = "feedback red";
    note.textContent = e.message;
  } finally {
    controls.forEach((c) => (c.disabled = false));
  }
}
$("view").addEventListener("submit", (e) => {
  e.preventDefault();
  configure(false);
});
$("view").addEventListener("input", () => {
  if ($("feedback")) $("feedback").textContent = "";
});
document.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-action]");
  if (!btn) return;
  const [action, arg] = btn.dataset.action.split(":");
  if (action === "reveal") {
    const input = $("signin").elements.password;
    const visible = input.type === "text";
    input.type = visible ? "password" : "text";
    btn.innerHTML = icon(visible ? "eye" : "hide");
    btn.setAttribute("aria-label", visible ? "显示密码" : "隐藏密码");
  }
  if (action === "out") {
    try {
      await api("logout", {});
      showLogin();
    } catch (err) {
      toast(err.message);
    }
  }
  if (action === "refresh") {
    btn.disabled = true;
    await load();
    btn.disabled = false;
  }
  if (action === "days") {
    days = Number(arg);
    await load();
  }
  if (action === "service") {
    filter = arg;
    render();
  }
  if (action === "test") await configure(true);
  if (["issue", "rotate", "revoke"].includes(action)) tokenDialog(action, arg);
  if (action === "close") modal.close();
  if (action === "copy") {
    try {
      await navigator.clipboard.writeText($("secret").textContent);
      btn.textContent = "已复制";
    } catch {
      btn.textContent = "请手动复制";
    }
  }
});
window.addEventListener("hashchange", () => {
  filter = "all";
  modal.close();
  render();
  window.scrollTo(0, 0);
});
let resize;
window.addEventListener("resize", () => {
  clearTimeout(resize);
  resize = setTimeout(() => {
    if (data && ["usage", "overview"].includes(page())) render();
  }, 130);
});
load();
