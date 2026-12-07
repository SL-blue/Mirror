// The page: a landing page for demos, chat, waiting check-ins, the beliefs view and settings. Talks to /api only. The chat never sees
// beliefs or the director's decision; the beliefs view shows only what decision 0021 allows.
(() => {
  const $ = (id) => document.getElementById(id);
  const PENDING_POLL_MS = 60000;
  let pid = null, cid = null, pollTimer = null;
  const base = () => `/api/participants/${encodeURIComponent(pid)}`;

  function status(text) { $("status").textContent = text || ""; }

  function add(role, text) {
    const li = document.createElement("li");
    li.className = role;
    li.textContent = text;
    $("messages").appendChild(li);
    li.scrollIntoView({ block: "end" });
    starters();
  }

  // One-tap openers while a conversation is empty (low friction: options, not only an empty box).
  function starters() { $("starters").hidden = !cid || $("messages").children.length > 0; }
  for (const b of document.querySelectorAll("#starters button")) {
    b.addEventListener("click", () => { $("message").value = b.textContent; $("message").focus(); });
  }

  function typing(on) {
    $("typing")?.remove();
    if (!on) return;
    const li = document.createElement("li");
    li.id = "typing";
    li.className = "mirror typing";
    li.setAttribute("aria-label", "Mirror is typing");
    li.append(document.createElement("span"), document.createElement("span"), document.createElement("span"));
    $("messages").appendChild(li);
    li.scrollIntoView({ block: "end" });
  }

  async function call(method, url, body) {
    const res = await fetch(url, {
      method, headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      throw new Error(res.status === 404 ? "Not found." : (detail.detail || `Error ${res.status}`));
    }
    return res.status === 204 ? null : res.json();
  }

  // ------------------------------------------------------------------ tabs
  function show(tab) {
    for (const b of document.querySelectorAll("#tabs button")) b.setAttribute("aria-pressed", String(b.dataset.tab === tab));
    for (const id of ["chat", "beliefs", "settings"]) $(id).hidden = id !== tab;
    status("");
    if (tab === "beliefs") loadBeliefs();
    if (tab === "settings") loadSettings();
    if (tab === "chat") loadPending();
  }
  for (const b of document.querySelectorAll("#tabs button")) b.addEventListener("click", () => show(b.dataset.tab));

  $("who").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("pid").value.trim();
    try {
      await call("GET", `/api/participants/${encodeURIComponent(id)}/preferences`);   // 404 for an unknown id
    } catch (err) { status(err.message === "Not found." ? "Unknown participant." : err.message); return; }
    pid = id; cid = null;
    $("messages").replaceChildren();
    $("composer").hidden = true;
    $("tabs").hidden = false;
    $("welcome").hidden = true;
    document.body.classList.remove("landing");
    show("chat");
    clearInterval(pollTimer);
    pollTimer = setInterval(loadPending, PENDING_POLL_MS);
  });

  // The landing page's own box just fills in the header form.
  $("start").addEventListener("submit", (e) => {
    e.preventDefault();
    $("pid").value = $("start-pid").value.trim();
    $("who").requestSubmit();
  });

  // ------------------------------------------------------------------ chat
  $("new-conversation").addEventListener("click", async () => {
    try {
      cid = (await call("POST", `${base()}/conversations`)).conversation_id;
      $("messages").replaceChildren();
      $("composer").hidden = false;
      starters();
      $("message").focus();
    } catch (err) { status(err.message); }
  });

  async function openConversation(id) {
    try {
      const conv = await call("GET", `${base()}/conversations/${encodeURIComponent(id)}`);
      cid = id;
      $("messages").replaceChildren();
      for (const t of conv.turns) {
        if (t.user_text !== null) add("user", t.user_text);
        add("mirror", t.assistant_text);
      }
      $("composer").hidden = false;
      $("message").focus();
    } catch (err) { status(err.message); }
  }

  async function loadPending() {
    if (!pid) return;
    try {
      const items = await call("GET", `${base()}/checkins`);
      const list = $("pending-list");
      list.replaceChildren();
      for (const p of items) {
        if (p.conversation_id === cid) continue;          // already open
        const li = document.createElement("li");
        const b = document.createElement("button");
        b.type = "button";
        b.className = "link";
        b.textContent = p.preview;
        b.addEventListener("click", async () => { await openConversation(p.conversation_id); loadPending(); });
        li.appendChild(b);
        list.appendChild(li);
      }
      $("pending").hidden = list.children.length === 0;
    } catch (err) { /* the list is a convenience; the chat still works */ }
  }

  $("composer").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("message").value.trim();
    if (!text || !cid) return;
    $("send").disabled = true;
    add("user", text);
    $("message").value = "";
    typing(true);
    try {
      const out = await call("POST", `${base()}/conversations/${encodeURIComponent(cid)}/turns`, { message: text });
      typing(false);
      add("mirror", out.reply);
      status("");
      loadPending();
    } catch (err) {
      typing(false);
      status(`Not sent: ${err.message}`);
    } finally {
      $("send").disabled = false;
      $("message").focus();
    }
  });

  $("message").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("composer").requestSubmit(); }
  });

  // ------------------------------------------------------------------ beliefs view
  async function loadBeliefs() {
    const list = $("beliefs-list");
    list.replaceChildren();
    try {
      const page = await call("GET", `${base()}/beliefs`);
      $("beliefs-note").hidden = !page.note;
      $("beliefs-note").textContent = page.note || "";
      if (!page.note && page.beliefs.length === 0) {
        $("beliefs-note").hidden = false;
        $("beliefs-note").textContent = "Nothing yet.";
      }
      for (const b of page.beliefs) list.appendChild(beliefItem(b));
    } catch (err) { status(err.message); }
  }

  function beliefItem(b) {
    const li = document.createElement("li");
    const text = document.createElement("p");
    text.textContent = b.statement;
    const sure = document.createElement("span");
    sure.className = "sure";
    sure.textContent = `How sure Mirror is: ${b.how_sure}`;
    const wrong = document.createElement("button");
    wrong.type = "button";
    wrong.textContent = "This is wrong";
    wrong.addEventListener("click", () => {
      wrong.hidden = true;
      const form = document.createElement("form");
      const words = document.createElement("textarea");
      words.rows = 2; words.maxLength = 1000;
      words.placeholder = "What's not right about it? (optional)";
      const send = document.createElement("button");
      send.type = "submit";
      send.textContent = "Send";
      form.append(words, send);
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        send.disabled = true;
        try {
          await call("POST", `${base()}/beliefs/${encodeURIComponent(b.id)}/wrong`, { words: words.value });
          li.replaceChildren(Object.assign(document.createElement("p"),
            { className: "thanks", textContent: "Thanks. Mirror will take that into account." }));
        } catch (err) { status(`Not sent: ${err.message}`); send.disabled = false; }
      });
      li.appendChild(form);
      words.focus();
    });
    li.append(text, sure, wrong);
    return li;
  }

  // ------------------------------------------------------------------ settings
  async function loadSettings() {
    try {
      const prefs = await call("GET", `${base()}/preferences`);
      for (const [name, value] of Object.entries(prefs)) {
        const input = document.querySelector(`#settings-form input[name="${name}"][value="${value}"]`);
        if (input) input.checked = true;
      }
    } catch (err) { status(err.message); }
  }

  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {};
    for (const name of ["interpretations", "directness", "checkins"]) {
      const checked = document.querySelector(`#settings-form input[name="${name}"]:checked`);
      if (checked) body[name] = checked.value;
    }
    try {
      await call("PUT", `${base()}/preferences`, body);
      status("Saved. This applies from your next message.");
    } catch (err) { status(`Not saved: ${err.message}`); }
  });

  // A participant's personal link (/?p=<id>) opens their chat directly and never shows the landing page: the landing
  // page describes Mirror's design and is for demos only; the study protocol doesn't explain the design to
  // participants during the week (PR review, B).
  const linked = new URLSearchParams(location.search).get("p");
  if (linked) {
    $("welcome").hidden = true;
    document.body.classList.remove("landing");
    $("pid").value = linked;
    $("who").requestSubmit();
  }
})();
