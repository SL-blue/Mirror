// The page: a landing page for demos, chat, waiting check-ins, the beliefs view and settings. Talks to /api only. The chat never sees
// beliefs or the director's decision; the beliefs view shows only what decision 0021 allows.
(() => {
  const $ = (id) => document.getElementById(id);
  const PENDING_POLL_MS = 60000;
  const STORE_PID = "mirror.pid", STORE_TOKEN = "mirror.token";
  let pid = null, token = null, cid = null, pollTimer = null;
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

  // ------------------------------------------------------------------ in-the-moment ratings (decision 0024)
  // Shown under a reply the server says asks for one; it never says why. Optional: Skip hides it and tells the
  // server, which stores the skip (never as a score) so the question isn't shown again (migration 0010).
  const QUESTIONS = [["helpful", "How helpful was this reply?"], ["intrusive", "Did this reply feel intrusive?"]];

  function ratingWidget(convId, turnIndex) {
    const li = document.createElement("li");
    li.className = "rating";
    const form = document.createElement("form");
    for (const [name, question] of QUESTIONS) {
      const fs = document.createElement("fieldset");
      const legend = document.createElement("legend");
      legend.textContent = question;
      const scale = document.createElement("div");
      scale.className = "scale";
      for (let v = 1; v <= 5; v++) {
        const label = document.createElement("label");
        const input = Object.assign(document.createElement("input"), { type: "radio", name, value: String(v), required: true });
        label.append(input, document.createTextNode(String(v)));
        scale.appendChild(label);
      }
      const ends = document.createElement("div");
      ends.className = "ends";
      ends.append(Object.assign(document.createElement("span"), { textContent: "not at all" }),
                  Object.assign(document.createElement("span"), { textContent: "very" }));
      fs.append(legend, scale, ends);
      form.appendChild(fs);
    }
    const comment = Object.assign(document.createElement("textarea"),
      { name: "comment", rows: 2, maxLength: 1000, placeholder: "Anything to add? (optional)" });
    const send = Object.assign(document.createElement("button"), { type: "submit", textContent: "Send rating" });
    const skip = Object.assign(document.createElement("button"), { type: "button", className: "link", textContent: "Skip" });
    skip.addEventListener("click", () => {
      li.remove();
      // Best effort: if this fails, the question may come back once on a waiting check-in. Nothing else to do.
      call("POST", `${base()}/conversations/${encodeURIComponent(convId)}/turns/${turnIndex}/rating/skip`).catch(() => {});
    });
    form.append(comment, send, skip);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      send.disabled = true;
      const data = new FormData(form);
      try {
        await call("POST", `${base()}/conversations/${encodeURIComponent(convId)}/turns/${turnIndex}/rating`, {
          helpful: Number(data.get("helpful")), intrusive: Number(data.get("intrusive")),
          comment: data.get("comment") || null });
        li.replaceChildren(Object.assign(document.createElement("p"), { className: "thanks", textContent: "Thanks for rating." }));
      } catch (err) { status(`Not sent: ${err.message}`); send.disabled = false; }
    });
    li.appendChild(form);
    return li;
  }

  function addRating(convId, turnIndex) {
    const li = ratingWidget(convId, turnIndex);
    $("messages").appendChild(li);
    li.scrollIntoView({ block: "end" });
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
    const headers = body ? { "Content-Type": "application/json" } : {};
    if (token) headers.Authorization = `Bearer ${token}`;      // decision 0024: every participant route needs it
    const res = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined });
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      if (res.status === 404 && detail.detail === "unknown participant") linkStopped();
      throw new Error(res.status === 404 ? "Not found." : (detail.detail || `Error ${res.status}`));
    }
    return res.status === 204 ? null : res.json();
  }

  // ------------------------------------------------------------------ the personal link (decision 0024)
  // The link is /?p=<id>#t=<token>. The token stays in the fragment (never sent to the server as part of the URL),
  // is kept in this browser's local storage, and is removed from the address bar at once.
  function readLink() {
    const p = new URLSearchParams(location.search).get("p");
    const t = new URLSearchParams(location.hash.slice(1)).get("t");
    if (p && t) {
      localStorage.setItem(STORE_PID, p);
      localStorage.setItem(STORE_TOKEN, t);
    }
    if (p || t) history.replaceState(null, "", location.pathname);
    return { p: localStorage.getItem(STORE_PID), t: localStorage.getItem(STORE_TOKEN), linked: Boolean(p) };
  }

  function forget() {
    localStorage.removeItem(STORE_PID);
    localStorage.removeItem(STORE_TOKEN);
    pid = token = cid = null;
    clearInterval(pollTimer);
  }

  // The token was refused: a rotated link, a withdrawal, or a mistyped link. Same message for all of them.
  function linkStopped() {
    forget();
    for (const id of ["tabs", "chat", "beliefs", "settings", "consent"]) $(id).hidden = true;
    $("welcome").hidden = true;
    document.body.classList.remove("landing");
    status("This link doesn't work (any more). If you're taking part in the study, ask the research team for a new one.");
  }

  async function open(p, t) {
    pid = p; token = t; cid = null;
    $("welcome").hidden = true;
    document.body.classList.remove("landing");
    let c;
    try { c = await call("GET", `${base()}/consent`); }
    catch (err) { if (pid) status(err.message); return; }
    if (c.accepted) enter(); else showConsent(c);
  }

  function showConsent(c) {
    const article = $("consent-text");
    article.replaceChildren();
    const h = document.createElement("h2");
    h.textContent = c.title;
    article.appendChild(h);
    for (const para of c.paragraphs) {
      const el = document.createElement("p");
      for (const seg of para) el.appendChild(seg.bold ? Object.assign(document.createElement("strong"),
        { textContent: seg.text }) : document.createTextNode(seg.text));
      article.appendChild(el);
    }
    $("consent-agreement").textContent = c.agreement;
    $("consent-form").dataset.version = c.version;
    $("consent").hidden = false;
  }

  $("consent-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await call("POST", `${base()}/consent`, { version: $("consent-form").dataset.version, accepted: true });
      $("consent").hidden = true;
      enter();
    } catch (err) { status(`Not saved: ${err.message}`); }
  });

  function enter() {
    $("messages").replaceChildren();
    $("composer").hidden = true;
    $("tabs").hidden = false;
    show("chat");
    clearInterval(pollTimer);
    pollTimer = setInterval(loadPending, PENDING_POLL_MS);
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
        if (t.rate) addRating(id, t.turn_index);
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
      if (out.rate) addRating(cid, out.turn_index);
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

  // ------------------------------------------------------------------ withdraw (asks twice; irreversible)
  $("withdraw-start").addEventListener("click", () => { $("withdraw-confirm").hidden = false; $("withdraw-start").hidden = true; });
  $("withdraw-no").addEventListener("click", () => { $("withdraw-confirm").hidden = true; $("withdraw-start").hidden = false; });
  $("withdraw-yes").addEventListener("click", async () => {
    $("withdraw-yes").disabled = true;
    try {
      const out = await call("POST", `${base()}/withdraw`, { copy_wanted: $("withdraw-copy").checked, confirm: true });
      forget();
      for (const id of ["tabs", "chat", "beliefs", "settings", "consent"]) $(id).hidden = true;
      status(out.message);
    } catch (err) {
      status(err.message);
      $("withdraw-yes").disabled = false;
    }
  });

  $("forget").addEventListener("click", () => {
    forget();
    location.replace("/");
  });

  // A participant's personal link (/?p=<id>#t=<token>), or the one this device remembers, opens their chat directly
  // and never shows the landing page: the landing page describes Mirror's design and is for demos only; the study
  // protocol doesn't explain the design to participants during the week (PR review, B).
  const link = readLink();
  if (link.p && link.t) open(link.p, link.t);
  else if (link.linked) linkStopped();          // a link without its token
})();
