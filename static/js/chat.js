(function () {
  const el = (id) => document.getElementById(id);
  const log = el("chatLog");
  const input = el("chatInput");
  const sendBtn = el("chatSend");
  const convSel = el("chatConversation");
  let conversationId = null;
  let busy = false;

  const GREETING = "Hi. Ask me to analyse an instrument, for example \"Analyse EUR/USD\". " +
    "Type \"help\" to see everything I can do.";

  function cookie(name) {
    const match = document.cookie.split("; ").find((row) => row.startsWith(name + "="));
    return match ? decodeURIComponent(match.split("=")[1]) : "";
  }

  async function request(url, init) {
    const res = await fetch(url, init);
    let body = {};
    try { body = await res.json(); } catch (e) { /* non-JSON error page */ }
    if (!res.ok) throw new Error(body.detail || "Request failed (" + res.status + ")");
    return body;
  }

  const getJSON = (url) => request(url, {
    credentials: "same-origin", headers: { Accept: "application/json" },
  });

  const postJSON = (url, data) => request(url, {
    method: "POST", credentials: "same-origin",
    headers: {
      Accept: "application/json", "Content-Type": "application/json",
      "X-CSRFToken": cookie("csrftoken"),
    },
    body: JSON.stringify(data),
  });

  function showError(message) {
    const box = el("chatError");
    box.textContent = message;
    box.hidden = !message;
  }

    function noteFor(data) {
    if (!data) return "";
    if (data.fallback) return "Standard answer. Claude was not used: " + data.fallback + ".";
    if (data.responder === "claude") return "Reworded by Claude. Numbers checked against the analysis.";
    return "";
  }

  function appendNote(div, note) {
    if (!note) return;
    const span = document.createElement("span");
    span.className = "bubble-note";
    span.textContent = note;
    div.appendChild(span);
  }

  function addBubble(role, text, extraClass, note) {
    const div = document.createElement("div");
    div.className = "bubble bubble-" + role + (extraClass ? " " + extraClass : "");
    div.textContent = text;
    appendNote(div, note);
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    return div;
  }





  function resetLog() {
    log.replaceChildren();
    addBubble("assistant", GREETING);
  }

  async function loadConversations() {
    try {
      const data = await getJSON("/api/chat/conversations/");
      convSel.replaceChildren();
      const fresh = document.createElement("option");
      fresh.value = "";
      fresh.textContent = "New conversation";
      convSel.appendChild(fresh);
      data.conversations.forEach((c) => {
        const opt = document.createElement("option");
        opt.value = c.id;
        opt.textContent = c.title || "Conversation " + c.id;
        convSel.appendChild(opt);
      });
      convSel.value = conversationId === null ? "" : String(conversationId);
    } catch (err) {
      showError(err.message);
    }
  }

  async function openConversation(id) {
    try {
      const data = await getJSON("/api/chat/conversations/" + id + "/");
      conversationId = data.id;
      log.replaceChildren();
      data.messages.forEach((m) => addBubble(m.role, m.content, null, noteFor(m.data)));
      showError("");
    } catch (err) {
      showError(err.message);
    }
  }

  async function send(text) {
    if (busy || !text.trim()) return;
    busy = true;
    sendBtn.disabled = true;
    showError("");
    addBubble("user", text);
    input.value = "";
    const pending = addBubble("assistant", "Working on it. Analyses can take several seconds...", "bubble-pending");
    try {
      const data = await postJSON("/api/chat/message/", { text: text, conversation_id: conversationId });
      conversationId = data.conversation_id;
      pending.textContent = data.reply.content;
      appendNote(pending, noteFor(data.reply.data));
      pending.classList.remove("bubble-pending");
      log.scrollTop = log.scrollHeight;
      await loadConversations();
    } catch (err) {
      pending.remove();
      showError(err.message);
    } finally {
      busy = false;
      sendBtn.disabled = false;
      input.focus();
    }
  }

  sendBtn.addEventListener("click", () => send(input.value));
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); send(input.value); }
  });
  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => send(chip.dataset.text));
  });
  convSel.addEventListener("change", () => {
    if (convSel.value === "") { conversationId = null; resetLog(); }
    else { openConversation(convSel.value); }
  });

  resetLog();
  loadConversations();
})();