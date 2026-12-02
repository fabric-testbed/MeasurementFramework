// MF web UI. Plain JS, no build step. All server data is inserted with
// textContent, never as HTML.
"use strict";

const $ = (sel) => document.querySelector(sel);
let session = null;

async function api(path, opts = {}) {
  const init = { credentials: "same-origin", headers: {} };
  if (opts.body !== undefined) {
    init.method = "POST";
    init.headers["Content-Type"] = "application/json";
    init.headers["X-MF-Requested"] = "1";
    init.body = JSON.stringify(opts.body);
  }
  const r = await fetch(path, init);   // relative: resolves under /mf/
  let data = null;
  try { data = await r.json(); } catch (e) { /* empty body */ }
  if (r.status === 401 && path !== "api/login") { showLogin(); }
  if (!r.ok) {
    const err = new Error((data && data.detail) || `HTTP ${r.status}`);
    err.status = r.status;
    throw err;
  }
  return data;
}

function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const c of children) if (c != null) e.append(c);
  return e;
}

function stateChip(state) {
  const cls = (state || "unknown").split(" ")[0];
  return el("span", { class: `state ${cls}`, text: state || "unknown" });
}

// Starts a job and waits for it, updating msgEl while it runs.
async function runJob(service, command, body, msgEl) {
  msgEl.classList.remove("error");
  msgEl.textContent = `${service} ${command}: starting...`;
  try {
    const { job_id } = await api(`api/services/${service}/${command}`, { body: body || {} });
    for (;;) {
      await new Promise((res) => setTimeout(res, 1500));
      const job = await api(`api/jobs/${job_id}`);
      if (job.state === "running") { msgEl.textContent = `${service} ${command}: running...`; continue; }
      const result = job.result || {};
      msgEl.textContent = `${service} ${command}: ${job.state}. ${result.msg || ""}`.trim();
      if (job.state !== "done") msgEl.classList.add("error");
      loadAudit();
      return result;
    }
  } catch (e) {
    msgEl.textContent = `${service} ${command}: ${e.message}`;
    msgEl.classList.add("error");
    return null;
  }
}

// ---------------------------------------------------------------- session

function showLogin() {
  session = null;
  $("#app").classList.add("hidden");
  $("#logout").classList.add("hidden");
  $("#who").textContent = "";
  $("#login").classList.remove("hidden");
}

function showApp() {
  $("#login").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#logout").classList.remove("hidden");
  $("#who").textContent = `${session.user}${session.admin ? " (admin)" : " (view only)"}`;
  $("#viewer-note").classList.toggle("hidden", session.admin);
  document.querySelectorAll(".admin-only").forEach((b) => { b.disabled = !session.admin; });
  loadServices();
  loadPromSettings();
  loadIperf(false);
  loadAudit();
}

$("#login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  $("#login-msg").textContent = "";
  try {
    session = await api("api/login", { body: { username: f.get("username"), password: f.get("password") } });
    ev.target.reset();
    showApp();
  } catch (e) {
    $("#login-msg").textContent = e.message;
  }
});

$("#logout").addEventListener("click", async () => {
  try { await api("api/logout", { body: {} }); } catch (e) { /* ignore */ }
  showLogin();
});

// ---------------------------------------------------------------- services

async function loadServices() {
  const box = $("#services");
  let services;
  try { services = await api("api/services"); } catch (e) { return; }
  box.replaceChildren();
  for (const s of services) {
    const msg = el("div", { class: "msg" });
    const buttons = el("div", { class: "row" });
    for (const cmd of s.commands) {
      if (s.panel || cmd === "update") continue;   // iperf and settings have their own panels
      buttons.append(el("button", {
        text: cmd[0].toUpperCase() + cmd.slice(1),
        onclick: async (ev) => {
          if (cmd === "stop" && !confirm(`Stop ${s.label}?`)) return;
          ev.target.disabled = true;
          await runJob(s.name, cmd, {}, msg);
          ev.target.disabled = false;
          loadServices();
        },
      }));
    }
    box.append(el("div", { class: "card" },
      el("div", { class: "row", style: "justify-content:space-between" }, el("h3", { text: s.label }), stateChip(s.state)),
      el("p", { text: s.description }),
      buttons, msg));
  }
}
$("#refresh-services").addEventListener("click", loadServices);

// ---------------------------------------------------------------- prometheus

async function loadPromSettings() {
  try {
    const v = await api("api/prometheus/settings");
    const f = $("#prom-form");
    for (const k of ["scrape_interval", "evaluation_interval", "retention_time"]) f.elements[k].value = v[k] || "";
  } catch (e) { /* not installed yet */ }
}

$("#prom-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  const settings = {};
  for (const [k, v] of f.entries()) if (String(v).trim()) settings[k] = String(v).trim();
  const btn = ev.target.querySelector("button");
  btn.disabled = true;
  await runJob("prometheus", "update", { settings }, $("#prom-msg"));
  btn.disabled = !session.admin;
  loadPromSettings();
  loadServices();
});

// ---------------------------------------------------------------- iperf

function fmtBps(bps) {
  if (bps == null) return "";
  const units = [["Gbit/s", 1e9], ["Mbit/s", 1e6], ["kbit/s", 1e3]];
  for (const [u, d] of units) if (bps >= d) return `${(bps / d).toFixed(2)} ${u}`;
  return `${Math.round(bps)} bit/s`;
}

function resultText(run) {
  const r = run.result || {};
  if (run.state === "failed" && r.error) return r.error;
  if (r.protocol === "udp") {
    return `${fmtBps(r.bits_per_second)}, jitter ${r.jitter_ms?.toFixed(3)} ms, loss ${r.lost_percent?.toFixed(2)}%`;
  }
  if (r.received_bits_per_second != null) {
    return `${fmtBps(r.received_bits_per_second)} received, ${r.retransmits ?? 0} retransmits`;
  }
  return "";
}

function fillNodeSelect(select, nodes) {
  const prev = select.value;
  select.replaceChildren(...nodes.map((n) => el("option", { value: n, text: n })));
  if (nodes.includes(prev)) select.value = prev;
}

async function loadIperf(refresh) {
  const msg = $("#iperf-msg");
  const result = await runJob("iperf", "info", { refresh: !!refresh }, msg);
  if (!result) return;
  msg.textContent = result.msg || "";
  const nodes = (result.nodes || []).map((n) => n.name);
  const f = $("#iperf-form");
  fillNodeSelect(f.elements.client, nodes);
  fillNodeSelect(f.elements.server, nodes);
  if (nodes.length > 1 && f.elements.client.value === f.elements.server.value) f.elements.server.value = nodes[1];

  const body = $("#iperf-runs");
  body.replaceChildren();
  for (const run of result.runs || []) {
    const p = run.params || {};
    const settings = `${p.protocol || "tcp"}, ${p.duration}s, ${p.parallel || 1} stream(s)` +
      (p.bandwidth ? `, ${p.bandwidth}` : "") + (p.reverse ? ", reverse" : "");
    const stop = (run.state === "running" || run.state === "starting") && session.admin
      ? el("button", { text: "Stop", onclick: async () => { await runJob("iperf", "stop", { run_id: run.id }, msg); loadIperf(true); } })
      : null;
    body.append(el("tr", {},
      el("td", { text: `${run.id}\n${run.started || ""}`, style: "white-space:pre" }),
      el("td", { text: `${p.client} → ${p.server} (${run.server_ip || "?"})` }),
      el("td", { text: settings }),
      el("td", {}, stateChip(run.state)),
      el("td", { text: resultText(run) }),
      el("td", {}, stop)));
  }
}

$("#iperf-refresh").addEventListener("click", () => loadIperf(true));

$("#iperf-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target.elements;
  const body = {
    client: f.client.value, server: f.server.value, protocol: f.protocol.value,
    duration: Number(f.duration.value), parallel: Number(f.parallel.value), reverse: f.reverse.checked,
  };
  if (f.bandwidth.value.trim()) body.bandwidth = f.bandwidth.value.trim();
  if (body.client === body.server) { $("#iperf-msg").textContent = "Pick two different nodes."; return; }
  const btn = ev.target.querySelector("button");
  btn.disabled = true;
  await runJob("iperf", "start", body, $("#iperf-msg"));
  btn.disabled = !session.admin;
  loadIperf(false);
});

// ---------------------------------------------------------------- audit

async function loadAudit() {
  let rows;
  try { rows = await api("api/audit"); } catch (e) { return; }
  $("#audit").replaceChildren(...rows.slice(0, 30).map((r) => el("tr", {},
    el("td", { text: (r.time || "").replace("T", " ").replace("+00:00", "") }),
    el("td", { text: r.user || "" }),
    el("td", { text: [r.action, r.service, r.command].filter(Boolean).join(" ") }),
    el("td", { text: r.detail && Object.keys(r.detail).length ? JSON.stringify(r.detail) : "" }))));
}

// ---------------------------------------------------------------- start

(async () => {
  try {
    session = await api("api/session");
    showApp();
  } catch (e) {
    showLogin();
  }
})();
