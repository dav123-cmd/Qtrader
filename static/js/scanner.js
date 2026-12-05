(function () {
  const el = (id) => document.getElementById(id);
  const body = el("scBody");
  let timer = null;

  function cookie(name) {
    const match = document.cookie.split("; ").find((row) => row.startsWith(name + "="));
    return match ? decodeURIComponent(match.split("=")[1]) : "";
  }

  async function request(url, init) {
    const res = await fetch(url, init);
    let data = {};
    try { data = await res.json(); } catch (e) { /* non-JSON error page */ }
    if (!res.ok) throw new Error(data.detail || "Request failed (" + res.status + ")");
    return data;
  }

  const getJSON = (url) => request(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
  const postJSON = (url) => request(url, {
    method: "POST", credentials: "same-origin",
    headers: { Accept: "application/json", "X-CSRFToken": cookie("csrftoken") },
  });

  const words = (s) => (s ? String(s).replace(/_/g, " ") : "--");
  const fmt = (n) => (n === null || n === undefined ? "--" : Number(n).toLocaleString(undefined, { maximumFractionDigits: 6 }));

  function showError(message) {
    const box = el("scError");
    box.textContent = message;
    box.hidden = !message;
  }

  function setStatus(run) {
    const tag = el("scStatus");
    if (!run) {
      tag.className = "tag";
      tag.textContent = "NO SCAN YET";
      el("scMeta").textContent = "";
      return;
    }
    const kind = run.status === "completed" ? "historical" : run.status === "running" ? "delayed" : "sample";
    tag.className = "tag tag-" + kind;
    tag.textContent = run.status.toUpperCase();
    const c = run.counts;
    el("scMeta").textContent = "started " + new Date(run.started_at).toLocaleString() +
      (run.duration_s !== null ? ", took " + run.duration_s.toFixed(0) + "s" : "") +
      " | " + c.total + " instruments: " + c.screened + " screened, " + c.analysed + " analysed, " +
      c.skipped + " skipped, " + c.errors + " errors" + (run.error ? " | " + run.error : "");
  }

  function actionClass(action) {
    return action === "BUY" ? "stance-supports" : action === "SELL" ? "stance-opposes"
      : action === "HOLD" ? "stance-caution" : "stance-info";
  }

  function addCell(row, text, className) {
    const td = document.createElement("td");
    td.textContent = text;
    if (className) td.className = className;
    row.appendChild(td);
  }

  async function loadReport(decisionId, target, button) {
    button.disabled = true;
    try {
      const data = await getJSON("/api/central-ai/decisions/" + decisionId + "/report/");
      target.textContent = data.text;
    } catch (err) {
      target.textContent = err.message;
    }
  }

  function detailRow(result) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 7;
    const lines = [];
    if (result.headline) lines.push(result.headline);
    if (result.explanation) lines.push(result.explanation);
    if (result.trade_plan) {
      const p = result.trade_plan;
      lines.push("Entry " + fmt(p.entry) + ", stop " + fmt(p.stop_loss) + ", target " + fmt(p.take_profit) +
        ", reward-to-risk " + fmt(p.risk_reward));
    }
    if (result.detail) lines.push(result.detail);
    if (!lines.length) lines.push("Not analysed in full: it was outside the top candidates this run.");

    const text = document.createElement("div");
    text.className = "muted";
    text.style.whiteSpace = "pre-wrap";
    text.textContent = lines.join("\n");
    td.appendChild(text);

    if (result.decision_id) {
      const pre = document.createElement("pre");
      pre.className = "report-text";
      pre.hidden = true;
      const button = document.createElement("button");
      button.className = "chip";
      button.textContent = "Load full reasoning report";
      button.addEventListener("click", () => { pre.hidden = false; loadReport(result.decision_id, pre, button); });
      td.appendChild(button);
      td.appendChild(pre);
    }
    tr.appendChild(td);
    return tr;
  }

  function render(data) {
    setStatus(data.run);
    body.replaceChildren();
    if (!data.run) {
      const tr = document.createElement("tr");
      addCell(tr, "No scan has run yet. Click \"Run scan now\" (the worker must be running).");
      tr.firstChild.colSpan = 7;
      body.appendChild(tr);
    }
    data.results.forEach((r) => {
      const tr = document.createElement("tr");
      tr.className = "clickable-row";
      addCell(tr, r.rank === null ? "-" : r.rank);
      addCell(tr, r.symbol + " (" + r.market + ")");
      addCell(tr, words(r.bias), r.bias === "bullish" ? "stance-supports" : r.bias === "bearish" ? "stance-opposes" : "");
      addCell(tr, r.prescreen_score === null ? "--" : r.prescreen_score.toFixed(2));
      addCell(tr, r.tags.length ? r.tags.map(words).join(", ") : "none");
      addCell(tr, r.action || (r.status === "error" ? "error" : "not analysed"), actionClass(r.action));
      addCell(tr, r.evidence_score === null ? "--" : r.evidence_score.toFixed(2));
      let details = null;
      tr.addEventListener("click", () => {
        if (details) { details.remove(); details = null; return; }
        details = detailRow(r);
        tr.after(details);
      });
      body.appendChild(tr);
    });

    const list = el("scSkipped");
    list.replaceChildren();
    data.skipped.forEach((s) => {
      const li = document.createElement("li");
      li.textContent = s.symbol + ": " + s.detail;
      list.appendChild(li);
    });
    el("scSkippedSummary").textContent = "Skipped (" + data.skipped.length + ")";
  }

  async function load() {
    clearTimeout(timer);
    let running = false;
    try {
      const data = await getJSON("/api/scanner/latest/");
      render(data);
      running = data.run && data.run.status === "running";
    } catch (err) {
      showError(err.message);
    }
    timer = setTimeout(load, running ? 4000 : 60000);
  }

  el("scRun").addEventListener("click", async () => {
    showError("");
    try {
      await postJSON("/api/scanner/run/");
      el("scStatus").className = "tag tag-delayed";
      el("scStatus").textContent = "QUEUED";
      clearTimeout(timer);
      timer = setTimeout(load, 3000);
    } catch (err) {
      showError(err.message);
    }
  });

  load();
})();