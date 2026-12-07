// The plain chat page. Talks to /api only; it never sees beliefs, ids of beliefs or the director's decision.
(() => {
  const $ = (id) => document.getElementById(id);
  let pid = null, cid = null;

  function add(role, text) {
    const li = document.createElement("li");
    li.className = role;
    li.textContent = text;
    $("messages").appendChild(li);
    li.scrollIntoView({ block: "end" });
  }

  function status(text) { $("status").textContent = text || ""; }

  async function call(method, url, body) {
    const res = await fetch(url, {
      method, headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      throw new Error(res.status === 404 ? "Unknown participant." : (detail.detail || `Error ${res.status}`));
    }
    return res.json();
  }

  $("who").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const id = $("pid").value.trim();
      const out = await call("POST", `/api/participants/${encodeURIComponent(id)}/conversations`);
      pid = id; cid = out.conversation_id;
      $("messages").replaceChildren();
      $("composer").hidden = false;
      $("message").focus();
      status("");
    } catch (err) { status(err.message); }
  });

  $("composer").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("message").value.trim();
    if (!text || !cid) return;
    $("send").disabled = true;
    add("user", text);
    $("message").value = "";
    status("Mirror is thinking…");
    try {
      const out = await call("POST",
        `/api/participants/${encodeURIComponent(pid)}/conversations/${encodeURIComponent(cid)}/turns`,
        { message: text });
      add("mirror", out.reply);
      status("");
    } catch (err) {
      status(`Not sent: ${err.message}`);
    } finally {
      $("send").disabled = false;
      $("message").focus();
    }
  });

  $("message").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("composer").requestSubmit(); }
  });
})();
