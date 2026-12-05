(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); };
  const icon = (name) => h("i", { class: "fa-solid fa-" + name });

  function csrf() { const m = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/); return m ? decodeURIComponent(m[1]) : ""; }
  async function api(method, url, body) {
    const opts = { method, credentials: "same-origin", headers: { "X-CSRFToken": csrf(), Accept: "application/json" } };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const res = await fetch(url, opts);
    let data = {};
    try { data = await res.json(); } catch (e) { /* empty */ }
    if (!res.ok) throw new Error(data.detail || "Request failed (" + res.status + ")");
    return data;
  }
  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    Object.entries(props || {}).forEach(([k, v]) => {
      if (k === "class") n.className = v; else if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v);
    });
    kids.flat().forEach((c) => n.append(c instanceof Node ? c : document.createTextNode(String(c))));
    return n;
  }
  function say(text, bad) { const m = $("bots-msg"); m.textContent = text || ""; m.className = "sec-msg" + (bad ? " bad" : ""); }
  async function guard(fn) { try { say(""); await fn(); } catch (e) { say(e.message, true); } }
  const num = (v, d) => (v == null ? "" : Number(v).toFixed(d == null ? 2 : d));
  const pct = (v) => (v == null ? "" : (v * 100).toFixed(1) + "%");

  function table(columns, rows) {
    return h("div", { class: "sec-scroll" }, h("table", { class: "sec-table" },
      h("thead", {}, h("tr", {}, columns.map((c) => h("th", {}, c.label)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, columns.map((c) => h("td", {}, c.fmt ? c.fmt(r[c.key]) : (r[c.key] == null ? "" : r[c.key]))))))));
  }

  function renderAutomation(d) {
    const box = $("bot-automation"); clear(box);
    const on = d.automation.enabled;
    box.append(h("p", {}, "State: ", h("span", { class: "sec-badge " + (on ? "warn" : "ok") }, on ? "ON (paper)" : "OFF")));
    if (on) {
      box.append(h("button", { class: "sec-btn danger", type: "button", onclick: () => guard(async () => {
        await api("POST", "/api/bots/automation/", { enabled: false }); say("Automation turned off."); load();
      }) }, icon("power-off"), " Turn automation off"));
      return;
    }
    const form = h("div", { class: "sec-form" },
      h("p", { class: "sec-note" }, "To turn it on, type " + d.enable_phrase + " and enter a fresh authenticator code."),
      h("label", { class: "sec-field" }, "Phrase", h("input", { name: "phrase", autocomplete: "off" })),
      h("label", { class: "sec-field" }, "Authenticator code", h("input", { name: "code", inputmode: "numeric", autocomplete: "off" })),
      h("button", { class: "sec-btn primary", type: "button", onclick: () => guard(async () => {
        await api("POST", "/api/bots/automation/", { enabled: true,
          phrase: form.querySelector("[name=phrase]").value, code: form.querySelector("[name=code]").value });
        say("Paper automation is on."); load();
      }) }, icon("lock-open"), " Turn automation on"));
    box.append(form);
  }

  function renderRules(d) {
    const ul = $("bot-rules"); clear(ul);
    const r = d.rules, spread = r.spread_pct || {};
    const items = [["Minimum evidence score", r.min_evidence], ["Approval window (hours)", r.pending_hours],
      ["Fill window (hours)", r.fill_window_hours], ["Maximum candles held", r.max_candles],
      ["Spread assumed (%)", Object.keys(spread).map((k) => k + " " + spread[k]).join(", ")],
      ["Current loss streak", d.loss_streak]];
    items.forEach(([k, v]) => ul.append(h("li", {}, h("strong", {}, k + ": "), v == null || v === "" ? "not set" : v)));
  }

  function renderStrategies(d) {
    const ul = $("bot-strategies"); clear(ul);
    if (!d.validated_strategies.length) {
      ul.append(h("li", {}, "No strategy has passed validation yet. That is a normal result, not a fault."));
      return;
    }
    d.validated_strategies.forEach((s) => ul.append(h("li", {}, icon("circle-check"), " ", s.name + " (" + s.variant + "), " + s.holdout_trades + " hold-out trades")));
  }

  function renderResults(d) {
    const box = $("bot-results"); clear(box);
    const rows = [["From scans", d.results.from_scans], ["Manual", d.results.manual]].map(([label, s]) =>
      ({ label, trades: s.trades, win_rate: s.win_rate, mean_r: s.mean_r, t_naive: s.t_naive, total_pnl: s.total_pnl, reliability: s.reliability }));
    box.append(table([
      { key: "label", label: "Source" }, { key: "trades", label: "Trades" }, { key: "win_rate", label: "Win rate", fmt: pct },
      { key: "mean_r", label: "Mean R", fmt: (v) => num(v, 3) }, { key: "t_naive", label: "Naive t" },
      { key: "total_pnl", label: "Total P/L" }, { key: "reliability", label: "Reliability" }], rows),
      h("p", { class: "sec-note" }, "Break-even win rate for a 2R target is about 33%. Under 100 trades, treat every figure as noise."));
  }

  function renderActivity(d) {
    const box = $("bot-activity"); clear(box);
    if (!d.activity.length) { box.append(h("p", { class: "sec-note" }, "No scan-sourced positions yet.")); return; }
    box.append(table([
      { key: "created_at", label: "Created", fmt: (v) => new Date(v).toLocaleString() }, { key: "symbol", label: "Symbol" },
      { key: "side", label: "Side" }, { key: "status", label: "Status" }, { key: "planned_entry", label: "Entry" },
      { key: "evidence_score", label: "Evidence", fmt: (v) => num(v) }, { key: "pnl", label: "P/L", fmt: (v) => num(v) },
      { key: "exit_reason", label: "Exit" }], d.activity));
  }


  function renderRulesForm(d) {
    const box = $("bot-rules-form"); clear(box);
    const r = d.bot_rules;
    const partial = r.allowed_markets.length < r.all_markets.length;
    const form = h("div", { class: "sec-form" },
      h("label", { class: "sec-field" }, "Minimum evidence score (" + r.floor_min_evidence.toFixed(2) + " to 1.00)",
        h("input", { name: "min_evidence", type: "number", step: "0.01", min: r.floor_min_evidence, max: "1", value: r.min_evidence })),
      h("label", { class: "sec-field" }, "Maximum active bot positions (1 to " + r.hard_max_open + ")",
        h("input", { name: "max_open_auto", type: "number", step: "1", min: "1", max: r.hard_max_open, value: r.max_open_auto })),
      h("p", { class: "sec-note" }, "Allowed markets (none ticked means all):"),
      r.all_markets.map((m) => h("label", { class: "sec-field" },
        h("input", Object.assign({ type: "checkbox", name: "market", value: m }, partial && r.allowed_markets.includes(m) ? { checked: "checked" } : {})),
        " " + m)),
      h("button", { class: "sec-btn", type: "button", onclick: () => guard(async () => {
        const min = parseFloat(form.querySelector("[name=min_evidence]").value);
        await api("PUT", "/api/bots/rules/", {
          min_evidence: isNaN(min) ? null : min,
          max_open_auto: parseInt(form.querySelector("[name=max_open_auto]").value, 10),
          allowed_markets: [...form.querySelectorAll("[name=market]:checked")].map((i) => i.value),
        });
        say("Bot limits saved."); load();
      }) }, icon("floppy-disk"), " Save limits"));
    box.append(form);
  }


  const when = (iso) => (iso ? new Date(iso).toLocaleString() : "never");
  function step(title, big, note) {
    return h("div", { class: "sec-card" }, h("div", { class: "sub" }, title), h("div", { class: "sub-value" }, big), h("div", { class: "sec-note" }, note));
  }


    function outcomeBadge(v) {
    const level = { order_placed: "ok", mirror_sent: "ok", proposal_created: "warn", mirror_skipped: "warn", mirror_failed: "bad" }[v] || "";
    return h("span", { class: "sec-badge " + level }, v.replace(/_/g, " "));
  }


  function renderPipeline(d) {
    const p = d.pipeline, box = $("bot-pipeline"); clear(box);
    p.warnings.forEach((w) => box.append(h("div", { class: "sec-banner", role: "alert" }, icon("triangle-exclamation"), " ", w)));
    box.append(h("p", {}, "Automation is ", h("span", { class: "sec-badge " + (p.automation_on ? "warn" : "ok") }, p.automation_on ? "ON" : "OFF"), " ",
      p.automation_on
        ? "When a scan finishes, each BUY or SELL that passes the evidence minimum, your bot limits and the risk engine becomes a paper order in your internal paper account, filled at the next candle open plus the spread."
        : "Scans still run on schedule, but signals only become proposals that wait for your approval."));
    const ls = p.last_scan, t = p.today, a = p.active_positions;
    box.append(h("div", { class: "split pipeline" },
      step("1. Scan", p.scheduler.alive ? "Scheduler running" : "Scheduler not seen",
        "Next scan " + when(p.scheduler.next_scan) + " (" + p.scheduler.schedule + ")"),
      step("2. Candidates today", String(t.candidates),
        ls ? "Last scan " + ls.status + " " + when(ls.finished_at || ls.started_at) + ", analysed " + ls.analysed : "No scan yet"),
      step("3. Orders today", String(t.orders), t.proposals + " proposals waiting for you, " + t.skipped + " skipped, " +
        t.mirrored + " sent to Alpaca paper" + (t.mirror_issues ? ", " + t.mirror_issues + " not sent" : "")),
      step("4. Active bot positions", String((a.pending || 0) + (a.working || 0) + (a.open || 0)),
        (a.working || 0) + " waiting to fill, " + (a.open || 0) + " open")));
    box.append(h("p", {},
      h("button", { class: "sec-btn primary", type: "button", onclick: () => guard(runScan) }, icon("play"), " Run scan now"), " ",
      h("a", { class: "sec-btn", href: "/market-scanner/" }, icon("magnifying-glass-chart"), " Open the Scanner page")));
    box.append(h("h3", {}, "Last scan: what the bot decided"));
    box.append(p.last_scan_decisions.length
      ? table([{ key: "symbol", label: "Symbol" }, { key: "action", label: "Action" },
          { key: "evidence_score", label: "Evidence", fmt: (v) => num(v) },
          { key: "outcome", label: "Outcome", fmt: outcomeBadge }, { key: "reason", label: "Why" }], p.last_scan_decisions)
      : h("p", { class: "sec-note" }, "No BUY or SELL candidates in the last scan. That is the usual result: the engine says NO TRADE most of the time."));
  }




  function renderMirror(d) {
    const m = d.mirror, box = $("bot-mirror"); clear(box);
    box.append(h("p", {}, "State: ", h("span", { class: "sec-badge " + (m.enabled ? "warn" : "ok") }, m.enabled ? "ON" : "OFF"),
      m.connection ? " via " + m.connection.label : ""));
    box.append(h("p", { class: "sec-note" }, "Per order: up to " + m.caps.max_qty + " shares, $" + m.caps.max_notional_usd +
      " order value, $" + m.caps.max_risk_usd + " risk at the stop, " + m.caps.max_orders_per_day +
      " orders per day. Bigger internal orders are scaled down. Long stock orders only, and only while the US market is open (holidays and early closes included)."));
    if (!m.orders_switch) box.append(h("p", { class: "sec-msg bad" }, "Broker orders are switched off on the server (BROKER_ORDERS_ENABLED)."));
    if (m.enabled) {
      box.append(h("button", { class: "sec-btn danger", type: "button", onclick: () => guard(async () => {
        await api("POST", "/api/bots/mirror/", { enabled: false }); say("Alpaca mirror turned off."); load();
      }) }, icon("power-off"), " Turn mirror off"));
    } else if (!m.eligible_connections.length) {
      box.append(h("p", { class: "sec-note" }, "No Alpaca connection is in paper-orders mode. Connect one and enable paper orders on the Trade Execution page first."));
    } else {
      const select = h("select", { name: "connection" }, m.eligible_connections.map((c) => h("option", { value: c.id }, c.label)));
      const form = h("div", { class: "sec-form" },
        h("label", { class: "sec-field" }, "Alpaca connection", select),
        h("label", { class: "sec-field" }, "Type " + m.enable_phrase, h("input", { name: "phrase", autocomplete: "off" })),
        h("label", { class: "sec-field" }, "Authenticator code", h("input", { name: "code", inputmode: "numeric", autocomplete: "off" })),
        h("button", { class: "sec-btn primary", type: "button", onclick: () => guard(async () => {
          await api("POST", "/api/bots/mirror/", { enabled: true, connection_id: parseInt(select.value, 10),
            phrase: form.querySelector("[name=phrase]").value, code: form.querySelector("[name=code]").value });
          say("Alpaca mirror is on."); load();
        }) }, icon("lock-open"), " Turn mirror on"));
      box.append(form);
    }
    const out = $("bot-mirror-orders"); clear(out);
    out.append(m.recent_orders.length
      ? table([{ key: "created_at", label: "Sent", fmt: (v) => new Date(v).toLocaleString() }, { key: "symbol", label: "Symbol" },
          { key: "qty", label: "Qty" }, { key: "status", label: "Status" },
          { key: "filled_avg_price", label: "Fill price" }, { key: "slippage_pct", label: "Slippage %" }, { key: "error", label: "Note" }], m.recent_orders)
      : h("p", { class: "sec-note" }, "No mirrored orders yet."));
  }



  async function runScan() {
    await api("POST", "/api/scanner/run/");
    say("Scan queued. This page refreshes while it runs; a full scan can take a few minutes.");
    setTimeout(load, 3000);
  }



  let reloadTimer = null;
  async function load() {
    clearTimeout(reloadTimer);
    const d = await api("GET", "/api/bots/");
    const banner = $("bot-banner");
    banner.hidden = !d.kill_switch.engaged;
    banner.textContent = d.kill_switch.engaged ? "Kill switch engaged: " + (d.kill_switch.reason || "no reason recorded") + ". Automation cannot run." : "";
    renderPipeline(d); renderAutomation(d); renderMirror(d); renderRules(d); renderRulesForm(d);
    renderStrategies(d); renderResults(d); renderActivity(d);
    const running = d.pipeline.last_scan && d.pipeline.last_scan.status === "running";
    if (running) reloadTimer = setTimeout(() => guard(load), 4000);
  }

  guard(load);
})();


