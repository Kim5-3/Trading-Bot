"use strict";
// Static app: reads JSON files published by the bot (data/*.json). No secrets live here.

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 2) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d));
const money = (v) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "—" : (Number(v) < 0 ? "−$" : "$") + Math.abs(Number(v)).toFixed(2));
const when = (iso) => (iso ? new Date(iso).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");
const ago = (iso) => { if (!iso) return "—"; const m = Math.round((Date.now() - new Date(iso)) / 60000); return m < 1 ? "just now" : m < 60 ? m + " min ago" : m < 1440 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " d ago"; };
const cap = (s) => (s ? String(s)[0].toUpperCase() + String(s).slice(1) : "—");
const kv = (k, v, cls = "") => `<div class="kv"><div class="k">${esc(k)}</div><div class="v ${cls}">${esc(v)}</div></div>`;
const pct = (v) => (v === null || v === undefined ? "—" : v + "%");
const ci = (c, suffix = "") => (c ? `${c[0]}${suffix} … ${c[1]}${suffix}` : "—");

let status = null;
let tracking = null;        // tracking.json for the dashboard (forward-test statuses), refreshed every few minutes
let trackingAt = 0;

// ---------------------------------------------------------------- theme (Auto follows the iPhone setting)
const THEME_KEY = "gold_theme";
function applyTheme(mode = localStorage.getItem(THEME_KEY) || "auto") {
  if (mode === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = mode;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim() || "#15181d";
}
applyTheme();
window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => applyTheme());
const regimeStudies = {};   // timeframe -> regimes_<tf>.json (research), loaded once
let tab = "signal";
let selectedTf = localStorage.getItem("gold_tf");

async function load(name) {
  const res = await fetch(`data/${name}?t=${Date.now()}`, { cache: "no-store" });
  if (!res.ok) throw new Error(res.status === 404 ? "not-found" : "HTTP " + res.status);
  return res.json();
}

// ---------------------------------------------------------------- tabs
document.querySelectorAll(".tabbar button").forEach((b) => b.addEventListener("click", () => {
  tab = b.dataset.tab;
  document.querySelectorAll(".tabbar button").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== "tab-" + tab));
  window.scrollTo(0, 0);
  if (location.hash !== "#" + tab) history.replaceState(null, "", "#" + tab);
  refresh();
}));
function openTabFromHash() {
  const b = document.querySelector(`.tabbar button[data-tab="${location.hash.slice(1)}"]`);
  if (b && b.dataset.tab !== tab) b.click();
}
window.addEventListener("hashchange", openTabFromHash);

// ---------------------------------------------------------------- header
// Gold hours in New York time (same rule as the bot): closed Fri 17:00 -> Sun 18:00, daily break 17:00-18:00.
function marketShouldBeOpen(date = new Date()) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short",
    hour: "numeric", hourCycle: "h23" }).formatToParts(date).map((x) => [x.type, x.value]));
  const h = Number(p.hour), d = p.weekday;
  if (d === "Sat" || (d === "Fri" && h >= 17) || (d === "Sun" && h < 18)) return false;
  return h !== 17;
}

function renderHeader() {
  const s = status, m = s.market || {};
  const age = (Date.now() - new Date(s.updated_at)) / 60000;
  // late = no fresh run although the market is (or should be) open - also catches "closed" data left over
  // from before the market reopened
  const late = age > 40 && (m.state !== "closed" || marketShouldBeOpen());
  const state = late ? "late" : m.state;
  $("conn").className = "conn " + ({ open: "ok", closed: "idle", break: "idle", stale: "warn", late: "warn", error: "bad" }[state] || "");
  $("conn-text").textContent = late ? `Bot last ran ${ago(s.updated_at)}` : `${m.message || ""} · updated ${ago(s.updated_at)}`;
  if (s.price) {
    $("price").textContent = num(s.price.bid);
    $("price-sub").textContent = `spread ~${num(s.price.spread)} · ${s.data_source}`;
  } else { $("price").textContent = "—"; $("price-sub").textContent = s.data_source || ""; }
}

function banners() {
  const s = status, out = [];
  if (s.data_source === "demo") out.push(`<div class="banner">Demo data – synthetic prices, not the real market.</div>`);
  const e = s.events || {};
  if (e.blocking) out.push(`<div class="banner warn">📅 <b>${esc(e.blocking.name)}</b> at ${esc(when(e.blocking.time))} – new signals paused (${e.window.before} min before → ${e.window.after} min after).</div>`);
  else if (e.warning) out.push(`<div class="banner warn">📅 <b>${esc(e.warning.name)}</b> soon: ${esc(when(e.warning.time))}</div>`);
  const pr = s.protection;
  if (pr && PROT_STATE[pr.state] === "fail") out.push(`<div class="banner bad">🛡️ <b>${esc(pr.state)}</b> – ${esc(pr.reason)}</div>`);
  else if (pr && pr.state === "CAUTION") out.push(`<div class="banner warn">🛡️ <b>Caution</b> – ${esc(pr.reason)}</div>`);
  (s.errors || []).forEach((x) => out.push(`<div class="banner bad">${esc(x)}</div>`));
  (s.data_warnings || []).forEach((x) => out.push(`<div class="banner warn">Data check: ${esc(x)}</div>`));
  (s.data_notes || []).forEach((x) => out.push(`<div class="banner">Note: ${esc(x)}</div>`));
  if (s.data_backup) out.push(`<div class="banner warn">${esc(s.data_backup)} Prices may differ slightly from usual.</div>`);
  if (s.market && s.market.state === "stale") out.push(`<div class="banner warn">${esc(s.market.message)} – no new signals until data is live.</div>`);
  const age = (Date.now() - new Date(s.updated_at)) / 60000;
  if (age > 40 && marketShouldBeOpen()) out.push(`<div class="banner warn">The bot has not run for ${Math.round(age)} min although the market is open. Data shown may be old – check the cron-job.org timer or press Run workflow on GitHub.</div>`);
  $("banners").innerHTML = out.join("");
}

// ---------------------------------------------------------------- why no signal (candle diary)
const WHY_LABEL = { signal: "Signals sent", no_trade: "Blocked by a rule (NO TRADE)", late: "Found too late (missed run)",
  htf: "Against the higher-timeframe trend", filter: "Stopped by a safety filter", near: "Close calls (one vote short)", weak: "No setup" };
function whyHtml() {
  const d = status.diary;
  if (!d || !d.week || !d.week.checked) return "";
  const row = (k) => `<tr><td>${esc(WHY_LABEL[k])}</td><td class="r">${d.day.counts[k]}</td><td class="r">${d.week.counts[k]}</td></tr>`;
  const recent = d.week.recent || [];
  return `<h3 class="mt">Why no signal</h3>
    <p class="small">${esc(d.day.headline)} in the last 24 hours.</p>
    <table class="brk"><thead><tr><th>Candles checked</th><th class="r">24 h</th><th class="r">7 days</th></tr></thead><tbody>
      ${Object.keys(WHY_LABEL).filter((k) => d.week.counts[k]).map(row).join("")}
      <tr><td><b>Total</b></td><td class="r"><b>${d.day.checked}</b></td><td class="r"><b>${d.week.checked}</b></td></tr></tbody></table>
    ${recent.length ? `<h3 class="mt">Closest setups this week</h3><ul class="reasons small">${recent.map((r) => `<li><b>${esc(r.direction || "—")} ${esc(r.timeframe)} ${r.score}/6</b> · ${esc(when(r.candle_time))}<br>
      ${esc(r.kind === "near" && r.missing ? "Missing: " + r.missing : (r.reason || WHY_LABEL[r.kind]))}</li>`).join("")}</ul>` : ""}
    <p class="hint">Each closed candle is checked once. A quiet week with close calls means the bot is working and waiting; no candles checked means it isn't running.</p>`;
}

// ---------------------------------------------------------------- system health (shared by Today and More)
function health() {
  const s = status, out = [];
  const add = (check, state, detail) => out.push({ check, state, detail });
  const age = (Date.now() - new Date(s.updated_at)) / 60000, open = marketShouldBeOpen();
  if (!open) add("Bot schedule", "info", `Market closed – last run ${ago(s.updated_at)}`);
  else if (age <= 25) add("Bot schedule", "ok", `Last run ${ago(s.updated_at)} (every 15 min)`);
  else if (age <= 40) add("Bot schedule", "warn", `Last run ${ago(s.updated_at)} – a run may have been skipped`);
  else add("Bot schedule", "fail", `No run for ${Math.round(age)} min – check the cron-job.org timer or press Run workflow on GitHub`);
  if ((s.errors || []).length) add("Last run", "fail", s.errors.join("; "));
  else if (s.last_success_at && s.updated_at && new Date(s.updated_at) - new Date(s.last_success_at) > 20 * 60000)
    add("Last run", "warn", `Last fully successful run ${ago(s.last_success_at)}`);
  else add("Last run", "ok", "Completed without errors");
  const m = s.market || {};
  if (m.state === "stale") add("Price data", "fail", m.message || "Price data is old");
  else if (s.price) add("Price data", "ok", `${s.data_source}, price ${Math.round(s.price.age_minutes ?? 0)} min old at the last run`);
  if (s.data_backup) add("Data source", "warn", s.data_backup);
  const dw = s.data_warnings || [];
  add("Data checks", dw.length ? "warn" : "ok", dw.length ? dw.join("; ")
    : "No missing candles, jumps or stuck prices; timeframes and live price agree");
  (s.data_notes || []).forEach((x) => add("Market gap", "info", x));
  const src = (s.events && s.events.sources) || [];
  const bad = src.filter((x) => /blocked|unavailable|fail|error|stale/i.test(x));
  const covered = ((s.events && s.events.coverage) || []).length && s.events.coverage.every((c) => c.state === "ok");
  // A blocked download only matters if the dates it would give are missing; the News dates check below says so.
  if (bad.length && covered) add("News calendar", "info", bad.map((x) => x.replace(/; add CPI\/NFP dates to events\.yaml$/, "")).join("; ")
    + " – the dates typed into events.yaml are used instead");
  else add("News calendar", bad.length ? "warn" : "ok", bad.length ? bad.join("; ") : (src.join("; ") || "Loaded"));
  const cov = (s.events && s.events.coverage) || [];
  if (cov.length) {
    const short = cov.filter((c) => c.state !== "ok");
    add("News dates", short.some((c) => c.state === "fail") ? "fail" : short.length ? "warn" : "ok",
      short.length ? short.map(coverText).join("; ") + " – add the next dates (Calendar tab)"
        : `All kinds of news covered for at least 30 days (until ${dshort(cov.reduce((a, c) => (c.last < a ? c.last : a), cov[0].last))})`);
  }
  (s.reminders || []).forEach((r) => add(r.name, r.state, `${daysText(r.days_left)} (${r.date})` + (r.state !== "ok" && r.note ? ` – ${r.note}` : "")));
  const pr = s.protection;
  if (pr) add("Account protection", PROT_STATE[pr.state] || "info", `${pr.state}: ${pr.reason}`);
  add("Telegram alerts", s.telegram ? "ok" : "warn", s.telegram ? "On" : "Off – no phone alerts");
  return out;
}

const PROT_STATE = { NORMAL: "ok", CAUTION: "warn", "MARGIN WARNING": "warn", "DAILY LOSS LIMIT": "fail", "WEEKLY LOSS LIMIT": "fail", "TRADING DISABLED": "fail" };
const STATE_CLS = { ok: "good-text", warn: "warn-text", fail: "bad-text", info: "muted" };
const dshort = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "—");
function daysText(n) {
  if (n == null) return "no dates";
  if (n < 0) return `ran out ${-n} day${n === -1 ? "" : "s"} ago`;
  return n === 0 ? "runs out today" : n === 1 ? "runs out tomorrow" : `${n} days left`;
}
function coverText(c) {
  return c.last == null ? `${c.label}: no dates` : `${c.label}: ${daysText(c.days_left)} (last ${dshort(c.last)})`;
}

function healthSummary(items) {
  const fails = items.filter((i) => i.state === "fail").length, warns = items.filter((i) => i.state === "warn").length;
  if (fails) return { cls: "bad-text", text: `${fails} problem${fails > 1 ? "s" : ""}` + (warns ? `, ${warns} warning${warns > 1 ? "s" : ""}` : "") };
  if (warns) return { cls: "warn-text", text: `${warns} warning${warns > 1 ? "s" : ""}` };
  return { cls: "good-text", text: "All normal" };
}

const MARK = { ok: "✓", fail: "✗", warn: "!", info: "•", manual: "☐" };
function checklistHtml(items) {
  return `<ul class="checklist">${items.map((i) => `<li class="ck-${esc(i.state)}"><span class="mark">${MARK[i.state] || "•"}</span>
    <div><b>${esc(i.check)}</b><div class="small">${esc(i.detail)}</div></div></li>`).join("")}</ul>`;
}

// ---------------------------------------------------------------- today (dashboard facts under the hallmark)
let paperSignals = null;
async function loadTracking() {
  if (Date.now() - trackingAt < 5 * 60000) return;
  trackingAt = Date.now();
  try { tracking = await load("tracking.json"); } catch (e) { /* not published yet */ }
  if (pLoad(PKEY).start) { try { paperSignals = await load("signals.json"); } catch (e) { /* none */ } }
  if (tab === "signal") renderToday();
}

function renderToday() {
  const s = status, lines = [];
  const line = (what, val, sub = "", cls = "") => lines.push(`<div class="line"><div class="what">${esc(what)}</div>
    <div class="val ${cls}">${val}${sub ? `<span class="small">${sub}</span>` : ""}</div></div>`);
  const ls = s.latest_signal;
  if (ls) {
    const res = ls.outcome === "OPEN" ? (ls.invalidated_at ? "open, invalidated" : "open") : `${ls.outcome}${ls.r_multiple == null ? "" : ` ${num(ls.r_multiple)}R`}`;
    line("Latest signal", `<a href="#history">${esc(ls.direction)} ${esc(ls.timeframe)} #${esc(ls.id)}</a>`, `${esc(ago(ls.created_at))} · ${esc(res)}`,
      ls.direction === "BUY" ? "good-text" : "bad-text");
  } else line("Latest signal", "None yet");
  const dd = s.diary && s.diary.day;
  if (dd && dd.checked) line("Last 24 hours", dd.counts.signal ? "Signal sent" : "No signal",
    esc(dd.headline.replace(/^No signal: /, "")), dd.counts.signal ? "good-text" : "");
  const up = ((s.events || {}).upcoming || [])[0];
  line("Next news", up ? esc(up.name) : "None in the next 7 days", up ? esc(when(up.time)) : "");
  if (pLoad(PKEY).start && paperSignals) {
    const pr = paperRun(paperSignals, pLoad(PKEY), paperCtx()), chg = pr.balance - pr.start;
    line("Paper account", `<a href="#journal">${esc(money(pr.balance))}</a>`, `${chg >= 0 ? "+" : ""}${esc(money(chg))} since ${esc(String(pLoad(PKEY).since).slice(0, 10))}`,
      chg >= 0 ? "good-text" : "bad-text");
  }
  const pr = s.protection;
  if (pr) line("Account protection", `<a href="#more">${esc(pr.state)}</a>`, esc(pr.reason), STATE_CLS[PROT_STATE[pr.state]] || "");
  const sum = healthSummary(health());
  line("System", `<a href="#more">${esc(sum.text)}</a>`, `last run ${esc(ago(s.updated_at))}`, sum.cls);
  if (tracking && tracking.setups) {
    Object.entries(tracking.setups).forEach(([name, v]) => {
      const pr = v.promotion;
      if (pr) line(name, `<a href="#results">${esc(pr.status)}</a>`, `${pr.closed} of 100 closed trades`);
    });
  }
  $("today-card").innerHTML = lines.join("");
}

// ---------------------------------------------------------------- signal tab
function renderSignal() {
  banners();
  const tfs = Object.keys(status.timeframes || {});
  if (!tfs.length) {
    $("tf-chips").innerHTML = "";
    $("signal-card").className = "card signal WAIT";
    $("signal-card").innerHTML = `<div class="action">—</div><div class="sub">${esc(status.market ? status.market.message : "Waiting for the first run")}</div>`;
    ["plan-card", "entry-card"].forEach((id) => $(id).classList.add("hidden"));
    $("analysis-card").innerHTML = ""; $("tech-card").innerHTML = "";
    return;
  }
  if (!selectedTf || !tfs.includes(selectedTf)) selectedTf = tfs.includes(status.primary_timeframe) ? status.primary_timeframe : tfs[0];
  $("tf-chips").innerHTML = tfs.map((tf) => {
    const f = status.timeframes[tf].final_action;
    const mark = f === "BUY" ? " ▲" : f === "SELL" ? " ▼" : f === "NO TRADE" ? " ⦸" : "";
    return `<button class="${tf === selectedTf ? "active" : ""}" data-tf="${esc(tf)}">${esc(tf)}${mark}</button>`;
  }).join("");
  $("tf-chips").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    selectedTf = b.dataset.tf; localStorage.setItem("gold_tf", selectedTf); renderSignal();
  }));

  const t = status.timeframes[selectedTf];
  if (!t || !t.analysis) {
    $("signal-card").className = "card signal WAIT";
    $("signal-card").innerHTML = `<div class="action">—</div><div class="sub">${esc((t && t.error) || "No analysis")}</div>`;
    $("plan-card").classList.add("hidden"); $("entry-card").classList.add("hidden");
    $("analysis-card").innerHTML = ""; $("tech-card").innerHTML = "";
    return;
  }
  const a = t.analysis, p = t.plan, fin = t.final_action;
  let sub;
  if (fin === "NO TRADE") sub = `${a.action} setup blocked: ${t.final_reason}`;
  else if (fin === "BUY" || fin === "SELL") sub = `Strong setup · score ${a.score}/6`;
  else if (t.final_reason) sub = `${a.direction} ${a.score}/6 but: ${t.final_reason}`;
  else if (a.grade === "moderate") sub = `Moderate ${a.direction} setup (${a.score}/6) – needs more confirmation`;
  else sub = `No qualified setup (best ${a.score}/6)`;
  $("signal-card").className = "card signal " + fin.replace(" ", "_") + ((fin === "BUY" || fin === "SELL") && t.fresh ? " fresh" : "");
  $("signal-card").innerHTML = `<div class="stamp">
    <div class="action">${esc(fin)}</div>
    <div class="sub">${esc(sub)}</div>
    <div class="meter" role="img" aria-label="${a.score} of 6 votes">${[1, 2, 3, 4, 5, 6].map((i) => `<i class="${i <= a.score ? "on" : ""}"></i>`).join("")}</div>
    <div class="sub small">${esc(selectedTf)} candle closed ${esc(ago(t.last_closed_candle))}${t.fresh ? "" : " – too old to signal"}</div></div>`;
  renderToday();

  renderEntry(t.active_signal, t.execution);

  if (p) {
    const ok = p.status === "OK", cls = p.direction === "BUY" ? "buy" : "sell";
    $("plan-card").classList.remove("hidden");
    $("plan-card").innerHTML = `
      <h3>Entry, stop & target · ${esc(p.direction)}</h3>
      <div class="status ${ok ? "ok" : "no"}">${esc(p.status_text)}</div>
      ${!t.fresh && t.active_signal ? `<p class="hint warn-text">This plan is recalculated at the latest price. The bot's actual signal is #${esc(t.active_signal.id)} above – use its entry, stop and target.</p>` : ""}
      ${p.candidate ? `<p class="hint good-text">⭐ Matches the best research candidate (BUY + no chasing): +0.44R per trade in 2020–2026 research, not proven yet. Tracked live in Results → Forward test.</p>` : ""}
      ${p.entry_limit ? `<p class="hint">Don't enter ${p.direction === "BUY" ? "above" : "below"} <b>${num(p.entry_limit)}</b> – after that the trade is too late.</p>` : ""}
      <div class="grid">
        ${kv("Entry", num(p.entry), cls)}${kv("Reward : risk", `1:${p.reward_risk} (net 1:${p.net_reward_risk})`)}
        ${kv("Stop loss", num(p.sl), "sell")}${kv("Take profit", num(p.tp), "buy")}
        ${kv("Stop based on", p.sl_basis)}${kv("Stop distance", "$" + num(p.sl_distance))}
        ${p.lots !== undefined ? kv("Lot size", ok ? p.lots : "—") + kv("Allowed risk", money(p.risk_amount)) +
          kv("Potential loss", ok ? money(p.potential_loss) : "—") + kv("Potential profit", ok ? money(p.potential_profit) : "—") : ""}
      </div>
      ${p.lots === undefined ? `<p class="hint">Lot size and $ amounts are kept off the public site – they are in your Telegram alert, or use the calculator below.</p>` : ""}
      ${p.status === "NO_TRADE_RISK_LIMIT" ? `<p class="hint">At this stop, your broker's smallest lot (0.01) would lose more than your risk limit${p.min_lot_risk !== undefined ? ` (${money(p.min_lot_risk)} vs ${money(p.risk_amount)})` : ""}. Recorded for statistics only.</p>` : ""}
      ${p.status === "NO_TRADE_MARGIN" ? `<p class="hint">Margin for this size would be more than allowed for your balance.</p>` : ""}
      ${a.invalidation && a.invalidation.length ? `<p class="hint"><b>Invalid if:</b> ${a.invalidation.map(esc).join(" · ")}</p>` : ""}
      <p class="hint">Costs included: spread ~${num(p.spread)}, slippage ${num(p.slippage)}, commission ${money(p.commission_per_lot)}/lot. Real losses can exceed this in fast markets.</p>
      ${p.loss_per_lot > 0 ? calcHtml() : ""}`;
    if (p.loss_per_lot > 0) bindCalc(p);
  } else if (t.active_signal) {
    // No NEW setup on this candle, but an earlier signal is still open: its execution check card says it all.
    $("plan-card").classList.add("hidden");
  } else {
    // No setup now: say where the entry and stop loss will appear, so an empty screen is not confusing.
    $("plan-card").classList.remove("hidden");
    $("plan-card").innerHTML = `
      <h3>Entry, stop & target</h3>
      <p class="small">No signal right now – nothing to enter. When a 5/6 setup appears, this card shows the
      <b>entry</b>, <b>stop loss</b>, <b>take profit</b> and lot size, and Telegram sends the same at once.</p>
      <p class="hint">Signals need 5 of 6 votes with the ${esc(a.htf || "higher")} trend agreeing – about 1–2 a week,
      none in choppy weeks. Past signals with their levels are in the History tab.</p>${whyHtml()}`;
  }

  const st = a.structure || {};
  const reasons = a.direction === "SELL" ? a.bear_reasons : a.bull_reasons;
  const chart = (a.chart_patterns || []).map((c) => `${c.name} (${c.status})`);
  $("analysis-card").innerHTML = `
    <h3>Market analysis · ${esc(selectedTf)}</h3>
    <div class="grid">
      ${kv("Trend", cap(a.trend), a.trend === "bullish" ? "buy" : a.trend === "bearish" ? "sell" : "")}
      ${kv(`Higher TF (${a.htf})`, cap(a.htf_trend), a.htf_trend === "bullish" ? "buy" : a.htf_trend === "bearish" ? "sell" : "")}
      ${kv("Regime", (a.regime_info && a.regime_info.label) || cap(a.regime))}${kv("Structure", cap(st.trend) + (st.choch ? " · CHoCH " + st.choch : st.bos ? " · BOS " + st.bos : ""))}
      ${kv("Support", num(st.support) + (st.support_touches ? ` (${st.support_touches}×)` : ""))}
      ${kv("Resistance", num(st.resistance) + (st.resistance_touches ? ` (${st.resistance_touches}×)` : ""))}
      ${kv("Candle patterns", a.patterns.length ? a.patterns.map((x) => x.name).join(", ") : "None")}
      ${kv("Chart patterns", chart.length ? chart.join(", ") : "None")}
    </div>
    ${regimeHtml(a)}
    <h3 class="mt">Votes · BUY ${a.bull_score} / SELL ${a.bear_score}</h3>
    ${reasons.length ? `<ul class="reasons">${reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : `<p class="muted">No confirming conditions.</p>`}
    ${a.blockers && a.blockers.length ? `<p class="hint bad-text">${a.blockers.map(esc).join("<br>")}</p>` : ""}
    ${st.sweep || st.equal_highs || st.equal_lows || (st.fvg && st.fvg.length) ? `<p class="hint">${[
      st.sweep ? "Liquidity sweep: " + st.sweep : "", st.equal_highs ? "Equal highs " + num(st.equal_highs) : "",
      st.equal_lows ? "Equal lows " + num(st.equal_lows) : "",
      st.fvg && st.fvg.length ? "Fair value gap " + st.fvg[0].type + " " + num(st.fvg[0].bottom) + "–" + num(st.fvg[0].top) : ""].filter(Boolean).map(esc).join(" · ")}</p>` : ""}`;

  const i = a.indicators;
  $("tech-card").innerHTML = `
    <h3>Indicators</h3>
    <div class="grid">
      ${kv("EMA 20", num(i.ema20))}${kv("EMA 50", num(i.ema50))}${kv("EMA 200", num(i.ema200))}${kv("RSI 14", num(i.rsi, 1))}
      ${kv("MACD hist", num(i.macd_hist, 3))}${kv("ATR 14", num(i.atr))}${kv("ADX 14", num(i.adx, 1))}${kv("Bollinger width", num(i.bb_width) + "%")}
    </div>`;
}

// ---------------------------------------------------------------- still OK to enter?
const EXEC_CLASS = { "READY FOR MANUAL REVIEW": "ok", "ENTRY STILL VALID": "ok", "ENTRY TOO LATE": "no", "PRICE DISCREPANCY": "no",
  "SPREAD TOO HIGH": "no", "NEWS RESTRICTION": "no", "RISK LIMIT EXCEEDED": "maybe", "INVALIDATED": "no", "NO TRADE": "neutral" };
const ITEM_MARK = { ok: "✓", fail: "✗", manual: "☐", info: "•", warn: "!" };

function renderEntry(s, ex) {
  const el = $("entry-card");
  if (!s) { el.classList.add("hidden"); return; }
  const side = s.direction === "BUY" ? "above" : "below";
  const st = (ex && ex.status) || (s.ok ? "ENTRY STILL VALID" : "ENTRY TOO LATE");
  const items = (ex && ex.items) || [];
  el.classList.remove("hidden");
  el.innerHTML = `
    <h3>Signal #${esc(s.id)} · ${esc(s.direction)} · execution check</h3>
    <div class="status ${EXEC_CLASS[st] || "neutral"}">${esc(st)}</div>
    <p class="small">${esc((ex && ex.headline) || s.verdict)}</p>
    <div class="grid">
      ${kv("Planned entry", num(s.entry), s.direction === "BUY" ? "buy" : "sell")}${kv(`Don't enter ${side}`, num(s.entry_limit), "sell")}
      ${kv("Stop loss", num(s.sl), "sell")}${kv("Take profit", num(s.tp), "buy")}
      ${kv("Price at last check", num(s.price))}${kv("R:R from that price", s.rr_now === null || s.rr_now === undefined ? "—" : "1:" + num(s.rr_now))}
      ${s.expires_at ? kv("Signal expires", when(s.expires_at)) : ""}
    </div>
    ${brokerLevels(s)}
    ${items.length ? `<ul class="checklist">${items.map((i) => `<li class="ck-${esc(i.state)}"><span class="mark">${ITEM_MARK[i.state] || "•"}</span>
      <div><b>${esc(i.check)}</b><div class="small">${esc(i.detail)}</div></div></li>`).join("")}</ul>` : ""}
    ${ex && ex.can_review ? mt5CheckHtml(s.id) : ""}
    <p class="hint">Signal sent ${esc(ago(s.created_at))}; checked ${esc(ago(s.checked_at))}. The app's price can be up to 15 minutes old.
    An alert is never an instruction to enter – you decide.</p>`;
  if (ex && ex.can_review) bindMt5Check(s, ex.limits || {});
}

function brokerLevels(s) {
  const off = brokerOffset();
  if (!off) return "";
  const side = s.direction === "BUY" ? "above" : "below", sh = (x) => num(Number(x) + off);
  return `<div class="cmp"><b>In your broker's prices</b> (${off > 0 ? "+" : ""}${off.toFixed(2)} from your Broker check):
    entry ${sh(s.entry)} · don't enter ${side} ${sh(s.entry_limit)} · stop ${sh(s.sl)} · target ${sh(s.tp)}
    <div class="small muted">Use these in MT5. The "Check against MT5 now" box below already allows for the difference.</div></div>`;
}

// ---------------------------------------------------------------- MT5 check (typed in by you, nothing is sent anywhere)
let mt5Typed = {};   // keeps what you typed across the auto-refresh (this page only)

function mt5CheckHtml(id) {
  if (mt5Typed.id !== id) mt5Typed = { id };
  return `<div class="calc"><h3 class="mt">Check against MT5 now</h3>
    <div class="calc-in">
      <label>MT5 Bid<input id="m-bid" type="number" step="0.01" inputmode="decimal" value="${esc(mt5Typed.bid ?? "")}"></label>
      <label>MT5 Ask<input id="m-ask" type="number" step="0.01" inputmode="decimal" value="${esc(mt5Typed.ask ?? "")}"></label>
    </div><div id="m-out" class="small muted">Type the live Bid and Ask from MT5.</div></div>`;
}

function mt5Verdict(s, lim, bid, ask, offset = 0) {
  const buy = s.direction === "BUY", px = (buy ? ask : bid) - offset, spread = ask - bid;   // px in the bot's prices
  if (!(bid > 0 && ask > 0) || ask < bid) return { st: null, text: "Type the live Bid and Ask from MT5." };
  if (lim.max_spread != null && spread > lim.max_spread) return { st: "SPREAD TOO HIGH", text: `Spread ${spread.toFixed(2)} is above ${num(lim.max_spread)}. Wait or skip.` };
  if ((buy && px <= s.sl) || (!buy && px >= s.sl)) return { st: "INVALIDATED", text: "Price is at or beyond the stop loss. Don't enter." };
  if ((buy && px >= s.tp) || (!buy && px <= s.tp)) return { st: "INVALIDATED", text: "Price already reached the take profit. Don't enter." };
  if ((buy && px > s.entry_limit) || (!buy && px < s.entry_limit)) return { st: "ENTRY TOO LATE", text: `Price is ${buy ? "above" : "below"} ${num(s.entry_limit)}. Don't chase it.` };
  const gap = s.price != null ? Math.abs(px - s.price) : null;
  const ageMin = s.checked_at ? (Date.now() - new Date(s.checked_at)) / 60000 : 99;
  if (gap != null && lim.max_price_discrepancy != null && ageMin <= 5 && gap > lim.max_price_discrepancy)
    return { st: "PRICE DISCREPANCY", text: `MT5 ${px.toFixed(2)} differs from the bot's ${num(s.price)} (checked ${Math.round(ageMin)} min ago) by more than ${lim.max_price_discrepancy}. Don't enter until they agree.` };
  const rr = Math.abs(s.tp - px) / Math.abs(px - s.sl);
  const note = gap == null ? "" : ` MT5 is ${gap.toFixed(2)} from the bot's price of ${Math.round(ageMin)} min ago${ageMin > 5 ? " (too old to compare exactly)" : ""}.`;
  return { st: "READY FOR MANUAL REVIEW", text: `Checks pass at ${px.toFixed(2)} (R:R 1:${rr.toFixed(2)}). Use SL ${num(s.sl)} and TP ${num(s.tp)}. Your decision.${note}` };
}

function bindMt5Check(s, lim) {
  if (mt5Typed.id !== s.id) mt5Typed = { id: s.id };
  const upd = () => {
    mt5Typed.bid = $("m-bid").value; mt5Typed.ask = $("m-ask").value;
    const v = mt5Verdict(s, lim, parseFloat($("m-bid").value), parseFloat($("m-ask").value), brokerOffset());
    $("m-out").className = v.st ? `status ${EXEC_CLASS[v.st]}` : "small muted";
    $("m-out").textContent = v.st ? `${v.st} – ${v.text}` : v.text;
  };
  $("m-bid").addEventListener("input", upd);
  $("m-ask").addEventListener("input", upd);
  if (mt5Typed.bid || mt5Typed.ask) upd();
}

// ---------------------------------------------------------------- broker check (saved on this phone only)
// Same rules as goldbot/broker.py. Your broker's gold may differ from the bot's data feed (contract size,
// spread, and a constant price offset); this checks it and adapts the lot size and levels.
const BKEY = "gold_broker_v1";
const bLoad = () => { try { return JSON.parse(localStorage.getItem(BKEY)) || {}; } catch (e) { return {}; } };
const bSave = (b) => localStorage.setItem(BKEY, JSON.stringify(b));
const STANDARD_CONTRACT = 100, MIN_SAMPLES = 5;

function bValidate(b) {
  const out = [], add = (check, state, detail) => out.push({ check, state, detail });
  const assumed = (status.settings && status.settings.assumed_spread) || 0.25;
  const cs = Number(b.contract);
  if (!(cs > 0)) add("Contract size", "fail", "Missing – copy it from MT5 (Specification → Contract size)");
  else if (cs === STANDARD_CONTRACT) add("Contract size", "ok", "100 oz per lot, as the bot assumes");
  else add("Contract size", "warn", `${cs} oz per lot (bot assumes 100) – the lot calculator scales lot sizes by ${STANDARD_CONTRACT / cs}`);
  const vmin = Number(b.minLot), step = Number(b.step);
  if (!(vmin > 0) || !(step > 0)) add("Lot sizes", "fail", "Missing smallest lot or lot step");
  else { const oz = vmin * (cs || STANDARD_CONTRACT);
    add("Lot sizes", oz <= 1 + 1e-9 ? "ok" : "warn", `smallest trade ${vmin} lot = ${+oz.toFixed(4)} oz, step ${step}` +
      (oz <= 1 + 1e-9 ? "" : " – bigger than the 1 oz (0.01 lot) the risk rules assume")); }
  const sp = Number(b.spread);
  if (b.spread === undefined || b.spread === "" || !(sp >= 0)) add("Spread", "fail", "Missing typical spread");
  else { const ratio = sp / assumed, st = ratio <= 1.2 ? "ok" : ratio <= 2 ? "warn" : "fail";
    add("Spread", st, `typical ${sp.toFixed(2)} vs ${assumed.toFixed(2)} in the research (${ratio.toFixed(1)}x)` +
      (st === "ok" ? "" : " – results will be worse than the backtest; see Results → If costs are higher")); }
  return out;
}

// Python statistics.quantiles(method="exclusive"), so the app and goldbot/broker.py agree
function quantile(sorted, p) {
  const n = sorted.length, h = (n + 1) * p, j = Math.min(Math.max(Math.floor(h), 1), n - 1);
  return sorted[j - 1] + (h - j) * (sorted[j] - sorted[j - 1]);
}

function bOffset(samples, threshold) {
  const d = (samples || []).map((x) => x.diff).filter(Number.isFinite).sort((a, b) => a - b), n = d.length;
  if (!n) return { n, median: null, consistent: false, state: "info", detail: `No price samples yet – take ${MIN_SAMPLES}` };
  const med = n % 2 ? d[(n - 1) / 2] : (d[n / 2 - 1] + d[n / 2]) / 2;
  const iqr = n >= 2 ? quantile(d, 0.75) - quantile(d, 0.25) : 0;
  if (n < MIN_SAMPLES) return { n, median: med, iqr, consistent: false, state: "info", detail: `${n} of ${MIN_SAMPLES} samples – keep comparing` };
  const consistent = Math.abs(med) > threshold && iqr < Math.abs(med);
  const detail = consistent ? `Your broker is consistently ${Math.abs(med).toFixed(2)} ${med > 0 ? "higher" : "lower"} than the bot's data. Shift entry, stop and target by ${med > 0 ? "+" : ""}${med.toFixed(2)} in MT5`
    : Math.abs(med) > threshold ? `Average gap ${med.toFixed(2)} but it varies a lot (${iqr.toFixed(2)}) – take more samples right after a bot run`
    : `Prices agree within ${threshold} (average gap ${med >= 0 ? "+" : ""}${med.toFixed(2)})`;
  return { n, median: med, iqr, consistent, state: Math.abs(med) > threshold ? "warn" : "ok", detail };
}

const pdThreshold = () => (status.settings && status.settings.max_price_discrepancy) || 1;
// the offset to ADD to bot levels to get broker levels (0 unless it is consistent)
function brokerOffset() { const o = bOffset(bLoad().samples, pdThreshold()); return o.consistent ? o.median : 0; }

function brokerHtml() {
  const b = bLoad(), off = bOffset(b.samples, pdThreshold());
  const fresh = status.updated_at && (Date.now() - new Date(status.updated_at)) / 60000 <= 5 && status.price;
  const items = b.contract || b.minLot || b.spread ? bValidate(b) : [];
  return `<div class="card"><h3>Broker check</h3>
    <p class="small">Your broker's gold can differ from the bot's price feed. Copy these from MT5 on your iPhone: tap the gold symbol in
    Quotes → <b>Specification</b> (spread: Ask minus Bid on the Quotes screen at a normal time). Saved on this phone only.</p>
    <form id="bform" class="jform">
      <label>Broker and symbol (e.g. XM GOLD)<input name="name" maxlength="40" value="${esc(b.name ?? "")}"></label>
      <div class="calc-in">
        <label>Contract size (oz per lot)<input name="contract" type="number" step="any" min="0" inputmode="decimal" value="${esc(b.contract ?? "")}"></label>
        <label>Typical spread ($)<input name="spread" type="number" step="0.01" min="0" inputmode="decimal" value="${esc(b.spread ?? "")}"></label>
        <label>Smallest lot<input name="minLot" type="number" step="any" min="0" inputmode="decimal" value="${esc(b.minLot ?? "")}"></label>
        <label>Lot step<input name="step" type="number" step="any" min="0" inputmode="decimal" value="${esc(b.step ?? "")}"></label>
      </div>
      <button type="submit" class="btn">Save broker details</button>
    </form>
    ${items.length ? checklistHtml(items) : ""}
    <h3 class="mt">Compare prices</h3>
    <p class="small">Right after the bot updates (top of the screen says "updated just now"), type the Bid and Ask MT5 shows.
    After ${MIN_SAMPLES} comparisons the app knows if your broker's prices sit consistently above or below the bot's.</p>
    ${fresh ? `<div class="calc-in">
        <label>MT5 Bid<input id="b-bid" type="number" step="0.01" inputmode="decimal"></label>
        <label>MT5 Ask<input id="b-ask" type="number" step="0.01" inputmode="decimal"></label></div>
        <button class="btn ghost" id="b-add">Add comparison (bot ${num(status.price.bid)} / ${num(status.price.ask)})</button>`
      : `<p class="hint warn-text">The bot's price is more than 5 minutes old. Come back right after the next run (every 15 minutes) so both prices are from the same moment.</p>`}
    ${checklistHtml([{ check: "Price offset", state: off.state, detail: off.detail + (off.n ? ` · ${off.n} sample${off.n > 1 ? "s" : ""}` : "") }])}
    ${(b.samples || []).length ? `<p class="small muted">${b.samples.slice(-5).map((x) => `${esc(x.time.slice(5, 16).replace("T", " "))}: ${x.diff >= 0 ? "+" : ""}${x.diff.toFixed(2)}`).join(" · ")}</p>
      <button class="link" id="b-clear">Clear comparisons</button>` : ""}
  </div>`;
}

function bindBroker() {
  $("bform").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target), b = bLoad();
    ["name", "contract", "spread", "minLot", "step"].forEach((k) => { b[k] = String(f.get(k) || "").trim(); });
    bSave(b); renderMore();
  });
  if ($("b-add")) $("b-add").addEventListener("click", () => {
    const bid = parseFloat($("b-bid").value), ask = parseFloat($("b-ask").value);
    if (!(bid > 0 && ask >= bid)) return alert("Type the MT5 Bid and Ask (Ask is the higher one).");
    const botMid = (status.price.bid + status.price.ask) / 2, diff = (bid + ask) / 2 - botMid;
    if (Math.abs(diff) > 50) return alert(`That is ${diff.toFixed(2)} away from the bot's price – check you typed the gold price.`);
    const b = bLoad();
    b.samples = [...(b.samples || []), { time: new Date().toISOString(), bid, ask, botBid: status.price.bid, diff: Math.round(diff * 100) / 100 }].slice(-30);
    bSave(b); renderMore();
  });
  if ($("b-clear")) $("b-clear").addEventListener("click", () => {
    if (!confirm("Delete all price comparisons?")) return;
    const b = bLoad(); b.samples = []; bSave(b); renderMore();
  });
}

// ---------------------------------------------------------------- lot size calculator
// Your own balance and risk, saved only on this phone. Uses the plan's stop distance and costs.
const CKEY = "gold_calc_v1";
const calcLoad = () => { try { return JSON.parse(localStorage.getItem(CKEY)) || {}; } catch (e) { return {}; } };

function calcHtml() {
  const c = calcLoad();
  return `<div class="calc"><h3 class="mt">Lot size for your account</h3>
    <div class="calc-in">
      <label>Balance ($)<input id="c-bal" type="number" step="0.01" min="0" inputmode="decimal" value="${esc(c.bal ?? "")}"></label>
      <label>Risk per trade (%)<input id="c-pct" type="number" step="0.1" min="0" max="10" inputmode="decimal" value="${esc(c.pct ?? 1)}"></label>
    </div><div id="c-out"></div></div>`;
}

function calcResult(p, bal, pct) {
  const acc = status.account || {}, br = bLoad();
  const step = Number(br.step) > 0 ? Number(br.step) : acc.lot_step || 0.01;
  const minLot = Number(br.minLot) > 0 ? Number(br.minLot) : acc.min_lot || 0.01;
  const scale = Number(br.contract) > 0 ? Number(br.contract) / (acc.contract_size || STANDARD_CONTRACT) : 1;
  if (scale !== 1) p = { ...p, loss_per_lot: p.loss_per_lot * scale, commission_per_lot: p.commission_per_lot * scale };
  const risk = bal * pct / 100;
  const perPrice = (p.loss_per_lot - p.commission_per_lot) / (p.sl_distance + 2 * p.slippage);
  const winPerLot = (Math.abs(p.tp - p.entry) - p.slippage) * perPrice - p.commission_per_lot;
  const raw = risk / p.loss_per_lot;
  const lots = Math.floor(raw / step + 1e-9) * step;
  return { risk, lots: Number(lots.toFixed(4)), minLot, minLoss: minLot * p.loss_per_lot,
    loss: lots * p.loss_per_lot, win: lots * winPerLot };
}

function bindCalc(p) {
  const update = () => {
    const bal = Number($("c-bal").value), pct = Number($("c-pct").value);
    localStorage.setItem(CKEY, JSON.stringify({ bal: $("c-bal").value, pct: $("c-pct").value }));
    if (!(bal > 0) || !(pct > 0)) { $("c-out").innerHTML = `<p class="hint">Enter your balance to get a lot size for this signal.</p>`; return; }
    const r = calcResult(p, bal, pct);
    $("c-out").innerHTML = r.lots >= r.minLot
      ? `<div class="grid">${kv("Your lot size", r.lots, "buy")}${kv("You risk", money(r.risk))}
          ${kv("Loss at stop", money(r.loss), "sell")}${kv("Profit at target", money(r.win), "buy")}</div>
         ${pct > 2 ? `<p class="hint warn-text">More than 2% per trade can empty an account in a normal losing streak.</p>` : ""}`
      : `<div class="status no">Too small for this stop</div>
         <p class="hint">The smallest lot (${r.minLot}) would lose ${money(r.minLoss)} here – more than your ${money(r.risk)}.
         Skip this trade, or use a cent account where the smallest trade is 100× smaller.</p>`;
  };
  ["c-bal", "c-pct"].forEach((id) => $(id).addEventListener("input", update));
  update();
}

// ---------------------------------------------------------------- history
async function renderHistory() {
  const rows = await load("signals.json");
  $("history").innerHTML = rows.length ? `<div class="card">${rows.map((r) => `
    <details class="hist">
      <summary>
        <div><span class="pill ${esc(r.direction)}">${esc(r.direction)}</span> <b>${esc(r.timeframe)}</b> · ${r.score}/6 · <span class="muted">#${esc(r.id)}</span>
          <div class="small muted">${esc(when(r.created_at))}</div>
          <div class="small">E ${num(r.entry)} · SL ${num(r.sl)} · TP ${num(r.tp)}</div>
          ${r.risk_status !== "OK" ? `<div class="small bad-text">${esc(r.risk_status.replaceAll("_", " "))}</div>` : (r.lots !== undefined ? `<div class="small muted">${r.lots} lots · risk ${money(r.potential_loss)}</div>` : "")}
          ${r.invalidated_at ? `<div class="small warn-text">Invalidated: ${esc(r.invalidated_reason)}</div>` : ""}
        </div>
        <div class="r"><span class="pill ${esc(r.outcome)}">${esc(r.outcome)}</span>
          <div class="small">${r.r_multiple === null ? "" : (r.r_multiple > 0 ? "+" : "") + num(r.r_multiple) + "R"}</div></div>
      </summary>
      <ul class="reasons small">${(r.reasons || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <p class="small muted">${esc(r.session || "")} · ${esc(r.regime || "")} · HTF ${esc(r.htf_trend || "")}</p>
    </details>`).join("")}</div>` : `<p class="muted">No signals yet. Qualified setups appear here.</p>`;
}

// ---------------------------------------------------------------- results
function verdictClass(v) {
  return v === "Statistically supported positive expectancy" ? "ok" : v === "Negative expectancy" ? "no"
    : v === "Promising but unconfirmed" ? "maybe" : "neutral";
}

function verdictTag(v) {
  return v ? `<div class="status ${verdictClass(v)}">${esc(v)}</div>` : "";
}

function robustBlock(title, rb) {
  if (!rb) return "";
  const mc = rb.monte_carlo;
  const years = Object.entries(rb.by_year || {});
  return `<div class="card"><h3>${esc(title)}</h3>${verdictTag(rb.verdict)}
    <p class="small">${esc(rb.verdict_reason || "")}</p><div class="grid">
    ${kv("Avg R 95% range (streak-aware)", ci(rb.expectancy_block_ci95, "R"))}
    ${rb.q_value == null ? "" : kv("q-value (many tests)", rb.q_value)}
    ${rb.sharpe_per_trade == null ? "" : kv("Sharpe / trade", rb.sharpe_per_trade)}
    ${rb.sortino_per_trade == null ? "" : kv("Sortino / trade", rb.sortino_per_trade)}
    ${rb.recovery_factor == null ? "" : kv("Recovery factor", rb.recovery_factor)}</div>
    ${mc ? `<p class="small"><b>Next ${mc.trades} trades if the past repeats</b> (${mc.runs} random orders):
      drawdown usually ${num(mc.max_drawdown_r.median)}R, bad case ${num(mc.max_drawdown_r.p95)}R ·
      losing streak usually ${mc.losing_streak.median}, bad case ${mc.losing_streak.p95} ·
      chance of ending below zero ${mc.chance_negative_pct}%</p>` : ""}
    ${years.length ? `<div class="small"><b>By year</b>${years.map(([y, v]) => `
      <div class="row"><div>${esc(y)}<div class="small muted">${v.closed} trades · ${pct(v.win_rate)}</div></div>
      <div class="r ${v.total_r < 0 ? "bad-text" : "good-text"}">${num(v.total_r)}R<div class="small muted">${num(v.expectancy_r)}R avg</div></div></div>`).join("")}</div>` : ""}
    <p class="hint">Says how much of the past could be luck. It does not predict the future.</p></div>`;
}

const PROMO_CLASS = { "ELIGIBLE FOR REVIEW": "ok", "SUPPORTED": "ok", "ON TRACK": "neutral", "FORWARD TESTING": "neutral",
  "UNDER WATCH": "maybe", "DEMOTED": "no" };

function promoBlock(title, pr) {
  if (!pr) return "";
  const hist = (pr.history || []).slice(-5).map((h) => `${esc(h.status)} (${esc(String(h.time).slice(0, 10))}, ${h.closed} closed)`).join(" → ");
  return `<div class="card"><h3>${esc(title)}</h3>
    <div class="status ${PROMO_CLASS[pr.status] || "neutral"}">${esc(pr.status)}</div>
    <p class="small">${esc(pr.explain)}</p>
    ${pr.warnings && pr.warnings.length ? `<p class="small warn-text">Warning: ${pr.warnings.map(esc).join("; ")}</p>` : ""}
    <p class="small"><b>Promotion requirements: ${pr.gates_passed} of ${pr.gates_total}</b></p>
    <ul class="checklist">${pr.gates.map((g) => `<li class="ck-${g.ok ? "ok" : "fail"}"><span class="mark">${g.ok ? "✓" : "✗"}</span>
      <div><b>${esc(g.gate)}</b><div class="small">${esc(g.detail)}</div></div></li>`).join("")}</ul>
    ${hist ? `<p class="small muted">History: ${hist}</p>` : ""}</div>`;
}

function statBlock(title, s) {
  if (!s) return "";
  return `<div class="card"><h3>${esc(title)}</h3>${s.closed ? verdictTag(s.verdict) : ""}<div class="grid">
    ${kv("Closed", s.closed + (s.open ? ` (+${s.open} open)` : ""))}${kv("Win rate", pct(s.win_rate))}
    ${kv("Win rate 95% range", ci(s.win_rate_ci95, "%"))}${kv("Expectancy", s.expectancy_r === null ? "—" : num(s.expectancy_r) + "R")}
    ${kv("Expectancy 95% range", ci(s.expectancy_ci95, "R"))}${kv("Profit factor", s.profit_factor === null ? "—" : s.profit_factor)}
    ${kv("Avg win / loss", `${num(s.avg_win_r)} / ${num(s.avg_loss_r)}R`)}${kv("Max drawdown", num(s.max_drawdown_r) + "R")}
    ${kv("Max losing streak", s.max_consecutive_losses)}${kv("Total", num(s.total_r) + "R")}
    ${s.p_value == null ? "" : kv("p-value (edge > 0)", s.p_value)}${s.recovery_factor == null ? "" : kv("Recovery factor", s.recovery_factor)}${s.avg_hold_minutes == null ? "" : kv("Avg hold", Math.round(s.avg_hold_minutes) + " min")}
  </div>${s.closed && !s.reliable ? `<p class="hint">Under 100 closed trades – too few to judge an edge.</p>` : ""}</div>`;
}

function groupTable(title, groups) {
  const e = Object.entries(groups || {}).filter(([, s]) => s.closed > 0);
  if (!e.length) return "";
  return `<div class="card"><h3>${esc(title)}</h3>${e.map(([k, s]) => `
    <div class="row"><div><b>${esc(k)}</b><div class="small muted">${s.closed} closed</div></div>
    <div class="r">${pct(s.win_rate)}<div class="small muted">${s.expectancy_r === null ? "" : num(s.expectancy_r) + "R avg"}</div></div></div>`).join("")}</div>`;
}

async function renderResults() {
  const parts = [];
  try {
    const p = await load("performance.json");
    parts.push(`<h3 class="section">Live signals</h3>`, statBlock("All signals (incl. blocked by risk)", p.overall),
      groupTable("By timeframe", p.by_timeframe), groupTable("By session", p.by_session), groupTable("By regime", p.by_regime),
      groupTable("By candle pattern", p.by_pattern), robustBlock("Live signals · could it be luck?", p.robustness),
      `<p class="disclaimer">${esc(p.note)}</p>`);
  } catch (e) { parts.push(`<p class="muted">No live results yet.</p>`); }
  try {
    const tr = await load("tracking.json");
    parts.push(`<h3 class="section">Forward test (tracking only – not signals)</h3><div class="card"><p class="hint">${esc(tr.note)}</p>
      <p class="hint">Reaching 100 trades is not enough: every requirement must pass, and nothing switches on by itself. Statuses drop automatically when results get worse.</p></div>`,
      promoBlock("Live six-vote rules · health", tr.live_rules));
    for (const [name, v] of Object.entries(tr.setups)) {
      const target = v.target || 100, done = Math.min(v.stats.closed || 0, target);
      if (v.verdict) parts.push(`<div class="card"><h3>${esc(name)} · progress</h3>
        <progress class="bar" value="${done}" max="${target}"></progress>
        <p class="small">${done} of ${target} closed trades needed before judging.</p>
        <p class="small"><b>Verdict:</b> ${esc(v.verdict)}</p></div>`, promoBlock(`${name} · status`, v.promotion));
      parts.push(statBlock(`${name} · ${v.timeframes.join(", ")}${v.htf_filter ? " · HTF filter" : ""}`, v.stats),
        robustBlock(`${name} · could it be luck?`, v.robustness));
      const ref = (tr.backtest_reference || {})[name];
      if (ref) parts.push(`<p class="disclaimer">Backtest for comparison: ${esc(ref)}</p>`);
    }
    const recent = tr.trades.slice(0, 15);
    if (recent.length) parts.push(`<div class="card"><h3>Latest tracked trades</h3>${recent.map(x => `
      <div class="row"><div><b>${esc(x.direction)} ${esc(x.timeframe)}</b><div class="small muted">${esc(x.created_at.slice(0, 16).replace("T", " "))} · entry ${num(x.entry)}</div></div>
      <div class="r">${esc(x.outcome)}<div class="small muted">${x.r_multiple === null ? "" : num(x.r_multiple) + "R"}</div></div></div>`).join("")}</div>`);
  } catch (e) { /* no forward test yet */ }
  for (const tf of ["M15", "H1", "M5", "M30", "H4"]) {
    try {
      const b = await load(`backtest_${tf}.json`);
      parts.push(`<h3 class="section">Backtest ${esc(tf)} · ${esc(b.period[0].slice(0, 10))} → ${esc(b.period[1].slice(0, 10))}</h3>
        <div class="card"><div class="status ${b.final_test_robustness ? verdictClass(b.final_test_robustness.verdict) : "no"}">${esc(b.verdict)}</div>
        <p class="small">${b.variants_tested} variants compared on train/validation; chosen: <b>${esc(b.chosen || "none")}</b>. Final test was unseen during selection.</p>
        <p class="hint">${esc(b.warning)}</p></div>`,
        statBlock("Final test (unseen data)", b.final_test), robustBlock("Final test · could it be luck?", b.final_test_robustness),
        `<div class="card"><h3>Variants (validation period)</h3>${Object.entries(b.variants).map(([k, v]) => `
          <div class="row"><div><b>${esc(k)}</b><div class="small muted">${v.validation.closed} trades</div></div>
          <div class="r">${pct(v.validation.win_rate)}<div class="small muted">${v.validation.expectancy_r === null ? "—" : num(v.validation.expectancy_r) + "R"}</div></div></div>`).join("")}</div>`);
      if (b.walk_forward) {
        parts.push(statBlock("Walk-forward out-of-sample (all folds)", b.walk_forward.combined_out_of_sample),
          robustBlock("Walk-forward · could it be luck?", b.walk_forward.robustness),
          `<div class="card"><h3>Walk-forward folds</h3><p class="hint">${esc(b.walk_forward.method)}</p>${b.walk_forward.folds.map(f => `
          <div class="row"><div><b>Fold ${f.fold}</b><div class="small muted">${esc(f.chosen || "nothing qualified")}</div></div>
          <div class="r">${f.result.closed} trades<div class="small muted">${f.result.expectancy_r === null ? "—" : num(f.result.expectancy_r) + "R"}</div></div></div>`).join("")}</div>`);
      }
      if (b.entry_delay_test) {
        parts.push(`<div class="card"><h3>If you enter later</h3><p class="hint">${esc(b.entry_delay_test.variant)}, ${esc(b.entry_delay_test.period)}</p>${Object.entries(b.entry_delay_test.results).map(([k, s]) => `
          <div class="row"><div><b>${esc(k)} after the alert</b><div class="small muted">${s.closed} trades</div></div>
          <div class="r">${pct(s.win_rate)}<div class="small muted">${s.expectancy_r === null ? "—" : num(s.expectancy_r) + "R"}</div></div></div>`).join("")}</div>`);
      }
      if (b.cost_test) {
        parts.push(`<div class="card"><h3>If costs are higher</h3><p class="hint">${esc(b.cost_test.variant)}, ${esc(b.cost_test.period)}. ${esc(b.cost_test.method)}.</p>${Object.entries(b.cost_test.results).map(([k, s]) => `
          <div class="row"><div><b>Spread & slippage ${esc(k)}</b><div class="small muted">${s.closed} trades</div></div>
          <div class="r">${pct(s.win_rate)}<div class="small muted">${s.expectancy_r === null ? "—" : num(s.expectancy_r) + "R"}</div></div></div>`).join("")}</div>`);
      }
    } catch (e) { /* no backtest for this timeframe yet */ }
    try {
      const st = await load(`strategies_${tf}.json`);
      const list = Object.entries(st.setups).sort((x, y) => (y[1].validation.expectancy_r ?? -9) - (x[1].validation.expectancy_r ?? -9));
      const wf = st.walk_forward.combined_out_of_sample;
      parts.push(`<h3 class="section">Strategies ${esc(tf)} (each alone)</h3>
        <div class="card"><p class="hint">${esc(st.method)}. Candidate = ${esc(st.candidate_rule)}.</p>
        <p class="small">Walk-forward (pick best on earlier data, test on the next block): ${wf.closed} trades,
        ${wf.expectancy_r === null ? "—" : num(wf.expectancy_r) + "R"} avg, 95% range ${ci(wf.expectancy_ci95, "R")}</p>
        <p class="hint">${esc(st.warning)}</p>${list.map(([k, v]) => `
        <details class="hist"><summary><div><b>${esc(k)}</b><div class="small muted">${v.candidate ? "CANDIDATE · " : ""}train ${v.train.closed} · valid ${v.validation.closed} trades</div></div>
        <div class="r">${v.validation.expectancy_r === null ? "—" : num(v.validation.expectancy_r) + "R"}<div class="small muted">train ${v.train.expectancy_r === null ? "—" : num(v.train.expectancy_r) + "R"}</div></div></summary>
        <p class="small">${esc(v.rule)}</p>
        ${v.final_test ? `<p class="small"><b>Final test:</b> ${v.final_test.closed} trades, ${pct(v.final_test.win_rate)}, ${num(v.final_test.expectancy_r)}R, range ${ci(v.final_test.expectancy_ci95, "R")}</p>` : ""}
        ${v.final_test_robustness ? `<p class="small"><b>Verdict:</b> ${esc(v.final_test_robustness.verdict)} – ${esc(v.final_test_robustness.verdict_reason)}</p>` : ""}
        ${v.train_validation_q == null ? "" : `<p class="small muted">q-value across all ${list.length} combinations (train + validation): ${v.train_validation_q}</p>`}
        </details>`).join("")}</div>`);
    } catch (e) { /* none */ }
    try {
      const vt = await load(`votes_${tf}.json`);
      const ov = vt.overlap_setups_4plus, nm = vt.names;
      parts.push(`<h3 class="section">Six votes ${esc(tf)} · are they independent?</h3>
        <div class="card"><p class="small">In setups with 4+ votes, the six votes are worth about
        <b>${num(ov.effective_independent_votes, 1)} independent votes</b> (6 = all independent, 1 = all the same).</p>
        <p class="small"><b>Votes that come together most:</b></p>${ov.strongest_pairs.slice(0, 3).map((pr) => `
          <div class="row"><div>${esc(nm[pr.a])} + ${esc(nm[pr.b])}</div><div class="r">${num(pr.phi)}<div class="small muted">correlation</div></div></div>`).join("")}
        <p class="small"><b>How often each vote is on</b> (setups with 4+ votes):</p>${Object.entries(ov.frequency).map(([k, f]) => `
          <div class="row"><div>${esc(nm[k])}</div><div class="r">${Math.round(100 * f)}%</div></div>`).join("")}</div>
        <div class="card"><h3>Remove one vote (need 4 of the other 5)</h3><p class="hint">${esc(vt.rule)}.</p>${Object.entries(vt.drop_one).map(([k, v]) => `
          <details class="hist"><summary><div><b>${esc(k)}</b><div class="small muted">${v.all.closed} trades · ${esc(v.all.verdict)}</div></div>
          <div class="r ${(v.all.expectancy_r ?? 0) < 0 ? "bad-text" : ""}">${v.all.expectancy_r === null ? "—" : num(v.all.expectancy_r) + "R"}<div class="small muted">${pct(v.all.win_rate)}</div></div></summary>
          <p class="small">Train ${v.train.closed} trades, ${v.train.expectancy_r === null ? "—" : num(v.train.expectancy_r) + "R"} ·
          validation ${v.validation.closed}, ${v.validation.expectancy_r === null ? "—" : num(v.validation.expectancy_r) + "R"} ·
          final test ${v.test.closed}, ${v.test.expectancy_r === null ? "—" : num(v.test.expectancy_r) + "R"}</p></details>`).join("")}
        <p class="small"><b>Redundant by the rule:</b> ${vt.redundant_by_rule.length ? vt.redundant_by_rule.map((k) => esc(nm[k])).join(", ") : "none"}</p></div>`);
    } catch (e) { /* none */ }
    try {
      const rg = await load(`regimes_${tf}.json`);
      for (const [name, st] of Object.entries(rg.sets)) {
        const w = st.test_with_block, wo = st.test_without_block;
        parts.push(`<h3 class="section">Regimes ${esc(tf)} · ${esc(name)}</h3>
          <div class="card"><p class="hint">${esc(rg.block_rule)}.</p>${Object.entries(st.by_regime).map(([k, v]) => `
          <details class="hist"><summary><div><b>${esc(v.label)}</b><div class="small muted">${v.all.closed} trades · ${esc(v.robustness.verdict)}</div></div>
          <div class="r ${(v.all.expectancy_r ?? 0) < 0 ? "bad-text" : ""}">${v.all.expectancy_r === null ? "—" : num(v.all.expectancy_r) + "R"}<div class="small muted">${pct(v.all.win_rate)}</div></div></summary>
          <p class="small">Train ${v.train.closed} trades, ${v.train.expectancy_r === null ? "—" : num(v.train.expectancy_r) + "R"} ·
          validation ${v.validation.closed}, ${v.validation.expectancy_r === null ? "—" : num(v.validation.expectancy_r) + "R"} ·
          final test ${v.test.closed}, ${v.test.expectancy_r === null ? "—" : num(v.test.expectancy_r) + "R"}</p>
          <p class="small muted">Streak-aware 95% range ${ci(v.robustness.expectancy_block_ci95, "R")}${v.q_value == null ? "" : ` · q ${v.q_value}`}</p>
          </details>`).join("")}
          <p class="small"><b>Blocked by the rule:</b> ${st.blocked_by_rule.length ? st.blocked_by_rule.map((k) => esc(st.by_regime[k].label)).join(", ") : "none"}.
          Final test without block: ${wo.closed} trades, ${wo.expectancy_r === null ? "—" : num(wo.expectancy_r) + "R"};
          with block: ${w.closed} trades, ${w.expectancy_r === null ? "—" : num(w.expectancy_r) + "R"}.</p></div>`);
      }
    } catch (e) { /* none */ }
    try {
      const pr = await load(`patterns_${tf}.json`);
      const list = Object.entries(pr.patterns).sort((x, y) => (y[1].all.expectancy_r ?? -9) - (x[1].all.expectancy_r ?? -9));
      parts.push(`<h3 class="section">Pattern research ${esc(tf)}</h3><div class="card"><p class="hint">${esc(pr.method)}</p>${list.map(([k, v]) => `
        <details class="hist"><summary><div><b>${esc(k)}</b><div class="small muted">${v.all.closed} trades · ${esc(v.kind)}</div></div>
        <div class="r">${pct(v.all.win_rate)}<div class="small muted">${v.all.expectancy_r === null ? "—" : num(v.all.expectancy_r) + "R"}</div></div></summary>
        <p class="small">${esc(v.rule || "")}</p>
        <p class="small">With trend: ${v.with_trend.closed} trades, ${pct(v.with_trend.win_rate)}, ${num(v.with_trend.expectancy_r)}R ·
        Against: ${v.against_trend.closed} trades, ${pct(v.against_trend.win_rate)}, ${num(v.against_trend.expectancy_r)}R</p></details>`).join("")}</div>`);
    } catch (e) { /* none */ }
  }
  try {
    const er = await load("events_research.json");
    parts.push(`<h3 class="section">News reaction research</h3><div class="card">${Object.entries(er.summary).map(([k, v]) => `
      <div class="row"><div><b>${esc(k)}</b><div class="small muted">${v.count} events</div></div>
      <div class="r">${v["60m"] ? "±$" + num(v["60m"].avg_abs_move) + " in 1h" : "—"}<div class="small muted">${v["60m"] ? v["60m"].up_pct + "% up" : ""}</div></div></div>`).join("")}
      <p class="hint">${esc(er.note)}</p></div>`);
  } catch (e) { /* none */ }
  $("results").innerHTML = parts.join("") || `<p class="muted">No results yet.</p>`;
}

// ---------------------------------------------------------------- calendar
function renderCalendar() {
  const e = status.events || {};
  const up = e.upcoming || [];
  $("calendar").innerHTML = `
    <div class="card"><h3>Next 7 days</h3>${up.length ? up.map((x) => `
      <div class="row"><div><b>${esc(x.name)}</b><div class="small muted">${esc(x.source)}</div></div>
      <div class="r">${esc(when(x.time))}<div class="small ${x.impact === "high" ? "bad-text" : "muted"}">${esc(x.impact)} impact</div></div></div>`).join("")
      : `<p class="muted">No high/medium-impact events found in the next 7 days.</p>`}</div>
    <div class="card"><h3>Dates known until</h3>${(e.coverage || []).map((c) => `
      <div class="row"><div><b>${esc(c.label)}</b><div class="small muted">${c.source ? esc(c.source) : "no dates"} · <a href="${esc(c.official)}" target="_blank" rel="noopener">official schedule</a></div></div>
      <div class="r">${esc(dshort(c.last))}<div class="small ${STATE_CLS[c.state]}">${esc(daysText(c.days_left))}</div></div></div>`).join("")}
      <p class="hint">You get a Telegram reminder 30 days before a kind of news runs out. Fed meetings download automatically; copy CPI, jobs report, PPI and PCE dates into <b>events.yaml</b>.</p></div>
    <div class="card"><h3>News rule</h3><p class="small">New signals pause ${e.window ? e.window.before : "—"} min before until ${e.window ? e.window.after : "—"} min after each high-impact event.</p>
    <h3>Calendar sources</h3><ul class="reasons small">${(e.sources || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
    <p class="hint">Add CPI, NFP, PCE or GDP dates to <b>events.yaml</b> in your GitHub project if a source is blocked.</p></div>`;
}

// ---------------------------------------------------------------- more
function protectionHtml() {
  const pr = status.protection;
  if (!pr) return "";
  const bar = (used, limit) => `${num(used, 1)}% of ${num(limit, 1)}%`;
  return `<div class="card"><h3>Account protection · <span class="${STATE_CLS[PROT_STATE[pr.state]] || ""}">${esc(pr.state)}</span></h3>
    <p class="small">${esc(pr.reason)}${pr.since ? ` <span class="muted">(since ${esc(ago(pr.since))})</span>` : ""}</p>
    ${(pr.other || []).length ? `<ul class="reasons small">${pr.other.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    <div class="row"><div>Lost today</div><div class="r">${bar(pr.day_used_pct, pr.daily_limit_pct)}</div></div>
    <div class="row"><div>Lost this week</div><div class="r">${bar(pr.week_used_pct, pr.weekly_limit_pct)}</div></div>
    <div class="row"><div>Losses in a row</div><div class="r">${esc(pr.streak)} of ${esc(pr.streak_limit)}</div></div>
    <p class="hint">Counts only signals that were within your risk limits. Daily and weekly limits and the losing-streak pause stop new signals; the bot never touches your trades. Limits are in <b>config.yaml</b>.</p></div>`;
}

async function renderMore() {
  const s = status.settings || {}, acc = status.account || {};
  let logs = [];
  try { logs = await load("log.json"); } catch (e) { /* none */ }
  const mode = localStorage.getItem(THEME_KEY) || "auto";
  const hl = health(), hs = healthSummary(hl);
  $("more").innerHTML = `
    <div class="card"><h3>System health · <span class="${hs.cls}">${esc(hs.text)}</span></h3>${checklistHtml(hl)}</div>
    ${protectionHtml()}
    ${brokerHtml()}
    <div class="card"><h3>Appearance</h3><div class="seg" role="group" aria-label="Appearance">
      ${["auto", "light", "dark"].map((m) => `<button data-theme-mode="${m}" class="${m === mode ? "on" : ""}" aria-pressed="${m === mode}">${cap(m)}</button>`).join("")}
      </div><p class="hint">Auto follows your iPhone's light or dark setting. Saved on this phone only.</p></div>
    <div class="card"><h3>Risk settings</h3><div class="grid">
      ${s.account_balance !== undefined ? kv("Balance", money(s.account_balance)) + kv("Risk per trade", s.risk_percent + "% = " + money(acc.risk_amount))
        : kv("Balance", "Private (not published)") + kv("Risk per trade", s.risk_percent + "%")}
      ${kv("Reward : risk", "1:" + s.reward_risk)}${kv("Stop", `structure, ${s.sl_min_atr}–${s.sl_max_atr}× ATR`)}
      ${kv("Daily loss limit", s.daily_max_loss_percent + "%")}${kv("Weekly loss limit", s.weekly_max_loss_percent + "%")}${kv("Max signals / day", s.max_signals_per_day)}
      ${kv("Pause after losses", s.max_consecutive_losses + " in a row")}${kv("Leverage (margin check)", "1:" + s.leverage)}
      ${kv("Spread / slippage", "$" + num(s.assumed_spread) + " / $" + num(s.slippage))}${kv("Min score", s.min_score + "/6")}
    </div><p class="hint">Change these in config.yaml in your GitHub project (the GitHub iPhone app works). Takes effect on the next run.</p></div>
    <div class="card"><h3>System details</h3><div class="grid">
      ${kv("Last run", when(status.updated_at))}${kv("Data source", status.data_source)}
      ${kv("Telegram alerts", status.telegram ? "On" : "Off")}${kv("API requests last run", status.requests_used ?? "—")}
      ${kv("Last successful run", when(status.last_success_at))}${kv("Version", status.version || "—")}
      ${Object.entries(status.data_quality || {}).map(([tf, q]) => kv(`Data ${tf}`,
        `${q.candles} candles · ${q.missing_recent ?? 0} missing · ${(q.jumps || []).length} jumps`, (q.warnings || []).length ? "warn-text" : "")).join("")}
    </div></div>
    <div class="card"><h3>System log (last run)</h3><div class="log">${logs.length ? logs.map((l) => `<div class="${l.level === "ERROR" ? "bad-text" : l.level === "WARNING" ? "warn-text" : ""}">${esc(l.time.slice(11, 19))} ${esc(l.msg)}</div>`).join("") : "No log yet."}</div></div>
    <div class="card"><h3>About</h3><p class="small">Signals-only analysis of gold (XAU/USD). Nothing here can place trades. No system is 100% accurate and losses can exceed planned risk because of gaps and slippage.</p></div>`;
  bindBroker();
  $("more").querySelectorAll("[data-theme-mode]").forEach((b) => b.addEventListener("click", () => {
    localStorage.setItem(THEME_KEY, b.dataset.themeMode); applyTheme(b.dataset.themeMode); renderMore();
  }));
}

// ---------------------------------------------------------------- balances (saved on this phone only)
// Bot paper account: what your balance would be if you had taken EVERY signal exactly as planned, from a start
// date, risking a fixed % of the balance at that moment. Real balance: a starting balance plus your journal P/L.
const PKEY = "gold_paper_v1", RKEY = "gold_real_v1";
const pLoad = (k) => { try { return JSON.parse(localStorage.getItem(k)) || {}; } catch (e) { return {}; } };
const toLocalInput = (iso) => { const d = new Date(iso); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
const PAPER_OK = ["OK", "NO_TRADE_RISK_LIMIT", "NO_TRADE_MARGIN"];   // blocked only by the account size: depends on YOUR balance

// cfg: {start, since, risk, mode: "skip" | "min"}; ctx: {contract, minLot, step, slippage, commission}
function paperRun(signals, cfg, ctx) {
  const start = Number(cfg.start), riskPct = Number(cfg.risk);
  const out = { start, balance: start, trades: [], skipped: 0, open: [], wins: 0, losses: 0, maxDd: 0, empty: false };
  if (!(start > 0) || !(riskPct > 0) || !cfg.since) return out;
  const since = new Date(cfg.since).getTime();
  const sigs = signals.filter((s) => new Date(s.created_at).getTime() >= since && PAPER_OK.includes(s.risk_status) && s.entry && s.sl);
  // events in time order: a trade is sized with the balance at its creation, its result lands at its close
  const ev = [];
  sigs.forEach((s) => {
    ev.push({ t: new Date(s.created_at).getTime(), kind: "open", s });
    if (s.outcome !== "OPEN" && s.r_multiple !== null && s.r_multiple !== undefined && s.outcome_time)
      ev.push({ t: new Date(s.outcome_time).getTime(), kind: "close", s });
  });
  ev.sort((a, b) => a.t - b.t || (a.kind === "close" ? -1 : 1));
  const live = {};
  let peak = start;
  for (const e of ev) {
    const s = e.s;
    if (e.kind === "open") {
      if (out.empty) { out.skipped++; continue; }
      const lossPerLot = (Math.abs(s.entry - s.sl) + 2 * ctx.slippage) * ctx.contract + ctx.commission;
      const budget = out.balance * riskPct / 100;
      let lots = Math.floor(budget / lossPerLot / ctx.step + 1e-9) * ctx.step;
      let forced = false;
      if (lots < ctx.minLot - 1e-9) {
        if (cfg.mode !== "min" || ctx.minLot * lossPerLot > out.balance) { out.skipped++; continue; }
        lots = ctx.minLot; forced = true;
      }
      lots = Number(lots.toFixed(4));
      live[s.id] = { s, lots, lossPerLot, riskUsd: lots * lossPerLot, riskPctReal: 100 * lots * lossPerLot / out.balance, forced };
    } else if (live[s.id]) {
      const tr = live[s.id]; delete live[s.id];
      const pl = Math.round(s.r_multiple * tr.lots * tr.lossPerLot * 100) / 100;
      out.balance = Math.round((out.balance + pl) * 100) / 100;
      if (pl > 0) out.wins++; else out.losses++;
      peak = Math.max(peak, out.balance); out.maxDd = Math.max(out.maxDd, peak - out.balance);
      out.trades.push({ ...tr, pl, after: out.balance, r: s.r_multiple, outcome: s.outcome, time: s.outcome_time });
      if (out.balance <= 0) out.empty = true;
    }
  }
  out.open = Object.values(live);
  return out;
}

function paperCtx() {
  const st = status.settings || {}, acc = status.account || {}, br = bLoad();
  return { contract: Number(br.contract) > 0 ? Number(br.contract) : acc.contract_size || 100,
    minLot: Number(br.minLot) > 0 ? Number(br.minLot) : acc.min_lot || 0.01,
    step: Number(br.step) > 0 ? Number(br.step) : acc.lot_step || 0.01,
    slippage: Number(st.slippage) || 0.1, commission: Number(st.commission_per_lot) || 0 };
}

function balancesHtml(signals, rows) {
  const cfg = pLoad(PKEY), rc = pLoad(RKEY);
  const pr = paperRun(signals, cfg, paperCtx());
  const chg = pr.balance - pr.start, pct = pr.start > 0 ? 100 * chg / pr.start : 0;
  const realStart = Number(rc.start);
  const mine = rows.filter((r) => !rc.since || (r.time || "") >= rc.since.slice(0, 16));
  const realBal = realStart > 0 ? realStart + mine.reduce((a, r) => a + (Number(r.pl) || 0), 0) : null;
  const sign = (v) => (v >= 0 ? "good-text" : "bad-text");
  const paper = cfg.start ? `
      <div class="grid">${kv("Paper balance", money(pr.balance), sign(chg))}${kv("Change", `${money(chg)} (${chg >= 0 ? "+" : ""}${num(pct, 1)}%)`, sign(chg))}
        ${kv("Signals taken", `${pr.trades.length} closed · ${pr.wins} won · ${pr.losses} lost`)}${kv("Skipped (too small)", pr.skipped)}
        ${kv("Deepest drop", money(pr.maxDd))}${kv("Started", `${money(pr.start)} on ${when(cfg.since)}`)}</div>
      ${pr.open.map((o) => `<p class="small"><b>Open:</b> ${esc(o.s.direction)} #${esc(o.s.id)} with ${o.lots} lot – risking ${money(o.riskUsd)}
        (${num(o.riskPctReal, 1)}% of the balance)${o.forced ? ` <span class="warn-text">– more than your ${esc(cfg.risk)}% because 0.01 lot is the smallest trade</span>` : ""}</p>`).join("")}
      ${pr.trades.length ? `<table class="brk"><thead><tr><th>Signal</th><th>Lots</th><th>Result</th><th>Balance</th></tr></thead><tbody>
        ${pr.trades.slice(-8).reverse().map((x) => `<tr><td>${esc(x.s.direction)} #${esc(x.s.id)}<div class="small muted">${esc(when(x.time))}</div></td>
          <td>${x.lots}${x.forced ? "*" : ""}</td><td class="${sign(x.pl)}">${money(x.pl)}<div class="small muted">${num(x.r)}R</div></td><td>${money(x.after)}</td></tr>`).join("")}
        </tbody></table>${pr.trades.some((x) => x.forced) ? `<p class="hint warn-text">* 0.01 lot was more than your ${esc(cfg.risk)}% risk – this is how small accounts empty quickly.</p>` : ""}`
        : `<p class="hint">No closed signals since ${esc(when(cfg.since))} yet. It updates by itself when a signal hits its take profit or stop loss.</p>`}
      ${pr.empty ? `<div class="status no">The paper account is empty – the signals would have used up this balance.</div>` : ""}` : "";
  return `<div class="card"><h3>Bot paper account</h3>
      <p class="small">What your balance would be if you took <b>every</b> signal exactly as planned, risking a fixed share of the balance each time.
      It updates by itself when a signal closes. Real trades differ (late entries, skipped signals, your broker's spread).</p>
      ${paper}
      <form id="pform" class="jform mt">
        <div class="calc-in">
          <label>Starting balance ($)<input name="start" type="number" step="0.01" min="0" inputmode="decimal" required value="${esc(cfg.start ?? "")}"></label>
          <label>Risk per trade (%)<input name="risk" type="number" step="0.1" min="0.1" max="10" inputmode="decimal" required value="${esc(cfg.risk ?? 1)}"></label>
        </div>
        <label>Count signals from<input name="since" type="datetime-local" required value="${esc(cfg.since ? toLocalInput(cfg.since) : nowLocal())}"></label>
        <label>When even 0.01 lot risks more than this %<select name="mode">
          <option value="skip" ${cfg.mode !== "min" ? "selected" : ""}>Skip the signal (safer)</option>
          <option value="min" ${cfg.mode === "min" ? "selected" : ""}>Take it with 0.01 lot and show the real risk</option></select></label>
        <button type="submit" class="btn">${cfg.start ? "Update paper account" : "Start paper account"}</button>
      </form>
    </div>
    <div class="card"><h3>My real balance</h3>
      ${realBal !== null ? `<div class="grid">${kv("Balance now", money(realBal), sign(realBal - realStart))}
        ${kv("Change", `${money(realBal - realStart)} (${realBal - realStart >= 0 ? "+" : ""}${num(100 * (realBal - realStart) / realStart, 1)}%)`, sign(realBal - realStart))}
        ${kv("Trades counted", mine.length)}${kv("Started", `${money(realStart)}${rc.since ? " on " + when(rc.since) : ""}`)}</div>`
        : `<p class="small">Enter the balance MT5 shows now. Each trade you add below (with the P/L from MT5) updates it.</p>`}
      <form id="rform" class="jform mt"><div class="calc-in">
        <label>Starting balance ($)<input name="start" type="number" step="0.01" min="0" inputmode="decimal" required value="${esc(rc.start ?? "")}"></label>
        <label>From<input name="since" type="datetime-local" required value="${esc(rc.since ? rc.since.slice(0, 16) : nowLocal())}"></label>
      </div><button type="submit" class="btn ghost">Save real balance</button></form>
      <p class="hint">Both balances are saved only on this phone – never uploaded.</p>
    </div>`;
}

function bindBalances() {
  $("pform").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const cfg = { start: String(f.get("start")), risk: String(f.get("risk")), since: new Date(String(f.get("since"))).toISOString(), mode: String(f.get("mode")) };
    if (!(Number(cfg.start) > 0) || !(Number(cfg.risk) > 0)) return alert("Enter a starting balance and a risk %.");
    localStorage.setItem(PKEY, JSON.stringify(cfg)); renderJournal();
  });
  $("rform").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const rc = { start: String(f.get("start")), since: String(f.get("since")) };
    if (!(Number(rc.start) > 0)) return alert("Enter your starting balance.");
    localStorage.setItem(RKEY, JSON.stringify(rc)); renderJournal();
  });
}

// ---------------------------------------------------------------- journal (your real MT5 trades)
// Stored ONLY on this device (localStorage). Never uploaded; the public site cannot see it.
const JKEY = "gold_journal_v1";
const jLoad = () => { try { return JSON.parse(localStorage.getItem(JKEY)) || []; } catch (e) { return []; } };
const jSave = (rows) => localStorage.setItem(JKEY, JSON.stringify(rows));
const nowLocal = () => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };

function jStats(rows) {
  const pl = rows.map((r) => Number(r.pl)).filter((x) => Number.isFinite(x));
  const wins = pl.filter((x) => x > 0), losses = pl.filter((x) => x <= 0);
  let eq = 0, peak = 0, dd = 0, streak = 0, maxStreak = 0;
  for (const x of pl) { eq += x; peak = Math.max(peak, eq); dd = Math.max(dd, peak - eq); streak = x <= 0 ? streak + 1 : 0; maxStreak = Math.max(maxStreak, streak); }
  const gw = wins.reduce((a, b) => a + b, 0), gl = -losses.reduce((a, b) => a + b, 0);
  return { n: pl.length, wins: wins.length, total: eq, winRate: pl.length ? Math.round(100 * wins.length / pl.length) : null,
    avgWin: wins.length ? gw / wins.length : null, avgLoss: losses.length ? -gl / losses.length : null,
    pf: gl > 0 ? gw / gl : null, dd, maxStreak };
}

function jBreakdown(title, rows, keyFn, sortKey = (k) => k) {
  const g = {};
  rows.forEach((r) => { const k = keyFn(r); if (k) (g[k] = g[k] || []).push(r); });
  const keys = Object.keys(g).sort((a, b) => (sortKey(a) < sortKey(b) ? -1 : sortKey(a) > sortKey(b) ? 1 : 0));
  if (keys.length < 1) return "";
  return `<div class="card"><h3>${esc(title)}</h3><table class="brk"><thead><tr><th></th><th>Trades</th><th>Win rate</th><th>Total P/L</th></tr></thead><tbody>
    ${keys.map((k) => { const st = jStats(g[k]); return `<tr><td>${esc(k)}</td><td>${st.n}</td><td>${st.winRate == null ? "—" : st.winRate + "%"}</td>
      <td class="${st.total >= 0 ? "good-text" : "bad-text"}">${money(st.total)}</td></tr>`; }).join("")}</tbody></table></div>`;
}

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const CSV_COLS = ["time", "direction", "lots", "entry", "exit", "pl", "followed", "signal", "notes"];
function jCsv(rows) {
  const cell = (v) => {
    if (typeof v === "number") return String(v);
    let x = String(v ?? "");
    if (/^[=+\-@\t]/.test(x)) x = "'" + x;            // text starting like a formula is kept as text
    return /[",\n\r']/.test(x) ? `"${x.replace(/"/g, '""')}"` : x;
  };
  return [CSV_COLS.join(","), ...rows.map((r) => CSV_COLS.map((c) => cell(c === "followed" ? (r.followed ? "yes" : "no") : r[c])).join(","))].join("\r\n");
}

function jDownload(text, type, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
}

function jBlock(title, st) {
  if (!st.n) return "";
  return `<div class="card"><h3>${esc(title)}</h3><div class="grid">
    ${kv("Trades", st.n)}${kv("Win rate", st.winRate + "%")}
    ${kv("Total P/L", money(st.total), st.total >= 0 ? "good-text" : "bad-text")}${kv("Profit factor", st.pf === null ? "—" : num(st.pf))}
    ${kv("Avg win / loss", `${money(st.avgWin)} / ${money(st.avgLoss)}`)}${kv("Max drawdown", money(st.dd))}
    ${kv("Max losing streak", st.maxStreak)}
  </div>${st.n < 30 ? `<p class="hint">Under 30 trades – too few to judge.</p>` : ""}</div>`;
}

// Compare a journal trade with the bot signal it followed. Prices in $ of gold; R = move / planned risk.
function jCompare(r, sig) {
  if (!sig || !sig.entry || !sig.sl) return null;
  const sign = sig.direction === "BUY" ? 1 : -1, risk = Math.abs(sig.entry - sig.sl);
  if (!(risk > 0)) return null;
  const entry = Number(r.entry), exit = Number(r.exit);
  const mySign = r.direction === "BUY" ? 1 : -1;
  const yourR = (exit - entry) * mySign / risk;                    // ignores costs
  const notes = [];
  if (r.direction !== sig.direction) notes.push("opposite direction to the signal");
  const entryDiff = (entry - sig.entry) * sign;                     // + = worse than planned
  if (Math.abs(entryDiff) >= 0.5) notes.push(`entry ${entryDiff > 0 ? "worse" : "better"} than planned by $${Math.abs(entryDiff).toFixed(2)}`);
  const beyondSl = (sig.sl - exit) * sign;                          // + = exit past the stop
  const toTp = (sig.tp - exit) * sign;                              // + = exit before the target
  if (beyondSl > 0.5) notes.push(`exit $${beyondSl.toFixed(2)} past the stop loss (stop moved or not set?)`);
  else if (yourR > 0 && toTp > 0.5) notes.push("closed a winner before the take profit");
  else if (yourR <= 0 && beyondSl < -0.5) notes.push("closed a loser before the stop");
  return { yourR, botR: sig.r_multiple, outcome: sig.outcome, notes };
}

async function renderJournal() {
  let signals = [];
  try { signals = await load("signals.json"); } catch (e) { /* offline or none yet */ }
  const sigById = Object.fromEntries(signals.map((s) => [String(s.id), s]));
  const rows = jLoad().sort((a, b) => (b.time || "").localeCompare(a.time || ""));
  const all = jStats(rows), followed = jStats(rows.filter((r) => r.followed)), own = jStats(rows.filter((r) => !r.followed));
  const linked = rows.map((r) => jCompare(r, sigById[String(r.signal)])).filter(Boolean);
  const closedBot = linked.filter((c) => c.botR !== null && c.botR !== undefined);
  const avg = (xs) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
  const habit = (txt) => linked.filter((c) => c.notes.some((n) => n.includes(txt))).length;
  const yourAvg = avg(linked.map((c) => c.yourR)), botAvg = avg(closedBot.map((c) => c.botR));
  $("journal").innerHTML = `
    ${balancesHtml(signals, rows)}
    <div class="card"><h3>Add a trade you took in MT5</h3>
      <form id="jform" class="jform">
        <label>Bot signal you followed (optional)<select name="signal" id="jsig"><option value="">— none / my own trade —</option>
          ${signals.slice(0, 30).map((s) => `<option value="${esc(s.id)}">#${esc(s.id)} ${esc(s.direction)} ${esc(s.timeframe)} · ${esc(when(s.created_at))} · E ${num(s.entry)}</option>`).join("")}
        </select></label>
        <label>Date & time<input name="time" type="datetime-local" required value="${nowLocal()}"></label>
        <label>Direction<select name="direction" id="jdir"><option>BUY</option><option>SELL</option></select></label>
        <label>Lots<input name="lots" id="jlots" type="number" step="0.01" min="0.01" inputmode="decimal" required></label>
        <label>Entry price<input name="entry" id="jentry" type="number" step="0.01" inputmode="decimal" required></label>
        <label>Exit price<input name="exit" type="number" step="0.01" inputmode="decimal" required></label>
        <label>Profit / loss in $ (from MT5)<input name="pl" type="number" step="0.01" inputmode="decimal" placeholder="leave empty to estimate"></label>
        <label class="check"><input name="followed" id="jfollowed" type="checkbox"> I followed a bot signal (entry, SL, TP, lots)</label>
        <label>Notes<input name="notes" type="text" maxlength="200"></label>
        <button type="submit" class="btn">Save trade</button>
      </form>
      <p class="hint">Saved only on this phone – never uploaded. Use the P/L MT5 shows (it includes your real spread and commission).
      An empty P/L is estimated with ${status.account && status.account.contract_size ? status.account.contract_size : 100} oz per lot and no costs.</p>
    </div>
    ${jBlock("All my trades", all)}
    ${jBlock("When I followed the bot", followed)}
    ${jBlock("My own trades", own)}
    ${rows.length >= 2 ? jBreakdown("By direction", rows, (r) => r.direction) +
      jBreakdown("By month", rows, (r) => (r.time || "").slice(0, 7)) +
      jBreakdown("By weekday", rows, (r) => (r.time ? WEEKDAYS[(new Date(r.time).getDay() + 6) % 7] : ""), (k) => WEEKDAYS.indexOf(k)) +
      jBreakdown("By timeframe (trades linked to a signal)", rows, (r) => (sigById[String(r.signal)] || {}).timeframe) : ""}
    ${linked.length ? `<div class="card"><h3>You vs the bot's plan</h3><div class="grid">
        ${kv("Trades linked to a signal", linked.length)}
        ${kv("Your average R", yourAvg === null ? "—" : num(yourAvg) + "R")}
        ${kv("Bot's average R, same signals", botAvg === null ? "still open" : num(botAvg) + "R")}
        ${kv("Winners closed early", habit("winner before"))}
        ${kv("Exits past the stop", habit("past the stop"))}
        ${kv("Worse entries", habit("worse than planned"))}
      </div><p class="hint">R = profit or loss divided by the planned risk (entry to stop). Your R ignores costs; the bot's includes them.
      If your R is clearly below the bot's on the same signals, the gap is execution, not the signals.</p></div>` : ""}
    ${rows.length ? `<div class="card"><h3>Trades</h3>${rows.map((r) => {
      const c = jCompare(r, sigById[String(r.signal)]);
      const bot = c ? (c.botR === null || c.botR === undefined ? esc(c.outcome || "open") : `${num(c.botR)}R (${esc(c.outcome)})`) : "";
      return `
      <div class="row"><div><b class="${r.direction === "BUY" ? "good-text" : "bad-text"}">${esc(r.direction)}</b> ${esc(r.lots)} lot
        <div class="small muted">${esc((r.time || "").replace("T", " "))} · ${num(r.entry)} → ${num(r.exit)}${r.followed ? " · bot" : ""}${r.signal ? " #" + esc(r.signal) : ""}</div>
        ${r.notes ? `<div class="small muted">${esc(r.notes)}</div>` : ""}
        ${c ? `<div class="small cmp">You ${num(c.yourR)}R · bot ${bot}<br>${c.notes.length
            ? `<span class="warn-text">${c.notes.map(esc).join(" · ")}</span>` : `<span class="muted">Matches the plan</span>`}</div>`
          : r.signal ? `<div class="small muted">Signal #${esc(r.signal)} is no longer in the last 300 signals</div>` : ""}</div>
        <div class="r"><b class="${Number(r.pl) >= 0 ? "good-text" : "bad-text"}">${money(r.pl)}</b>
        <div><button class="link" data-del="${esc(r.id)}">delete</button></div></div></div>`;
    }).join("")}</div>` : ""}
    <div class="card"><h3>Backup</h3>
      <p class="small">Your journal lives only in this browser. Export it now and then (save the file in iCloud Drive / Files).
      The backup file can be imported again; the spreadsheet file opens in Numbers or Excel.</p>
      <div class="btns"><button class="btn" id="jexport">Export backup</button><button class="btn ghost" id="jcsv">Export spreadsheet (CSV)</button>
      <label class="btn">Import<input id="jimport" type="file" accept="application/json,.json" hidden></label></div>
    </div>`;

  bindBalances();
  $("jsig").addEventListener("change", () => {
    const s = sigById[$("jsig").value];
    $("jfollowed").checked = !!s;
    if (!s) return;
    $("jdir").value = s.direction;
    if (!$("jentry").value) $("jentry").value = s.entry;
    if (!$("jlots").value && s.lots > 0) $("jlots").value = s.lots;
  });
  $("jform").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const lots = Number(f.get("lots")), entry = Number(f.get("entry")), exit = Number(f.get("exit"));
    const sign = f.get("direction") === "BUY" ? 1 : -1;
    const size = (status.account && status.account.contract_size) || 100;
    let pl = f.get("pl") === "" ? (exit - entry) * sign * lots * size : Number(f.get("pl"));
    const row = { id: String(Date.now()), time: f.get("time"), direction: f.get("direction"), lots, entry, exit,
      pl: Math.round(pl * 100) / 100, followed: f.get("followed") === "on", signal: String(f.get("signal") || "").trim(),
      notes: String(f.get("notes") || "").trim() };
    if (![lots, entry, exit, row.pl].every(Number.isFinite)) return alert("Please enter valid numbers.");
    const all = jLoad(); all.push(row); jSave(all); renderJournal();
  });
  $("journal").querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", () => {
    if (!confirm("Delete this trade from the journal?")) return;
    jSave(jLoad().filter((r) => r.id !== b.dataset.del)); renderJournal();
  }));
  const day = new Date().toISOString().slice(0, 10);
  $("jexport").addEventListener("click", () => jDownload(JSON.stringify(jLoad(), null, 1), "application/json", `gold-journal-${day}.json`));
  $("jcsv").addEventListener("click", () => {
    const all = jLoad().sort((a, b) => (a.time || "").localeCompare(b.time || ""));
    jDownload("\ufeff" + jCsv(all), "text/csv", `gold-journal-${day}.csv`);
  });
  $("jimport").addEventListener("change", async (ev) => {
    const file = ev.target.files[0]; if (!file) return;
    try {
      const data = JSON.parse(await file.text());
      if (!Array.isArray(data)) throw new Error("not a journal file");
      const clean = data.filter((r) => r && r.id && r.direction && Number.isFinite(Number(r.pl)));
      const byId = Object.fromEntries(jLoad().map((r) => [r.id, r]));
      clean.forEach((r) => { byId[r.id] = r; });
      jSave(Object.values(byId)); renderJournal();
      alert(`Imported ${clean.length} trades.`);
    } catch (e) { alert("Could not import: " + e.message); }
  });
}

function regimeHtml(a) {
  const ri = a.regime_info;
  if (!ri || !ri.key) return "";
  const study = regimeStudies[selectedTf];
  let past = "";
  if (study) {
    const live = Object.values(study.sets)[0];
    const r = live && live.by_regime[ri.key];
    if (r && r.all.closed) {
      past = `<p class="small">Past ${esc(selectedTf)} signals in this regime (${esc(study.period[0].slice(0, 4))}–${esc(study.period[1].slice(0, 4))}):
        ${r.all.closed} trades, ${pct(r.all.win_rate)} won, ${num(r.all.expectancy_r)}R average · <b>${esc(r.robustness.verdict)}</b></p>`;
    }
    if (live && live.blocked_by_rule && live.blocked_by_rule.includes(ri.key)) {
      past += `<p class="small warn-text">The research found this regime losing on both test periods.</p>`;
    }
  }
  return `<h3 class="mt">Market regime</h3>
    <p><b>${esc(ri.label)}</b>${ri.volatility && ri.volatility !== "unknown" ? ` · ${esc(ri.volatility)} volatility` : ""}${ri.adx == null ? "" : ` · ADX ${num(ri.adx, 0)}`}</p>
    <p class="small muted">${esc(ri.meaning)}</p>${past}`;
}

async function loadRegimeStudy(tf) {
  if (!tf || tf in regimeStudies) return;
  regimeStudies[tf] = null;
  try { regimeStudies[tf] = await load(`regimes_${tf}.json`); if (tab === "signal") renderSignal(); } catch (e) { /* not run yet */ }
}

// ---------------------------------------------------------------- loop
async function refresh() {
  try {
    status = await load("status.json");
    renderHeader();
    if (tab === "signal") { renderSignal(); loadRegimeStudy(selectedTf); loadTracking(); }
    else if (tab === "history") await renderHistory();
    else if (tab === "results") await renderResults();
    else if (tab === "calendar") renderCalendar();
    else if (tab === "journal") await renderJournal();
    else if (tab === "more") await renderMore();
  } catch (err) {
    $("conn").className = "conn bad";
    $("conn-text").textContent = err.message === "not-found" ? "Waiting for the bot's first run" : "Can't reach data";
  }
}

openTabFromHash();
if (tab === "signal") refresh();
setInterval(() => { const typing = document.activeElement && document.activeElement.tagName === "INPUT"; if (!typing && (tab === "signal" || tab === "history")) refresh(); }, 60000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
