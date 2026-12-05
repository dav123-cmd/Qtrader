(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); };
  const icon = (name) => h("i", { class: "fa-solid fa-" + name });
  const LEVEL = { working: "ok", idle: "warn", untested: "warn", sample: "warn", not_configured: "warn",
    degraded: "bad", down: "bad", disabled: "bad" };
  let data = null;

  function csrf() { const m = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/); return m ? decodeURIComponent(m[1]) : ""; }
  async function api(method, url, body) {
    const opts = { method, credentials: "same-origin", headers: { "X-CSRFToken": csrf(), Accept: "application/json" } };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const res = await fetch(url, opts);
    let out = {};
    try { out = await res.json(); } catch (e) { /* empty */ }
    if (!res.ok) throw new Error(out.detail || "Request failed (" + res.status + ")");
    return out;
  }
  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    Object.entries(props || {}).forEach(([k, v]) => {
      if (k === "class") n.className = v; else if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v);
    });
    kids.flat().forEach((c) => n.append(c instanceof Node ? c : document.createTextNode(String(c))));
    return n;
  }
  function say(text, bad) { const m = $("int-msg"); m.textContent = text || ""; m.className = "sec-msg" + (bad ? " bad" : ""); }
  async function guard(fn) { try { say(""); await fn(); } catch (e) { say(e.message, true); } }
  function ago(iso) {
    if (!iso) return "never";
    const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
    return m < 1 ? "just now" : m < 120 ? m + " min ago" : Math.round(m / 60) + " h ago";
  }

  function showTest(row, res) {
    const box = $("int-test"); clear(box);
    box.append(h("p", {}, h("span", { class: "sec-badge " + (res.ok ? "ok" : "bad") }, res.ok ? "PASSED" : "FAILED"), " ",
      h("strong", {}, row.name), ": ", res.detail));
    if (res.checks) {
      box.append(h("ul", { class: "sec-list" }, res.checks.map((c) => h("li", { class: c.ok ? "ok" : "warn" },
        icon(c.ok ? "circle-check" : "circle-exclamation"), " ", h("strong", {}, c.name), " ", c.detail, c.ms != null ? " (" + c.ms + " ms)" : ""))));
    }
  }

  function renderRow(r) {
    const meta = [];
    if (r.markets) meta.push("Markets: " + r.markets.join(", "));
    if (r.feed) meta.push("Feed: " + r.feed);
    if (r.account_status) meta.push("Account: " + r.account_status);
    if (r.equity != null) meta.push("Equity: " + r.equity);
    if ("last_success" in r) meta.push("Last success: " + ago(r.last_success));
    if ("last_synced" in r) meta.push("Last sync: " + ago(r.last_synced));
    const li = h("li", {},
      h("span", { class: "sec-badge " + (LEVEL[r.status] || "warn") }, r.status.replace(/_/g, " ")), " ",
      h("strong", {}, r.name), r.about ? " | " + r.about : "",
      h("div", { class: "sec-note" }, r.detail), h("div", { class: "sec-note" }, meta.join(" | ")));
    if (r.can_test) {
      li.append(h("button", { class: "sec-btn small", type: "button", onclick: (event) => guard(async () => {
        const btn = event.currentTarget; btn.disabled = true; btn.textContent = "Testing...";
        try {
          const res = await api("POST", "/api/dashboard/integrations/test/", { target: r.id });
          showTest(r, res);
          await load();
        } finally { btn.disabled = false; btn.textContent = "Test now"; }
      }) }, "Test now"));
    }
    return li;
  }

  function render() {
    const only = $("only-working").checked;
    const fill = (id, rows) => {
      const ul = $(id); clear(ul);
      const shown = only ? rows.filter((r) => r.status === "working") : rows;
      if (!shown.length) ul.append(h("li", {}, only ? "Nothing is working right now." : "Nothing to show."));
      shown.forEach((r) => ul.append(renderRow(r)));
    };
    fill("int-providers", data.providers);
    fill("int-brokers", data.brokers);
    const badge = (id, s) => { const el = $(id); el.textContent = s.working + " of " + s.total + " working"; el.className = "sec-badge " + (s.working === s.total && s.total ? "ok" : "warn"); };
    badge("sum-providers", data.summary.providers);
    badge("sum-brokers", data.summary.brokers);
    $("int-brokers-note").textContent = data.other_brokers_note;
  }

  async function load() { data = await api("GET", "/api/dashboard/integrations/"); render(); }
  function init() { $("only-working").addEventListener("change", () => data && render()); guard(load); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();