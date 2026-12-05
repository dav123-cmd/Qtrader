(function () {
  "use strict";

  function csrf() {
    const m = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  async function api(method, url, body) {
    const opts = { method, credentials: "same-origin", headers: { "X-CSRFToken": csrf(), Accept: "application/json" } };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const res = await fetch(url, opts);
    let data = {};
    try { data = await res.json(); } catch (e) { /* empty body */ }
    if (!res.ok) { const err = new Error(data.detail || "Request failed (" + res.status + ")"); err.status = res.status; throw err; }
    return data;
  }

  function h(tag, props, ...kids) {
    const node = document.createElement(tag);
    Object.entries(props || {}).forEach(([k, v]) => {
      if (k === "class") node.className = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    });
    kids.flat().forEach((c) => node.append(c instanceof Node ? c : document.createTextNode(String(c))));
    return node;
  }
  const icon = (name) => h("i", { class: "fa-solid fa-" + name });
  const $ = (id) => document.getElementById(id);
  const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); };

  function say(text, bad) {
    const m = $("sec-msg");
    m.textContent = text || "";
    m.className = "sec-msg" + (bad ? " bad" : "");
  }
  async function guard(fn) {
    try { say(""); await fn(); } catch (e) { say(e.message, true); }
  }
  function field(label, name, type, extra) {
    return h("label", { class: "sec-field" }, label,
      h("input", Object.assign({ name, type: type || "text", autocomplete: "off" }, extra || {})));
  }
  const val = (root, name) => root.querySelector("[name=" + name + "]").value;

  function renderChecks(checks) {
    const ul = $("sec-checks"); clear(ul);
    checks.forEach((c) => ul.append(h("li", { class: c.ok ? "ok" : "warn" },
      icon(c.ok ? "circle-check" : "circle-exclamation"), " ", h("strong", {}, c.label), " ", c.detail)));
  }

  function showCodes(codes) {
    const box = $("tfa-codes"); clear(box); box.hidden = false;
    box.append(
      h("p", { class: "sec-note" }, "Save these recovery codes now. Each works once and they will not be shown again."),
      h("pre", { class: "sec-codes" }, codes.join("\n")),
      h("button", { class: "sec-btn", type: "button", onclick: () => navigator.clipboard && navigator.clipboard.writeText(codes.join("\n")) }, icon("copy"), " Copy"),
      h("button", { class: "sec-btn", type: "button", onclick: () => {
        const a = h("a", { href: URL.createObjectURL(new Blob([codes.join("\n") + "\n"], { type: "text/plain" })), download: "quantumtrader-recovery-codes.txt" });
        document.body.append(a); a.click(); a.remove();
      } }, icon("download"), " Download"),
      h("button", { class: "sec-btn primary", type: "button", onclick: () => { box.hidden = true; clear(box); load(); } }, icon("check"), " I have saved them"));
  }

  function renderTfa(tf) {
    $("tfa-status").textContent = tf.enabled
      ? "Enabled. " + tf.recovery_remaining + " recovery codes unused."
      : "Not enabled." + (tf.required ? " Required for this system." : "");
    $("sec-banner").hidden = !(tf.required && !tf.enabled);
    const box = $("tfa-actions"); clear(box);
    if (!tf.enabled) {
      box.append(h("button", { class: "sec-btn primary", type: "button", onclick: () => guard(startSetup) }, icon("qrcode"), " Set up authenticator app"));
      return;
    }
    const form = h("div", { class: "sec-form" },
      field("Password", "password", "password"), field("Authenticator code", "code", "text", { inputmode: "numeric" }),
      h("button", { class: "sec-btn", type: "button", onclick: () => guard(async () => {
        const r = await api("POST", "/api/security/2fa/recovery/", { code: val(form, "code") });
        showCodes(r.recovery_codes);
      }) }, icon("rotate"), " New recovery codes"),
      h("button", { class: "sec-btn danger", type: "button", onclick: () => guard(async () => {
        await api("POST", "/api/security/2fa/disable/", { password: val(form, "password"), code: val(form, "code") });
        say("Two-factor authentication disabled."); load();
      }) }, icon("ban"), " Disable"));
    box.append(form);
  }

  async function startSetup() {
    const d = await api("POST", "/api/security/2fa/setup/");
    const box = $("tfa-setup"); clear(box); box.hidden = false;
    if (d.qr) box.append(h("img", { src: d.qr, alt: "QR code for your authenticator app", class: "sec-qr" }));
    box.append(
      h("p", { class: "sec-note" }, "Scan the QR code, or enter this key manually in your authenticator app:"),
      h("code", { class: "sec-key" }, d.secret.match(/.{1,4}/g).join(" ")),
      field("6-digit code from the app", "code", "text", { inputmode: "numeric" }),
      h("button", { class: "sec-btn primary", type: "button", onclick: () => guard(async () => {
        const r = await api("POST", "/api/security/2fa/confirm/", { code: val(box, "code") });
        box.hidden = true; clear(box); say("Two-factor authentication is on."); showCodes(r.recovery_codes);
      }) }, icon("check"), " Confirm"));
  }

  function renderPassword() {
    const box = $("pw-form"); clear(box);
    const form = h("div", { class: "sec-form" },
      field("Current password", "current", "password"), field("New password (12+ characters)", "next", "password"),
      h("button", { class: "sec-btn", type: "button", onclick: () => guard(async () => {
        await api("POST", "/api/security/password/", { current_password: val(form, "current"), new_password: val(form, "next") });
        say("Password changed. Other devices were signed out."); renderPassword(); loadSessions();
      }) }, icon("floppy-disk"), " Change password"));
    box.append(form);
  }

  async function loadSessions() {
    const d = await api("GET", "/api/security/sessions/");
    const ul = $("sessions"); clear(ul);
    d.results.forEach((s) => ul.append(h("li", {},
      icon(s.current ? "desktop" : "laptop"), " ", s.ip || "unknown IP", " | ", s.user_agent || "unknown device",
      " | last seen ", new Date(s.last_seen).toLocaleString(), s.current ? " (this device)" : " ",
      s.current ? "" : h("button", { class: "sec-btn small", type: "button", onclick: () => guard(async () => {
        await api("POST", "/api/security/sessions/" + s.id + "/revoke/"); loadSessions();
      }) }, "Sign out"))));
  }

  function renderSecrets(items) {
    const ul = $("secrets"); clear(ul);
    if (!items.length) ul.append(h("li", {}, "No secrets stored."));
    items.forEach((s) => ul.append(h("li", {}, icon("key"), " ", h("strong", {}, s.name), s.hint ? " ending " + s.hint : "",
      " ", h("button", { class: "sec-btn small danger", type: "button", onclick: () => guard(async () => {
        await api("DELETE", "/api/security/secrets/" + encodeURIComponent(s.name) + "/"); load();
      }) }, "Delete"))));
    const box = $("secret-form"); clear(box);
    const form = h("div", { class: "sec-form" },
      field("Name (for example kraken-demo-key)", "name"), field("Value", "value", "password"),
      h("button", { class: "sec-btn", type: "button", onclick: () => guard(async () => {
        await api("PUT", "/api/security/secrets/", { name: val(form, "name"), value: val(form, "value") });
        say("Secret saved (encrypted)."); load();
      }) }, icon("lock"), " Save or replace"));
    box.append(form);
  }

  async function loadAudit(prefix) {
    const d = await api("GET", "/api/security/audit/?limit=50" + (prefix ? "&prefix=" + encodeURIComponent(prefix) : ""));
    const body = $("audit-body"); clear(body);
    d.results.forEach((r) => body.append(h("tr", {},
      h("td", {}, r.at ? new Date(r.at).toLocaleString() : ""), h("td", {}, r.action), h("td", {}, r.detail || ""), h("td", {}, r.ip || ""))));
  }

  async function loadSystem() {
    const ul = $("sys-status"); clear(ul);
    try {
      const d = await api("GET", "/api/system/status/");
      d.checks.forEach((c) => ul.append(h("li", { class: c.level === "ok" ? "ok" : "warn" },
        icon(c.level === "ok" ? "circle-check" : "circle-exclamation"), " ", h("strong", {}, c.label), " ", c.detail)));
    } catch (e) {
      ul.append(h("li", { class: "warn" }, icon("circle-exclamation"), " Available after two-factor authentication is set up."));
    }
  }

  async function load() {
    const o = await api("GET", "/api/security/overview/");
    renderChecks(o.checks); renderTfa(o.two_factor); renderSecrets(o.secrets);
    await loadSessions();
    await loadAudit("");
    await loadSystem();
  }

  function init() {
    if (new URLSearchParams(location.search).get("required")) $("sec-banner").hidden = false;
    renderPassword();
    $("revoke-others").addEventListener("click", () => guard(async () => {
      const r = await api("POST", "/api/security/sessions/revoke-others/");
      say(r.revoked + " other session(s) signed out."); loadSessions();
    }));
    const f = $("audit-filter");
    const input = h("input", { placeholder: "Filter by action prefix (login, 2fa, secret)", class: "sec-input" });
    input.addEventListener("change", () => guard(() => loadAudit(input.value.trim())));
    f.append(input);
    guard(load);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();