(function () {
  const el = (id) => document.getElementById(id);
  const btn = el("bellBtn");
  if (!btn) return;
  const panel = el("bellPanel");
  const list = el("bellList");
  const count = el("bellCount");
  const settingsPanel = el("bellSettingsPanel");

  const KIND_LABELS = {
    opportunity: "New opportunities", signal_change: "Signal changes",
    signal_outcome: "Signal outcomes (target or stop reached)", volatility: "Volatility alerts",
    model: "Model alerts", scan: "Scanner problems", system: "System messages",position: "Paper trading positions",
  };

  function cookie(name) {
    const match = document.cookie.split("; ").find((row) => row.startsWith(name + "="));
    return match ? decodeURIComponent(match.split("=")[1]) : "";
  }

  async function request(url, method, body) {
    const init = { method: method || "GET", credentials: "same-origin",
                   headers: { Accept: "application/json", "X-CSRFToken": cookie("csrftoken") } };
    if (body) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
    const res = await fetch(url, init);
    if (!res.ok) throw new Error("Request failed (" + res.status + ")");
    return res.json();
  }

  function setCount(n) {
    count.hidden = n === 0;
    count.textContent = n > 99 ? "99+" : n;
  }

  function render(data) {
    setCount(data.unread_count);
    list.replaceChildren();
    if (!data.notifications.length) {
      const empty = document.createElement("div");
      empty.className = "bell-empty";
      empty.textContent = "No notifications yet.";
      list.appendChild(empty);
      return;
    }
    data.notifications.forEach((n) => {
      const item = document.createElement("div");
      item.className = "bell-item bell-" + n.severity + (n.read ? " bell-read" : "");
      const title = document.createElement("div");
      title.className = "bell-title";
      title.textContent = n.title;
      const body = document.createElement("div");
      body.className = "bell-body";
      body.textContent = n.body;
      const time = document.createElement("div");
      time.className = "bell-time";
      time.textContent = new Date(n.created_at).toLocaleString();
      item.append(title, body, time);
      item.addEventListener("click", async () => {
        try { if (!n.read) await request("/api/notifications/" + n.id + "/read/", "POST"); } catch (e) { /* ignore */ }
        if (n.data && n.data.link) window.location.href = n.data.link; else refresh();
      });
      list.appendChild(item);
    });
  }

  async function refresh() {
    try { render(await request("/api/notifications/?limit=10")); } catch (e) { /* stay quiet when offline */ }
  }

  async function buildSettings() {
    const prefs = await request("/api/notifications/preferences/");
    settingsPanel.replaceChildren();
    const save = async () => {
      const muted = prefs.kinds.filter((k) => !el("pref-" + k).checked);
      await request("/api/notifications/preferences/", "PUT",
        { muted_kinds: muted, email_enabled: el("pref-email").checked });
    };
    const addRow = (id, label, checked) => {
      const row = document.createElement("label");
      row.className = "bell-pref";
      const box = document.createElement("input");
      box.type = "checkbox"; box.id = id; box.checked = checked;
      box.addEventListener("change", save);
      row.append(box, document.createTextNode(" " + label));
      settingsPanel.appendChild(row);
    };
    prefs.kinds.forEach((k) => addRow("pref-" + k, KIND_LABELS[k] || k, !prefs.muted_kinds.includes(k)));
    addRow("pref-email", "Also email me alerts (needs email set up)", prefs.email_enabled);
  }

  btn.addEventListener("click", (event) => {
    event.stopPropagation();
    panel.hidden = !panel.hidden;
    if (!panel.hidden) refresh();
  });
  panel.addEventListener("click", (event) => event.stopPropagation());
  document.addEventListener("click", () => { panel.hidden = true; });
  el("bellReadAll").addEventListener("click", async () => {
    try { await request("/api/notifications/read-all/", "POST"); } catch (e) { /* ignore */ }
    refresh();
  });
  el("bellSettings").addEventListener("click", async () => {
    settingsPanel.hidden = !settingsPanel.hidden;
    if (!settingsPanel.hidden) { try { await buildSettings(); } catch (e) { /* ignore */ } }
  });

  refresh();
  setInterval(refresh, 60000);
})();