/* LAVE OS staff dashboard. Plain JS, hash-routed, talks to /api/staff with the session cookie. */
(() => {
  "use strict";

  const app = document.getElementById("app");
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = (p) => "£" + ((p || 0) / 100).toFixed(2);
  const toPence = (v) => Math.round(parseFloat(String(v).replace(/[£,\s]/g, "")) * 100);
  // What the client told us about a piece to quote: their description and photos (services/quote_notes.py).
  function quoteNote(o, l) {
    if (!l.note && !l.photos?.length) return "";
    const before = o.requested_items.slice(0, o.requested_items.indexOf(l)).reduce((n, x) => n + (x.photos?.length || 0), 0);
    return `<div class="quote-note">${l.note ? `<p class="small" style="white-space:pre-wrap;margin:4px 0">“${esc(l.note)}”</p>` : ""}
      ${l.photos?.length ? `<div class="thumb-row">${l.photos.map((_, i) => `<a href="/api/staff/orders/${o.id}/quote-photos/${before + i}" target="_blank" rel="noopener"><img src="/api/staff/orders/${o.id}/quote-photos/${before + i}" alt="Client's photo of the piece to quote" loading="lazy"></a>`).join("")}</div>` : ""}</div>`;
  }
  const parse = (iso) => new Date(iso.length === 10 ? iso + "T00:00:00" : iso);
  const D = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });
  const DT = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const T = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });
  const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const human = (s) => String(s || "").replace(/_/g, " ");
  const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

  const STATUS_LABEL = {
    awaiting_collection: "Awaiting collection", collected: "Collected", awaiting_customer_call: "Awaiting customer call", inspected: "Inspected", in_care: "In care",
    quality_check: "Quality check", ready: "Ready", out_for_delivery: "Out for delivery", delivered: "Delivered", cancelled: "Cancelled",
  };
  // Mirrors app/services/orders.py TRANSITIONS; the server is the authority.
  const NEXT = {
    awaiting_collection: ["collected", "cancelled"], collected: ["inspected", "cancelled"], awaiting_customer_call: ["cancelled"], inspected: ["in_care"],
    in_care: ["quality_check"], quality_check: ["ready", "in_care"], ready: ["out_for_delivery", "delivered"],
    out_for_delivery: ["delivered", "ready"], delivered: [], cancelled: [],
  };
  const ACTION_LABEL = {
    collected: "Mark collected", inspected: "Mark inspected", in_care: "Start care", quality_check: "Send to quality check",
    ready: "Mark ready", out_for_delivery: "Out for delivery", delivered: "Mark delivered", cancelled: "Cancel order",
  };
  const PIPE = ["awaiting_collection", "collected", "awaiting_customer_call", "inspected", "in_care", "quality_check", "ready", "out_for_delivery"];

  const pill = (status) => {
    const cls = { delivered: "ok", paid: "ok", completed: "ok", stored: "ok", waived: "ok", cancelled: "err", failed: "err", missed: "err",
      unpaid: "warn", retrieval_requested: "warn", awaiting_customer_call: "warn", ready: "ink", en_route: "ink", dispatched: "ok", collected: "ok",
      pending_payment: "warn" }[status] || "";
    return `<span class="pill ${cls}">${esc(STATUS_LABEL[status] || human(status))}</span>`;
  };

  // Density rules (13–14 of the profitability rules): set by hand in Settings → Slots.
  const ROUTE_DAY_NOTE = `<section class="panel note-box"><h2>Route days: two rules you set here</h2>
    <p><strong>13. Only open slots on route days.</strong> At launch, keep collections to a few days (for example Tuesday, Thursday and Saturday) and set every other day's capacity to 0. Fuller days cost less per job: about £14 at 8 jobs a day, under £10 at 12.</p>
    <p><strong>14. Open another route day once each day averages about 12 jobs.</strong> A new day only pays once it can reach 8 jobs. Check <a href="#/profit">Profitability</a> for jobs per route day.</p>
    <p class="small muted">Route days must still support the 48-hour promise: with fewer days, some returns land later than 48 hours, never earlier.</p></section>`;

  let me = null;
  // The open editor's unsaved-changes check and save action, or null when no editor is open.
  let unsaved = null;
  let saveShortcut = null;
  let services = [];

  async function api(method, path, body) {
    const res = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined, credentials: "same-origin" });
    if (res.status === 401 && !path.endsWith("/auth/login")) { me = null; renderLogin(); throw new Error("Signed out"); }
    if (res.status === 204) return null;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = typeof data.detail === "string" ? data.detail : Array.isArray(data.detail) ? "Check the form: " + data.detail.map((d) => d.loc?.slice(-1)[0]).join(", ") : "Something went wrong. Try again.";
      throw new Error(msg);
    }
    return data;
  }

  /* A photo of a piece (from the phone's camera or a file), then the piece as the tag page shows it. */
  async function uploadPhoto(garmentId, file) {
    const fd = new FormData(); fd.append("photo", file);
    const res = await fetch(`/api/staff/items/${garmentId}/photos`, { method: "POST", body: fd, credentials: "same-origin" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The photo couldn't be uploaded. Try again.");
    return data;
  }

  // What a tag's QR code or a scanner gives (lavelondon.com/t/LV-7K2M9P-01), or a typed tag: the tag itself.
  const tagFrom = (text) => { const m = String(text).trim().match(/\/t\/([A-Za-z0-9-]+)/); return (m ? m[1] : String(text).trim()).toUpperCase(); };

  function toast(msg, isErr = false) {
    const t = document.createElement("div");
    t.className = "toast" + (isErr ? " err" : "");
    t.setAttribute("role", "status");
    t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), isErr ? 5000 : 2500);
  }

  // Run an action, report errors as a toast, then re-render the current route.
  const act = (fn, okMsg) => async (...args) => {
    try { await fn(...args); if (okMsg) toast(okMsg); route(); }
    catch (e) { if (e.message !== "Signed out") toast(e.message, true); }
  };

  /* Login & shell */

  function renderLogin() {
    app.innerHTML = `<div class="login"><form id="login">
      <div class="brand"><img src="/static/site/brand/lave-wordmark-navy.svg" alt="LAVE" width="174" height="48"><small style="display:block;font-size:11px;letter-spacing:.24em;margin-top:6px">Atelier OS</small></div>
      <label>Email<input name="email" type="email" autocomplete="username" required></label>
      <label>Password<input name="password" type="password" autocomplete="current-password" required></label>
      <p class="error" hidden></p>
      <button class="btn primary" type="submit">Sign in</button>
      <button class="link small" type="button" id="forgot">Forgot password?</button>
    </form></div>`;
    document.getElementById("forgot").addEventListener("click", renderForgot);
    document.getElementById("login").addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = Object.fromEntries(new FormData(e.target).entries());
      try {
        const r = await api("POST", "/api/staff/auth/login", f);
        if (r.two_step) { renderCode(r.pending); return; }
        me = { ...r.staff, setup_two_step: r.setup_two_step };
        route();
      } catch (ex) { const el = e.target.querySelector(".error"); el.textContent = ex.message; el.hidden = false; }
    });
  }

  // Two-step sign-in: the code from the authenticator app, after the password.
  function renderCode(pending) {
    app.innerHTML = `<div class="login"><form id="code-form">
      <div class="brand"><img src="/static/site/brand/lave-wordmark-navy.svg" alt="LAVE" width="174" height="48"><small style="display:block;font-size:11px;letter-spacing:.24em;margin-top:6px">Atelier OS</small></div>
      <p class="small">Enter the six-digit code from your authenticator app.</p>
      <label>Code<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="20" required autofocus></label>
      <p class="small muted">Lost your phone? Enter one of your recovery codes instead.</p>
      <p class="error" hidden></p>
      <button class="btn primary" type="submit">Sign in</button>
      <button class="link small" type="button" id="back">Back</button>
    </form></div>`;
    document.getElementById("back").addEventListener("click", renderLogin);
    document.getElementById("code-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        me = (await api("POST", "/api/staff/auth/login/code", { pending, code: e.target.code.value })).staff;
        route();
      } catch (ex) { const el = e.target.querySelector(".error"); el.textContent = ex.message; el.hidden = false; }
    });
  }

  // Set up two-step sign-in: scan the QR code, confirm with a code, keep the recovery codes.
  async function twoStepSetup(box, { forced = false } = {}) {
    const r = await api("POST", "/api/staff/auth/two-step/setup");
    box.innerHTML = `<section class="panel stack" style="max-width:520px">
      <h2>Turn on two-step sign-in</h2>
      ${forced ? `<p class="notice small">LAVE OS now asks everyone to use two-step sign-in. It takes a minute.</p>` : ""}
      <p class="small">1. Open an authenticator app on your phone (Google Authenticator, Microsoft Authenticator or 1Password) and scan this code.</p>
      <div class="qr">${r.qr_svg}</div>
      <p class="small muted">Can't scan? Enter this key instead: <span class="tag">${esc(r.secret)}</span></p>
      <form id="enable" class="stack"><label>2. Enter the six-digit code it shows<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" required></label>
        <p class="error" hidden></p><div><button class="btn primary">Turn on</button></div></form></section>`;
    box.querySelector("#enable").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const done = await api("POST", "/api/staff/auth/two-step/enable", { code: e.target.code.value });
        me = { ...me, ...done.staff, setup_two_step: false };
        box.innerHTML = `<section class="panel stack" style="max-width:520px"><h2>Two-step sign-in is on</h2>
          <p>Keep these recovery codes somewhere safe, such as your password manager. Each one works once, if you lose your phone. They won't be shown again.</p>
          <pre class="recovery">${done.recovery_codes.map(esc).join("\n")}</pre>
          <div class="row"><button class="btn primary" id="saved-codes">I've saved them</button></div></section>`;
        box.querySelector("#saved-codes").addEventListener("click", () => { location.hash = forced ? "#/today" : "#/settings?tab=security"; route(); });
      } catch (ex) { const el = e.target.querySelector(".error"); el.textContent = ex.message; el.hidden = false; }
    });
  }

  function renderForgot() {
    app.innerHTML = `<div class="login"><form id="forgot-form">
      <div class="brand"><img src="/static/site/brand/lave-wordmark-navy.svg" alt="LAVE" width="174" height="48"><small style="display:block;font-size:11px;letter-spacing:.24em;margin-top:6px">Atelier OS</small></div>
      <p class="small">Enter your staff email and we'll send you a link to choose a new password.</p>
      <label>Email<input name="email" type="email" autocomplete="username" required></label>
      <p class="error" hidden></p><p class="small ok" hidden role="status"></p>
      <button class="btn primary" type="submit">Email me a link</button>
      <button class="link small" type="button" id="back">Back to sign in</button>
    </form></div>`;
    document.getElementById("back").addEventListener("click", renderLogin);
    document.getElementById("forgot-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target, err = f.querySelector(".error"), ok = f.querySelector(".ok");
      try {
        await api("POST", "/api/staff/auth/forgot", { email: f.email.value });
        err.hidden = true; ok.hidden = false;
        ok.textContent = "If that email belongs to a staff account, a link is on its way. It works for one hour.";
      } catch (ex) { err.textContent = ex.message; err.hidden = false; }
    });
  }

  function renderReset(token) {
    app.innerHTML = `<div class="login"><form id="reset-form">
      <div class="brand"><img src="/static/site/brand/lave-wordmark-navy.svg" alt="LAVE" width="174" height="48"><small style="display:block;font-size:11px;letter-spacing:.24em;margin-top:6px">Atelier OS</small></div>
      <p class="small">Choose a new password (12 characters or more).</p>
      <label>New password<input name="password" type="password" autocomplete="new-password" minlength="12" required></label>
      <label>Type it again<input name="again" type="password" autocomplete="new-password" minlength="12" required></label>
      <p class="error" hidden></p>
      <button class="btn primary" type="submit">Save new password</button>
    </form></div>`;
    document.getElementById("reset-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target, err = f.querySelector(".error");
      if (f.password.value !== f.again.value) { err.textContent = "The two passwords don't match."; err.hidden = false; return; }
      try {
        const r = await api("POST", "/api/staff/auth/reset", { token, password: f.password.value });
        history.replaceState(null, "", "/admin#/today");
        renderLogin();
        document.querySelector('#login input[name="email"]').value = r.email;
        const note = document.querySelector("#login .error");
        note.className = "small ok"; note.textContent = "Password changed. Sign in with your new password."; note.hidden = false;
      } catch (ex) { err.textContent = ex.message; err.hidden = false; }
    });
  }

  function shell(active, title, actionsHtml = "") {
    const isOps = me.role !== "driver";
    const admin = me.role === "admin";
    // Related screens share one menu item, with tabs across the top (Stanley, 14 Dec 2026: 13 menu items down to 9).
    const groups = [
      ["shop", "Shop & prices", [["shop", "Apothecary orders"], ...(admin ? [["products", "Price list"]] : [])]],
      ["website", "Website & emails", [["website", "Website"], ["journal", "Journal"], ["journey", "Customer journey"], ["concierge", "Concierge"]]],
      ["numbers", "Numbers", [...(admin ? [["plan", "Plan vs actual"]] : []), ["profit", "Profitability"]]],
    ];
    const group = groups.find(([, , tabs]) => tabs.some(([k]) => k === active));
    const links = [["today", "Today"], ...(isOps ? [["orders", "Orders"], ["clients", "Clients"], ["vault", "Vault"], ["partners", "Partners"],
      ...groups.map(([g, label, tabs]) => [tabs[0][0], label, g]), ["settings", "Settings"]] : [])];
    app.innerHTML = `<div class="shell">
      <aside class="side">
        <div class="brand"><img src="/static/site/brand/lave-wordmark-white.svg" alt="LAVE" width="128" height="35"><small>Atelier OS</small></div>
        <nav>${links.map(([k, l, g]) => `<a href="#/${k}" ${active === k || (g && group?.[0] === g) ? 'aria-current="page"' : ""}>${l}</a>`).join("")}</nav>
        <div class="who"><span>${esc(me.name)} · ${esc(me.role)}</span><button id="logout">Sign out</button></div>
      </aside>
      <div class="main">
        <div class="top"><h1>${esc(title)}</h1><div class="row">${actionsHtml}
          <form class="scan" id="scan"><input name="code" placeholder="Scan or type a tag" aria-label="Tag code"><button class="btn">Find</button></form></div></div>
        <div class="content" id="content"></div>
      </div></div>`;
    document.getElementById("logout").addEventListener("click", async () => { await api("POST", "/api/staff/auth/logout"); me = null; renderLogin(); });
    document.getElementById("scan").addEventListener("submit", async (e) => {
      e.preventDefault();
      const code = tagFrom(e.target.code.value);
      if (!code) return;
      try {
        const r = await api("GET", "/api/staff/tags/" + encodeURIComponent(code));
        e.target.code.value = "";
        location.hash = r.garment ? `#/tag/${encodeURIComponent(code)}?scan=1` : `#/clients/${r.vault_item.client.id}`;
      } catch (ex) { toast(ex.message, true); }
    });
    const content = document.getElementById("content");
    if (group && group[2].length > 1) {
      content.insertAdjacentHTML("beforebegin", `<div class="row group-tabs" style="margin:12px 24px 0">${group[2].map(([k, l]) =>
        `<a class="btn sm ${k === active ? "primary" : "ghost"}" href="#/${k}">${l}</a>`).join("")}</div>`);
    }
    if (!me.two_step && active !== "settings") {
      content.insertAdjacentHTML("beforebegin", `<p class="notice small" style="margin:12px 24px 0">Protect your account: <a href="#/settings?tab=security">turn on two-step sign-in</a>.</p>`);
    }
    return content;
  }

  /* Today */

  async function viewToday(params) {
    const day = params.get("day") || isoDay(new Date());
    const c = shell("today", "Today", `<input type="date" id="day" value="${day}" aria-label="Day">`);
    document.getElementById("day").addEventListener("change", (e) => { location.hash = "#/today?day=" + e.target.value; });
    c.innerHTML = `<p class="loading">Loading…</p>`;
    const d = await api("GET", "/api/staff/dashboard?day=" + day);
    const drivers = d.drivers;
    const run = (b) => `
      <div class="run">
        <div><div class="time">${T.format(parse(b.starts_at))}–${T.format(parse(b.ends_at))}</div><span class="small muted">${b.atelier ? "Drop-off" : b.window_type === "saver" ? "Saver" : "1 hour"}</span></div>
        <div class="stack" style="gap:2px">
          <strong>${esc(b.client.name)}</strong>
          <span class="small">${b.atelier ? "Drop-off · " + esc(b.atelier.name) : b.address ? esc(b.address.one_line) : "At the atelier"}${b.client.phone ? " · " + esc(b.client.phone) : ""}</span>
          ${b.bag_codes?.length ? `<span class="small">${b.bag_codes.map((code) => `<span class="tag">${esc(code)}</span>${b.bags_checked.includes(code) ? " ✓" : ""}`).join(" · ")}</span>` : ""}
          ${b.address?.instructions ? `<span class="small muted">${esc(b.address.instructions)}</span>` : ""}
          ${b.notes ? `<span class="small muted">${esc(b.notes)}</span>` : ""}
          ${b.order_id && me.role !== "driver" ? `<a class="small" href="#/orders/${b.order_id}">${esc(b.order_ref)}</a>` : b.order_ref ? `<span class="small">${esc(b.order_ref)}</span>` : ""}
        </div>
        <div class="acts">
          ${pill(b.status)}
          ${b.mode === "lave_collects" && me.role !== "driver" ? `<select data-driver="${b.id}" aria-label="Driver"><option value="">Unassigned</option>${drivers.map((x) => `<option value="${x.id}" ${b.driver?.id === x.id ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select>` : b.driver ? `<span class="small">${esc(b.driver.name)}</span>` : ""}
          ${b.atelier ? `<span class="small muted">${b.bags_checked.length} of ${b.bags} bag${b.bags === 1 ? "" : "s"} in</span>` : ""}
          ${!b.atelier && ["scheduled", "en_route"].includes(b.status) ? `<div class="row">
            ${b.status === "scheduled" && b.mode === "lave_collects" ? `<button class="btn sm" data-bstatus="en_route" data-id="${b.id}">En route</button>` : ""}
            <button class="btn sm primary" data-bstatus="completed" data-id="${b.id}">Done</button>
            <button class="btn sm ghost" data-bstatus="missed" data-id="${b.id}">Missed</button></div>` : ""}
        </div>
      </div>`;
    c.innerHTML = `
      ${me.role !== "driver" ? `<div class="pipeline">${PIPE.map((s) => `<a href="#/orders?status=${s}"><span class="n">${d.pipeline[s] || 0}</span><span class="l">${STATUS_LABEL[s]}</span></a>`).join("")}</div>
      ${d.needs_you?.length ? `<section class="panel"><h2>Needs you</h2><div class="alerts">${d.needs_you.map((n) => `<a class="alert" href="${esc(n.href)}">${esc(n.text)}</a>`).join("")}</div></section>` : ""}
      <div class="alerts">
        ${d.ready_unpaid ? `<a class="alert" href="#/orders?status=ready">${d.ready_unpaid} ready but unpaid</a>` : ""}
        ${d.vault_retrievals ? `<a class="alert" href="#/vault?status=retrieval_requested">${d.vault_retrievals} Vault items to retrieve</a>` : ""}
        ${d.partners ? d.partners.overdue.map((r) => `<a class="alert" href="#/partners/batches/${r.id}">Partner batch ${esc(r.ref)} overdue: ${r.outstanding} at ${esc(r.partner)}</a>`).join("") : ""}
        ${d.partners ? d.partners.due_today.map((r) => `<a class="alert" href="#/partners/batches/${r.id}">Collect ${esc(r.ref)} from ${esc(r.partner)} today (${r.outstanding} items)</a>`).join("") : ""}
        ${d.partners?.open_incidents ? `<a class="alert" href="#/partners/batches">${d.partners.open_incidents} open partner incident${d.partners.open_incidents === 1 ? "" : "s"}</a>` : ""}
      </div>` : ""}
      ${d.route_advice?.length ? `<section class="panel"><h2>Route suggestions</h2><p class="small muted">Suggestions only: nothing has been moved. Thin days need 8 collections by their cut-off; returns at risk are those the partner can't have back in time.</p><div class="alerts">${d.route_advice.map((n) => `<a class="alert" href="${esc(n.href)}">${esc(n.text)}</a>`).join("")}</div></section>` : ""}
      ${me.role !== "driver" ? `<section class="panel" id="run"><h2>Tomorrow's run</h2><p class="loading">Loading…</p></section>` : ""}
      ${me.role !== "driver" ? `<section class="panel" id="coming-up"><h2>Coming up for members</h2><p class="loading">Loading…</p></section>` : ""}
      <section class="panel"><h2>Drop-off check-in</h2>
        <form id="checkin" class="row"><input name="code" placeholder="Scan or type a bag code, e.g. LV-7K2M9P-1" aria-label="Bag code" style="min-width:280px"><button class="btn primary">Check in</button></form>
        ${me.role !== "driver" ? `<details><summary class="small">Bags left without a booking</summary>
          <form id="unbooked" class="form-grid" style="margin-top:10px">
            <label>Member<input name="q" placeholder="Name, email or phone" autocomplete="off"></label>
            <label>Found<select name="client_id" required><option value="">Search first</option></select></label>
            <label>Atelier<select name="atelier_id" required></select></label>
            <label>Bags<input name="bags" type="number" min="1" max="20" value="1"></label>
            <label style="grid-column:span 2">Note<input name="note" placeholder="Left at the concierge desk"></label>
            <button class="btn">Log drop-off</button></form></details>` : ""}
      </section>
      <div class="cols">
        <section class="panel"><div class="row between"><h2>Collections</h2><span class="muted">${d.collections.length}</span></div>
          ${d.collections.length ? d.collections.map(run).join("") : `<p class="empty">No collections ${day === isoDay(new Date()) ? "today" : "on " + D.format(parse(day))}.</p>`}</section>
        <section class="panel"><div class="row between"><h2>Deliveries</h2><span class="muted">${d.deliveries.length}</span></div>
          ${d.deliveries.length ? d.deliveries.map(run).join("") : `<p class="empty">No deliveries ${day === isoDay(new Date()) ? "today" : "on " + D.format(parse(day))}.</p>`}</section>
      </div>`;
    c.querySelectorAll("[data-bstatus]").forEach((b) => b.addEventListener("click", act(() => api("PATCH", `/api/staff/bookings/${b.dataset.id}`, { status: b.dataset.bstatus }), "Updated")));
    const runBox = c.querySelector("#run");
    const drawRun = (p) => {
      const hour = (x) => x.eta_from ? `${T.format(parse(x.eta_from))}–${T.format(parse(x.eta_to))}` : "–";
      runBox.innerHTML = `<div class="row between"><h2>Run for ${esc(D.format(parse(p.day)))}</h2><span class="muted">${p.stops.length} stop${p.stops.length === 1 ? "" : "s"}</span></div>
        <p class="small muted">Stops go zone by zone, ${p.minutes_per_stop} minutes each. Each customer is told a one-hour arrival time inside their window, automatically at ${esc(p.send_eta_at)} the evening before. Move stops first if the order needs changing. On the day, marking a stop Done or Missed texts the customer two stops on.</p>
        ${p.stops.length ? `<div class="table-wrap"><table><thead><tr><th>#</th><th>Zone</th><th>Customer</th><th>Booked</th><th>Arrival</th><th>Told</th><th></th></tr></thead>
          <tbody>${p.stops.map((x, i) => `<tr><td>${i + 1}</td><td>${esc(x.zone)}</td>
            <td><strong>${esc(x.client)}</strong>${x.usual ? ' <span class="small muted">usual</span>' : ""}<br><span class="small">${esc(x.kind === "collection" ? "Collect" : "Return")} · ${esc(x.address)}</span></td>
            <td class="small">${T.format(parse(x.starts_at))}–${T.format(parse(x.ends_at))}</td><td>${hour(x)}</td>
            <td class="small">${x.eta_sent ? "✓" : ""}${x.near_sent ? " · 2 stops" : ""}</td>
            <td><button type="button" class="btn sm ghost" data-mv="${x.id}" data-by="-1" ${i ? "" : "disabled"} aria-label="Move up">↑</button><button type="button" class="btn sm ghost" data-mv="${x.id}" data-by="1" ${i < p.stops.length - 1 ? "" : "disabled"} aria-label="Move down">↓</button></td></tr>`).join("")}</tbody></table></div>
          <div class="row"><button type="button" class="btn" id="run-send">Send arrival times now</button></div>` : `<p class="empty">No home visits that day.</p>`}`;
      runBox.querySelectorAll("[data-mv]").forEach((b) => b.addEventListener("click", async () => {
        try { drawRun(await api("POST", `/api/staff/route-plan/${b.dataset.mv}/move`, { by: Number(b.dataset.by) })); } catch (e) { toast(e.message, true); }
      }));
      runBox.querySelector("#run-send")?.addEventListener("click", async () => {
        try { const r = await api("POST", `/api/staff/route-plan/send?day=${p.day}`); drawRun(r); toast(r.sent ? `Arrival times sent to ${r.sent}` : "Everyone has already been told"); } catch (e) { toast(e.message, true); }
      });
    };
    if (runBox) {
      const next = parse(day); next.setDate(next.getDate() + 1);
      api("GET", `/api/staff/route-plan?day=${isoDay(next)}`).then(drawRun).catch(() => runBox.remove());
    }
    const coming = c.querySelector("#coming-up");
    if (coming) api("GET", "/api/staff/coming-up?days=14").then((events) => {
      const KIND = { credit: "LAVE credit", gift: "Gift", experience: "Experience", note: "Note" };
      const when = (d) => D.format(parse(d));
      const gesture = (e) => {
        const g = e.gesture;
        const state = g.sent ? pill("completed").replace(/>[^<]+</, ">Sent<") : g.status === "approved" ? `<span class="pill ok">Approved by ${esc(g.decided_by)}</span>` : g.status === "skipped" ? `<span class="pill">Skipped</span>` : `<span class="pill warn">To review</span>`;
        return `<div class="stack" style="gap:6px;padding:12px 0;border-top:1px solid var(--line)">
          <div class="row between"><strong>🎂 ${esc(e.client.name)}'s birthday · ${when(e.day)}</strong>${state}</div>
          <span class="small"><a href="#/clients/${e.client.id}">${esc(e.client.full_name)}</a> · ${esc({ essence: "Essence", elevate: "Elevate", eclat: "Éclat" }[e.client.plan] || "")} member</span>
          <div class="notice"><strong>${esc(g.title)}</strong>${g.value_pence ? ` · ${money(g.value_pence)}` : ""} <span class="small muted">(${KIND[g.kind]})</span><br><span class="small">${esc(g.detail)}</span>
            ${g.reasons.length ? `<br><span class="small muted">Why: ${g.reasons.map(esc).join(" · ")}</span>` : ""}</div>
          ${!g.sent && g.status !== "approved" ? `<div class="row"><button class="btn sm primary" data-g-approve="${g.id}">Approve</button>
            <button class="btn sm" data-g-change="${g.id}">Choose another</button><button class="btn sm ghost" data-g-skip="${g.id}">Skip this year</button></div>
            <form class="stack" data-g-form="${g.id}" hidden>
              ${g.alternatives.length ? `<div class="stack small">${g.alternatives.map((alt, i) => `<label class="check-label"><input type="radio" name="pick" value="${i}"> <strong>${esc(alt.title)}</strong>${alt.value_pence ? " · " + money(alt.value_pence) : ""} <span class="muted">${esc(alt.detail)}</span></label>`).join("")}
                <label class="check-label"><input type="radio" name="pick" value="own" checked> My own idea:</label></div>` : ""}
              <div class="form-grid"><label>Gesture<input name="title" value="${esc(g.title)}"></label>
                <label>Type<select name="kind">${Object.entries(KIND).map(([k, l]) => `<option value="${k}" ${k === g.kind ? "selected" : ""}>${l}</option>`).join("")}</select></label>
                <label>Value (£)<input name="value" value="${(g.value_pence / 100).toFixed(2)}"></label>
                <label style="grid-column:1/-1">Details for the birthday note<input name="detail" value="${esc(g.detail)}"></label></div>
              <div><button class="btn sm primary">Approve this instead</button></div></form>` : ""}
        </div>`;
      };
      const line = (e) => e.kind === "birthday" ? gesture(e)
        : `<div class="row between" style="padding:10px 0;border-top:1px solid var(--line)"><span>${e.kind === "anniversary" ? `✨ <a href="#/clients/${e.client.id}">${esc(e.client.full_name)}</a>: ${e.years} year${e.years === 1 ? "" : "s"} a member`
            : `📅 <a href="#/clients/${e.client.id}">${esc(e.client.full_name)}</a>: ${esc(e.title)}${e.note ? ` <span class="small muted">· ${esc(e.note)}</span>` : ""}`}</span><span class="small muted">${when(e.day)}</span></div>`;
      coming.innerHTML = `<h2>Coming up for members</h2><p class="small muted">Birthdays, anniversaries and occasions in the next two weeks. Approved gestures go out on the day; nothing reaches a member until you approve it.</p>
        ${events.length ? events.map(line).join("") : `<p class="empty">Nothing in the next two weeks.</p>`}`;
      const decide = (id, body, msg) => act(() => api("POST", `/api/staff/gestures/${id}`, body), msg)();
      coming.querySelectorAll("[data-g-approve]").forEach((b) => b.addEventListener("click", () => decide(b.dataset.gApprove, { action: "approve" }, "Approved: it goes out on their birthday")));
      coming.querySelectorAll("[data-g-skip]").forEach((b) => b.addEventListener("click", () => decide(b.dataset.gSkip, { action: "skip" }, "Skipped this year")));
      coming.querySelectorAll("[data-g-change]").forEach((b) => b.addEventListener("click", () => { coming.querySelector(`[data-g-form="${b.dataset.gChange}"]`).hidden = false; }));
      coming.querySelectorAll("[data-g-form]").forEach((f) => {
        const ev = events.find((e) => e.gesture?.id === Number(f.dataset.gForm));
        f.querySelectorAll("[name=pick]").forEach((r) => r.addEventListener("change", () => {
          const alt = ev.gesture.alternatives[Number(r.value)];
          if (!alt) return;
          f.title.value = alt.title; f.kind.value = alt.kind; f.value.value = (alt.value_pence / 100).toFixed(2); f.detail.value = alt.detail;
        }));
        f.addEventListener("submit", (e) => { e.preventDefault(); decide(f.dataset.gForm, { action: "approve", title: f.title.value, kind: f.kind.value,
          value_pence: toPence(f.value.value || "0"), detail: f.detail.value }, "Approved: it goes out on their birthday"); });
      });
    }).catch((ex) => { coming.innerHTML = `<h2>Coming up for members</h2><p class="error">${esc(ex.message)}</p>`; });
    c.querySelector("#checkin").addEventListener("submit", async (e) => {
      e.preventDefault();
      const code = e.target.code.value.trim();
      if (!code) return;
      try {
        const r = await api("POST", "/api/staff/dropoffs/check-in", { code });
        toast(`${code.toUpperCase()} checked in · ${r.bags_checked.length} of ${r.bags} bag${r.bags === 1 ? "" : "s"} in for ${r.client.name}`);
        route();
      } catch (ex) { toast(ex.message, true); e.target.code.select(); }
    });
    const unbooked = c.querySelector("#unbooked");
    if (unbooked) {
      api("GET", "/api/staff/ateliers").then((list) => {
        unbooked.atelier_id.innerHTML = list.filter((a) => a.status !== "retired").map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("") || `<option value="">Add an atelier in Settings first</option>`;
      });
      let timer = null;
      unbooked.q.addEventListener("input", () => {
        clearTimeout(timer);
        timer = setTimeout(async () => {
          const q = unbooked.q.value.trim();
          if (q.length < 2) return;
          const found = await api("GET", "/api/staff/clients?q=" + encodeURIComponent(q));
          unbooked.client_id.innerHTML = found.length ? found.map((x) => `<option value="${x.id}">${esc(x.full_name || x.email)} · ${esc(x.phone || x.email)}</option>`).join("") : `<option value="">No match</option>`;
        }, 250);
      });
      unbooked.addEventListener("submit", act(async (e) => {
        e.preventDefault();
        const f = e.target;
        const o = await api("POST", "/api/staff/dropoffs/unbooked", { client_id: Number(f.client_id.value), atelier_id: Number(f.atelier_id.value), bags: Number(f.bags.value) || 1, note: f.note.value });
        location.hash = "#/orders/" + o.id;
      }, "Drop-off logged"));
    }
    c.querySelectorAll("[data-driver]").forEach((s) => s.addEventListener("change", act(() => api("PATCH", `/api/staff/bookings/${s.dataset.driver}`, { driver_id: s.value ? Number(s.value) : null }), "Driver assigned")));
  }

  /* Orders */

  async function viewOrders(params) {
    const status = params.get("status") || "";
    const q = params.get("q") || "";
    const c = shell("orders", "Orders");
    c.innerHTML = `<form class="row" id="filters">
        <select name="status" aria-label="Status"><option value="">All active</option>${Object.keys(STATUS_LABEL).map((s) => `<option value="${s}" ${s === status ? "selected" : ""}>${STATUS_LABEL[s]}</option>`).join("")}</select>
        <input name="q" value="${esc(q)}" placeholder="Reference, name or email" aria-label="Search">
        <button class="btn">Filter</button>
      </form><div id="list"><p class="loading">Loading…</p></div>`;
    c.querySelector("#filters").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = new URLSearchParams(new FormData(e.target));
      [...f.keys()].forEach((k) => { if (!f.get(k)) f.delete(k); });
      location.hash = "#/orders" + (f.toString() ? "?" + f : "");
    });
    const qs = new URLSearchParams();
    if (status) qs.set("status", status); else qs.set("active", "true");
    if (q) qs.set("q", q);
    const rows = await api("GET", "/api/staff/orders?" + qs);
    c.querySelector("#list").innerHTML = rows.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Order</th><th>Client</th><th>Status</th><th class="num">Items</th><th class="num">Total</th><th>Payment</th><th>Next booking</th><th>Created</th></tr></thead>
      <tbody>${rows.map((o) => {
        const next = o.bookings.find((b) => b.status === "scheduled");
        return `<tr class="click" data-href="#/orders/${o.id}"><td><strong class="tag">${esc(o.ref)}</strong></td><td>${esc(o.client.name)}</td><td>${pill(o.status)}</td>
          <td class="num">${o.item_count}</td><td class="num">${money(o.total_pence)}</td><td>${pill(o.payment_status)}</td>
          <td class="small">${next ? `${next.kind === "collection" ? "Collect" : "Return"} ${D.format(parse(next.starts_at))} ${T.format(parse(next.starts_at))}` : "–"}</td>
          <td class="small muted">${D.format(parse(o.created_at))}</td></tr>`;
      }).join("")}</tbody></table></div>` : `<p class="empty">No orders match.</p>`;
    c.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
    const ta = await api("GET", "/api/staff/turnaround").catch(() => null);
    if (ta) {
      const h = (x) => x == null ? "–" : hoursText(x);
      if (ta.waiting.length) c.insertAdjacentHTML("afterbegin", `<div class="notice stack" style="margin-bottom:16px"><strong>${ta.waiting.length} piece${ta.waiting.length === 1 ? " has" : "s have"} waited over ${ta.stuck_after_hours} hours in one stage</strong>
        <ul class="plain-list small">${ta.waiting.map((w) => `<li><a href="#/tag/${encodeURIComponent(w.tag_code)}" class="tag">${esc(w.tag_code)}</a> ${esc(w.description)} · ${esc(w.stage)} for ${h(w.hours)} · <a href="#/orders/${w.order_id}">${esc(w.order_ref)}</a></li>`).join("")}</ul></div>`);
      c.insertAdjacentHTML("beforeend", `<details class="panel" style="margin-top:24px"><summary><strong>Turnaround, last ${ta.days} days</strong> <span class="small muted">arrival to ready: ${h(ta.arrival_to_ready.median_hours)} typically (${ta.arrival_to_ready.pieces} pieces)</span></summary>
        <div class="table-wrap" style="margin-top:12px"><table><thead><tr><th>Stage</th><th class="num">Pieces</th><th class="num">Typical</th><th class="num">Average</th></tr></thead>
        <tbody>${ta.steps.map((st) => `<tr><td>${esc(st.label)}</td><td class="num">${st.pieces}</td><td class="num">${h(st.median_hours)}</td><td class="num">${h(st.average_hours)}</td></tr>`).join("")}
        <tr><td><strong>Arrival to ready</strong></td><td class="num">${ta.arrival_to_ready.pieces}</td><td class="num"><strong>${h(ta.arrival_to_ready.median_hours)}</strong></td><td class="num">${h(ta.arrival_to_ready.average_hours)}</td></tr></tbody></table></div>
        <p class="small muted" style="margin-top:8px">Each scan of a tag is time-stamped. "Typical" is the middle value, so one slow piece doesn't skew it.</p></details>`);
    }
    if (me.role === "admin") {
      const gone = await api("GET", "/api/staff/deleted-orders");
      if (gone.length) c.insertAdjacentHTML("beforeend", `<details class="panel" style="margin-top:24px"><summary><strong>Deleted orders (${gone.length})</strong> <span class="small muted">a record of orders removed as mistakes</span></summary>
        <div class="table-wrap" style="margin-top:12px"><table><thead><tr><th>Order</th><th>Client</th><th>What it was</th><th class="num">Total</th><th>Why</th><th>Deleted</th></tr></thead>
        <tbody>${gone.map((d) => `<tr><td class="tag">${esc(d.ref)}</td><td>${d.client_id ? `<a href="#/clients/${d.client_id}">Open</a>` : "–"}</td><td class="small">${esc(d.summary)}</td>
          <td class="num">${money(d.total_pence)}</td><td class="small">${esc(d.reason)}</td><td class="small muted">${DT.format(parse(d.deleted_at))}<br>${esc(d.deleted_by)}</td></tr>`).join("")}</tbody></table></div></details>`);
    }
  }

  /* A piece's tag page: what scanning its QR code opens. One big button moves it to its next stage, and every move
     is time-stamped for the turnaround figures on the Orders page. */
  const AUTO_KEY = "lave_scan_moves";
  const autoMove = () => { try { return localStorage.getItem(AUTO_KEY) === "1"; } catch (_) { return false; } };
  const hoursText = (h) => h < 1 ? `${Math.max(1, Math.round(h * 60))} minutes` : h < 48 ? `${Math.round(h)} hour${Math.round(h) === 1 ? "" : "s"}` : `${Math.round(h / 24)} days`;
  const sentence = (s) => { const t = human(s); return t.charAt(0).toUpperCase() + t.slice(1); };

  async function viewTag(code, params) {
    const c = shell("orders", "Piece");
    c.innerHTML = `<p class="loading">Loading…</p>`;
    const r = await api("GET", "/api/staff/tags/" + encodeURIComponent(code));
    if (!r.garment) { location.hash = `#/clients/${r.vault_item.client.id}`; return; }
    const gid = r.garment.id;
    const move = (to) => api("POST", `/api/staff/items/${gid}/move`, { to });
    let piece = r.piece, moved = null;
    if (params.get("scan") === "1") {
      history.replaceState(null, "", `#/tag/${encodeURIComponent(code)}`);  // so a refresh doesn't move it again
      if (autoMove() && piece.next) {
        const from = piece.stage;
        try { piece = await move(piece.next); moved = { back: from, label: piece.stage_label }; }
        catch (ex) { toast(ex.message, true); }
      }
    }

    const draw = () => {
      const p = piece, g = p.garment, o = p.order;
      document.querySelector(".top h1").textContent = g.tag_code;
      const idx = p.stages.findIndex((st) => st.key === p.stage);
      c.innerHTML = `<div class="piece stack">
        ${moved ? `<div class="notice row between"><span><strong>Moved to ${esc(moved.label)}.</strong></span><button class="btn sm" id="undo">Undo</button></div>` : ""}
        <div class="row between"><div>
          <p class="tag-code">${esc(g.tag_code)}</p>
          <p>${esc([g.colour, g.brand, g.description].filter(Boolean).join(" "))}${g.service ? ` · ${esc(g.service.name)}` : ""}</p>
          <p class="small muted">Piece ${o.number} of ${o.pieces} · <a href="#/orders/${o.id}">Order ${esc(o.ref)}</a> · ${esc(o.client_name)} · ${esc(o.status_label)}</p></div>
          ${g.send_to_vault ? '<span class="pill">To the Vault</span>' : ""}</div>
        <ol class="stages">${p.stages.map((st, i) => `<li class="${idx >= 0 && i < idx ? "done" : i === idx ? "now" : ""}">${esc(st.label)}<span>${st.at ? DT.format(parse(st.at)) : "–"}</span></li>`).join("")}</ol>
        ${idx < 0 ? `<p class="notice">${esc(p.stage_label)}.</p>` : ""}
        ${r.partner && ["packed", "at_partner", "back", "rework"].includes(r.partner.status) ? `<p class="notice">${r.partner.status === "rework" ? "Failed quality check at" : r.partner.status === "packed" ? "Packed for" : r.partner.status === "back" ? "Back from" : "At"} <strong>${esc(r.partner.partner)}</strong>
          · batch <a class="link" href="#/partners/batches/${r.partner.batch_id}">${esc(r.partner.batch_ref)}</a>${r.partner.status === "at_partner" && r.partner.due_on ? ` · due back ${shortDate(r.partner.due_on)}` : ""}</p>` : ""}
        ${p.stage === "received" ? `<p class="notice">Inspect and price <a href="#/orders/${o.id}">order ${esc(o.ref)}</a> before its pieces go into care.</p>` : ""}
        ${p.next ? `<button class="btn primary huge" id="next">Move to ${esc(p.next_label)}</button>` : ""}
        ${p.waiting_hours != null ? `<p class="small ${p.waiting_hours >= 24 ? "warn-text" : "muted"}">${esc(p.stage_label)} for ${hoursText(p.waiting_hours)}.</p>` : ""}
        ${p.previous && !moved ? `<p><button class="link small" id="back">${p.stage === "quality_check" ? "Send back to care" : `Move back to ${esc(p.previous_label.toLowerCase())}`}</button></p>` : ""}
        ${o.can_mark_ready ? `<div class="notice row between"><span>All ${o.ready_pieces} piece${o.ready_pieces === 1 ? " is" : "s are"} ready.</span><button class="btn primary" id="order-ready">Mark the order ready</button></div>`
          : p.stage === "ready" && o.pieces > 1 ? `<p class="small muted">${o.ready_pieces} of ${o.pieces} pieces ready.</p>` : ""}
        <section class="panel stack"><div class="row between"><h2>Photos</h2>
          <label class="camera btn sm">Take a photo<input type="file" accept="image/*" capture="environment" id="photo"></label></div>
          ${g.photo_ids.length ? `<div class="photos">${g.photo_ids.map((pid) => `<figure><a href="/api/staff/garment-photos/${pid}" target="_blank" rel="noopener"><img src="/api/staff/garment-photos/${pid}" alt="Photo of ${esc(g.description)}"></a></figure>`).join("")}</div>`
            : `<p class="muted small">No photos yet. A photo when a piece arrives puts its condition on record, and the client sees it in their account.</p>`}
        </section>
        <section class="panel"><h2>History</h2><ul class="timeline">${p.history.slice().reverse().map((e) => `<li><span class="small muted">${DT.format(parse(e.at))}</span><span>${esc(STATUS_LABEL[e.status] || sentence(e.status.replace(/^item_/, "")))}${e.note ? ` <span class="muted">· ${esc(e.note)}</span>` : ""}</span></li>`).join("")}</ul></section>
        <label class="check-label small"><input type="checkbox" id="auto" ${autoMove() ? "checked" : ""}> Move pieces on as soon as I scan them, on this device</label>
      </div>`;
      const step = (to, after) => async (e) => {
        e.target.disabled = true;
        try { piece = await move(to); moved = after ? after() : null; draw(); }
        catch (ex) { e.target.disabled = false; toast(ex.message, true); }
      };
      const from = p.stage;
      c.querySelector("#next")?.addEventListener("click", step(p.next, () => ({ back: from, label: piece.stage_label })));
      c.querySelector("#undo")?.addEventListener("click", step(moved?.back));
      c.querySelector("#back")?.addEventListener("click", step(p.previous));
      c.querySelector("#order-ready")?.addEventListener("click", async (e) => {
        e.target.disabled = true;
        try {
          if (o.status === "in_care") await api("POST", `/api/staff/orders/${o.id}/status`, { status: "quality_check" });
          await api("POST", `/api/staff/orders/${o.id}/status`, { status: "ready" });
          toast(`Order ${o.ref} is ready`);
          piece = (await api("GET", "/api/staff/tags/" + encodeURIComponent(g.tag_code))).piece; moved = null; draw();
        } catch (ex) { e.target.disabled = false; toast(ex.message, true); }
      });
      c.querySelector("#photo").addEventListener("change", async (e) => {
        if (!e.target.files[0]) return;
        try { piece = await uploadPhoto(gid, e.target.files[0]); toast("Photo added"); draw(); }
        catch (ex) { toast(ex.message, true); }
      });
      c.querySelector("#auto").addEventListener("change", (e) => { try { localStorage.setItem(AUTO_KEY, e.target.checked ? "1" : "0"); } catch (_) { /* private browsing */ } });
    };
    draw();
  }

  async function viewOrder(id) {
    const c = shell("orders", "Order");
    c.innerHTML = `<p class="loading">Loading…</p>`;
    const [o] = await Promise.all([api("GET", "/api/staff/orders/" + id), services.length ? null : api("GET", "/api/staff/services").then((s) => { services = s; })]);
    document.querySelector(".top h1").textContent = "Order " + o.ref;
    const itemsEditable = ["collected", "inspected", "in_care", "quality_check"].includes(o.status) && o.payment_status !== "paid";
    const removable = ["collected", "inspected"].includes(o.status) && o.payment_status !== "paid";
    const paid = ["paid", "waived"].includes(o.payment_status);
    const svcOptions = (sel) => {
      // Grouped by price-list category so 300+ items stay findable (type to jump within the list).
      const groups = {};
      services.filter((s) => s.active || s.id === sel).forEach((s) => { (groups[s.product_category || "Other"] ||= []).push(s); });
      return `<option value="">No service</option>` + Object.entries(groups).map(([g, list]) => `<optgroup label="${esc(g)}">${list.map((s) =>
        `<option value="${s.id}" data-price="${s.price_pence}" ${s.id === sel ? "selected" : ""}>${esc(s.name)} · ${s.sale_mode === "quote" ? "from " : ""}${money(s.price_pence)}</option>`).join("")}</optgroup>`).join("");
    };

    c.innerHTML = `
      <div class="row between">
        <div class="row">${pill(o.status)} ${pill(o.payment_status)} <a href="#/clients/${o.client.id}"><strong>${esc(o.client.name)}</strong></a> <span class="muted small">${esc(o.client.email)}</span></div>
        <div class="row">
          ${NEXT[o.status].map((s) => `<button class="btn ${s === "cancelled" ? "danger" : "primary"}" data-next="${s}">${ACTION_LABEL[s]}</button>`).join("")}
        </div>
      </div>
      ${o.status === "awaiting_customer_call" ? `<section class="panel stack"><h2>Get the client's OK before cleaning</h2>
        <p class="small">The review differs from what was booked, or prices a quoted piece. Email ${esc(o.client.name)} a link to approve or decline: approving charges or credits the difference and moves the order on by itself. Or call them, then note what you agreed.</p>
        <div class="row"><button class="btn primary" id="approval-link" ${o.client.email ? "" : "disabled title=\"No email address\""}>${/Approval link emailed/.test(o.call_notes || "") ? "Email the approval link again" : "Email an approval link"}</button></div>
        <pre class="small" style="white-space:pre-wrap;margin:0">${esc(o.call_notes)}</pre>
        <form id="call-done" class="stack"><label>What did you agree?<textarea name="note" required placeholder="Client agreed the sixth shirt at £6.99"></textarea></label>
          <div><button class="btn">Agreed on the phone: settle the difference</button></div></form></section>`
        : o.call_notes ? `<div class="notice"><strong>Call notes:</strong> <span style="white-space:pre-wrap">${esc(o.call_notes)}</span></div>` : ""}
      ${o.requested_wardrobe?.length ? `<div class="notice"><strong>Sending again from their Wardrobe:</strong> ${o.requested_wardrobe.map((w) => esc(w.title)).join(", ")}</div>` : ""}
      ${o.requested_items?.length ? `<div class="notice"><strong>Client's list${o.estimate_pence != null ? ` · estimate ${money(o.estimate_pence)}` : ""}:</strong>
        <ul class="plain-list">${o.requested_items.map((l) => `<li>${l.qty} × ${esc(l.name)}${l.kind === "pack" ? ` <span class="small muted">pack: ${esc(l.detail)}</span>` : ""}${l.priced_later ? ` <span class="small muted">(quote)</span>` : ""}
          ${quoteNote(o, l)}
          ${itemsEditable && l.kind === "item" ? `<button class="link small" data-prefill="${l.id}" data-name="${esc(l.name)}">Add</button>` : ""}</li>`).join("")}</ul></div>` : ""}
      ${o.client_notes || o.requested_services.length ? `<div class="notice"><strong>From the client:</strong> ${esc(o.requested_services.map(human).join(", "))}${o.client_notes ? (o.requested_services.length ? " · " : "") + esc(o.client_notes) : ""}</div>` : ""}
      <div class="cols-3">
        <div class="stack">
          <section class="panel">
            <div class="row between"><h2>Garments</h2>${o.items.length ? `<button class="btn sm ghost" id="print">Print tags</button>` : ""}</div>
            ${o.items.length ? `<div class="table-wrap"><table>
              <thead><tr><th>Tag</th><th>Item</th><th>Service</th><th>Status</th><th>Vault</th><th class="num">Price</th><th></th></tr></thead>
              <tbody>${o.items.map((i) => `<tr>
                <td class="tag"><a href="#/tag/${encodeURIComponent(i.tag_code)}">${esc(i.tag_code)}</a>
                  <div class="thumb-row" style="margin-top:4px">${i.photo_ids.map((pid) => `<a href="/api/staff/garment-photos/${pid}" target="_blank" rel="noopener"><img src="/api/staff/garment-photos/${pid}" alt="Photo of ${esc(i.description)}" loading="lazy"></a>`).join("")}
                    <label class="camera link small">${i.photo_ids.length ? "+ Photo" : "Add photo"}<input type="file" accept="image/*" capture="environment" data-item-photo="${i.id}"></label></div></td>
                <td>${esc([i.colour, i.brand, i.description].filter(Boolean).join(" "))}${i.fibre ? `<br><span class="small muted">${esc(i.fibre)}</span>` : ""}${i.condition_notes ? `<br><span class="small muted">${esc(i.condition_notes)}</span>` : ""}</td>
                <td>${itemsEditable ? `<select data-item-svc="${i.id}" aria-label="Service">${svcOptions(i.service?.id)}</select>` : esc(i.service?.name || "–")}</td>
                <td>${pill(i.status)}</td>
                <td>${itemsEditable ? `<input type="checkbox" data-item-vault="${i.id}" ${i.send_to_vault ? "checked" : ""} aria-label="Send to Vault">` : i.send_to_vault ? "Yes" : ""}</td>
                <td class="num">${itemsEditable ? `<input data-item-price="${i.id}" value="${(i.price_pence / 100).toFixed(2)}" size="6" aria-label="Price" style="text-align:right">` : money(i.price_pence)}${i.allowance_pence ? `<br><span class="pill ok" title="Covered by this month's membership allowance">Allowance ${money(i.allowance_pence)}</span>` : ""}</td>
                <td>${removable ? `<button class="link small" data-item-del="${i.id}">Remove</button>` : ""}</td></tr>`).join("")}</tbody>
              <tfoot>
                <tr><td colspan="5">Items</td><td class="num">${money(o.items_total_pence)}</td><td></td></tr>
                ${o.items.some((i) => i.allowance_pence) ? `<tr><td colspan="5" class="small muted">Covered by the membership allowance, not charged</td><td class="num small muted">${money(o.items.reduce((t, i) => t + (i.allowance_pence || 0), 0))}</td><td></td></tr>` : ""}
                ${o.minimum_pence ? `<tr><td colspan="5">Minimum order top-up <span class="small muted">minimum ${paid ? money(o.minimum_pence) : `<input id="minimum" value="${(o.minimum_pence / 100).toFixed(2)}" size="5" style="text-align:right" aria-label="Minimum order">`}; set 0 to waive</span></td><td class="num">${money(o.minimum_top_up_pence)}</td><td></td></tr>` : ""}
                ${o.missed_visits_pence ? `<tr><td colspan="5">Missed visits <span class="small muted">first one free, then the collection and delivery charge</span></td><td class="num">${money(o.missed_visits_pence)}</td><td></td></tr>` : ""}
                <tr><td colspan="5">Collection and delivery${o.delivery_basis?.manual ? ' <span class="small muted">set by hand</span>' : ""}</td><td class="num">${paid ? money(o.fees_pence) : `<input id="fees" value="${(o.fees_pence / 100).toFixed(2)}" size="6" style="text-align:right" aria-label="Fees">`}</td><td></td></tr>
                <tr><td colspan="5">Discount</td><td class="num">${paid ? "−" + money(o.discount_pence) : `<input id="discount" value="${(o.discount_pence / 100).toFixed(2)}" size="6" style="text-align:right" aria-label="Discount">`}</td><td></td></tr>
                <tr><td colspan="5">Total</td><td class="num">${money(o.total_pence)}</td><td></td></tr>
              </tfoot></table></div>` : `<p class="empty">No garments yet. Add each piece as you inspect the bag.</p>`}
            ${itemsEditable ? `<form id="add-item" class="form-grid">
              ${o.client_wardrobe?.length ? `<label style="grid-column:span 2">Same piece as before?<select name="wardrobe_item_id"><option value="">New piece</option>
                ${o.client_wardrobe.map((w) => `<option value="${w.id}" data-service="${w.service_id || ""}" data-title="${esc(w.title)}" ${o.requested_wardrobe?.some((r) => r.id === w.id) ? "" : ""}>${esc(w.title)}${o.requested_wardrobe?.some((r) => r.id === w.id) ? " (requested)" : ""}</option>`).join("")}</select></label>` : ""}
              <label style="grid-column:span 2">Description<input name="description" required placeholder="e.g. Silk blouse"></label>
              <label>Service<select name="service_id">${svcOptions(null)}</select></label>
              <label>Price (£)<input name="price" placeholder="From service"></label>
              <label>Colour<input name="colour"></label>
              <label>Brand<input name="brand"></label>
              <label>Fibre<input name="fibre" placeholder="Silk, wool…"></label>
              <label style="grid-column:span 2">Condition<input name="condition_notes" placeholder="Stains, damage, missing buttons"></label>
              <label class="check-label"><input type="checkbox" name="send_to_vault"> Store in the Vault</label>
              <button class="btn primary" type="submit">Add garment</button>
            </form>` : ""}
          </section>
          <section class="panel">
            <h2>Payment</h2>
            <dl class="kv"><dt>Total</dt><dd><strong>${money(o.total_pence)}</strong>${o.items.length ? "" : ' <span class="small muted">not counted yet</span>'}</dd><dt>Status</dt><dd>${pill(o.payment_status)}${o.paid_at ? ` <span class="small muted">${DT.format(parse(o.paid_at))}</span>` : ""}</dd>
              ${o.payments.filter((p) => p.status === "succeeded").map((p) => `<dt>${{ booking: "Paid at booking", adjustment: "Paid after review", refund: "Credit refunded" }[p.kind]}</dt><dd>${money(p.amount_pence)}</dd>`).join("")}
              ${o.credit_used_pence ? `<dt>Account credit used</dt><dd>${money(o.credit_used_pence)}</dd>` : ""}
              ${o.credited_pence ? `<dt>Credited to account</dt><dd>${money(o.credited_pence)}</dd>` : ""}
              <dt>${o.balance_pence < 0 ? "We owe" : "Still to pay"}</dt><dd><strong>${money(Math.abs(o.balance_pence))}</strong></dd>
              <dt>Card</dt><dd>${o.client.has_card_on_file ? "On file" : '<span class="muted">None. Ask the client to add one from their account.</span>'}</dd></dl>
            ${!paid ? `<div class="row">
              <button class="btn primary" id="charge" ${o.items.length && o.status !== "awaiting_customer_call" && (o.balance_pence <= 0 || o.client.has_card_on_file) ? "" : "disabled"}>${o.balance_pence > 0 ? `Charge ${money(o.balance_pence)} to card` : o.balance_pence < 0 ? `Credit ${money(-o.balance_pence)} to their account` : "Settle"}</button>
              ${me.role === "admin" ? `<button class="btn" data-manual="paid">Record paid in person</button><button class="btn ghost" data-manual="waived">Waive</button>` : ""}
            </div>` : ""}
            ${o.payment_status === "paid" ? `<p style="margin-top:12px"><a class="btn sm ghost" href="/api/staff/orders/${id}/receipt.pdf">Download receipt (PDF)</a></p>` : ""}
          </section>
          <section class="panel" id="invoices"><h2>Invoices</h2><p class="loading">Loading…</p></section>
        </div>
        <div class="stack">
          <section class="panel"><h2>Bookings</h2>
            ${o.return_preference ? `<p class="small notice">Some items need longer: ${o.return_preference === "split" ? "split return (48-hour items first)" : "return together once everything is ready"}.</p>` : ""}
            ${o.bookings.length ? o.bookings.map((b) => `<div class="stack" style="gap:2px"><div class="row between"><strong>${b.atelier ? "Drop-off" : b.kind === "collection" ? (b.usual ? "Usual collection" : "Collection") : "Return"}</strong>${b.usual && b.member_reply ? ` <span class="small muted">${b.member_reply === "yes" ? "Bag ready" : "Skipped"}</span>` : ""}${pill(b.status)}</div>
              <span class="small">${D.format(parse(b.starts_at))}, ${T.format(parse(b.starts_at))}–${T.format(parse(b.ends_at))} · ${b.atelier ? esc(b.atelier.name) : b.window_type === "hour" ? "One-hour" : "Saver"}</span>
              ${b.bag_codes?.length ? `<span class="small">${b.bag_codes.map((code) => `<span class="tag">${esc(code)}</span>${b.bags_checked.includes(code) ? " ✓" : ""}`).join(" · ")}</span>` : ""}
              ${b.address ? `<span class="small muted">${esc(b.address.one_line)}</span>` : ""}
              ${b.missed ? `<span class="small warn-text">Missed ${b.missed}×${b.missed_fee_pence ? `, ${money(b.missed_fee_pence)} charged` : ", first one free"}</span>` : ""}
              ${["scheduled", "missed"].includes(b.status) && !b.atelier && b.mode === "lave_collects" ? `<details data-move="${b.id}" data-kind="${b.kind}" data-window="${b.window_type}"><summary class="small">${b.status === "missed" ? "Rebook" : "Move to another time"}</summary><div class="stack" style="margin-top:8px"><div data-chooser></div><div class="row"><button class="btn sm primary" data-move-go disabled>Move</button></div></div></details>` : ""}</div>`).join("") : `<p class="muted small">Walk-in order, no bookings.</p>`}
            ${!["delivered", "cancelled"].includes(o.status) && o.bookings.some((b) => b.kind === "collection" && b.status !== "cancelled") ? `<details id="ret"><summary class="small">Book a return</summary>
              <form id="return-form" class="form-grid" style="margin-top:10px">
                <p class="small muted" id="ret-ready" style="grid-column:1/-1"></p>
                <label>Day<input type="date" name="day" required></label>
                <label>Window<select name="window"><option value="saver">Saver</option><option value="hour">One-hour</option></select></label>
                <label style="grid-column:span 2">Time<select name="slot" required><option value="">Choose a day</option></select></label>
                <label style="grid-column:span 2">Address<select name="address" required></select></label>
                <button class="btn primary">Book return</button></form></details>` : ""}
          </section>
          <section class="panel"><h2>Staff notes</h2>
            <textarea id="staff-notes" placeholder="Visible to staff only">${esc(o.staff_notes)}</textarea>
            <button class="btn sm" id="save-notes">Save notes</button></section>
          <section class="panel"><h2>History</h2>
            <ul class="timeline">${o.timeline.slice().reverse().map((e) => `<li><span class="small muted">${DT.format(parse(e.at))}</span><span>${esc(STATUS_LABEL[e.status] || human(e.status))}${e.note ? ` <span class="muted">· ${esc(e.note)}</span>` : ""}</span></li>`).join("")}</ul></section>
          ${me.role === "admin" ? `<p class="small" id="order-delete-box"><button class="link small danger-text" id="order-delete">Delete this order…</button></p>` : ""}
        </div>
      </div>
      <div class="tags-print" id="tags-print"></div>`;

    const reviewToast = (r) => {
      const v = r.review || {};
      if (v.on_hold) toast("On hold: call the client to agree the change before charging.", true);
      else if (v.error) toast(v.error, true);
      else if (v.charged) toast(`Inspected. ${money(v.charged)} charged to the saved card.`);
      else if (v.credited) toast(`Inspected. ${money(v.credited)} credited to the client's LAVE account.`);
      else toast("Inspected. Nothing more to charge.");
      route();
    };
    // Invoices: issued from here (admin), kept forever; a wrong one is voided with a reason and a new one issued.
    const loadInvoices = async () => {
      const box = c.querySelector("#invoices");
      const data = await api("GET", `/api/staff/orders/${id}/invoices`);
      const canIssue = me.role === "admin" && o.status !== "cancelled";
      const b = data.bill_to;
      box.innerHTML = `<h2>Invoices</h2>
        ${data.invoices.length ? `<div class="table-wrap"><table><thead><tr><th>Invoice</th><th>Bill to</th><th class="num">Due</th><th>Status</th><th></th></tr></thead>
          <tbody>${data.invoices.map((i) => `<tr><td class="tag"><strong>${esc(i.number)}</strong><br><span class="small muted">${D.format(parse(i.issued_on))} · ${esc(i.terms)}</span></td>
            <td>${esc(i.company)}<br><span class="small muted">${esc(i.email)}</span></td><td class="num">${money(i.due_pence)}<br><span class="small muted">by ${D.format(parse(i.due_on))}</span></td>
            <td>${i.voided_at ? `<span class="pill err">Void</span><br><span class="small muted">${esc(i.void_reason)}</span>` : i.sent_at ? `<span class="pill ok">Sent</span><br><span class="small muted">${DT.format(parse(i.sent_at))}</span>` : `<span class="pill">Not sent</span>`}${i.estimate ? '<br><span class="small muted">From the booking, before the count</span>' : ""}</td>
            <td class="small"><a href="/api/staff/invoices/${i.id}.pdf">PDF</a>${me.role === "admin" && !i.voided_at ? ` · <button class="link small" data-inv-send="${i.id}">${i.sent_at ? "Send again" : "Send"}</button> · <button class="link small danger-text" data-inv-void="${i.id}">Void</button>` : ""}</td></tr>`).join("")}</tbody></table></div>`
          : `<p class="muted small">No invoices yet. Clients get a receipt automatically once the order is paid; issue an invoice when a business client needs one.</p>`}
        ${canIssue ? `<details id="inv-new"><summary class="small">Create an invoice</summary>
          <form class="form-grid" style="margin-top:10px">
            <label style="grid-column:span 2">Company (or person) to bill<input name="company" required maxlength="160" value="${esc(b.company)}" placeholder="e.g. Haydon Hotels Ltd"></label>
            <label>Contact name<input name="contact_name" maxlength="160" value="${esc(b.contact_name)}"></label>
            <label>Email to send it to<input name="email" type="email" value="${esc(b.email)}"></label>
            <label style="grid-column:span 2">Billing address<textarea name="address" rows="3" maxlength="600">${esc(b.address)}</textarea></label>
            <label>Their reference or PO number<input name="po_ref" maxlength="80" placeholder="Optional"></label>
            <label>Payment terms<select name="terms_days">${Object.entries(data.terms).map(([d, label]) => `<option value="${d}" ${Number(d) === data.terms_days ? "selected" : ""}>${esc(label)}</option>`).join("")}</select></label>
            <label style="grid-column:span 2">Note on the invoice<input name="note" maxlength="1000" placeholder="Optional, e.g. Monthly linen for October"></label>
            ${o.items.length ? "" : `<p class="small notice" style="grid-column:1/-1">The items haven't been counted yet, so this invoice uses what was booked. You can void it and issue a new one after the count.</p>`}
            <div class="row" style="grid-column:1/-1"><button class="btn primary" name="go" value="send">Create and email</button><button class="btn" name="go" value="keep">Create only</button></div>
          </form></details>` : ""}`;
      box.querySelector("#inv-new form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const f = Object.fromEntries(new FormData(e.target).entries());
        try {
          const r = await api("POST", `/api/staff/orders/${id}/invoices`, { ...f, email: f.email || null, terms_days: Number(f.terms_days), send: e.submitter?.value === "send" });
          toast(r.emailed ? `Invoice ${r.number} created and emailed to ${r.email}` : r.emailed === false ? `Invoice ${r.number} created, but the email couldn't be sent` : `Invoice ${r.number} created`, r.emailed === false);
          loadInvoices();
        } catch (ex) { toast(ex.message, true); }
      });
      box.querySelectorAll("[data-inv-send]").forEach((btn) => btn.addEventListener("click", async () => {
        btn.disabled = true;
        try { const r = await api("POST", `/api/staff/invoices/${btn.dataset.invSend}/send`); toast(`Invoice ${r.number} emailed to ${r.email}`); loadInvoices(); }
        catch (ex) { btn.disabled = false; toast(ex.message, true); }
      }));
      box.querySelectorAll("[data-inv-void]").forEach((btn) => btn.addEventListener("click", () => {
        const cell = btn.closest("td");
        cell.innerHTML = `<form class="stack" style="gap:6px"><input name="reason" required minlength="3" maxlength="300" placeholder="Why is it void?" aria-label="Why is it void?">
          <span class="row"><button class="btn danger sm">Void invoice</button><button class="btn ghost sm" type="button" data-no>Keep</button></span></form>`;
        cell.querySelector("[data-no]").addEventListener("click", () => loadInvoices());
        cell.querySelector("form").addEventListener("submit", async (e) => {
          e.preventDefault();
          try { const r = await api("POST", `/api/staff/invoices/${btn.dataset.invVoid}/void`, { reason: e.target.reason.value }); toast(`Invoice ${r.number} voided`); loadInvoices(); }
          catch (ex) { toast(ex.message, true); }
        });
      }));
    };
    loadInvoices().catch((ex) => { c.querySelector("#invoices").innerHTML = `<h2>Invoices</h2><p class="small err-text">${esc(ex.message)}</p>`; });
    c.querySelector("#order-delete")?.addEventListener("click", async () => {
      const box = c.querySelector("#order-delete-box");
      try {
        const chk = await api("GET", `/api/staff/orders/${id}/delete-check`);
        if (chk.blockers.length) {
          box.innerHTML = `<span class="small">This order can't be deleted: ${chk.blockers.map(esc).join("; ")}.</span>`;
          return;
        }
        const parts = [chk.garments && `${chk.garments} garment${chk.garments === 1 ? "" : "s"}`, chk.bookings && `${chk.bookings} booking${chk.bookings === 1 ? "" : "s"}`, "its history"].filter(Boolean);
        box.innerHTML = `<span class="small">Delete order ${esc(o.ref)} completely, with ${parts.join(", ")}? Use this only for an order made by mistake. This can't be undone. A short record of what it was stays under Orders → Deleted orders.</span>
          <form class="stack" style="margin-top:8px"><label>Why?<input name="reason" required minlength="3" maxlength="300" placeholder="e.g. Created by mistake while testing"></label>
          <span class="row"><button class="btn danger sm">Delete order</button><button class="btn ghost sm" type="button" data-no>Keep it</button></span></form>`;
        box.querySelector("[data-no]").addEventListener("click", () => route());
        box.querySelector("form").addEventListener("submit", async (e) => {
          e.preventDefault();
          try { const r = await api("POST", `/api/staff/orders/${id}/delete`, { reason: e.target.reason.value }); toast(`Order ${r.deleted} deleted`); location.hash = "#/clients/" + r.client_id; }
          catch (ex) { toast(ex.message, true); }
        });
      } catch (ex) { toast(ex.message, true); }
    });
    c.querySelector("#approval-link")?.addEventListener("click", act(() => api("POST", `/api/staff/orders/${id}/approval-link`), "Approval link emailed to the client"));
    c.querySelector("#call-done")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { reviewToast(await api("POST", `/api/staff/orders/${id}/status`, { status: "inspected", note: e.target.note.value })); }
      catch (ex) { toast(ex.message, true); }
    });
    c.querySelectorAll("[data-next]").forEach((b) => b.addEventListener("click", async () => {
      if (b.dataset.next === "inspected") {
        try { reviewToast(await api("POST", `/api/staff/orders/${id}/status`, { status: "inspected" })); }
        catch (ex) { toast(ex.message, true); }
        return;
      }
      if (b.dataset.next === "cancelled") {
        b.outerHTML = `<span class="row"><span class="small">Cancel this order?</span><button class="btn danger" id="confirm-cancel">Yes, cancel</button></span>`;
        c.querySelector("#confirm-cancel").addEventListener("click", act(() => api("POST", `/api/staff/orders/${id}/status`, { status: "cancelled" }), "Order cancelled"));
        return;
      }
      act(() => api("POST", `/api/staff/orders/${id}/status`, { status: b.dataset.next }), STATUS_LABEL[b.dataset.next])();
    }));
    c.querySelectorAll("[data-prefill]").forEach((b) => b.addEventListener("click", () => {
      const f = c.querySelector("#add-item");
      f.description.value = b.dataset.name;
      f.service_id.value = b.dataset.prefill;
      f.scrollIntoView({ behavior: "smooth", block: "center" });
      f.colour.focus();
    }));
    c.querySelector("#add-item")?.addEventListener("submit", act(async (e) => {
      e.preventDefault();
      const f = Object.fromEntries(new FormData(e.target).entries());
      await api("POST", `/api/staff/orders/${id}/items`, {
        description: f.description, service_id: f.service_id ? Number(f.service_id) : null, colour: f.colour, brand: f.brand,
        fibre: f.fibre, condition_notes: f.condition_notes, send_to_vault: !!f.send_to_vault,
        price_pence: f.price ? toPence(f.price) : null,
        wardrobe_item_id: f.wardrobe_item_id ? Number(f.wardrobe_item_id) : null,
      });
      setTimeout(() => document.querySelector("#add-item input[name=description]")?.focus(), 50);
    }, "Garment added"));
    // Picking a Wardrobe piece fills in what we know about it.
    c.querySelector("#add-item select[name=wardrobe_item_id]")?.addEventListener("change", (e) => {
      const opt = e.target.selectedOptions[0], form = e.target.form;
      if (!opt.value) return;
      form.description.value = opt.dataset.title;
      if (opt.dataset.service) form.service_id.value = opt.dataset.service;
    });
    c.querySelectorAll("[data-item-svc]").forEach((s) => s.addEventListener("change", act(() => {
      const price = s.selectedOptions[0]?.dataset.price;
      return api("PATCH", `/api/staff/items/${s.dataset.itemSvc}`, { service_id: s.value ? Number(s.value) : null, ...(price ? { price_pence: Number(price) } : {}) });
    }, "Updated")));
    c.querySelectorAll("[data-item-price]").forEach((i) => i.addEventListener("change", act(() => api("PATCH", `/api/staff/items/${i.dataset.itemPrice}`, { price_pence: toPence(i.value) }), "Price updated")));
    c.querySelectorAll("[data-item-vault]").forEach((i) => i.addEventListener("change", act(() => api("PATCH", `/api/staff/items/${i.dataset.itemVault}`, { send_to_vault: i.checked }), "Updated")));
    c.querySelectorAll("[data-item-del]").forEach((b) => b.addEventListener("click", act(() => api("DELETE", `/api/staff/items/${b.dataset.itemDel}`), "Removed")));
    c.querySelector("#fees")?.addEventListener("change", act((e) => api("PATCH", `/api/staff/orders/${id}`, { fees_pence: toPence(e.target.value) }), "Fees updated"));
    c.querySelector("#discount")?.addEventListener("change", act((e) => api("PATCH", `/api/staff/orders/${id}`, { discount_pence: toPence(e.target.value) }), "Discount updated"));
    c.querySelectorAll("details[data-move]").forEach((d) => d.addEventListener("toggle", async () => {
      if (!d.open || d.dataset.ready) return;
      d.dataset.ready = "1";
      let chosen = null;
      const go = d.querySelector("[data-move-go]");
      const after = d.dataset.kind === "delivery" ? (await api("GET", `/api/staff/orders/${id}/earliest-return`)).earliest_return : null;
      slotChooser(d.querySelector("[data-chooser]"), { windowType: d.dataset.window, fixedWindow: true, after, onPick: (slot) => { chosen = slot; go.disabled = !slot; } });
      go.addEventListener("click", act(() => api("POST", `/api/staff/bookings/${d.dataset.move}/move`, { template_id: chosen.template_id, day: chosen.day }), "Moved. The client has been emailed."));
    }));
    c.querySelector("#minimum")?.addEventListener("change", act((e) => api("PATCH", `/api/staff/orders/${id}`, { minimum_pence: toPence(e.target.value) || 0 }), "Minimum order updated"));
    c.querySelector("#save-notes").addEventListener("click", act(() => api("PATCH", `/api/staff/orders/${id}`, { staff_notes: c.querySelector("#staff-notes").value }), "Notes saved"));
    c.querySelector("#charge")?.addEventListener("click", act(() => api("POST", `/api/staff/orders/${id}/charge`), "Payment taken"));
    c.querySelectorAll("[data-manual]").forEach((b) => b.addEventListener("click", act(() => api("POST", `/api/staff/orders/${id}/payment`, { status: b.dataset.manual }), "Payment recorded")));
    c.querySelector("#print")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const tags = await api("GET", `/api/staff/orders/${id}/tags`);
        c.querySelector("#tags-print").innerHTML = tags.map((t) => `<div>${t.qr_svg}<div><strong>${esc(t.tag_code)}</strong>
          <span class="of">${t.number} of ${t.of} · ${esc(t.order_ref)}</span><br>${esc(t.description)}${t.service ? `<br>${esc(t.service)}` : ""}${t.vault ? "<br>To the Vault" : ""}</div></div>`).join("");
        window.print();
      } catch (ex) { toast(ex.message, true); }
      finally { e.target.disabled = false; }
    });
    c.querySelectorAll("[data-item-photo]").forEach((input) => input.addEventListener("change", async () => {
      if (!input.files[0]) return;
      try { await uploadPhoto(input.dataset.itemPhoto, input.files[0]); toast("Photo added"); route(); }
      catch (ex) { toast(ex.message, true); }
    }));
    const rf = c.querySelector("#return-form");
    if (rf) {
      let ready = null;
      c.querySelector("#ret").addEventListener("toggle", async () => {
        if (ready) return;
        ready = await api("GET", `/api/staff/orders/${id}/earliest-return`).catch(() => ({}));
        rf.querySelector("#ret-ready").textContent = ready.text || "";
        if (ready.earliest_return) rf.day.value = rf.day.min = ready.earliest_return.slice(0, 10);
        const client = await api("GET", "/api/staff/clients/" + o.client.id);
        rf.address.innerHTML = client.addresses.map((a) => `<option value="${a.id}" ${a.in_zone === false ? "disabled" : ""}>${esc(a.one_line)}${a.in_zone === false ? " · not yet in our area" : ""}</option>`).join("") || `<option value="">No saved address</option>`;
        loadSlots();
      });
      const loadSlots = async () => {
        if (!rf.day.value) return;
        const q = new URLSearchParams({ start: rf.day.value, days: "1", window: rf.window.value, any_day: "1", ...(ready?.earliest_return ? { after: ready.earliest_return } : {}) });
        const slots = await api("GET", "/api/slots?" + q);
        rf.slot.innerHTML = slots.filter((s) => s.available).map((s) => `<option value="${s.template_id}">${T.format(parse(s.starts_at))}–${T.format(parse(s.ends_at))} · ${s.remaining} left</option>`).join("") || `<option value="">Nothing free that day</option>`;
      };
      rf.day.addEventListener("change", loadSlots);
      rf.window.addEventListener("change", loadSlots);
      rf.addEventListener("submit", act((e) => {
        e.preventDefault();
        return api("POST", `/api/staff/orders/${id}/return`, { slot: { template_id: Number(rf.slot.value), day: rf.day.value }, address_id: Number(rf.address.value) });
      }, "Return booked"));
    }
  }

  /* Clients */

  async function viewClients(params) {
    const q = params.get("q") || "";
    const c = shell("clients", "Clients");
    c.innerHTML = `<div class="row between"><form class="row" id="search"><input name="q" value="${esc(q)}" placeholder="Name, email or phone" aria-label="Search clients"><button class="btn">Search</button></form>
      <button class="btn primary" id="new-client">New client</button></div>
      <form id="client-form" class="panel form-grid" hidden>
        <label>Email<input name="email" type="email" required></label><label>First name<input name="first_name"></label>
        <label>Last name<input name="last_name"></label><label>Phone<input name="phone"></label>
        <button class="btn primary" type="submit">Create client</button></form>
      <div id="list"><p class="loading">Loading…</p></div>`;
    c.querySelector("#search").addEventListener("submit", (e) => { e.preventDefault(); location.hash = "#/clients?q=" + encodeURIComponent(e.target.q.value); });
    c.querySelector("#new-client").addEventListener("click", () => { c.querySelector("#client-form").hidden = false; });
    c.querySelector("#client-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try { const cl = await api("POST", "/api/staff/clients", Object.fromEntries(new FormData(e.target).entries())); location.hash = "#/clients/" + cl.id; }
      catch (ex) { toast(ex.message, true); }
    });
    const showAll = params.get("unconfirmed") === "1";
    const archived = params.get("deleted") === "1";
    const qs = new URLSearchParams({ ...(q ? { q } : {}), ...(showAll ? { unconfirmed: "true" } : {}), ...(archived ? { deleted: "true" } : {}) });
    const [rows, unconf, gone] = await Promise.all([api("GET", "/api/staff/clients?" + qs), api("GET", "/api/staff/clients/unconfirmed"), api("GET", "/api/staff/clients/deleted")]);
    if (archived) {
      c.querySelector("#list").insertAdjacentHTML("beforebegin", `<p class="notice small">Archive: clients who were deleted. Their names and contact details are gone; their past orders stay for the books. <a href="#/clients">Back to clients</a></p>`);
    }
    if (unconf.count && !archived) {
      c.querySelector("#list").insertAdjacentHTML("beforebegin", `<p class="notice small">${unconf.count} website sign-up${unconf.count === 1 ? "" : "s"} never confirmed their email ${showAll ? "are shown below" : "are hidden"}. Most are bots using other people's addresses, but a real client may be waiting because our email went to junk: open them to send a new link.
        <a href="#/clients?${showAll ? "" : "unconfirmed=1"}">${showAll ? "Hide them" : "Show them"}</a>${me.role === "admin" ? ` · <button class="link small" id="purge">Remove those older than 2 days</button>` : ""}</p>`);
      c.querySelector("#purge")?.addEventListener("click", (e) => {
        e.target.outerHTML = `<span class="small">Delete unconfirmed sign-ups older than 2 days that have no orders, bookings, membership or address? This can't be undone. <button class="btn danger sm" id="purge-yes">Remove</button></span>`;
        c.querySelector("#purge-yes").addEventListener("click", async () => {
          try { const r = await api("POST", "/api/staff/clients/remove-unconfirmed", { days: 2 }); toast(`Removed ${r.removed} unconfirmed sign-up${r.removed === 1 ? "" : "s"}`); route(); }
          catch (ex) { toast(ex.message, true); }
        });
      });
    }
    c.querySelector("#list").innerHTML = rows.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Name</th><th>Email</th><th>Phone</th><th>Membership</th><th>Card</th><th>Joined</th></tr></thead>
      <tbody>${rows.map((x) => `<tr class="click" data-href="#/clients/${x.id}"><td><strong>${esc(x.full_name)}</strong>${x.deletion_requested_at && !x.deleted_at ? ' <span class="pill warn">Asked to delete</span>' : ""}${x.unconfirmed ? ' <span class="pill warn">Not confirmed</span>' : ""}</td><td>${esc(x.email)}</td><td>${esc(x.phone)}</td>
        <td>${x.membership ? pill(x.membership.status === "active" ? x.membership.plan_name : x.membership.status) : "–"}</td><td>${x.has_card_on_file ? "On file" : "–"}</td>
        <td class="small muted">${D.format(parse(x.created_at))}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">${archived ? "No deleted clients." : "No clients found."}</p>`;
    if (gone.count && !archived) {
      c.querySelector("#list").insertAdjacentHTML("afterend", `<p class="small muted">${gone.count} deleted client${gone.count === 1 ? " is" : "s are"} archived. <a href="#/clients?deleted=1">View archive</a></p>`);
    }
    c.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
  }

  async function viewClient(id) {
    const c = shell("clients", "Client");
    c.innerHTML = `<p class="loading">Loading…</p>`;
    const x = await api("GET", "/api/staff/clients/" + id);
    document.querySelector(".top h1").textContent = x.full_name;
    const prefs = Object.entries(x.preferences || {});
    c.innerHTML = `
      <div class="row between"><div class="row">${x.membership ? pill(x.membership.status === "active" ? x.membership.plan_name + " member" : "Membership " + x.membership.status) : ""}
        <span class="muted small">${x.paid_orders} paid orders</span>
        ${x.missed_12m ? `<span class="pill ${x.missed_12m > 1 ? "err" : "warn"}">Missed ${x.missed_12m}× in 12 months</span>` : ""}
        ${x.events_attended ? `<span class="muted small">${x.events_attended} event${x.events_attended === 1 ? "" : "s"} attended</span>` : ""}
        ${me.role === "admin" && x.membership && x.membership.status !== "cancelled" ? `<span id="end-box"><button class="link small danger-text" id="end-membership">End membership</button></span>` : ""}</div>
        <div class="row"><button class="btn primary" id="book-for">Book a collection</button><button class="btn" id="walk-in">New walk-in order</button></div></div>
      <div id="book-for-box" hidden></div>
      ${x.unconfirmed && !x.deleted_at ? `<div class="notice row between"><span><strong>Email not confirmed yet.</strong> They signed up on the website on ${D.format(parse(x.created_at))} but haven't clicked the link we emailed them. If it went to their junk folder, send a new one.</span>
        <span id="confirm-box"><button class="btn sm" id="resend-confirm">Send a new confirmation link</button></span></div>` : ""}
      ${x.deleted_at ? `<p class="notice">This client was deleted on ${D.format(parse(x.deleted_at))}. Their orders are kept for the records, without personal details.</p>` : ""}
      ${x.deletion_requested_at && !x.deleted_at ? `<div class="notice row between"><span><strong>Asked to delete their account</strong> on ${D.format(parse(x.deletion_requested_at))}. Respond within one month.</span>${me.role === "admin" ? `<span id="delete-box"><button class="btn danger sm" id="delete-client">Delete client…</button></span>` : ""}</div>` : ""}
      <div class="cols-3">
        <div class="stack">
          <section class="panel"><h2>Orders</h2>
            ${x.orders.length ? `<div class="table-wrap"><table><thead><tr><th>Order</th><th>Status</th><th class="num">Items</th><th class="num">Total</th><th>Payment</th><th>Created</th></tr></thead>
              <tbody>${x.orders.map((o) => `<tr class="click" data-href="#/orders/${o.id}"><td class="tag"><strong>${esc(o.ref)}</strong></td><td>${pill(o.status)}</td><td class="num">${o.item_count}</td>
              <td class="num">${money(o.total_pence)}</td><td>${pill(o.payment_status)}</td><td class="small muted">${D.format(parse(o.created_at))}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">No orders yet.</p>`}
          </section>
          <section class="panel"><div class="row between"><h2>Events</h2>${x.events.length ? `<span class="small muted">${x.events_attended} attended${x.events_missed ? ` · ${x.events_missed} didn't come` : ""}</span>` : ""}</div>
            ${x.events.length ? `<div class="table-wrap"><table><thead><tr><th>Event</th><th>Date</th><th class="num">Places</th><th>Attendance</th></tr></thead>
              <tbody>${x.events.map((ev) => `<tr class="click" data-href="#/journal/${ev.post_id}"><td><strong>${esc(ev.title)}</strong></td>
              <td class="small muted">${ev.starts_at ? D.format(parse(ev.starts_at)) : "–"}</td><td class="num">${ev.places}</td>
              <td><span class="pill ${{ Attended: "ok", "Didn't come": "err", Going: "ok", "Waiting list": "warn", "Not marked": "warn" }[ev.label] || ""}">${esc(ev.label)}</span>${ev.walk_in ? ' <span class="small muted">walk-in</span>' : ""}</td></tr>`).join("")}</tbody></table></div>`
              : `<p class="empty">No events yet. Reservations for LAVE Experiences show here, with whether they came.</p>`}
          </section>
          <section class="panel"><h2>Vault</h2>
            ${x.vault.length ? `<div class="table-wrap"><table><thead><tr><th>Tag</th><th>Item</th><th>Location</th><th>Status</th><th>Stored</th></tr></thead>
              <tbody>${x.vault.map((v) => `<tr><td class="tag">${esc(v.tag_code)}</td><td>${esc(v.description)}</td><td>${esc(v.location || "–")}</td><td>${pill(v.status)}</td><td class="small muted">${D.format(parse(v.stored_at))}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">Nothing stored.</p>`}
          </section>
        </div>
        <div class="stack">
          <section class="panel"><h2>Contact</h2>
            <form id="client-edit" class="stack">
              <div class="form-grid"><label>First name<input name="first_name" value="${esc(x.first_name)}"></label><label>Last name<input name="last_name" value="${esc(x.last_name)}"></label></div>
              <label>Email<input value="${esc(x.email)}" disabled></label>
              <label>Phone<input name="phone" value="${esc(x.phone)}"></label>
              <label>Staff notes<textarea name="staff_notes" placeholder="Allergies to fragrance, concierge name, VIP…">${esc(x.staff_notes)}</textarea></label>
              <button class="btn sm" type="submit">Save</button></form></section>
          <section class="panel"><h2>Care preferences</h2>
            ${prefs.length ? `<dl class="kv">${prefs.map(([k, v]) => `<dt>${esc(human(k))}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` : `<p class="muted small">None set. Clients set these from their account.</p>`}</section>
          <section class="panel"><h2>Addresses</h2>
            ${x.addresses.length ? x.addresses.map((a) => `<p class="small"><strong>${esc(a.label)}</strong>${a.is_default ? " (default)" : ""}<br>${esc(a.one_line)}${a.instructions ? `<br><span class="muted">${esc(a.instructions)}</span>` : ""}</p>`).join("") : `<p class="muted small">No addresses.</p>`}</section>
          <section class="panel" id="about-them"><h2>About them</h2><p class="loading">Loading…</p></section>
          <section class="panel" id="credit"><h2>LAVE account credit</h2><p class="loading">Loading…</p></section>
          <section class="panel"><h2>Account</h2><dl class="kv">
            <dt>Card</dt><dd>${x.has_card_on_file ? "On file" : "None"}</dd>
            <dt>Website</dt><dd>${x.wp_user_id ? "Linked (user " + x.wp_user_id + ")" : "Not linked yet"}</dd>
            <dt>Stripe</dt><dd class="small">${esc(x.stripe_customer_id || "–")}</dd></dl>
            ${me.role === "admin" && !x.deleted_at && !x.deletion_requested_at ? `<p class="small" id="delete-box-2"><button class="link small danger-text" id="delete-client-2">Delete this client…</button></p>` : ""}</section>
        </div>
      </div>`;
    c.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
    c.querySelector("#client-edit").addEventListener("submit", act((e) => { e.preventDefault(); return api("PATCH", "/api/staff/clients/" + id, Object.fromEntries(new FormData(e.target).entries())); }, "Saved"));
    c.querySelector("#resend-confirm")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const r = await api("POST", `/api/staff/clients/${id}/confirmation-link`);
        c.querySelector("#confirm-box").innerHTML = `<span class="small">Sent to ${esc(r.sent_to)}. The link works for 24 hours.</span>`;
      } catch (ex) { e.target.disabled = false; toast(ex.message, true); }
    });
    c.querySelector("#end-membership")?.addEventListener("click", () => {
      const box = c.querySelector("#end-box");
      box.innerHTML = `<span class="small">End ${esc(x.membership.plan_name)} now? Billing stops and benefits end today.</span>
        <button class="btn danger sm" data-yes>End membership</button> <button class="btn ghost sm" data-no>Keep</button>`;
      box.querySelector("[data-no]").addEventListener("click", () => route());
      box.querySelector("[data-yes]").addEventListener("click", async () => {
        try { const r = await api("POST", `/api/staff/clients/${id}/membership/end`); toast(r.note); route(); } catch (e) { toast(e.message, true); }
      });
    });
    api("GET", `/api/staff/clients/${id}/about`).then((ab) => {
      const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
      const rows = [["Call them", ab.preferred_name], ["Birthday", ab.birthday_day ? `${ab.birthday_day} ${MONTHS[ab.birthday_month - 1]}` : ""],
        ["Contact", [ab.channel_options[ab.contact_channel] !== "No preference" ? ab.channel_options[ab.contact_channel] : "", ab.contact_times].filter(Boolean).join(", ")],
        ["Special pieces", ab.special_pieces], ["Allergies", ab.allergies], ["Enjoys", ab.interests.join(", ")], ["Dietary", ab.dietary],
        ["Household", ab.household.map((h) => [h.name, h.relation, h.age].filter(Boolean).join(", ")).join("; ")],
        ["Journal", ab.feature_ok ? "Happy to be featured (ask first)" : ""]].filter(([, v]) => v);
      c.querySelector("#about-them").innerHTML = `<h2>About them</h2>
        ${rows.length ? `<dl class="kv">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` : `<p class="muted small">Nothing yet. Members fill this in under Account → About you.</p>`}
        ${ab.occasions.length ? `<p class="small"><strong>Coming up:</strong> ${ab.occasions.map((o) => `${esc(o.title)} (${D.format(parse(o.day))})`).join(", ")}</p>` : ""}
        <details><summary class="small">Add what they told you</summary><form id="about-edit" class="form-grid" style="margin-top:8px">
          <label>Birthday day<input name="birthday_day" type="number" min="1" max="31" value="${ab.birthday_day ?? ""}"></label>
          <label>Month<input name="birthday_month" type="number" min="1" max="12" value="${ab.birthday_month ?? ""}"></label>
          <label style="grid-column:span 2">Call them<input name="preferred_name" value="${esc(ab.preferred_name)}"></label>
          <label style="grid-column:1/-1">Special pieces<input name="special_pieces" value="${esc(ab.special_pieces)}"></label>
          <button class="btn sm">Save</button></form></details>`;
      c.querySelector("#about-edit").addEventListener("submit", act((e) => {
        e.preventDefault();
        const f = e.target;
        return api("PUT", `/api/staff/clients/${id}/about`, { birthday_day: f.birthday_day.value ? Number(f.birthday_day.value) : null,
          birthday_month: f.birthday_month.value ? Number(f.birthday_month.value) : null, preferred_name: f.preferred_name.value, special_pieces: f.special_pieces.value });
      }, "Saved"));
    }).catch(() => c.querySelector("#about-them")?.remove());
    api("GET", `/api/staff/clients/${id}/credit`).then((cr) => {
      const box = c.querySelector("#credit");
      box.innerHTML = `<h2>LAVE account credit</h2><p><strong>${money(cr.balance_pence)}</strong> <span class="small muted">used automatically on their next booking</span></p>
        ${cr.history.length ? `<ul class="timeline">${cr.history.slice(0, 10).map((h) => `<li><span class="small muted">${h.at ? DT.format(parse(h.at)) : ""}</span><span>${h.amount_pence > 0 ? "+" : "−"}${money(Math.abs(h.amount_pence))} · ${esc(h.reason)}${h.expires_at ? ` <span class="muted">(expires ${D.format(parse(h.expires_at))})</span>` : ""}</span></li>`).join("")}</ul>` : ""}
        ${me.role === "admin" && cr.balance_pence ? `<button class="btn sm" id="refund-credit">Refund ${money(cr.balance_pence)} to their card</button>` : ""}`;
      box.querySelector("#refund-credit")?.addEventListener("click", act(() => api("POST", `/api/staff/clients/${id}/credit/refund`, {}), "Credit refunded to card"));
    }).catch(() => { c.querySelector("#credit").remove(); });
    c.querySelector("#book-for").addEventListener("click", () => bookForClient(c.querySelector("#book-for-box"), x));
    const askDelete = async () => {
      const box = c.querySelector("#delete-box") || c.querySelector("#delete-box-2");
      const chk = await api("GET", `/api/staff/clients/${id}/delete-check`);
      box.innerHTML = chk.blockers.length
        ? `<span class="small warn-text">Not yet: ${esc(chk.blockers.join("; "))}.</span>`
        : `<span class="small">Remove their name, contact details, addresses, notes, About them and Wardrobe for good? Orders and payments stay, without personal details. Their saved card is removed from Stripe.</span>
           <button class="btn danger sm" data-yes>Delete for good</button> <button class="btn ghost sm" data-no>Keep</button>`;
      box.querySelector("[data-no]")?.addEventListener("click", () => route());
      box.querySelector("[data-yes]")?.addEventListener("click", act(() => api("DELETE", `/api/staff/clients/${id}`), "Client deleted"));
    };
    c.querySelector("#delete-client")?.addEventListener("click", askDelete);
    c.querySelector("#delete-client-2")?.addEventListener("click", askDelete);
    c.querySelector("#walk-in").addEventListener("click", async () => {
      try { const o = await api("POST", "/api/staff/orders", { client_id: Number(id) }); location.hash = "#/orders/" + o.id; }
      catch (e) { toast(e.message, true); }
    });
  }

  /* Pick a home-visit time: a day, a window type, then one of that day's open slots. Used when staff book or move a
     visit for a client. `after` (ISO) hides anything earlier, e.g. a return before the items are ready. */
  function slotChooser(box, { windowType = "saver", fixedWindow = false, after = null, onPick }) {
    const first = after ? after.slice(0, 10) : isoDay(new Date(Date.now() + 86400000));
    box.innerHTML = `<div class="row"><label>Day<input type="date" data-day value="${first}" min="${first}"></label>
        ${fixedWindow ? `<span class="small muted">${windowType === "hour" ? "One-hour" : "Saver"} window</span>` : `<label>Window<select data-window><option value="saver" ${windowType === "saver" ? "selected" : ""}>Saver (3 hours)</option><option value="hour" ${windowType === "hour" ? "selected" : ""}>One hour</option></select></label>`}</div>
      <div class="chips" data-slots><p class="loading">Finding times…</p></div>`;
    const load = async () => {
      const day = box.querySelector("[data-day]").value, win = box.querySelector("[data-window]")?.value || windowType;
      const list = box.querySelector("[data-slots]");
      onPick(null);
      if (!day) { list.innerHTML = ""; return; }
      const q = new URLSearchParams({ start: day, days: "1", window: win, mode: "lave_collects", any_day: "1" });
      if (after) q.set("after", after);
      try {
        const slots = (await api("GET", "/api/slots?" + q)).filter((x) => x.day === day);
        list.innerHTML = slots.length ? slots.map((x, i) => `<button type="button" class="btn sm" data-i="${i}" ${x.available ? "" : "disabled"}>${T.format(parse(x.starts_at))}–${T.format(parse(x.ends_at))}${x.available ? "" : " (full)"}</button>`).join("")
          : `<p class="small muted">No times open that day.</p>`;
        list.querySelectorAll("[data-i]").forEach((b) => b.addEventListener("click", () => {
          list.querySelectorAll("[data-i]").forEach((x) => x.classList.toggle("primary", x === b));
          onPick(slots[Number(b.dataset.i)]);
        }));
      } catch (e) { list.innerHTML = `<p class="error">${esc(e.message)}</p>`; }
    };
    box.querySelector("[data-day]").addEventListener("change", load);
    box.querySelector("[data-window]")?.addEventListener("change", load);
    load();
  }

  /* Book a collection for a client (by phone, for a concierge). Nothing is charged now: settled after review. */
  function bookForClient(box, x) {
    const id = x.id, usable = x.addresses.filter((a) => a.in_zone !== false);
    const st = { collection: null, delivery: null };
    box.hidden = false;
    box.innerHTML = `<section class="panel stack"><h2>Book a collection for ${esc(x.first_name || x.full_name)}</h2>
      <p class="small muted">We'll email them the confirmation. Nothing is charged now: the order is settled after the atelier's review (the minimum order still applies then).</p>
      <div class="form-grid">
        <label style="grid-column:span 2">Address<select data-address>${usable.map((a) => `<option value="${a.id}" ${a.is_default ? "selected" : ""}>${esc(a.label)}: ${esc(a.one_line)}</option>`).join("")}<option value="new">+ A new address…</option></select></label>
        ${x.phone ? "" : `<label>Mobile (for the driver's text)<input data-phone placeholder="07700 900123"></label>`}
      </div>
      <form data-new-address class="form-grid" ${usable.length ? "hidden" : ""}>
        <label>Label<input name="label" value="Home"></label><label style="grid-column:span 2">Address line 1<input name="line1" required></label>
        <label>Line 2<input name="line2"></label><label>Postcode<input name="postcode" required></label>
        <label style="grid-column:span 2">Access notes<input name="instructions" placeholder="Concierge, door code…"></label>
        <button class="btn sm">Save address</button></form>
      <h3>Collection</h3><div data-collect></div>
      <h3>Return</h3>
      <label class="check-label"><input type="checkbox" data-later checked> Arrange the return later</label>
      <div data-return hidden></div>
      <label>Notes for the atelier<textarea data-notes rows="2"></textarea></label>
      <p class="error" hidden></p>
      <div class="row"><button class="btn primary" data-book disabled>Book</button><button class="btn ghost" data-close type="button">Close</button></div></section>`;
    const $ = (sel) => box.querySelector(sel), err = $(".error");
    const ready = () => { $("[data-book]").disabled = !st.collection || (!$("[data-later]").checked && !st.delivery) || $("[data-address]").value === "new"; };
    $("[data-close]").addEventListener("click", () => { box.hidden = true; box.innerHTML = ""; });
    $("[data-address]").addEventListener("change", (e) => { $("[data-new-address]").hidden = e.target.value !== "new"; ready(); });
    $("[data-new-address]").addEventListener("submit", act((e) => { e.preventDefault(); return api("POST", `/api/staff/clients/${id}/addresses`, Object.fromEntries(new FormData(e.target).entries())); }, "Address saved"));
    const drawReturn = async () => {
      st.delivery = null; ready();
      const r = $("[data-return]");
      r.hidden = $("[data-later]").checked;
      if (r.hidden) return;
      if (!st.collection) { r.innerHTML = `<p class="small muted">Choose the collection first.</p>`; return; }
      const e = await api("GET", "/api/staff/earliest-return?collection_end=" + encodeURIComponent(st.collection.ends_at));
      r.innerHTML = `<p class="small muted">${esc(e.text)}</p><div></div>`;
      slotChooser(r.lastElementChild, { after: e.earliest_return, onPick: (slot) => { st.delivery = slot; ready(); } });
    };
    $("[data-later]").addEventListener("change", drawReturn);
    slotChooser($("[data-collect]"), { onPick: (slot) => { st.collection = slot; ready(); if (!$("[data-later]").checked) drawReturn(); } });
    $("[data-book]").addEventListener("click", async () => {
      err.hidden = true; $("[data-book]").disabled = true;
      try {
        const o = await api("POST", `/api/staff/clients/${id}/bookings`, {
          collection: { template_id: st.collection.template_id, day: st.collection.day },
          delivery: st.delivery ? { template_id: st.delivery.template_id, day: st.delivery.day } : null,
          address_id: Number($("[data-address]").value), notes: $("[data-notes]").value, phone: $("[data-phone]")?.value || "" });
        toast(`Booked: ${o.ref}. Confirmation emailed.`);
        location.hash = "#/orders/" + o.id;
      } catch (e) { err.textContent = e.message; err.hidden = false; ready(); }
    });
  }

  /* Vault */

  async function viewVault(params) {
    const status = params.get("status") || "";
    const q = params.get("q") || "";
    const c = shell("vault", "Vault");
    c.innerHTML = `<form class="row" id="filters">
      <select name="status" aria-label="Status"><option value="">In storage</option><option value="retrieval_requested" ${status === "retrieval_requested" ? "selected" : ""}>Return requested</option><option value="retrieved" ${status === "retrieved" ? "selected" : ""}>Returned</option></select>
      <input name="q" value="${esc(q)}" placeholder="Tag, item, location or client" aria-label="Search"><button class="btn">Filter</button></form><div id="list"><p class="loading">Loading…</p></div>`;
    c.querySelector("#filters").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = new URLSearchParams(new FormData(e.target));
      [...f.keys()].forEach((k) => { if (!f.get(k)) f.delete(k); });
      location.hash = "#/vault" + (f.toString() ? "?" + f : "");
    });
    const qs = new URLSearchParams();
    if (status) qs.set("status", status);
    if (q) qs.set("q", q);
    const rows = await api("GET", "/api/staff/vault?" + qs);
    c.querySelector("#list").innerHTML = rows.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Tag</th><th>Item</th><th>Client</th><th>Location</th><th>Season</th><th>Status</th><th>Return</th><th></th></tr></thead>
      <tbody>${rows.map((v) => `<tr><td class="tag">${esc(v.tag_code)}</td><td>${esc(v.description)}</td><td><a href="#/clients/${v.client.id}">${esc(v.client.name)}</a></td>
        <td><input data-loc="${v.id}" value="${esc(v.location)}" placeholder="R1-S1-B01" size="10" aria-label="Location"></td>
        <td><select data-season="${v.id}" aria-label="Season">${["", "Spring/Summer", "Autumn/Winter", "All year"].map((s) => `<option ${v.season === s ? "selected" : ""}>${s}</option>`).join("")}</select></td>
        <td>${pill(v.status)}</td>
        <td class="small">${v.retrieval ? `${D.format(parse(v.retrieval.starts_at))} ${T.format(parse(v.retrieval.starts_at))}` : "–"}</td>
        <td>${v.status !== "retrieved" ? `<button class="btn sm" data-retrieved="${v.id}">Mark returned</button>` : ""}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">Nothing here.</p>`;
    c.querySelectorAll("[data-loc]").forEach((i) => i.addEventListener("change", act(() => api("PATCH", `/api/staff/vault/${i.dataset.loc}`, { location: i.value.toUpperCase() }), "Location saved")));
    c.querySelectorAll("[data-season]").forEach((s) => s.addEventListener("change", act(() => api("PATCH", `/api/staff/vault/${s.dataset.season}`, { season: s.value }), "Saved")));
    c.querySelectorAll("[data-retrieved]").forEach((b) => b.addEventListener("click", act(() => api("POST", `/api/staff/vault/${b.dataset.retrieved}/retrieved`), "Marked returned")));
  }

  /* Apothecary shop */

  async function viewShop(params) {
    const tab = params.get("tab") || "orders";
    const c = shell("shop", "Apothecary");
    const ov = await api("GET", "/api/staff/shop");
    const isAdmin = me.role === "admin";
    c.innerHTML = `
      <div class="row between">
        <div class="row">${[["orders", `To pack${ov.to_pack ? " (" + ov.to_pack + ")" : ""}`], ["history", "All orders"], ["products", "Products & stock"], ["selling", "Selling"]]
          .map(([k, l]) => `<a class="btn ${k === tab ? "primary" : ""}" href="#/shop?tab=${k}">${l}</a>`).join("")}</div>
        <span class="pill ${ov.selling ? "ok" : "warn"}">${ov.selling ? "Selling" : "Waitlist only"}</span>
      </div><div id="pane"><p class="loading">Loading…</p></div>`;
    const pane = c.querySelector("#pane");

    if (tab === "orders" || tab === "history") {
      const rows = await api("GET", "/api/staff/shop/orders?status=" + (tab === "orders" ? "open" : "all"));
      pane.innerHTML = rows.length ? rows.map((o) => `
        <section class="panel">
          <div class="row between"><div class="row"><strong class="tag">${esc(o.ref)}</strong>${pill(o.status)}<span class="pill">${o.fulfilment === "collect" ? "Collect" : "Delivery"}</span></div>
            <span class="small muted">${o.paid_at ? "Paid " + DT.format(parse(o.paid_at)) : "Created " + DT.format(parse(o.created_at))}</span></div>
          ${o.stock_issue ? `<p class="error">Oversold: ${esc(o.stock_issue)}. Contact the client before packing.</p>` : ""}
          <div class="cols">
            <div class="table-wrap"><table><tbody>${o.lines.map((l) => `<tr><td>${l.qty} ×</td><td>${esc(l.name)}<br><span class="small muted">${esc(l.variant)}</span></td><td class="num">${money(l.unit_price_pence * l.qty)}</td></tr>`).join("")}</tbody>
              <tfoot><tr><td colspan="2">Delivery</td><td class="num">${money(o.shipping_pence)}</td></tr><tr><td colspan="2">Total</td><td class="num">${money(o.total_pence)}</td></tr></tfoot></table></div>
            <div class="stack">
              <dl class="kv"><dt>Client</dt><dd>${o.client ? `<a href="#/clients/${o.client.id}">${esc(o.client.name)}</a>` : "Guest"}</dd><dt>Email</dt><dd>${esc(o.email || "–")}</dd>
                ${o.fulfilment === "delivery" ? `<dt>Ship to</dt><dd>${esc([o.address.name, o.address.line1, o.address.line2, o.address.city, o.address.postal_code].filter(Boolean).join(", ") || "–")}</dd>` : ""}
                ${o.tracking ? `<dt>Tracking</dt><dd>${esc(o.tracking)}</dd>` : ""}</dl>
              ${o.status === "paid" ? (o.fulfilment === "delivery"
                ? `<form class="row" data-dispatch="${o.id}"><input name="tracking" placeholder="Tracking number (optional)"><button class="btn primary">Mark dispatched</button></form>`
                : `<button class="btn primary" data-collected="${o.id}">Mark collected</button>`) : ""}
            </div>
          </div>
        </section>`).join("") : `<p class="empty">${tab === "orders" ? "Nothing to pack." : "No Apothecary orders yet."}</p>`;
      pane.querySelectorAll("[data-dispatch]").forEach((f) => f.addEventListener("submit", act((e) => { e.preventDefault();
        return api("POST", `/api/staff/shop/orders/${f.dataset.dispatch}/status`, { status: "dispatched", tracking: f.tracking.value }); }, "Marked dispatched")));
      pane.querySelectorAll("[data-collected]").forEach((b) => b.addEventListener("click", act(() =>
        api("POST", `/api/staff/shop/orders/${b.dataset.collected}/status`, { status: "collected" }), "Marked collected")));
    }

    if (tab === "products") {
      const rows = await api("GET", "/api/staff/shop/products");
      const dis = isAdmin ? "" : "disabled";
      pane.innerHTML = rows.map((p) => `
        <section class="panel"><div class="row between"><h3>${esc(p.name)}</h3><span class="small muted">${esc(p.menu)} · <a href="/apothecary/products/${p.slug}/" target="_blank">View on site</a></span></div>
          <div class="table-wrap"><table><thead><tr><th>Option</th><th>SKU</th><th class="num">Price (£)</th><th class="num">Stock</th><th>On sale</th></tr></thead>
          <tbody>${p.variants.map((v) => `<tr><td>${esc(v.label)}</td><td class="tag small">${esc(v.sku)}</td>
            <td class="num"><input data-var="${v.id}" data-f="price" value="${(v.price_pence / 100).toFixed(2)}" size="6" style="text-align:right" ${dis} aria-label="Price"></td>
            <td class="num"><input data-var="${v.id}" data-f="stock" value="${v.stock}" size="4" style="text-align:right" ${dis} aria-label="Stock">${v.stock <= 3 ? ' <span class="pill warn">Low</span>' : ""}</td>
            <td><input type="checkbox" data-var="${v.id}" data-f="active" ${v.active ? "checked" : ""} ${dis} aria-label="On sale"></td></tr>`).join("")}</tbody></table></div>
        </section>`).join("");
      pane.querySelectorAll("[data-var]").forEach((i) => i.addEventListener("change", act(() => {
        const body = i.dataset.f === "price" ? { price_pence: toPence(i.value) } : i.dataset.f === "stock" ? { stock: Math.max(0, parseInt(i.value, 10) || 0) } : { active: i.checked };
        return api("PATCH", `/api/staff/shop/variants/${i.dataset.var}`, body);
      }, "Saved")));
    }

    if (tab === "selling") {
      const waiting = ov.waitlist.filter((w) => !w.notified).length;
      pane.innerHTML = `
        <section class="panel">
          <h2>${ov.selling ? "The Apothecary is selling" : "The Apothecary shows the waitlist"}</h2>
          <p>${ov.selling ? "Visitors can add products to their basket and pay by card." : "Visitors see products marked “Coming soon” and can join the waitlist."}</p>
          ${isAdmin ? `<div class="row" id="switch">${ov.selling
            ? `<button class="btn danger" data-on="0">Stop selling</button>`
            : `<button class="btn primary" data-on="1">Start selling</button><span class="small muted">${waiting} ${waiting === 1 ? "person" : "people"} on the waitlist will get an email that the Apothecary is open.</span>`}</div>` : `<p class="notice">Only admins can switch selling on or off.</p>`}
        </section>
        <section class="panel"><h2>Waitlist (${ov.waitlist.length})</h2>
          ${ov.waitlist.length ? `<div class="table-wrap"><table><thead><tr><th>Name</th><th>Email</th><th>Heard via</th><th>Joined</th><th>Told it's open</th></tr></thead>
          <tbody>${ov.waitlist.map((w) => `<tr><td>${esc(w.name)}</td><td>${esc(w.email)}</td><td>${esc(w.source || "–")}</td><td class="small">${D.format(parse(w.joined))}</td><td class="small">${w.notified ? D.format(parse(w.notified)) : "–"}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">Nobody yet.</p>`}
        </section>`;
      pane.querySelector("[data-on]")?.addEventListener("click", (e) => {
        const on = e.target.dataset.on === "1";
        const box = pane.querySelector("#switch");
        box.innerHTML = `<span>${on ? `Start selling and email ${waiting} ${waiting === 1 ? "person" : "people"}?` : "Stop selling? The basket and checkout will close."}</span>
          <button class="btn ${on ? "primary" : "danger"}" data-confirm>${on ? "Yes, start selling" : "Yes, stop selling"}</button><button class="btn ghost" data-cancel>Cancel</button>`;
        box.querySelector("[data-cancel]").addEventListener("click", () => route());
        box.querySelector("[data-confirm]").addEventListener("click", async () => {
          try { const r = await api("POST", "/api/staff/shop/selling", { on }); toast(on ? `Selling. ${r.emails_sent} waitlist emails sent.` : "Selling stopped."); route(); }
          catch (ex) { toast(ex.message, true); }
        });
      });
    }
  }

  /* Journal, pages and messages */

  const KIND = { thread: "THREAD by LAVE", event: "Event", press: "Press" };

  async function viewJournal(params) {
    const tab = params.get("tab") || "posts";
    const c = shell("journal", "Journal", `<a class="btn primary" href="#/journal/new">New post</a>`);
    c.innerHTML = `<div class="row">${[["posts", "Posts"], ["pages", "LAVEWorld pages"], ["messages", "Messages"], ["newsletter", "Newsletter"]]
      .map(([k, l]) => `<a class="btn ${k === tab ? "primary" : ""}" href="#/journal?tab=${k}">${l}</a>`).join("")}</div><div id="pane"><p class="loading">Loading…</p></div>`;
    const pane = c.querySelector("#pane");
    if (tab === "posts") {
      const rows = await api("GET", "/api/staff/posts");
      pane.innerHTML = rows.length ? `<div class="table-wrap"><table><thead><tr><th>Title</th><th>Type</th><th>Status</th><th>Date</th><th>Updated</th></tr></thead>
        <tbody>${rows.map((p) => `<tr class="click" data-href="#/journal/${p.id}"><td><strong>${esc(p.title)}</strong></td><td>${KIND[p.kind]}</td>
          <td>${p.status === "published" ? (parse(p.published_at) > new Date() ? '<span class="pill warn">Scheduled</span>' : '<span class="pill ok">Published</span>') : '<span class="pill">Draft</span>'}</td>
          <td class="small">${p.kind === "event" && p.event_starts_at ? "Event " + D.format(parse(p.event_starts_at)) : p.published_at ? D.format(parse(p.published_at)) : "–"}</td>
          <td class="small muted">${DT.format(parse(p.updated_at))}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">No posts yet. Press New post to write the first.</p>`;
      pane.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
    }
    if (tab === "pages") {
      const rows = await api("GET", "/api/staff/pages");
      pane.innerHTML = rows.map((pg) => `
        <form class="panel stack" data-page="${pg.id}">
          <div class="row between"><div class="row"><h3>${esc(pg.title)}</h3>${pg.published ? '<span class="pill ok">Live</span>' : '<span class="pill">Hidden</span>'}</div>
            <a class="small" href="${pg.path}" target="_blank">${esc(pg.path)}</a></div>
          <div class="form-grid"><label>Title<input name="title" value="${esc(pg.title)}" required></label>
            <label style="grid-column:span 2">Introduction<input name="intro" value="${esc(pg.intro)}"></label>
            <label>Image<input name="image" value="${esc(pg.image)}" placeholder="Upload or paste a link"></label></div>
          <label>Text (Markdown)<textarea name="body" rows="6">${esc(pg.body)}</textarea></label>
          <div class="row"><label class="check-label"><input type="checkbox" name="published" ${pg.published ? "checked" : ""}> Show on the site</label>
            <button class="btn primary">Save</button></div>
        </form>`).join("");
      pane.querySelectorAll("[data-page]").forEach((f) => f.addEventListener("submit", act((e) => { e.preventDefault();
        return api("PATCH", `/api/staff/pages/${f.dataset.page}`, { title: f.title.value, intro: f.intro.value, body: f.body.value,
          image: f.image.value, published: f.published.checked }); }, "Page saved")));
    }
    if (tab === "messages") {
      const rows = await api("GET", "/api/staff/messages");
      pane.innerHTML = rows.length ? rows.map((m) => `
        <section class="panel ${m.handled ? "muted" : ""}"><div class="row between"><div class="row"><strong>${esc(m.name)}</strong><a href="mailto:${esc(m.email)}">${esc(m.email)}</a><span class="pill">${esc(m.topic)}</span></div>
          <span class="small muted">${DT.format(parse(m.created_at))}</span></div>
          <p style="white-space:pre-wrap">${esc(m.message)}</p>
          <div><button class="btn sm ${m.handled ? "ghost" : ""}" data-handled="${m.id}">${m.handled ? "Mark as not handled" : "Mark handled"}</button></div></section>`).join("")
        : `<p class="empty">No messages yet.</p>`;
      pane.querySelectorAll("[data-handled]").forEach((b) => b.addEventListener("click", act(() => api("POST", `/api/staff/messages/${b.dataset.handled}/handled`))));
    }
    if (tab === "newsletter") {
      const n = await api("GET", "/api/staff/newsletter");
      const waiting = n.signups.filter((s) => !s.sent_at).length;
      pane.innerHTML = `<section class="panel stack">
        <h2>Newsletter sign-ups (${n.signups.length})</h2>
        ${n.klaviyo ? `<p class="ok small">Connected to Klaviyo: new sign-ups go straight to your list, and Klaviyo emails them to confirm.</p>`
          : `<p class="notice">Klaviyo isn't connected yet, so sign-ups are kept here only. Add LAVE_KLAVIYO_PUBLIC_KEY and LAVE_KLAVIYO_LIST_ID in Render → lave-os → Environment.</p>`}
        <div class="row">${n.klaviyo && waiting && me.role === "admin" ? `<button class="btn primary" id="nl-send">Send ${waiting} waiting to Klaviyo</button>` : ""}
          ${n.signups.length ? `<button class="btn" id="nl-csv">Download CSV</button>` : ""}
          <a class="btn ghost" href="#/website/content/signup">Edit the box's wording</a></div>
        ${n.signups.length ? `<div class="table-wrap"><table><thead><tr><th>Email</th><th>Signed up on</th><th>Joined</th><th>In Klaviyo</th></tr></thead>
          <tbody>${n.signups.map((s) => `<tr><td>${esc(s.email)}</td><td class="small">${esc(s.page || "–")}</td><td class="small">${DT.format(parse(s.created_at))}</td>
            <td class="small">${s.sent_at ? D.format(parse(s.sent_at)) : s.error ? `<span class="error" title="${esc(s.error)}">Not sent</span>` : "Waiting"}</td></tr>`).join("")}</tbody></table></div>`
          : `<p class="empty">Nobody yet.</p>`}</section>`;
      pane.querySelector("#nl-send")?.addEventListener("click", act(async () => {
        const r = await api("POST", "/api/staff/newsletter/send");
        toast(r.waiting ? `${r.sent} sent, ${r.waiting} still waiting: check the Klaviyo settings.` : `${r.sent} sent to Klaviyo.`, !!r.waiting);
      }));
      pane.querySelector("#nl-csv")?.addEventListener("click", () => {
        const q = (v) => `"${String(v || "").replace(/"/g, '""')}"`;
        const csv = ["Email,Signed up on,Joined", ...n.signups.map((s) => [s.email, s.page, s.created_at].map(q).join(","))].join("\n");
        const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: "lave-newsletter.csv" });
        a.click();
        URL.revokeObjectURL(a.href);
      });
    }
  }

  async function viewPost(id) {
    const isNew = id === "new";
    const c = shell("journal", isNew ? "New post" : "Edit post");
    const p = isNew ? { kind: "thread", title: "", excerpt: "", body: "", cover_image: "", author: "LAVE", status: "draft", event_location: "",
      event_theme: "", members_only: false, outlet: "", external_url: "", event_starts_at: null, event_ends_at: null, event_note: "", event_link: "", event_link_label: "", event_audiences: [], event_price: "", event_capacity: 0, event_places_each: 1,
      event_address: "", event_address_private: false, event_included: "", event_bring: "", event_timings: "", event_good_to_know: "",
      event_quote: "", event_second_image: "", event_host_name: "", event_host_bio: "", event_host_image: "" } : await api("GET", "/api/staff/posts/" + id);
    const eventUrl = `/memberships/access/upcoming-events/${p.slug}/`;
    const local = (iso) => (iso ? iso.slice(0, 16) : "");
    c.innerHTML = `
      <form id="post" class="cols-3">
        <div class="stack">
          <label>Title<input name="title" value="${esc(p.title)}" required maxlength="200"></label>
          <label>Summary (shown on cards and in search results)<textarea name="excerpt" rows="2" maxlength="600">${esc(p.excerpt)}</textarea></label>
          <div class="row between"><span class="small muted">Write in Markdown: ## for headings, **bold**, - for lists, [text](link).</span>
            <button type="button" class="btn sm ghost" id="toggle-preview">Preview</button></div>
          <textarea name="body" rows="22" id="body">${esc(p.body)}</textarea>
          <div id="preview" class="panel prose-preview" hidden></div>
        </div>
        <div class="stack">
          <section class="panel">
            <div class="row between"><h2>Publishing</h2>${p.status === "published" ? '<span class="pill ok">Published</span>' : '<span class="pill">Draft</span>'}</div>
            <label>Type<select name="kind">${Object.entries(KIND).map(([k, l]) => `<option value="${k}" ${p.kind === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
            <label>Author<input name="author" value="${esc(p.author)}"></label>
            ${!isNew ? `<label>Web address<input name="slug" value="${esc(p.slug)}"></label>` : ""}
            ${p.status !== "published" ? `<label>Publish on (leave blank for now)<input type="datetime-local" name="publish_at"></label>` : ""}
            <div class="row">
              <button class="btn ${p.status === "published" ? "primary" : ""}" type="submit">${p.status === "published" ? "Save changes" : "Save draft"}</button>
              ${p.status === "published" ? `<button class="btn ghost" type="button" data-pub="0">Unpublish</button>` : `<button class="btn primary" type="button" data-pub="1">Publish</button>`}
            </div>
            ${!isNew ? `<a class="small" href="${p.kind === "event" ? eventUrl : `/journal/${p.slug}/`}" target="_blank">${p.status === "published" ? "View on site" : "Preview on site"}</a>` : ""}
          </section>
          <section class="panel">
            <h2>Cover image</h2>
            ${p.cover_url ? `<img src="${esc(p.cover_url)}" alt="" style="width:100%;aspect-ratio:16/10;object-fit:cover">` : ""}
            <input name="cover_image" value="${esc(p.cover_image)}" placeholder="Paste a link, or upload">
            <input type="file" id="upload" accept="image/jpeg,image/png,image/webp,image/avif">
          </section>
          <section class="panel" id="event-fields" ${p.kind === "event" ? "" : "hidden"}>
            <h2>Event</h2>
            <label>Starts<input type="datetime-local" name="event_starts_at" value="${local(p.event_starts_at)}"></label>
            <label>Ends <span class="muted small">(optional: the last day of a run, or when the evening ends)</span><input type="datetime-local" name="event_ends_at" value="${local(p.event_ends_at)}"></label>
            <label>Location<input name="event_location" value="${esc(p.event_location)}" placeholder="e.g. The atelier, Streatham"></label>
            <label>Kind <span class="muted small">(the small label above the title)</span><select name="event_theme">${[...new Set(["", "lifestyle", "sport", "wellbeing", "talks", "culture", "workshops", p.event_theme || ""])].map((t) => `<option value="${t}" ${(p.event_theme || "") === t ? "selected" : ""}>${t ? t[0].toUpperCase() + t.slice(1) : "None"}</option>`).join("")}</select></label>
            <fieldset class="stack" style="border:0;padding:0;margin:0;gap:4px"><legend class="small">For <span class="muted">(tick any; none means everyone, shown under All)</span></legend>
              ${Object.entries({ households: "Households", individuals: "Individuals", corporates: "Corporates" }).map(([k, l]) => `<label class="check-label"><input type="checkbox" name="event_audiences" value="${k}" ${(p.event_audiences || []).includes(k) ? "checked" : ""}> ${l}</label>`).join("")}
            </fieldset>
            <label class="check-label"><input type="checkbox" name="members_only" ${p.members_only ? "checked" : ""}> Members only</label>
            <label>Extra line <span class="muted small">(time, price or what to bring)</span><input name="event_note" maxlength="400" value="${esc(p.event_note)}" placeholder="e.g. 6.30pm to 8pm. Free for members; £15 for a guest."></label>
            <label>Button wording<input name="event_link_label" maxlength="60" value="${esc(p.event_link_label)}" placeholder="Reserve a place"></label>
            <label>Outside booking link <span class="muted small">(only if places are booked elsewhere, e.g. a ticketing site; leave empty and members reserve on LAVE)</span><input name="event_link" maxlength="400" value="${esc(p.event_link)}" placeholder="https://"></label>
            <p class="small muted">Published events appear on <a href="/memberships/access/upcoming-events/" target="_blank">LAVE Experiences</a> until they end, and each has its own page.</p>
          </section>
          <section class="panel stack" id="event-page" ${p.kind === "event" ? "" : "hidden"}>
            <h2>Event page</h2>
            <p class="small muted">All optional: anything left empty doesn't show.</p>
            <label>Price <span class="muted small">(as it should read)</span><input name="event_price" maxlength="160" value="${esc(p.event_price)}" placeholder="Included with your membership"></label>
            <div class="form-grid">
              <label>Places <span class="muted small">(0: no limit)</span><input type="number" min="0" name="event_capacity" value="${p.event_capacity || 0}"></label>
              <label>Places each member may reserve<input type="number" min="1" max="10" name="event_places_each" value="${p.event_places_each || 1}"></label>
            </div>
            <label>Full address<input name="event_address" maxlength="300" value="${esc(p.event_address)}" placeholder="438 Streatham High Road, London SW16 3PX"></label>
            <label class="check-label"><input type="checkbox" name="event_address_private" ${p.event_address_private ? "checked" : ""}> Show the address only to confirmed guests</label>
            <label>Timings <span class="muted small">(one a line)</span><textarea name="event_timings" rows="3" placeholder="6.30pm  Arrival and drinks">${esc(p.event_timings)}</textarea></label>
            <label>What's included <span class="muted small">(one a line)</span><textarea name="event_included" rows="3">${esc(p.event_included)}</textarea></label>
            <label>What to bring or wear <span class="muted small">(one a line)</span><textarea name="event_bring" rows="2">${esc(p.event_bring)}</textarea></label>
            <label>Good to know <span class="muted small">(accessibility, children, guests: one a line)</span><textarea name="event_good_to_know" rows="3">${esc(p.event_good_to_know)}</textarea></label>
            <label>A line to quote <span class="muted small">(shown large, mid-page)</span><input name="event_quote" maxlength="300" value="${esc(p.event_quote)}"></label>
            <label>Second photo<input name="event_second_image" maxlength="400" value="${esc(p.event_second_image)}" placeholder="Paste a link from the image library"></label>
            <label>Host's name<input name="event_host_name" maxlength="120" value="${esc(p.event_host_name)}"></label>
            <label>About the host<textarea name="event_host_bio" rows="2" maxlength="400">${esc(p.event_host_bio)}</textarea></label>
            <label>Host's photo<input name="event_host_image" maxlength="400" value="${esc(p.event_host_image)}" placeholder="Paste a link from the image library"></label>
          </section>
          ${!isNew && p.kind === "event" ? `<section class="panel" id="guests"><h2>Guest list</h2><p class="loading">Loading…</p></section>` : ""}
          <section class="panel" id="press-fields" ${p.kind === "press" ? "" : "hidden"}>
            <h2>Press</h2>
            <label>Publication<input name="outlet" value="${esc(p.outlet)}"></label>
            <label>Link to the article<input name="external_url" value="${esc(p.external_url)}" placeholder="https://"></label>
          </section>
          ${!isNew && me.role === "admin" ? `<div id="del"><button class="btn danger sm" type="button" data-delete>Delete post</button></div>` : ""}
        </div>
      </form>`;
    const f = c.querySelector("#post");
    const payload = () => ({
      title: f.title.value, kind: f.kind.value, excerpt: f.excerpt.value, body: f.body.value, cover_image: f.cover_image.value,
      author: f.author.value || "LAVE", slug: f.slug?.value || null, event_starts_at: f.event_starts_at.value || null,
      event_location: f.event_location.value, event_theme: f.event_theme.value, members_only: f.members_only.checked,
      event_ends_at: f.event_ends_at.value || null, event_note: f.event_note.value, event_link: f.event_link.value,
      event_link_label: f.event_link_label.value,
      event_audiences: [...f.querySelectorAll('[name="event_audiences"]:checked')].map((x) => x.value),
      event_price: f.event_price.value, event_capacity: Number(f.event_capacity.value || 0), event_places_each: Number(f.event_places_each.value || 1),
      event_address: f.event_address.value, event_address_private: f.event_address_private.checked, event_timings: f.event_timings.value,
      event_included: f.event_included.value, event_bring: f.event_bring.value, event_good_to_know: f.event_good_to_know.value,
      event_quote: f.event_quote.value, event_second_image: f.event_second_image.value, event_host_name: f.event_host_name.value,
      event_host_bio: f.event_host_bio.value, event_host_image: f.event_host_image.value,
      outlet: f.outlet.value, external_url: f.external_url.value,
    });
    const save = async () => {
      const saved = isNew ? await api("POST", "/api/staff/posts", payload()) : await api("PATCH", "/api/staff/posts/" + id, payload());
      return saved;
    };
    // Unsaved changes: a bar stays at the bottom of the screen until they're saved, Cmd/Ctrl+S saves,
    // and leaving the page asks first. A published post stays published when saved; the live page updates.
    const live = p.status === "published";
    const bar = document.createElement("div");
    bar.className = "savebar";
    bar.hidden = true;
    bar.innerHTML = `<span>${live ? "Unsaved changes. Saving updates the live page." : "Unsaved changes."}</span>
      <div class="row"><button type="button" class="btn ghost" data-discard>Discard</button>
      <button type="button" class="btn primary" data-save>${live ? "Save changes" : "Save draft"}</button></div>`;
    c.appendChild(bar);
    let snapshot = JSON.stringify(payload());
    const isDirty = () => JSON.stringify(payload()) !== snapshot;
    const refresh = () => { bar.hidden = !isDirty(); };
    f.addEventListener("input", refresh);
    f.addEventListener("change", refresh);
    bar.querySelector("[data-save]").addEventListener("click", () => f.requestSubmit());
    bar.querySelector("[data-discard]").addEventListener("click", () => {
      if (!confirm("Discard your unsaved changes?")) return;
      snapshot = JSON.stringify(payload());
      route();
    });
    unsaved = isDirty;
    saveShortcut = () => f.requestSubmit();
    f.kind.addEventListener("change", () => {
      c.querySelector("#event-fields").hidden = f.kind.value !== "event";
      c.querySelector("#event-page").hidden = f.kind.value !== "event";
      c.querySelector("#press-fields").hidden = f.kind.value !== "press";
    });
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const s2 = await save();
        snapshot = JSON.stringify(payload());
        toast(live ? "Saved. The live page is updated." : "Saved");
        if (isNew) location.hash = "#/journal/" + s2.id; else route();
      }
      catch (ex) { toast(ex.message, true); }
    });
    c.querySelector("[data-pub]")?.addEventListener("click", async (e) => {
      try {
        const s2 = await save();
        snapshot = JSON.stringify(payload());
        await api("POST", `/api/staff/posts/${s2.id}/publish`, { publish: e.target.dataset.pub === "1", published_at: f.publish_at?.value || null });
        toast(e.target.dataset.pub === "1" ? "Published" : "Moved back to drafts");
        location.hash = "#/journal/" + s2.id; route();
      } catch (ex) { toast(ex.message, true); }
    });
    c.querySelector("#upload").addEventListener("change", async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      const fd = new FormData(); fd.append("file", file);
      const res = await fetch("/api/staff/uploads", { method: "POST", body: fd, credentials: "same-origin" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) return toast(data.detail || "Upload failed.", true);
      f.cover_image.value = data.url; refresh(); toast("Image uploaded. Save to keep it.");
    });
    const preview = c.querySelector("#preview");
    c.querySelector("#toggle-preview").addEventListener("click", async (e) => {
      const show = preview.hidden;
      if (show) preview.innerHTML = (await api("POST", "/api/staff/markdown", { text: f.body.value })).html || "<p class='muted'>Nothing written yet.</p>";
      preview.hidden = !show; c.querySelector("#body").hidden = show;
      e.target.textContent = show ? "Edit" : "Preview";
    });
    // Guest list: who's coming, the waiting list in order, and cancelling a place (the guest is emailed).
    const loadGuests = async () => {
      const box = c.querySelector("#guests");
      if (!box) return;
      const g = await api("GET", `/api/staff/posts/${id}/reservations`);
      const active = g.reservations.filter((r) => r.status !== "cancelled");
      const label = { confirmed: "Going", waitlist: "Waiting list", cancelled: "Cancelled" };
      box.innerHTML = `<div class="row between"><h2>Guest list</h2>${active.length ? `<button class="btn sm ghost" type="button" id="guests-csv">Download CSV</button>` : ""}</div>
        <p class="small">${g.taken} place${g.taken === 1 ? "" : "s"} reserved${g.capacity ? ` of ${g.capacity}` : ""}${g.left === 0 ? " · full" : ""}${active.some((r) => r.status === "waitlist") ? ` · ${active.filter((r) => r.status === "waitlist").length} waiting` : ""}${g.started ? ` · ${g.attended} attended` : ""}</p>
        ${g.started ? "" : `<p class="small muted">Mark who came, and add guests who came without reserving, from the day of the event. It shows on each guest's profile.</p>`}
        ${g.reservations.length ? `<div class="table-wrap"><table><thead><tr><th>Guest</th><th class="num">Places</th><th>Status</th>${g.started ? "<th>Attended</th>" : ""}<th></th></tr></thead><tbody>
          ${g.reservations.map((r) => `<tr><td><a href="#/clients/${r.client_id}">${esc(r.name)}</a><br><span class="small muted">${esc(r.email)}${r.phone ? " · " + esc(r.phone) : ""}</span>${r.note ? `<br><span class="small">${esc(r.note)}</span>` : ""}</td>
            <td class="num">${r.places}</td><td>${r.walk_in && r.status === "confirmed" ? '<span class="pill ok">Walk-in</span>' : r.status === "confirmed" ? '<span class="pill ok">Going</span>' : r.status === "waitlist" ? '<span class="pill warn">Waiting list</span>' : '<span class="pill">Cancelled</span>'}<br><span class="small muted">${D.format(parse(r.reserved_at))}</span></td>
            ${g.started ? `<td>${r.status === "cancelled" ? "" : `<div class="row" style="gap:6px;flex-wrap:nowrap">
              <button type="button" class="btn sm ${r.attended === true ? "primary" : "ghost"}" data-attend="${r.id}" data-val="${r.attended === true ? "" : "1"}" aria-pressed="${r.attended === true}">Came</button>
              <button type="button" class="btn sm ${r.attended === false ? "danger" : "ghost"}" data-attend="${r.id}" data-val="${r.attended === false ? "" : "0"}" aria-pressed="${r.attended === false}">Didn't come</button></div>`}</td>` : ""}
            <td>${r.status !== "cancelled" ? `<button class="link small danger-text" type="button" data-cancel-res="${r.id}">Cancel</button>` : ""}</td></tr>`).join("")}</tbody></table></div>`
          : `<p class="muted small">No reservations yet.${p.event_link ? " Places for this event are booked through its outside link." : ""}</p>`}
        ${g.started ? `<div class="walkin">
          <button class="btn sm ghost" type="button" id="wi-open">Add a guest who came</button>
          <div id="wi" hidden>
            <h3>Add a guest who came</h3>
            <p class="small muted">For someone who came without reserving. They're added as attended and nobody is emailed.</p>
            <label>Find a client<input type="search" data-wi="q" placeholder="Name, email or phone" autocomplete="off"></label>
            <div id="wi-results" class="stack"></div>
            <p class="small muted">Not a client yet? Enter their details.</p>
            <div class="form-grid">
              <label>First name<input data-wi="first_name" maxlength="120" autocomplete="off"></label>
              <label>Last name<input data-wi="last_name" maxlength="120" autocomplete="off"></label>
              <label>Email<input type="email" data-wi="email" maxlength="255" autocomplete="off"></label>
              <label>Phone <span class="muted small">(optional)</span><input data-wi="phone" maxlength="40" autocomplete="off"></label>
              <label>Places<input type="number" data-wi="places" min="1" max="20" value="1"></label>
            </div>
            <div class="row"><button class="btn sm primary" type="button" id="wi-add">Add new guest</button><button class="btn sm ghost" type="button" id="wi-close">Close</button></div>
          </div></div>` : ""}`;
      box.querySelector("#guests-csv")?.addEventListener("click", () => {
        const cell = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const came = (r) => (r.attended === true ? "Yes" : r.attended === false ? "No" : "");
        const csv = [["Name", "Email", "Phone", "Places", "Status", "Attended", "Note", "Reserved"], ...active.map((r) => [r.name, r.email, r.phone, r.places, r.walk_in ? "Walk-in" : label[r.status], came(r), r.note, r.reserved_at])]
          .map((row) => row.map(cell).join(",")).join("\n");
        const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: `guest-list-${p.slug}.csv` });
        a.click();
      });
      // Walk-ins: pick an existing client from a search, or enter a new guest (email needed to create their profile).
      const wi = box.querySelector("#wi");
      if (wi) {
        const field = (k) => wi.querySelector(`[data-wi="${k}"]`);
        const places = () => Math.min(20, Math.max(1, Number(field("places").value) || 1));
        const add = async (body) => {
          try { const r = await api("POST", `/api/staff/posts/${id}/walk-ins`, { ...body, places: places() }); toast(`${r.name} added as a walk-in`); loadGuests(); }
          catch (ex) { toast(ex.message, true); }
        };
        box.querySelector("#wi-open").addEventListener("click", (e) => { wi.hidden = false; e.target.hidden = true; field("q").focus(); });
        box.querySelector("#wi-close").addEventListener("click", () => { wi.hidden = true; box.querySelector("#wi-open").hidden = false; });
        // These fields sit inside the post form: Enter must not submit it.
        wi.querySelectorAll("input").forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); }));
        const onList = new Set(active.map((r) => r.client_id));
        let timer, seq = 0;
        field("q").addEventListener("input", () => {
          clearTimeout(timer);
          const q = field("q").value.trim(), out = box.querySelector("#wi-results");
          if (q.length < 2) { out.innerHTML = ""; return; }
          timer = setTimeout(async () => {
            const mine = ++seq;
            try {
              const rows = (await api("GET", `/api/staff/clients?q=${encodeURIComponent(q)}`)).slice(0, 6);
              if (mine !== seq) return;
              out.innerHTML = rows.length ? rows.map((cl) => `<div class="row between wi-hit"><span>${esc(cl.full_name)}<br><span class="small muted">${esc(cl.email)}${cl.phone ? " · " + esc(cl.phone) : ""}</span></span>
                ${onList.has(cl.id) ? '<span class="small muted">On the guest list</span>' : `<button class="btn sm" type="button" data-wi-client="${cl.id}">Add</button>`}</div>`).join("")
                : `<p class="small muted">No client matches "${esc(q)}".</p>`;
              out.querySelectorAll("[data-wi-client]").forEach((b) => b.addEventListener("click", () => add({ client_id: Number(b.dataset.wiClient) })));
            } catch (ex) { out.innerHTML = `<p class="small err-text">${esc(ex.message)}</p>`; }
          }, 250);
        });
        box.querySelector("#wi-add").addEventListener("click", () => {
          const email = field("email").value.trim();
          if (!email || !field("email").checkValidity()) { toast("Enter the guest's email to add them.", true); field("email").focus(); return; }
          add({ email, first_name: field("first_name").value.trim(), last_name: field("last_name").value.trim(), phone: field("phone").value.trim() });
        });
      }
      // Came / Didn't come: clicking the selected one again clears it.
      box.querySelectorAll("[data-attend]").forEach((b) => b.addEventListener("click", async () => {
        const val = b.dataset.val === "" ? null : b.dataset.val === "1";
        try { await api("POST", `/api/staff/reservations/${b.dataset.attend}/attendance`, { attended: val }); loadGuests(); }
        catch (ex) { toast(ex.message, true); }
      }));
      box.querySelectorAll("[data-cancel-res]").forEach((b) => b.addEventListener("click", () => {
        const cellEl = b.closest("td");
        cellEl.innerHTML = `<span class="small">Cancel this place? The guest is emailed.</span><br><button class="btn danger sm" type="button" data-yes>Cancel place</button> <button class="btn ghost sm" type="button" data-no>Keep</button>`;
        cellEl.querySelector("[data-no]").addEventListener("click", () => loadGuests());
        cellEl.querySelector("[data-yes]").addEventListener("click", async () => {
          try { const r = await api("POST", `/api/staff/reservations/${b.dataset.cancelRes}/cancel`); toast(r.moved_up.length ? `Cancelled. ${r.moved_up.join(", ")} moved up from the waiting list.` : "Cancelled"); loadGuests(); }
          catch (ex) { toast(ex.message, true); }
        });
      }));
    };
    loadGuests().catch((ex) => { const box = c.querySelector("#guests"); if (box) box.innerHTML = `<h2>Guest list</h2><p class="small err-text">${esc(ex.message)}</p>`; });
    c.querySelector("[data-delete]")?.addEventListener("click", () => {
      const box = c.querySelector("#del");
      box.innerHTML = `<span class="small">Delete this post permanently?</span> <button class="btn danger sm" type="button" data-yes>Delete</button> <button class="btn ghost sm" type="button" data-no>Keep</button>`;
      box.querySelector("[data-no]").addEventListener("click", () => route());
      box.querySelector("[data-yes]").addEventListener("click", async () => { await api("DELETE", "/api/staff/posts/" + id); toast("Deleted"); location.hash = "#/journal"; });
    });
  }

  /* Website: content editor, image library, services and products */

  const VIEW_ON_SITE = { "page.resell": "/atelier/rehome/resell/", "home": "/", "page.atelier": "/atelier/", "page.apothecary": "/apothecary/", "page.membership": "/memberships/",
    "page.laveworld": "/laveworld/", "menus": "/atelier/", "plans": "/memberships/", "footer": "/" };
  const fieldName = (k) => k.replace(/_pence$/, "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  const isImageKey = (k) => /(^|_)(image|hero)$/.test(k);
  const isLongText = (k, v) => /(^|_)(text|lead|summary|tagline)$/.test(k) || (typeof v === "string" && v.length > 90);
  const itemName = (v, i) => (v && typeof v === "object" && (v.title || v.label || v.name || v.heading || v.group || v.text)) || `Item ${i + 1}`;
  const getAt = (obj, path) => path.reduce((o, k) => o[k], obj);
  const blankLike = (v) => Array.isArray(v) ? [] : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, blankLike(x)]))
    : typeof v === "number" ? 0 : typeof v === "boolean" ? false : "";

  async function pickImage() {
    // Image library picker: resolves to a URL, or null if closed.
    return new Promise(async (resolve) => {
      const lib = await api("GET", "/api/staff/media");
      const box = document.createElement("div");
      box.className = "modal";
      box.innerHTML = `<div class="modal-card" role="dialog" aria-modal="true" aria-label="Choose an image">
        <div class="row between"><h2>Choose an image</h2><button class="btn ghost sm" data-close>Close</button></div>
        <div class="row"><input type="file" accept="image/jpeg,image/png,image/webp,image/avif" data-upload><span class="small muted">Or upload a new one.</span></div>
        <div class="media-grid">${lib.items.map((m) => `<button class="media-tile" data-url="${esc(m.url)}" title="${esc(m.filename)}"><img src="${esc(m.url)}" alt="${esc(m.alt)}" loading="lazy"></button>`).join("") || '<p class="muted">The library is empty. Upload an image, or copy the website\'s images from Website → Images.</p>'}</div>
      </div>`;
      document.body.appendChild(box);
      const done = (v) => { box.remove(); resolve(v); };
      box.querySelector("[data-close]").addEventListener("click", () => done(null));
      box.addEventListener("click", (e) => { if (e.target === box) done(null); });
      box.querySelectorAll("[data-url]").forEach((b) => b.addEventListener("click", () => done(b.dataset.url)));
      box.querySelector("[data-upload]").addEventListener("change", async (e) => {
        const fd = new FormData(); fd.append("file", e.target.files[0]);
        const res = await fetch("/api/staff/uploads", { method: "POST", body: fd, credentials: "same-origin" });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) return toast(data.detail || "Upload failed.", true);
        done(data.url);
      });
    });
  }

  async function viewWebsite(params) {
    const tab = params.get("tab") || "pages";
    const c = shell("website", "Website");
    c.innerHTML = `<div class="row">${[["pages", "Pages & menus"], ["products", "Apothecary products"], ["resell", "Resell"], ["images", "Images"]]
      .map(([k, l]) => `<a class="btn ${k === tab ? "primary" : ""}" href="#/website?tab=${k}">${l}</a>`).join("")}</div>
      ${me.role !== "admin" ? '<p class="notice">You can look around; only admins can save changes to the website.</p>' : ""}
      <div id="pane"><p class="loading">Loading…</p></div>`;
    const pane = c.querySelector("#pane");

    if (tab === "pages") {
      const docs = await api("GET", "/api/staff/content");
      pane.innerHTML = `<div class="table-wrap"><table><thead><tr><th>What</th><th>About</th><th>Status</th></tr></thead><tbody>
        ${docs.map((d) => `<tr class="click" data-href="#/website/content/${d.key}"><td><strong>${esc(d.title)}</strong></td><td class="small">${esc(d.help)}</td>
          <td class="small">${d.customised ? `Edited ${DT.format(parse(d.updated_at))}${d.updated_by ? " by " + esc(d.updated_by) : ""}` : '<span class="muted">Original</span>'}</td></tr>`).join("")}
        </tbody></table></div>`;
      pane.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
    }

    if (tab === "images") {
      const lib = await api("GET", "/api/staff/media");
      const st = lib.import;
      pane.innerHTML = `
        <section class="panel">
          <div class="row between"><h2>Image library (${lib.items.length})</h2><label class="btn sm">Upload image<input type="file" accept="image/jpeg,image/png,image/webp,image/avif" hidden data-upload></label></div>
          ${lib.still_on_wordpress || st.running ? `<div class="notice">
            ${st.running ? `Copying images from lavelondon.com: ${st.done} of ${st.total}…` :
              `<strong>${lib.still_on_wordpress} images</strong> on the site still load from lavelondon.com. Copy them into the library so nothing breaks when WordPress is switched off.
               ${me.role === "admin" ? `<div style="margin-top:10px"><button class="btn primary sm" data-import>Copy images now</button></div>` : ""}`}
          </div>` : `<p class="small ok">Every image on the site is in the library.</p>`}
          ${st.failed?.length ? `<details><summary class="small">${st.failed.length} images couldn't be copied</summary><ul class="small">${st.failed.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></details>` : ""}
          <div class="media-grid">${lib.items.map((m) => `<figure class="media-card">
            <img src="${esc(m.url)}" alt="${esc(m.alt)}" loading="lazy">
            <figcaption><span class="small" title="${esc(m.filename)}">${esc(m.filename || m.url)}</span>
              <input data-alt="${m.id}" value="${esc(m.alt)}" placeholder="Describe the image (for screen readers)">
              <button class="link small" data-copy="${esc(m.url)}">Copy address</button></figcaption></figure>`).join("") || '<p class="empty">No images yet.</p>'}</div>
        </section>`;
      pane.querySelector("[data-upload]")?.addEventListener("change", async (e) => {
        const fd = new FormData(); fd.append("file", e.target.files[0]);
        const res = await fetch("/api/staff/uploads", { method: "POST", body: fd, credentials: "same-origin" });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) return toast(data.detail || "Upload failed.", true);
        toast("Uploaded"); route();
      });
      pane.querySelector("[data-import]")?.addEventListener("click", act(() => api("POST", "/api/staff/media/import-wordpress"), "Copying started"));
      pane.querySelectorAll("[data-alt]").forEach((i) => i.addEventListener("change", act(() => api("PATCH", `/api/staff/media/${i.dataset.alt}`, { alt: i.value }), "Saved")));
      pane.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(location.origin + b.dataset.copy); toast("Address copied"); } catch (_) { toast(b.dataset.copy); }
      }));
      if (st.running) setTimeout(() => { if (location.hash.startsWith("#/website?tab=images")) route(); }, 2000);
    }

    if (tab === "services") {
      const rows = await api("GET", "/api/staff/services");
      pane.innerHTML = `<div class="row between"><p class="muted small">Services marked "On website" appear on the Atelier pages. Staff use the whole list when itemising orders.</p>
        ${me.role === "admin" ? `<a class="btn primary" href="#/website/services/new">New service</a>` : ""}</div>
        <div class="table-wrap"><table><thead><tr><th></th><th>Service</th><th>Shown under</th><th class="num">Price</th><th>Website</th><th>Check</th></tr></thead><tbody>
        ${rows.map((x) => `<tr class="click" data-href="#/website/services/${x.id}"><td style="width:56px">${x.image ? `<img class="thumb" src="${esc(x.image.startsWith("http") || x.image.startsWith("/") ? x.image : "https://lavelondon.com/wp-content/uploads/" + x.image)}" alt="">` : ""}</td>
          <td><strong>${esc(x.name.split(" – ")[0])}</strong>${x.active ? "" : ' <span class="pill">Archived</span>'}</td><td class="small">${esc(x.collections.join(", ") || "–")}</td>
          <td class="num">${money(x.price_pence)}</td><td>${x.show_online ? '<span class="pill ok">On website</span>' : '<span class="pill">Price list only</span>'}</td>
          <td class="small">${x.review_note ? `<span class="pill warn">To check</span>` : ""}</td></tr>`).join("")}</tbody></table></div>`;
      pane.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
    }

    if (tab === "products") {
      const rows = await api("GET", "/api/staff/shop/products");
      pane.innerHTML = `<div class="row between"><p class="muted small">Prices and stock for each size and scent are also under Shop → Products & stock.</p>
        ${me.role === "admin" ? `<a class="btn primary" href="#/website/products/new">New product</a>` : ""}</div>
        <div class="table-wrap"><table><thead><tr><th>Product</th><th>Menu</th><th class="num">Options</th><th>Status</th></tr></thead><tbody>
        ${rows.map((p) => `<tr class="click" data-href="#/website/products/${p.id}"><td><strong>${esc(p.name)}</strong></td><td class="small">${esc(p.menu)}</td>
          <td class="num">${p.variants.length}</td><td>${p.active ? '<span class="pill ok">Shown</span>' : '<span class="pill">Hidden</span>'}</td></tr>`).join("")}</tbody></table></div>`;
      pane.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
    }

    if (tab === "resell") {
      const r = await api("GET", "/api/staff/resell");
      const cat = Object.fromEntries(r.categories), cond = Object.fromEntries(r.conditions);
      const state = { available: "ok", reserved: "warn", sold: "" };
      pane.innerHTML = `<div class="row between"><p class="muted small">Pieces on the <a href="/atelier/rehome/resell/" target="_blank">Resell page</a>. The banner, category photos and service strip are under <a href="#/website/content/page.resell">Pages &amp; menus → Resell page</a>.</p>
        ${me.role === "admin" ? `<a class="btn primary" href="#/website/resell/new">New piece</a>` : ""}</div>
        ${r.pieces.length ? `<div class="table-wrap"><table><thead><tr><th></th><th>Piece</th><th>Category</th><th>Condition</th><th class="num">Price</th><th>Status</th><th>Online</th></tr></thead><tbody>
        ${r.pieces.map((p) => `<tr class="click" data-href="#/website/resell/${p.id}">
          <td>${p.images[0] ? `<img src="${esc(p.images[0])}" alt="" style="width:44px;height:56px;object-fit:cover;background:#f2f2f2">` : ""}</td>
          <td><strong>${esc(p.title)}</strong><br><span class="small muted">${esc([p.designer, p.detail].filter(Boolean).join(" · "))}</span></td>
          <td class="small">${esc(cat[p.category] || p.category)}</td><td class="small">${esc(cond[p.condition] || p.condition)}</td>
          <td class="num">${money(p.price_pence)}</td><td><span class="pill ${state[p.status]}">${esc(p.status)}</span></td>
          <td>${p.show_online ? "Shown" : '<span class="muted">Hidden</span>'}</td></tr>`).join("")}</tbody></table></div>`
          : `<p class="empty">No pieces yet. Add the first, with its photos, and it appears on the Resell page.</p>`}`;
      pane.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => { location.hash = tr.dataset.href; }));
    }
  }

  /* One Resell piece: details, photos (first one leads; the second shows on hover), price and status. */
  async function viewResellEdit(id) {
    const isNew = id === "new";
    const c = shell("website", isNew ? "New piece" : "Edit piece");
    const r = await api("GET", "/api/staff/resell");
    const p = isNew ? { title: "", designer: "", detail: "", category: "bags", condition: "nearly_new", price_pence: 0, images: [],
      description: "", condition_notes: "", status: "available", show_online: true, sort: 0 } : r.pieces.find((x) => String(x.id) === String(id));
    if (!p) { c.innerHTML = `<p class="error">Piece not found.</p>`; return; }
    const isAdmin = me.role === "admin", dis = isAdmin ? "" : "disabled";
    const opts = (list, v) => list.map(([k, l]) => `<option value="${k}" ${k === v ? "selected" : ""}>${esc(l)}</option>`).join("");
    const draw = () => {
      c.innerHTML = `<form id="piece" class="cols-3">
          <div class="stack panel">
            <label>Name<input name="title" value="${esc(p.title)}" required placeholder="Quilted Shoulder Bag" ${dis}></label>
            <div class="form-grid"><label>Designer<input name="designer" value="${esc(p.designer)}" placeholder="Leave blank if unknown" ${dis}></label>
              <label>Material and colour<input name="detail" value="${esc(p.detail)}" placeholder="Black lambskin, gold hardware" ${dis}></label></div>
            <div class="form-grid">
              <label>Category<select name="category" ${dis}>${opts(r.categories, p.category)}</select></label>
              <label>Condition<select name="condition" ${dis}>${opts(r.conditions, p.condition)}</select></label>
              <label>Price (£)<input name="price" value="${(p.price_pence / 100).toFixed(2)}" ${dis}></label>
              <label>Status<select name="status" ${dis}>${opts(r.statuses.map((s) => [s, s[0].toUpperCase() + s.slice(1)]), p.status)}</select></label>
              <label>Order (lower first)<input name="sort" type="number" value="${p.sort}" ${dis}></label>
            </div>
            <label>About this piece<textarea name="description" rows="5" placeholder="Its story, size, what comes with it" ${dis}>${esc(p.description)}</textarea></label>
            <label>Condition notes<textarea name="condition_notes" rows="3" placeholder="Light wear to the corners; cleaned and conditioned by LAVE" ${dis}>${esc(p.condition_notes)}</textarea></label>
            <label class="check-label"><input type="checkbox" name="show_online" ${p.show_online ? "checked" : ""} ${dis}> Show on the Resell page</label>
          </div>
          <div class="stack panel"><h2>Photos</h2>
            <p class="small muted">The first photo leads; the second appears when someone hovers. Portrait photos on a plain light background suit the page best.</p>
            <div class="stack">${p.images.map((u, i) => `<div class="row" style="align-items:center;gap:10px">
              <img src="${esc(u)}" alt="" style="width:64px;height:80px;object-fit:cover;background:#f2f2f2">
              ${isAdmin ? `<button type="button" class="btn sm ghost" data-up="${i}" ${i ? "" : "disabled"} aria-label="Move up">↑</button>
              <button type="button" class="btn sm ghost" data-del="${i}">Remove</button>` : ""}</div>`).join("") || '<p class="small muted">No photos yet.</p>'}</div>
            ${isAdmin ? `<button type="button" class="btn sm" data-add>Add a photo</button>` : ""}
            ${!isNew ? `<a class="small" href="${esc(p.url)}" target="_blank">View on site</a>` : ""}
          </div>
        </form>
        ${isAdmin ? `<div class="row"><button class="btn primary" data-save>${isNew ? "Add piece" : "Save piece"}</button><a class="btn ghost" href="#/website?tab=resell">Back</a>
          ${!isNew ? `<span id="del-box"><button class="btn danger" data-delete>Delete</button></span>` : ""}</div>` : ""}`;
      const f = c.querySelector("#piece");
      const read = () => { Object.assign(p, { title: f.title.value, designer: f.designer.value, detail: f.detail.value, category: f.category.value,
        condition: f.condition.value, price_pence: toPence(f.price.value) || 0, status: f.status.value, sort: Number(f.sort.value) || 0,
        description: f.description.value, condition_notes: f.condition_notes.value, show_online: f.show_online.checked }); };
      c.querySelector("[data-add]")?.addEventListener("click", async () => { read(); const u = await pickImage(); if (u) { p.images.push(u); draw(); } });
      c.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", () => { read(); p.images.splice(Number(b.dataset.del), 1); draw(); }));
      c.querySelectorAll("[data-up]").forEach((b) => b.addEventListener("click", () => {
        read(); const i = Number(b.dataset.up); [p.images[i - 1], p.images[i]] = [p.images[i], p.images[i - 1]]; draw(); }));
      c.querySelector("[data-save]")?.addEventListener("click", async () => {
        read();
        const body = { ...p }; delete body.id; delete body.slug; delete body.url;
        try {
          if (isNew) { const made = await api("POST", "/api/staff/resell", body); toast("Piece added"); location.hash = "#/website/resell/" + made.id; }
          else { Object.assign(p, await api("PATCH", `/api/staff/resell/${id}`, body)); toast("Saved"); draw(); }
        } catch (ex) { toast(ex.message, true); }
      });
      c.querySelector("[data-delete]")?.addEventListener("click", () => {
        const box = c.querySelector("#del-box");
        box.innerHTML = `<span class="small">Delete this piece for good?</span> <button class="btn danger sm" data-yes>Delete</button> <button class="btn ghost sm" data-no>Keep</button>`;
        box.querySelector("[data-no]").addEventListener("click", draw);
        box.querySelector("[data-yes]").addEventListener("click", async () => {
          try { await api("DELETE", `/api/staff/resell/${id}`); toast("Piece deleted"); location.hash = "#/website?tab=resell"; } catch (ex) { toast(ex.message, true); }
        });
      });
    };
    draw();
  }

  async function viewContent(key) {
    const c = shell("website", "Website");
    const d = await api("GET", "/api/staff/content/" + key);
    document.querySelector(".top h1").textContent = d.title;
    const doc = JSON.parse(JSON.stringify(d.value));
    const locked = new Set(d.locked), readonly = new Set(d.readonly);
    const canSave = me.role === "admin";

    const field = (value, path, key, parent = "") => {
      const p = esc(JSON.stringify(path));
      if (Array.isArray(value)) {
        const lockedList = locked.has(key);
        const simple = value.every((v) => typeof v !== "object");
        return `<fieldset class="ed-list"><legend>${esc(fieldName(key))}</legend>
          ${value.map((v, i) => `<div class="ed-item">${simple
            ? `<div class="ed-row">${field(v, [...path, i], key + "_item")}</div>`
            : `<details ${value.length <= 3 ? "open" : ""}><summary>${esc(String(itemName(v, i)).slice(0, 60))}</summary>${field(v, [...path, i], key)}</details>`}
            ${lockedList ? "" : `<div class="ed-tools"><button type="button" class="link small" data-move="-1" data-path="${p}" data-i="${i}" ${i === 0 ? "disabled" : ""}>Up</button>
              <button type="button" class="link small" data-move="1" data-path="${p}" data-i="${i}" ${i === value.length - 1 ? "disabled" : ""}>Down</button>
              <button type="button" class="link small danger-text" data-remove data-path="${p}" data-i="${i}">Remove</button></div>`}</div>`).join("")}
          ${lockedList ? "" : `<button type="button" class="btn sm ghost" data-add data-path="${p}">Add ${esc(fieldName(key).replace(/s$/, "").toLowerCase())}</button>`}
        </fieldset>`;
      }
      if (value && typeof value === "object") {
        return `<div class="ed-group">${Object.entries(value).map(([k, v]) => field(v, [...path, k], k, key)).join("")}</div>`;
      }
      const ro = readonly.has(key) || readonly.has(parent + "." + key) ? "disabled" : "";
      const label = key.endsWith("_item") ? "" : `<span>${esc(fieldName(key))}${key.endsWith("_pence") ? " (£)" : ""}</span>`;
      if (typeof value === "boolean") return `<label class="check-label"><input type="checkbox" data-field="${p}" ${value ? "checked" : ""} ${ro}> ${esc(fieldName(key))}</label>`;
      if (key.endsWith("_pence")) return `<label>${label}<input data-field="${p}" data-money value="${(value / 100).toFixed(2)}" ${ro}></label>`;
      if (typeof value === "number") return `<label>${label}<input type="number" data-field="${p}" data-number value="${value}" ${ro}></label>`;
      if (isImageKey(key)) return `<div class="ed-image"><label>${label}<input data-field="${p}" value="${esc(value)}" ${ro}></label>
        ${value ? `<img src="${esc(value)}" alt="">` : ""}<button type="button" class="btn sm" data-pick="${p}">Choose image</button></div>`;
      if (isLongText(key, value)) return `<label>${label}<textarea data-field="${p}" rows="${Math.min(6, Math.max(2, Math.ceil(value.length / 90)))}" ${ro}>${esc(value)}</textarea></label>`;
      return `<label>${label}<input data-field="${p}" value="${esc(value)}" ${ro}></label>`;
    };

    const draw = () => {
      c.innerHTML = `
        <div class="row between"><p class="muted">${esc(d.help)}</p>
          <div class="row"><a class="btn ghost" href="${VIEW_ON_SITE[key] || "/"}" target="_blank">View on site</a>
          ${canSave ? `${d.customised ? `<span id="reset-box"><button class="btn ghost" data-reset>Reset to original</button></span>` : ""}<button class="btn primary" data-save>Save changes</button>` : ""}</div></div>
        <form class="editor stack" id="editor">${field(doc, [], key)}</form>
        ${canSave ? `<div class="row"><button class="btn primary" data-save>Save changes</button><span class="small muted">Changes go live as soon as you save.</span></div>` : ""}`;
      const form = c.querySelector("#editor");
      form.addEventListener("input", (e) => {
        const el = e.target.closest("[data-field]");
        if (!el) return;
        const path = JSON.parse(el.dataset.field), last = path.pop(), parent = getAt(doc, path);
        parent[last] = el.type === "checkbox" ? el.checked : el.dataset.money !== undefined ? Math.round(parseFloat(el.value || "0") * 100) || 0
          : el.dataset.number !== undefined ? parseInt(el.value || "0", 10) || 0 : el.value;
      });
      form.querySelectorAll("[data-add]").forEach((b) => b.addEventListener("click", () => {
        const list = getAt(doc, JSON.parse(b.dataset.path));
        list.push(list.length ? blankLike(list[list.length - 1]) : "");
        draw();
      }));
      form.querySelectorAll("[data-remove]").forEach((b) => b.addEventListener("click", () => {
        getAt(doc, JSON.parse(b.dataset.path)).splice(Number(b.dataset.i), 1); draw();
      }));
      form.querySelectorAll("[data-move]").forEach((b) => b.addEventListener("click", () => {
        const list = getAt(doc, JSON.parse(b.dataset.path)), i = Number(b.dataset.i), j = i + Number(b.dataset.move);
        [list[i], list[j]] = [list[j], list[i]]; draw();
      }));
      form.querySelectorAll("[data-pick]").forEach((b) => b.addEventListener("click", async () => {
        const url = await pickImage();
        if (!url) return;
        const path = JSON.parse(b.dataset.pick), last = path.pop();
        getAt(doc, path)[last] = url; draw();
      }));
      c.querySelectorAll("[data-save]").forEach((b) => b.addEventListener("click", async () => {
        try { await api("PUT", "/api/staff/content/" + key, { value: doc }); d.customised = true; toast("Saved. The website is updated."); draw(); }
        catch (ex) { toast(ex.message, true); }
      }));
      c.querySelector("[data-reset]")?.addEventListener("click", () => {
        const box = c.querySelector("#reset-box");
        box.innerHTML = `<span class="small">Undo every edit to this page?</span> <button class="btn danger sm" data-yes>Reset</button> <button class="btn ghost sm" data-no>Keep</button>`;
        box.querySelector("[data-no]").addEventListener("click", draw);
        box.querySelector("[data-yes]").addEventListener("click", async () => {
          const r = await api("POST", `/api/staff/content/${key}/reset`);
          Object.keys(doc).forEach((k) => delete doc[k]); Object.assign(doc, r.value); d.customised = false; toast("Back to the original"); draw();
        });
      });
    };
    draw();
  }

  const COLLECTION_NAMES = ["women", "men", "children", "pets"];

  async function viewServiceEdit(id) {
    const isNew = id === "new";
    const c = shell("website", isNew ? "New service" : "Edit service");
    const x = isNew ? { name: "", price_pence: 0, summary: "", image: "", collections: [], show_online: true, active: true, review_note: "", category: "clean", unit: "item", code: "" }
      : (await api("GET", "/api/staff/services")).find((s) => String(s.id) === String(id));
    if (!x) { c.innerHTML = `<p class="error">Service not found.</p>`; return; }
    const imgUrl = (v) => !v ? "" : v.startsWith("http") || v.startsWith("/") ? v : "https://lavelondon.com/wp-content/uploads/" + v;
    c.innerHTML = `
      ${x.review_note ? `<div class="notice"><strong>To check:</strong> ${esc(x.review_note)} <button class="link small" data-clear-note>Mark as checked</button></div>` : ""}
      <form id="svc" class="cols-3">
        <div class="stack panel">
          <label>Name<input name="name" value="${esc(x.name)}" required></label>
          <div class="form-grid"><label>Price (£)<input name="price" value="${(x.price_pence / 100).toFixed(2)}" required></label>
            ${isNew ? `<label>Code<input name="code" placeholder="e.g. DC_SCARF" required></label>` : ""}
            <label>Category<select name="category">${["clean", "press", "refresh", "preserve", "vault", "repair"].map((k) => `<option ${x.category === k ? "selected" : ""}>${k}</option>`).join("")}</select></label></div>
          <label>Description<textarea name="summary" rows="5">${esc(x.summary)}</textarea></label>
          <fieldset class="ed-list"><legend>Show under</legend><div class="row">${COLLECTION_NAMES.map((k) => `<label class="check-label"><input type="checkbox" name="col" value="${k}" ${x.collections.includes(k) ? "checked" : ""}> ${k[0].toUpperCase() + k.slice(1)}</label>`).join("")}</div></fieldset>
          <div class="row"><label class="check-label"><input type="checkbox" name="show_online" ${x.show_online ? "checked" : ""}> Show on the website</label>
            <label class="check-label"><input type="checkbox" name="active" ${x.active ? "checked" : ""}> Available (untick to archive)</label></div>
        </div>
        <div class="stack panel"><h2>Photo</h2>${x.image ? `<img src="${esc(imgUrl(x.image))}" alt="" style="width:100%;aspect-ratio:4/5;object-fit:contain;background:var(--panel)">` : '<p class="muted small">No photo yet.</p>'}
          <input name="image" value="${esc(x.image)}"><button type="button" class="btn sm" data-pick>Choose image</button>
          ${x.slug && x.show_online ? `<a class="small" href="/atelier/services/${esc(x.slug)}/" target="_blank">View on site</a>` : ""}</div>
      </form>
      ${me.role === "admin" ? `<div class="row"><button class="btn primary" data-save>${isNew ? "Create service" : "Save changes"}</button><a class="btn ghost" href="#/website?tab=services">Back</a></div>` : ""}`;
    const f = c.querySelector("#svc");
    c.querySelector("[data-pick]").addEventListener("click", async () => { const u = await pickImage(); if (u) { f.image.value = u; toast("Image chosen. Save to keep it."); } });
    c.querySelector("[data-clear-note]")?.addEventListener("click", act(() => api("PATCH", `/api/staff/services/${id}`, { review_note: "" }), "Marked as checked"));
    c.querySelector("[data-save]")?.addEventListener("click", async () => {
      const body = { name: f.name.value, price_pence: toPence(f.price.value), category: f.category.value, summary: f.summary.value, image: f.image.value,
        collections: [...f.querySelectorAll("input[name=col]:checked")].map((i) => i.value), show_online: f.show_online.checked, active: f.active.checked };
      try {
        if (isNew) { const s2 = await api("POST", "/api/staff/services", { ...body, code: f.code.value.toUpperCase(), unit: "item" }); location.hash = "#/website/services/" + s2.id; }
        else { await api("PATCH", `/api/staff/services/${id}`, body); toast("Saved"); route(); }
      } catch (ex) { toast(ex.message, true); }
    });
  }

  async function viewProductEdit(id) {
    const isNew = id === "new";
    const c = shell("website", isNew ? "New product" : "Edit product");
    const products = await api("GET", "/api/staff/shop/products");
    const p = isNew ? { name: "", summary: "", image: "", menu: "wash / ", active: true, variants: [] } : products.find((x) => String(x.id) === String(id));
    if (!p) { c.innerHTML = `<p class="error">Product not found.</p>`; return; }
    const [menuSub, menuItem] = p.menu.split(" / ");
    const content = await api("GET", "/api/staff/content/menus");
    const apo = content.value.sections.find((s) => s.key === "apothecary");
    const itemsFor = (sub) => (apo.subnav.find((n) => n.title.toLowerCase() === sub)?.columns || []).flatMap((col) => col.links.map((l) => l.label));
    const slugify = (t) => t.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/&/g, "and").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
    c.innerHTML = `
      <form id="prod" class="cols-3">
        <div class="stack panel">
          <label>Name<input name="name" value="${esc(p.name)}" required></label>
          <label>Description<textarea name="summary" rows="4">${esc(p.summary || "")}</textarea></label>
          <div class="form-grid">
            <label>Menu<select name="menu_sub">${apo.subnav.map((n) => `<option value="${slugify(n.title)}" ${slugify(n.title) === menuSub ? "selected" : ""}>${esc(n.title)}</option>`).join("")}</select></label>
            <label>Under<select name="menu_item"></select></label>
          </div>
          <label class="check-label"><input type="checkbox" name="active" ${p.active ? "checked" : ""}> Show in the Apothecary</label>
        </div>
        <div class="stack panel"><h2>Photo</h2><input name="image" value="${esc(p.image || "")}"><button type="button" class="btn sm" data-pick>Choose image</button>
          ${!isNew ? `<a class="small" href="/apothecary/products/${esc(p.slug)}/" target="_blank">View on site</a>` : ""}</div>
      </form>
      ${me.role === "admin" ? `<div class="row"><button class="btn primary" data-save>${isNew ? "Create product" : "Save product"}</button><a class="btn ghost" href="#/website?tab=products">Back</a></div>` : ""}
      ${!isNew ? `<section class="panel"><h2>Sizes and scents</h2>
        <div class="table-wrap"><table><thead><tr><th>Option</th><th class="num">Price (£)</th><th class="num">Stock</th><th>On sale</th></tr></thead><tbody>
        ${p.variants.map((v) => `<tr><td>${esc(v.label)}</td><td class="num"><input data-var="${v.id}" data-f="price" value="${(v.price_pence / 100).toFixed(2)}" size="6" style="text-align:right"></td>
          <td class="num"><input data-var="${v.id}" data-f="stock" value="${v.stock}" size="4" style="text-align:right"></td><td><input type="checkbox" data-var="${v.id}" data-f="active" ${v.active ? "checked" : ""}></td></tr>`).join("") || '<tr><td colspan="4" class="muted">No options yet. Add the first below.</td></tr>'}</tbody></table></div>
        <form id="add-var" class="form-grid"><label>Size<input name="size" required placeholder="e.g. 1 L"></label><label>Scent<input name="scent" placeholder="Leave blank if none"></label>
          <label>Price (£)<input name="price" required></label><label>Stock<input name="stock" value="0"></label><button class="btn primary">Add option</button></form></section>` : ""}`;
    const f = c.querySelector("#prod");
    const fillItems = () => { f.menu_item.innerHTML = `<option value="">(none)</option>` + itemsFor(f.menu_sub.value).map((l) => `<option value="${slugify(l)}" ${slugify(l) === menuItem ? "selected" : ""}>${esc(l)}</option>`).join(""); };
    fillItems(); f.menu_sub.addEventListener("change", fillItems);
    c.querySelector("[data-pick]").addEventListener("click", async () => { const u = await pickImage(); if (u) { f.image.value = u; toast("Image chosen. Save to keep it."); } });
    c.querySelector("[data-save]")?.addEventListener("click", async () => {
      const body = { name: f.name.value, summary: f.summary.value, image: f.image.value, menu_sub: f.menu_sub.value, menu_item: f.menu_item.value, active: f.active.checked };
      try {
        if (isNew) { const r = await api("POST", "/api/staff/shop/products", body); location.hash = "#/website/products/" + r.id; }
        else { await api("PATCH", `/api/staff/shop/products/${id}`, body); toast("Saved"); }
      } catch (ex) { toast(ex.message, true); }
    });
    c.querySelectorAll("[data-var]").forEach((i) => i.addEventListener("change", act(() => {
      const b = i.dataset.f === "price" ? { price_pence: toPence(i.value) } : i.dataset.f === "stock" ? { stock: Math.max(0, parseInt(i.value, 10) || 0) } : { active: i.checked };
      return api("PATCH", `/api/staff/shop/variants/${i.dataset.var}`, b);
    }, "Saved")));
    c.querySelector("#add-var")?.addEventListener("submit", act((e) => { e.preventDefault(); const a = e.target;
      return api("POST", `/api/staff/shop/products/${id}/variants`, { size: a.size.value, scent: a.scent.value, price_pence: toPence(a.price.value), stock: parseInt(a.stock.value, 10) || 0 }); }, "Option added"));
  }

  /* Products: the private product repository (prices, costs, margins, packs) */

  const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const SALE_SHORT = { pack: "Packs only", single_or_pack: "Single or pack", single: "Single", quote: "Quote", per_m2: "Per m²", per_kg: "Per kg" };
  let repoState = null;
  const repoFilters = { q: "", cat: "", mode: "", svc: "", missing: false, low: false, hidden: false };

  const marginPill = (m, min) => m == null ? `<span class="muted small">no cost</span>`
    : `<span class="pill ${m >= min ? "ok" : m >= min - 10 ? "warn" : "err"}">${m}%</span>`;

  async function viewProducts(params) {
    const tab = params.get("tab") || "items";
    const c = shell("products", "Products", `<a class="btn ghost sm" href="/atelier/prices/" target="_blank">Client view: shop services</a><a class="btn ghost sm" href="/atelier/packs/" target="_blank">Client view: packs</a>`);
    if (me.role !== "admin") { c.innerHTML = `<p class="notice">The product repository includes costs and margins, so only admins can open it.</p>`; return; }
    c.innerHTML = `<div class="row">${[["items", "Items"], ["packs", "Packs"], ["import", "Import & export"], ["rules", "Pricing rules"]]
      .map(([k, l]) => `<a class="btn ${k === tab ? "primary" : ""}" href="#/products?tab=${k}">${l}</a>`).join("")}</div><div id="pane"><p class="loading">Loading…</p></div>`;
    repoState = await api("GET", "/api/staff/repository");
    const pane = c.querySelector("#pane");
    ({ items: () => repoItems(pane), packs: () => repoPacks(pane), import: () => repoImport(pane), rules: () => repoRules(pane) })[tab]();
  }

  function repoItems(pane) {
    const R = repoState, min = R.rules.minimum_margin, st = R.stats;
    pane.innerHTML = `
      <div class="stat-tiles">
        <div class="stat-tile"><strong>${st.items}</strong><span>Items</span></div>
        <div class="stat-tile"><strong>${st.online}</strong><span>On the website</span></div>
        <button class="stat-tile ${repoFilters.missing ? "on" : ""}" data-toggle="missing"><strong>${st.missing_cost}</strong><span>Missing cost</span></button>
        <button class="stat-tile ${repoFilters.low ? "on" : ""}" data-toggle="low"><strong>${st.low_margin}</strong><span>Below ${min}% margin</span></button>
        <div class="stat-tile"><strong>${st.quote}</strong><span>Quote only</span></div>
        <a class="stat-tile" href="#/products?tab=packs"><strong>${st.packs}</strong><span>Packs</span></a>
      </div>
      <div class="repo-filters">
        <input type="search" placeholder="Search items, notes, basis…" value="${esc(repoFilters.q)}" data-f="q" aria-label="Search">
        <select data-f="cat" aria-label="Category"><option value="">All categories</option>${R.categories.map((x) => `<option ${x === repoFilters.cat ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>
        <select data-f="mode" aria-label="How sold"><option value="">Any way of selling</option>${Object.entries(SALE_SHORT).map(([k, l]) => `<option value="${k}" ${k === repoFilters.mode ? "selected" : ""}>${l}</option>`).join("")}</select>
        <select data-f="svc" aria-label="Service"><option value="">Any service</option>${R.service_types.map((x) => `<option ${x === repoFilters.svc ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>
        <label class="check-label"><input type="checkbox" data-f="hidden" ${repoFilters.hidden ? "checked" : ""}> Hidden or retired only</label>
        <button class="btn primary" data-new>New item</button>
      </div>
      <div id="repo-table"></div>`;
    const draw = () => {
      const f = repoFilters, q = f.q.trim().toLowerCase();
      const rows = R.items.filter((s) => (!q || (s.name + " " + s.internal_notes + " " + s.price_basis + " " + s.service_type).toLowerCase().includes(q))
        && (!f.cat || s.product_category === f.cat) && (!f.mode || s.sale_mode === f.mode) && (!f.svc || s.service_type === f.svc)
        && (!f.missing || s.cost_pence == null) && (!f.low || (s.margin != null && s.margin < min))
        && (f.hidden ? (!s.active || !s.show_online) : s.active));
      const groups = {};
      rows.forEach((s) => { (groups[s.product_category] ||= []).push(s); });
      pane.querySelector("#repo-table").innerHTML = rows.length ? Object.entries(groups).map(([g, list]) => `
        <section class="repo-group"><div class="repo-group-head">${R.category_images[g] ? `<img src="${esc(R.category_images[g])}" alt="">` : `<span class="repo-noimg">No photo</span>`}
          <h2>${esc(g)} <span class="muted small">${list.length}</span></h2><button class="link small" data-cat-photo="${esc(g)}">${R.category_images[g] ? "Change photo" : "Add photo"}</button></div>
        <div class="table-wrap"><table class="repo-table"><thead><tr><th>Item</th><th>How sold</th><th class="num">Price</th><th class="num">Pack of 5</th><th class="num">Cost</th><th class="num">Margin</th><th>Website</th></tr></thead>
        <tbody>${list.map((s) => `<tr class="click" data-item="${s.id}">
          <td><div class="repo-item">${s.image ? `<img src="${esc(s.image.startsWith("http") || s.image.startsWith("/") ? s.image : "https://lavelondon.com/wp-content/uploads/" + s.image)}" alt="" loading="lazy">` : `<span class="repo-thumb-empty"></span>`}
            <span><strong>${esc(s.name)}</strong><br><span class="small muted">${esc(s.service_type)}${s.price_basis ? " · " + esc(s.price_basis) : ""}</span></span></div></td>
          <td><span class="pill ${s.sale_mode === "quote" ? "warn" : s.sale_mode === "pack" ? "ink" : ""}">${SALE_SHORT[s.sale_mode]}</span></td>
          <td class="num">${s.sale_mode === "quote" ? `<span class="small muted">from</span> ` : ""}${money(s.price_pence)}${s.sale_mode === "per_m2" ? "/m²" : s.sale_mode === "per_kg" ? "/kg" : ""}</td>
          <td class="num">${s.pack_pence ? money(s.pack_pence) : ""}</td>
          <td class="num">${s.cost_pence != null ? money(s.cost_pence) : `<span class="muted">–</span>`}</td>
          <td class="num">${marginPill(s.margin, min)}</td>
          <td>${!s.active ? `<span class="pill">Retired</span>` : s.show_online ? `<span class="pill ok">Shown</span>` : `<span class="pill">Hidden</span>`}</td></tr>`).join("")}</tbody></table></div></section>`).join("")
        : `<p class="empty">No items match. Clear a filter or search for something else.</p>`;
      pane.querySelectorAll("tr[data-item]").forEach((tr) => tr.addEventListener("click", () => repoEditItem(R.items.find((s) => String(s.id) === tr.dataset.item))));
      pane.querySelectorAll("[data-cat-photo]").forEach((b) => b.addEventListener("click", async () => {
        const url = await pickImage();
        if (!url) return;
        try { R.category_images = await api("PUT", "/api/staff/repository/category-image", { category: b.dataset.catPhoto, image: url }); toast("Category photo saved"); draw(); }
        catch (ex) { toast(ex.message, true); }
      }));
    };
    pane.querySelectorAll("[data-f]").forEach((el) => el.addEventListener(el.type === "search" ? "input" : "change", () => {
      repoFilters[el.dataset.f] = el.type === "checkbox" ? el.checked : el.value; draw();
    }));
    pane.querySelectorAll("[data-toggle]").forEach((b) => b.addEventListener("click", () => {
      repoFilters[b.dataset.toggle] = !repoFilters[b.dataset.toggle]; repoItems(pane);
    }));
    pane.querySelector("[data-new]").addEventListener("click", () => repoEditItem(null));
    draw();
  }

  function repoEditItem(s) {
    const R = repoState, isNew = !s;
    s = s || { name: "", product_category: repoFilters.cat || R.categories[0], sale_mode: "single_or_pack", service_type: "Dry clean", price_pence: 0,
      cost_pence: null, price_basis: "", internal_notes: "", summary: "", image: "", show_online: true, active: true, collections: [] };
    const box = document.createElement("div");
    box.className = "modal panel-right";
    box.innerHTML = `<div class="modal-card side-card" role="dialog" aria-modal="true" aria-label="${isNew ? "New item" : "Edit item"}">
      <div class="row between"><h2>${isNew ? "New item" : esc(s.name)}</h2><button class="btn ghost sm" data-close>Close</button></div>
      <form class="stack" id="item-form">
        <label>Item name<input name="name" value="${esc(s.name)}" required></label>
        <div class="form-grid">
          <label>Category<input name="product_category" list="cat-list" value="${esc(s.product_category)}" required>
            <datalist id="cat-list">${R.categories.map((x) => `<option value="${esc(x)}">`).join("")}</datalist></label>
          <label>How sold<select name="sale_mode">${Object.entries(SALE_SHORT).map(([k, l]) => `<option value="${k}" ${k === s.sale_mode ? "selected" : ""}>${l}</option>`).join("")}</select></label>
          <label>Service<input name="service_type" list="svc-list" value="${esc(s.service_type)}"><datalist id="svc-list">${R.service_types.map((x) => `<option value="${esc(x)}">`).join("")}</datalist></label>
        </div>
        <div class="form-grid">
          <label>Price (£)<input name="price" value="${(s.price_pence / 100).toFixed(2)}" required inputmode="decimal"></label>
          <label>LAVE cost (£)<input name="cost" value="${s.cost_pence != null ? (s.cost_pence / 100).toFixed(2) : ""}" placeholder="Not known yet" inputmode="decimal"></label>
          <div class="margin-preview"><span class="small muted">Margin</span><span id="m-preview"></span><span class="small muted" id="p-preview"></span></div>
        </div>
        <label>Price basis<input name="price_basis" value="${esc(s.price_basis)}" placeholder="American Standard, Market reference ×1.67…"></label>
        <label>Internal notes<textarea name="internal_notes" rows="3" placeholder="Only you see these">${esc(s.internal_notes)}</textarea></label>
        <fieldset class="ed-list"><legend>Clients see</legend>
          <label>Description (optional)<textarea name="summary" rows="2" placeholder="A line under the item name on the price list">${esc(s.summary)}</textarea></label>
          <div class="ed-image"><label>Photo<input name="image" value="${esc(s.image)}"></label>${s.image ? `<img src="${esc(s.image.startsWith("http") || s.image.startsWith("/") ? s.image : "https://lavelondon.com/wp-content/uploads/" + s.image)}" alt="">` : "<span></span>"}<button type="button" class="btn sm" data-pick>Choose image</button></div>
          <div class="row">${R.collections.map((k) => `<label class="check-label"><input type="checkbox" name="col" value="${k}" ${(s.collections || []).includes(k) ? "checked" : ""}> ${k[0].toUpperCase() + k.slice(1)}</label>`).join("")}</div>
          <span class="small muted">Ticked pages list this item (Atelier → Clean). Every item shown on the website is also on the full price list.</span>
          <label class="check-label"><input type="checkbox" name="show_online" ${s.show_online ? "checked" : ""}> Show on the website</label>
        </fieldset>
        ${isNew ? "" : `<label class="check-label"><input type="checkbox" name="active" ${s.active ? "checked" : ""}> Available (untick to retire: hidden everywhere, kept on past orders)</label>`}
        <div class="row"><button class="btn primary" type="submit">${isNew ? "Create item" : "Save"}</button><button type="button" class="btn ghost" data-close>Cancel</button>
          ${isNew ? "" : `<a class="small" href="/atelier/prices/item/${esc(s.slug)}/" target="_blank">See it on the price list</a>`}</div>
      </form></div>`;
    document.body.appendChild(box);
    const f = box.querySelector("#item-form"), close = () => box.remove();
    box.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", close));
    box.addEventListener("click", (e) => { if (e.target === box) close(); });
    const preview = () => {
      const p = toPence(f.price.value), cost = f.cost.value.trim() ? toPence(f.cost.value) : null;
      const m = cost != null && p > 0 ? Math.round((p - cost) * 100 / p) : null;
      box.querySelector("#m-preview").innerHTML = marginPill(m, R.rules.minimum_margin);
      box.querySelector("#p-preview").textContent = ["pack", "single_or_pack"].includes(f.sale_mode.value) && p ? `Pack of 5: ${money(p * 5)}` : "";
    };
    ["input", "change"].forEach((ev) => f.addEventListener(ev, preview)); preview();
    box.querySelector("[data-pick]").addEventListener("click", async () => { const u = await pickImage(); if (u) f.image.value = u; });
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = { name: f.name.value.trim(), product_category: f.product_category.value.trim(), sale_mode: f.sale_mode.value,
        service_type: f.service_type.value.trim(), price_pence: toPence(f.price.value), cost_pence: f.cost.value.trim() ? toPence(f.cost.value) : null,
        price_basis: f.price_basis.value, internal_notes: f.internal_notes.value, summary: f.summary.value, image: f.image.value,
        show_online: f.show_online.checked, collections: [...f.querySelectorAll("input[name=col]:checked")].map((i) => i.value) };
      if (!isNew) body.active = f.active.checked;
      if (Number.isNaN(body.price_pence) || (body.cost_pence != null && Number.isNaN(body.cost_pence))) return toast("Check the price and cost.", true);
      try { await api(isNew ? "POST" : "PATCH", isNew ? "/api/staff/repository/items" : `/api/staff/repository/items/${s.id}`, body);
        close(); toast(isNew ? "Item created" : "Saved"); route(); }
      catch (ex) { toast(ex.message, true); }
    });
    f.name.focus();
  }

  function repoPacks(pane) {
    const R = repoState, min = R.rules.minimum_margin, month = new Date().getMonth() + 1;
    pane.innerHTML = `<div class="row between"><p class="muted small">A pack's price is always the sum of its items, so it updates when item prices change. "In season" packs are featured on the website in their months.</p>
        <button class="btn primary" data-new-pack>New pack</button></div>
      <div class="pack-admin-grid">${R.packs.map((p) => `<button class="pack-admin ${p.active ? "" : "off"}" data-pack="${p.id}">
        ${p.image ? `<img class="pack-admin-img" src="${esc(p.image)}" alt="" loading="lazy">` : ""}
        <span class="row between"><span class="pill ${p.kind === "starter" ? "ink" : ""}">${p.kind === "starter" ? "Everyday" : "Themed"}</span>
          <span>${!p.active ? `<span class="pill">Off</span>` : !p.show_online ? `<span class="pill">Hidden</span>` : p.months.includes(month) ? `<span class="pill ok">In season</span>` : ""}${p.unavailable ? ` <span class="pill err">Has a retired item</span>` : ""}</span></span>
        <strong>${esc(p.name)}</strong>
        <span class="small muted">${esc(p.note)}</span>
        <span class="small">${p.items.map((i) => `${i.qty} × ${esc(i.name)}`).join(", ")}</span>
        <span class="row between"><strong>${money(p.price_pence)}</strong><span class="small">${p.count} items · ${marginPill(p.margin, min)}</span></span>
</button>`).join("")}</div>`;
    pane.querySelector("[data-new-pack]").addEventListener("click", () => repoEditPack(null));
    pane.querySelectorAll("[data-pack]").forEach((b) => b.addEventListener("click", () => repoEditPack(R.packs.find((p) => String(p.id) === b.dataset.pack))));
  }

  function repoEditPack(p) {
    const R = repoState, isNew = !p, byId = Object.fromEntries(R.items.map((s) => [s.id, s]));
    const pack = p ? JSON.parse(JSON.stringify(p)) : { name: "", kind: "themed", note: "", summary: "", months: [], image: "", active: true, show_online: true, items: [] };
    const options = (sel) => {
      const groups = {};
      R.items.filter((s) => s.active || s.id === sel).forEach((s) => { (groups[s.product_category] ||= []).push(s); });
      return `<option value="">Choose an item</option>` + Object.entries(groups).map(([g, list]) => `<optgroup label="${esc(g)}">${list.map((s) => `<option value="${s.id}" ${s.id === sel ? "selected" : ""}>${esc(s.name)} · ${money(s.price_pence)}</option>`).join("")}</optgroup>`).join("");
    };
    const box = document.createElement("div");
    box.className = "modal panel-right";
    const draw = () => {
      const lines = pack.items.filter((l) => byId[l.service_id]);
      const price = lines.reduce((t, l) => t + byId[l.service_id].price_pence * l.qty, 0);
      const costKnown = lines.length && lines.every((l) => byId[l.service_id].cost_pence != null);
      const cost = costKnown ? lines.reduce((t, l) => t + byId[l.service_id].cost_pence * l.qty, 0) : null;
      const count = lines.reduce((t, l) => t + l.qty, 0);
      box.innerHTML = `<div class="modal-card side-card" role="dialog" aria-modal="true" aria-label="Pack">
        <div class="row between"><h2>${isNew ? "New pack" : esc(pack.name)}</h2><button class="btn ghost sm" data-close>Close</button></div>
        <form class="stack" id="pack-form">
          <div class="form-grid"><label style="grid-column:span 2">Pack name<input name="name" value="${esc(pack.name)}" required></label>
            <label>Type<select name="kind"><option value="starter" ${pack.kind === "starter" ? "selected" : ""}>Everyday</option><option value="themed" ${pack.kind === "themed" ? "selected" : ""}>Themed</option></select></label></div>
          <label>When / who it's for<input name="note" value="${esc(pack.note)}" placeholder="e.g. November–February; put-away in April"></label>
          <label>Description for clients (optional)<textarea name="summary" rows="2">${esc(pack.summary)}</textarea></label>
          <div class="ed-image"><label>Photo<input name="image" value="${esc(pack.image || "")}"></label>${pack.image ? `<img src="${esc(pack.image)}" alt="">` : "<span></span>"}<button type="button" class="btn sm" data-pick-pack>Choose image</button></div>
          <fieldset class="ed-list"><legend>Items</legend>
            ${pack.items.map((l, i) => `<div class="pack-line"><select data-line="${i}" aria-label="Item">${options(l.service_id)}</select>
              <input data-qty="${i}" type="number" min="1" max="50" value="${l.qty}" aria-label="Quantity">
              <span class="small num">${byId[l.service_id] ? money(byId[l.service_id].price_pence * l.qty) : ""}</span>
              <button type="button" class="link small danger-text" data-remove-line="${i}">Remove</button></div>`).join("")}
            <button type="button" class="btn sm ghost" data-add-line>Add item</button>
          </fieldset>
          <div class="pack-sum"><span>${count} item${count === 1 ? "" : "s"}</span><strong>${money(price)}</strong>${marginPill(cost != null && price ? Math.round((price - cost) * 100 / price) : null, R.rules.minimum_margin)}</div>
          <fieldset class="ed-list"><legend>In season (featured on the website these months; none = all year)</legend>
            <div class="month-chips">${MONTH_NAMES.map((m, i) => `<label class="month-chip"><input type="checkbox" name="month" value="${i + 1}" ${pack.months.includes(i + 1) ? "checked" : ""}><span>${m}</span></label>`).join("")}</div></fieldset>
          <div class="row"><label class="check-label"><input type="checkbox" name="active" ${pack.active ? "checked" : ""}> Available</label>
            <label class="check-label"><input type="checkbox" name="show_online" ${pack.show_online ? "checked" : ""}> Show on the website</label></div>
          <div class="row"><button class="btn primary" type="submit">${isNew ? "Create pack" : "Save"}</button><button type="button" class="btn ghost" data-close>Cancel</button>
            ${isNew ? "" : `<span id="del-box"><button type="button" class="btn danger" data-delete>Delete pack</button></span>`}</div>
        </form></div>`;
      const f = box.querySelector("#pack-form");
      const keep = () => { pack.name = f.name.value; pack.kind = f.kind.value; pack.note = f.note.value; pack.summary = f.summary.value; pack.image = f.image.value;
        pack.months = [...f.querySelectorAll("input[name=month]:checked")].map((i) => Number(i.value)); pack.active = f.active.checked; pack.show_online = f.show_online.checked; };
      box.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => box.remove()));
      f.querySelectorAll("[data-line]").forEach((s) => s.addEventListener("change", () => { keep(); pack.items[s.dataset.line].service_id = Number(s.value); draw(); }));
      f.querySelectorAll("[data-qty]").forEach((q) => q.addEventListener("change", () => { keep(); pack.items[q.dataset.qty].qty = Math.max(1, Number(q.value) || 1); draw(); }));
      f.querySelectorAll("[data-remove-line]").forEach((b) => b.addEventListener("click", () => { keep(); pack.items.splice(Number(b.dataset.removeLine), 1); draw(); }));
      f.querySelector("[data-add-line]").addEventListener("click", () => { keep(); pack.items.push({ service_id: 0, qty: 1 }); draw(); });
      f.querySelector("[data-pick-pack]").addEventListener("click", async () => { keep(); const u = await pickImage(); if (u) { pack.image = u; draw(); } });
      f.querySelector("[data-delete]")?.addEventListener("click", () => {
        const d = box.querySelector("#del-box");
        d.innerHTML = `<span class="small">Delete ${esc(pack.name)}?</span> <button type="button" class="btn danger sm" data-yes>Delete</button>`;
        d.querySelector("[data-yes]").addEventListener("click", async () => {
          try { await api("DELETE", `/api/staff/repository/packs/${p.id}`); box.remove(); toast("Pack deleted"); route(); } catch (ex) { toast(ex.message, true); }
        });
      });
      f.addEventListener("submit", async (e) => {
        e.preventDefault(); keep();
        const items = pack.items.filter((l) => l.service_id);
        if (!items.length) return toast("Add at least one item.", true);
        try { await api(isNew ? "POST" : "PUT", isNew ? "/api/staff/repository/packs" : `/api/staff/repository/packs/${p.id}`, { ...pack, items });
          box.remove(); toast(isNew ? "Pack created" : "Saved"); route(); }
        catch (ex) { toast(ex.message, true); }
      });
    };
    document.body.appendChild(box);
    box.addEventListener("click", (e) => { if (e.target === box) box.remove(); });
    draw();
  }

  function repoImport(pane) {
    pane.innerHTML = `<section class="panel">
        <h2>Download</h2>
        <p class="small muted">The whole repository as a CSV, in the same columns as your pricing sheet plus Code, On website and Client description. Open it in Google Sheets or Excel.</p>
        <div><a class="btn" href="/api/staff/repository/export.csv">Download CSV</a></div>
      </section>
      <section class="panel">
        <h2>Upload from your pricing sheet</h2>
        <p class="small muted">In Google Sheets choose File → Download → CSV (the item list tab), then upload it here. You'll see every change before anything is saved. Items are matched by Code (if the file has one) or by name. Margin % and Pack of 5 are worked out here, so those columns are ignored.</p>
        <label class="btn">Choose CSV file<input type="file" accept=".csv,text/csv" hidden data-file></label>
        <div id="preview"></div>
      </section>`;
    let file = null;
    const sendFile = async (apply, retire) => {
      const fd = new FormData(); fd.append("file", file); fd.append("apply", apply ? "true" : "false"); fd.append("retire_missing", retire ? "true" : "false");
      const res = await fetch("/api/staff/repository/import", { method: "POST", body: fd, credentials: "same-origin" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Import failed.");
      return data;
    };
    const FIELD = { product_category: "Category", sale_mode: "How sold", service_type: "Service", price_pence: "Price", cost_pence: "Cost", price_basis: "Basis", internal_notes: "Notes", name: "Name", active: "Available" };
    const show = (k, v) => v == null || v === "" ? "–" : (k === "price_pence" || k === "cost_pence") ? money(v) : k === "sale_mode" ? SALE_SHORT[v] : esc(String(v));
    pane.querySelector("[data-file]").addEventListener("change", async (e) => {
      file = e.target.files[0];
      const out = pane.querySelector("#preview");
      out.innerHTML = `<p class="loading">Reading ${esc(file.name)}…</p>`;
      try {
        const d = await sendFile(false, false);
        out.innerHTML = `
          ${d.problems.length ? `<div class="notice err-text"><strong>Fix these in the sheet first:</strong><ul>${d.problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul></div>` : ""}
          <div class="stat-tiles"><div class="stat-tile"><strong>${d.rows}</strong><span>Rows</span></div><div class="stat-tile"><strong>${d.new.length}</strong><span>New</span></div>
            <div class="stat-tile"><strong>${d.changed.length}</strong><span>Changed</span></div><div class="stat-tile"><strong>${d.unchanged}</strong><span>Unchanged</span></div>
            <div class="stat-tile"><strong>${d.missing.length}</strong><span>Not in the file</span></div></div>
          ${d.new.length ? `<details open><summary><strong>New items (${d.new.length})</strong></summary><ul class="small">${d.new.map((n) => `<li>${esc(n.name)} <span class="muted">${esc(n.category)} · ${money(n.price_pence)}</span></li>`).join("")}</ul></details>` : ""}
          ${d.changed.length ? `<details open><summary><strong>Changes (${d.changed.length})</strong></summary><div class="table-wrap"><table><thead><tr><th>Item</th><th>What changes</th></tr></thead><tbody>
            ${d.changed.map((c) => `<tr><td>${esc(c.name)}</td><td class="small">${Object.entries(c.changes).map(([k, [a, b]]) => `${FIELD[k] || k}: <s>${show(k, a)}</s> → <strong>${show(k, b)}</strong>`).join("<br>")}</td></tr>`).join("")}</tbody></table></div></details>` : ""}
          ${d.missing.length ? `<details><summary><strong>In LAVE OS but not in the file (${d.missing.length})</strong></summary><ul class="small">${d.missing.map((m) => `<li>${esc(m.name)} <span class="muted">${esc(m.category)}</span></li>`).join("")}</ul></details>
            <label class="check-label"><input type="checkbox" data-retire> Retire these ${d.missing.length} items (hidden everywhere, kept on past orders)</label>` : ""}
          ${!d.problems.length && (d.new.length || d.changed.length || d.missing.length) ? `<div class="row"><button class="btn primary" data-apply>Apply ${d.new.length + d.changed.length} change${d.new.length + d.changed.length === 1 ? "" : "s"}</button></div>`
            : !d.problems.length ? `<p class="ok small">Everything already matches the file.</p>` : ""}`;
        out.querySelector("[data-apply]")?.addEventListener("click", async (ev) => {
          ev.target.disabled = true;
          try { const r = await sendFile(true, !!out.querySelector("[data-retire]")?.checked);
            toast(`Imported: ${r.added} new, ${r.updated} updated${r.retired ? `, ${r.retired} retired` : ""}.`); location.hash = "#/products?tab=items"; }
          catch (ex) { toast(ex.message, true); ev.target.disabled = false; }
        });
      } catch (ex) { out.innerHTML = `<p class="error">${esc(ex.message)}</p>`; }
    });
  }

  function repoRules(pane) {
    const r = repoState.rules;
    pane.innerHTML = `<form class="panel stack" id="rules">
        <h2>Pricing rules</h2>
        <div class="form-grid">
          <label>Minimum order, home (£)<input name="home_min" value="${(r.home_minimum_pence / 100).toFixed(2)}"></label>
          <label>Minimum order, drop-off (£)<input name="drop_min" value="${(r.dropoff_minimum_pence / 100).toFixed(2)}"></label>
          <label>Collection &amp; return, Saver (£, non-members)<input name="saver_fee" value="${(r.nonmember_saver_pence / 100).toFixed(2)}"></label>
          <label>Collection &amp; return, one-hour (£, non-members)<input name="hour_fee" value="${(r.nonmember_one_hour_pence / 100).toFixed(2)}"></label>
          <label>Minimum margin (%)<input name="minimum_margin" type="number" min="0" max="95" value="${r.minimum_margin}"></label>
        </div>
        <p class="small muted">The minimum orders and collection &amp; return charges are shown to clients and used in their list and checkout. One charge covers both collection and return; there's no free-collection threshold, members have their own rates (Settings → Collection &amp; delivery), and drop-offs are never charged. The minimum margin colours the Margin column here.</p>
        <div class="notes-block">
          <div class="notes-head"><span class="notes-title">Rules and notes (private)</span>
            <button type="button" class="btn ghost" data-notes-toggle>Edit notes</button></div>
          <nav class="notes-toc" data-notes-toc hidden></nav>
          <article class="notes-read" data-notes-read><p class="muted">Loading notes…</p></article>
          <textarea name="text" class="notes-edit" rows="26" spellcheck="true" aria-label="Rules and notes (private)" hidden>${esc(r.text)}</textarea>
          <p class="small muted" data-notes-help hidden>Write in Markdown: <code>## Heading</code> starts a section, <code>- </code> starts a point, <code>**bold**</code> for emphasis. Save rules to keep changes.</p>
        </div>
        <div><button class="btn primary">Save rules</button></div>
      </form>`;
    // The notes read as a formatted page; Edit notes opens the Markdown behind them. "- 1. Text" points show as one numbered list.
    const notesText = pane.querySelector(".notes-edit"), notesRead = pane.querySelector("[data-notes-read]"), notesToc = pane.querySelector("[data-notes-toc]");
    const notesBtn = pane.querySelector("[data-notes-toggle]"), notesHelp = pane.querySelector("[data-notes-help]");
    const showNotes = async () => {
      const html = notesText.value.trim() ? (await api("POST", "/api/staff/markdown", { text: notesText.value.replace(/^(\s*)[-*] (\d+)\. /gm, "$1$2. ") })).html : "";
      notesRead.innerHTML = html || `<p class="muted">No notes yet. Use Edit notes to add them.</p>`;
      const heads = [...notesRead.querySelectorAll("h1, h2")];
      heads.forEach((h, i) => { h.id = `note-${i}`; });
      notesToc.innerHTML = heads.length > 1 ? heads.map((h) => `<a href="#" data-to="${h.id}">${esc(h.textContent)}</a>`).join("") : "";
      notesToc.hidden = heads.length < 2;
      if (notesText.value.replace(/\r/g, "").trim() !== (r.text || "").replace(/\r/g, "").trim()) notesRead.insertAdjacentHTML("afterbegin", `<p class="notice small">Not saved yet. Press Save rules to keep these changes.</p>`);
    };
    notesToc.addEventListener("click", (e) => { const a = e.target.closest("[data-to]"); if (!a) return; e.preventDefault();
      notesRead.querySelector("#" + a.dataset.to)?.scrollIntoView({ behavior: "smooth", block: "start" }); });
    notesBtn.addEventListener("click", async () => {
      const editing = notesText.hidden;
      if (!editing) { try { await showNotes(); } catch (ex) { toast(ex.message, true); return; } }
      notesText.hidden = !editing; notesHelp.hidden = !editing; notesRead.hidden = editing; notesToc.hidden = editing || !notesToc.innerHTML;
      notesBtn.textContent = editing ? "Done editing" : "Edit notes";
      if (editing) notesText.focus();
    });
    showNotes().catch(() => { notesRead.hidden = true; notesText.hidden = false; notesBtn.textContent = "Done editing"; });
    pane.querySelector("#rules").addEventListener("submit", act((e) => { e.preventDefault(); const f = e.target;
      return api("PUT", "/api/staff/repository/rules", { home_minimum_pence: toPence(f.home_min.value), dropoff_minimum_pence: toPence(f.drop_min.value),
        nonmember_saver_pence: toPence(f.saver_fee.value), nonmember_one_hour_pence: toPence(f.hour_fee.value),
        minimum_margin: Number(f.minimum_margin.value), text: f.text.value }); }, "Rules saved"));
  }

  /* Settings */

  async function viewSettings(params) {
    const tab = params.get("tab") || "slots";
    const isAdmin = me.role === "admin";
    const c = shell("settings", "Settings");
    const tabs = [["slots", "Slots"], ["closures", "Closures"], ["delivery", "Collection & delivery"], ["routes", "Zones & route days"], ["area", "Service area"], ["ateliers", "Ateliers"],
      ["security", "Two-step sign-in"], ...(isAdmin ? [["team", "Team"], ["email", "Email"], ["system", "System"]] : [])];
    c.innerHTML = `<div class="row">${tabs.map(([k, l]) => `<a class="btn ${k === tab ? "primary" : ""}" href="#/settings?tab=${k}">${l}</a>`).join("")}</div>
      ${isAdmin ? "" : `<p class="notice">Only admins can change settings.</p>`}<div id="pane"><p class="loading">Loading…</p></div>`;
    const pane = c.querySelector("#pane");
    const dis = isAdmin ? "" : "disabled";

    if (tab === "services") {
      services = await api("GET", "/api/staff/services");
      pane.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Code</th><th>Name</th><th>Category</th><th>Unit</th><th class="num">Price (£)</th><th>Active</th></tr></thead>
        <tbody>${services.map((s) => `<tr><td class="tag">${esc(s.code)}</td><td><input data-svc="${s.id}" data-f="name" value="${esc(s.name)}" ${dis}></td><td>${esc(s.category)}</td><td>${esc(s.unit)}</td>
          <td class="num"><input data-svc="${s.id}" data-f="price" value="${(s.price_pence / 100).toFixed(2)}" size="7" style="text-align:right" ${dis}></td>
          <td><input type="checkbox" data-svc="${s.id}" data-f="active" ${s.active ? "checked" : ""} ${dis} aria-label="Active"></td></tr>`).join("")}</tbody></table></div>
        ${isAdmin ? `<form id="svc-add" class="panel form-grid"><label>Code<input name="code" required placeholder="DC_SCARF"></label><label>Name<input name="name" required></label>
          <label>Category<select name="category">${["clean", "press", "refresh", "preserve", "vault", "repair"].map((x) => `<option>${x}</option>`).join("")}</select></label>
          <label>Unit<input name="unit" value="item"></label><label>Price (£)<input name="price" required></label><button class="btn primary">Add service</button></form>` : ""}`;
      pane.querySelectorAll("[data-svc]").forEach((i) => i.addEventListener("change", act(() => {
        const body = i.dataset.f === "price" ? { price_pence: toPence(i.value) } : i.dataset.f === "active" ? { active: i.checked } : { name: i.value };
        return api("PATCH", `/api/staff/services/${i.dataset.svc}`, body);
      }, "Saved")));
      pane.querySelector("#svc-add")?.addEventListener("submit", act((e) => {
        e.preventDefault();
        const f = Object.fromEntries(new FormData(e.target).entries());
        return api("POST", "/api/staff/services", { code: f.code.toUpperCase(), name: f.name, category: f.category, unit: f.unit, price_pence: toPence(f.price) });
      }, "Service added"));
    }

    if (tab === "email") {
      const e = await api("GET", "/api/staff/email");
      pane.innerHTML = `<section class="panel stack">
        <h2>Email sending</h2>
        ${e.configured ? `<p class="ok small">Set up: sending through <strong>${esc(e.host)}</strong> as <strong>${esc(e.mail_from)}</strong>.</p>`
          : `<p class="notice">Not set up yet, so sign-in links, password resets and receipts aren't being sent. Add the LAVE_SMTP_ settings in Render → lave-os → Environment.</p>`}
        <dl class="kv"><dt>Mail server</dt><dd>${esc(e.host || "–")}${e.host ? ":" + e.port : ""}</dd><dt>Username</dt><dd>${esc(e.user || "–")}</dd><dt>Sent from</dt><dd>${esc(e.mail_from)}</dd></dl>
        <form class="row" id="test-email"><input name="to" type="email" value="${esc(e.send_to)}" aria-label="Send the test to" style="min-width:300px">
          <button class="btn primary">Send a test email</button></form>
        <p class="small muted">Try a Gmail or iCloud address too: it shows emails reach clients' inboxes, not only lavelondon.com.</p>
        <p class="small muted" id="email-result" role="status"></p></section>`;
      pane.querySelector("#test-email").addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const out = pane.querySelector("#email-result"), btn = ev.target.querySelector("button");
        btn.disabled = true; out.className = "small muted"; out.textContent = "Sending…";
        try { const r = await api("POST", "/api/staff/email/test", { to: ev.target.to.value.trim() || null }); out.className = "small ok"; out.textContent = `Sent. Check the inbox for ${r.sent_to} (and the spam folder, the first time).`; }
        catch (ex) { out.className = "small error"; out.textContent = ex.message; }
        btn.disabled = false;
      });
    }

    if (tab === "slots") {
      const rows = await api("GET", "/api/staff/slots/templates");
      const groups = {};
      rows.forEach((t) => { (groups[`${t.mode}|${t.window_type}`] ||= []).push(t); });
      const groupName = { "lave_collects|hour": "LAVE collects · 1 hour", "lave_collects|saver": "LAVE collects · Saver" };
      pane.innerHTML = `<p class="muted">Capacity is how many bookings each window can take. Changes apply to new bookings. Charges are set under <a href="#/settings?tab=delivery">Collection &amp; delivery</a>.</p>
        ${ROUTE_DAY_NOTE}
        ${Object.entries(groups).filter(([k]) => groupName[k]).map(([k, list]) => {
          const times = [...new Set(list.map((t) => t.start + "–" + t.end))].sort();
          return `<section class="panel"><h2>${groupName[k] || k}</h2><div class="table-wrap"><table>
            <thead><tr><th>Window</th>${WEEKDAYS.map((d) => `<th>${d}</th>`).join("")}</tr></thead>
            <tbody>${times.map((tm) => {
              const cells = WEEKDAYS.map((_, wd) => list.find((t) => t.weekday === wd && t.start + "–" + t.end === tm));
              const any = cells.find(Boolean);
              return `<tr><td class="tag">${tm}</td>${cells.map((t) => `<td>${t ? `<input data-tpl="${t.id}" data-f="capacity" value="${t.active ? t.capacity : 0}" size="2" ${dis} aria-label="Capacity">` : `<span class="muted">–</span>`}</td>`).join("")}</tr>`;
            }).join("")}</tbody></table></div></section>`;
        }).join("")}`;
      pane.querySelectorAll("[data-tpl]").forEach((i) => i.addEventListener("change", act(() => {
        const n = Math.max(0, parseInt(i.value, 10) || 0);
        return api("PATCH", `/api/staff/slots/templates/${i.dataset.tpl}`, n ? { capacity: n, active: true } : { active: false });
      }, "Capacity saved")));
    }

    if (tab === "delivery") {
      const d = await api("GET", "/api/staff/delivery-settings");
      const p = (k) => (d[k] / 100).toFixed(2);
      const field = (k, label) => `<label>${label}<input name="${k}" value="${p(k)}" ${dis}></label>`;
      pane.innerHTML = `<form id="delivery" class="panel stack">
          <h2>Minimum order</h2>
          <p class="small muted">Items in a booking must come to at least this. Quotes count at their "from" price; curated packs can always be booked. Booked without a list? We charge up to the minimum at review. See <a href="#/profit">Profitability</a> for what each order earns.</p>
          <div class="form-grid">
            ${field("home_minimum_pence", "Home collection (£)")}
            ${field("dropoff_minimum_pence", "Atelier drop-off (£)")}
          </div>
          <h2>Charges</h2>
          <p class="small muted">One charge per booking covers collection and return. If either leg is one-hour, the one-hour charge applies, once.</p>
          <div class="form-grid">
            ${field("nonmember_saver_under_pence", "Non-member Saver (£)")}
            ${field("nonmember_one_hour_pence", "Non-member one-hour (£)")}
            ${field("essence_saver_pence", "Essence Saver (£)")}
            ${field("essence_one_hour_pence", "Essence one-hour (£)")}
            ${field("elevate_eclat_saver_pence", "Elevate & Éclat Saver (£)")}
            ${field("elevate_eclat_one_hour_pence", "Elevate & Éclat one-hour (£)")}
          </div>
          <h2>Missed visits</h2>
          <p class="small muted">A customer's first missed visit in any 12 months is rebooked free. After that, non-members pay the collection and delivery charge for that window, and members pay this.</p>
          <div class="form-grid">${field("member_missed_visit_pence", "Members, each missed visit (£)")}</div>
          <h2>Turnaround</h2>
          <div class="form-grid">
            <label>Returns open after (hours)<input name="turnaround_hours" type="number" min="1" value="${d.turnaround_hours}" ${dis}></label>
            <label style="grid-column:span 3">Categories confirmed per order (one per line; anything sold as a quote is always included)
              <textarea name="confirmed_categories" rows="4" ${dis}>${esc(d.confirmed_categories.join("\n"))}</textarea></label>
          </div>
          <h2>Reserved slots</h2>
          <p class="small muted">A chosen collection is kept while the customer shops, then released. Near the end, they can add more time with "Need more time?".</p>
          <div class="form-grid">
            <label>Keep a reserved slot for (minutes)<input name="hold_minutes" type="number" min="5" value="${d.hold_minutes}" ${dis}></label>
            <label>"Need more time?" adds (minutes)<input name="hold_extra_minutes" type="number" min="5" value="${d.hold_extra_minutes}" ${dis}></label>
          </div>
          <label class="check-label"><input type="checkbox" name="dropoff_enabled" ${d.dropoff_enabled ? "checked" : ""} ${dis}> Members can drop off at an atelier</label>
          ${isAdmin ? `<div><button class="btn primary">Save</button></div>` : ""}
        </form>
        <form id="credit-expiry" class="panel stack"><h2>LAVE account credit</h2>
          <p class="small muted">Money we owe a client after review goes to their LAVE account and is used on their next booking (or refunded to their card if they ask).</p>
          <label style="max-width:320px">Credit expires after (days; blank: never)<input name="days" type="number" min="1" value="${d.credit_expiry_days ?? ""}" ${dis}></label>
          ${isAdmin ? `<div><button class="btn">Save</button></div>` : ""}</form>
        <section class="panel"><h2>Driver on the way</h2><p class="small">When a visit is marked <strong>En route</strong> on Today, the client is told their driver is on the way:
          ${d.texts ? "by text message, or by email if they have no mobile number or the text fails." : "by email. To send text messages instead, add the LAVE_TWILIO_ settings in Render → lave-os → Environment."}</p>
          ${isAdmin ? `<form id="sms-test" class="row"><input name="phone" placeholder="Your mobile, e.g. 07700 900123" aria-label="Mobile number"><button class="btn">Send a test text</button></form>` : ""}</section>
        <section class="panel"><h2>Bank holidays</h2><p class="small muted">England &amp; Wales, from gov.uk (checked daily). No collections or returns on these days. Close other days under <a href="#/settings?tab=closures">Closures</a>.</p>
          <p>${d.bank_holidays.map((x) => D.format(parse(x))).join(" · ") || "None listed"}</p></section>`;
      pane.querySelector("#sms-test")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try { const r = await api("POST", "/api/staff/sms/test", { phone: e.target.phone.value }); toast(`Test text sent to ${r.sent_to}`); }
        catch (ex) { toast(ex.message, true); }
      });
      pane.querySelector("#credit-expiry").addEventListener("submit", act((e) => {
        e.preventDefault();
        return api("PUT", "/api/staff/credit-expiry", { days: e.target.days.value ? Number(e.target.days.value) : null });
      }, "Credit expiry saved"));
      pane.querySelector("#delivery").addEventListener("submit", act((e) => {
        e.preventDefault();
        const f = e.target, body = {};
        ["home_minimum_pence", "dropoff_minimum_pence", "nonmember_saver_under_pence", "nonmember_one_hour_pence", "essence_saver_pence", "essence_one_hour_pence",
          "elevate_eclat_saver_pence", "elevate_eclat_one_hour_pence", "member_missed_visit_pence"].forEach((k) => { body[k] = toPence(f[k].value); });
        body.turnaround_hours = Number(f.turnaround_hours.value);
        body.hold_minutes = Number(f.hold_minutes.value);
        body.hold_extra_minutes = Number(f.hold_extra_minutes.value);
        body.confirmed_categories = f.confirmed_categories.value.split("\n").map((x) => x.trim()).filter(Boolean);
        body.dropoff_enabled = f.dropoff_enabled.checked;
        return api("PUT", "/api/staff/delivery-settings", body);
      }, "Collection & delivery saved"));
    }

    if (tab === "routes") {
      const r = await api("GET", "/api/staff/routes");
      const DAYS6 = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
      const dayBoxes = (name, chosen) => DAYS6.map((d, i) => `<label class="check-label"><input type="checkbox" name="${name}" value="${i}" ${chosen.includes(i) ? "checked" : ""} ${dis}> ${d}</label>`).join(" ");
      const dayRow = (name, chosen) => `<span class="row" style="gap:16px;display:inline-flex;flex-wrap:wrap;vertical-align:middle">${dayBoxes(name, chosen)}</span>`;
      const zoneForm = (z, i) => `<fieldset class="panel stack" data-zone="${i}">
          <div class="form-grid">
            <label>Letter<input name="code" value="${esc(z.code || "")}" maxlength="4" required ${dis}></label>
            <label style="grid-column:span 2">Name<input name="name" value="${esc(z.name || "")}" required ${dis}></label>
            <label>Visits from<input name="start" type="time" value="${esc(z.start || "07:00")}" ${dis}></label>
            <label>Until<input name="end" type="time" value="${esc(z.end || "12:00")}" ${dis}></label>
            <label style="grid-column:1/-1">Streets and landmarks (for us)<input name="area" value="${esc(z.area || "")}" ${dis}></label>
            <label style="grid-column:1/-1">Postcode sectors (one per line, e.g. SW11 4)<textarea name="sectors" rows="3" ${dis}>${esc((z.sectors || []).join("\n"))}</textarea></label>
          </div>
          <p class="small">Own route days (leave all blank to use the shared days): ${dayRow("zdays" + i, z.days || [])}</p>
          <p class="small muted">${r.coverage.postcodes_by_zone[z.code] ?? 0} postcodes${r.zone_text[z.code] ? " · Customers see: " + esc(r.zone_text[z.code]) : ""}</p>
          ${isAdmin ? `<div><button type="button" class="btn link small" data-zone-del="${i}">Remove this zone</button></div>` : ""}
        </fieldset>`;
      const buildingForm = (b, i) => `<fieldset class="panel stack" data-building="${i}">
          <div class="form-grid">
            <label style="grid-column:span 2">Building<input name="name" value="${esc(b.name || "")}" required ${dis}></label>
            <label>Link name<input name="slug" value="${esc(b.slug || "")}" placeholder="from the name" ${dis}></label>
            <label style="grid-column:1/-1">Address (for us)<input name="address" value="${esc(b.address || "")}" ${dis}></label>
            <label>Visit from<input name="start" type="time" value="${esc(b.start || "10:00")}" ${dis}></label>
            <label>Until<input name="end" type="time" value="${esc(b.end || "12:00")}" ${dis}></label>
            <label>Cut-off (hours before)<input name="cutoff_hours" type="number" min="0" value="${b.cutoff_hours ?? 24}" ${dis}></label>
            <label>Concierge<input name="concierge" value="${esc(b.concierge || "")}" ${dis}></label>
            <label>Concierge phone<input name="concierge_phone" value="${esc(b.concierge_phone || "")}" ${dis}></label>
            <label style="grid-column:1/-1">Building postcodes (one per line, e.g. SW11 7BZ)<textarea name="postcodes" rows="2" ${dis}>${esc((b.postcodes || []).join("\n"))}</textarea></label>
          </div>
          <p class="small">Visit days (two a week, 48 hours apart): ${dayRow("bdays" + i, b.days || [])}</p>
          <label class="check-label"><input type="checkbox" name="active" ${b.active !== false ? "checked" : ""} ${dis}> Active</label>
          ${b.slug ? `<p class="small">Resident sign-up link: <a href="/buildings/${esc(b.slug)}/" target="_blank" rel="noopener">lavelondon.com/buildings/${esc(b.slug)}/</a> · <button type="button" class="btn link small" data-pack="${esc(b.slug)}">Pack lists</button></p>` : ""}
          ${isAdmin ? `<div><button type="button" class="btn link small" data-building-del="${i}">Remove this building</button></div>` : ""}
          <div data-pack-out="${esc(b.slug || "")}"></div>
        </fieldset>`;
      let zones = r.zones.map((z) => ({ ...z }));
      let buildings = (r.buildings || []).map((b) => ({ ...b }));
      const draw = () => {
        pane.innerHTML = `<form id="routes" class="stack">
          <section class="panel stack"><h2>Route days</h2>
            <p class="small muted">Customers can only book collections and returns on route days, and only in their zone's hours. A window belongs to a zone when it starts inside the zone's hours. Returns come on the next route day, from the start of the zone's hours. Staff can still book any day from a client's page.</p>
            <label class="check-label"><input type="checkbox" name="enabled" ${r.enabled ? "checked" : ""} ${dis}> Zones and route days are on</label>
            <p>Shared route days: ${dayRow("days", r.days)}</p>
            <p class="small muted">Plan: Tuesday, Thursday and Saturday at launch, 48 hours apart. A route day runs with 8 or more paid orders. Once a zone passes about 16 orders a day, give it its own days (A first, on Monday, Wednesday and Friday).</p>
          </section>
          <section class="panel stack"><h2>Provisional days</h2>
            <p class="small muted">A route day is provisional until it has enough collections booked (every zone together). Customers see "Provisional", "Confirmed" or "Popular" when they book. A day that misses its cut-off stops taking new collections, unless you run it anyway below.</p>
            <div class="form-grid">
              <label>Collections a day needs<input name="min_orders" type="number" min="1" value="${r.min_orders}" ${dis}></label>
              <label>Cut-off: days before<input name="confirm_days_before" type="number" min="0" value="${r.confirm_days_before}" ${dis}></label>
              <label>Cut-off: time<input name="confirm_time" type="time" value="${esc(r.confirm_time)}" ${dis}></label>
              <label>"Popular" from (collections)<input name="popular_at" type="number" min="1" value="${r.popular_at}" ${dis}></label>
              <label>Quiet below (collections)<input name="quiet_below" type="number" min="0" value="${r.quiet_below}" ${dis}></label>
              <label>Quiet-day surcharge (£, 0: off)<input name="quiet_surcharge" value="${(r.quiet_surcharge_pence / 100).toFixed(2)}" ${dis}></label>
            </div>
            <div class="table-wrap"><table><thead><tr><th>Route day</th><th class="num">Collections</th><th>Status</th><th>Cut-off</th><th></th></tr></thead>
              <tbody>${r.board.map((b) => `<tr><td>${esc(D.format(parse(b.day)))}</td><td class="num">${b.orders} / ${r.min_orders}</td>
                <td>${b.popular ? "Popular" : b.status === "confirmed" ? "Confirmed" : b.status === "provisional" ? "Provisional" : `<span class="error">Short: not taking collections</span>`}${b.quiet ? ' <span class="small muted">(quiet)</span>' : ""}</td>
                <td class="small muted">${esc(D.format(parse(b.confirm_by)))}, ${esc(T.format(parse(b.confirm_by)))}</td>
                <td>${isAdmin ? (r.run_anyway.includes(b.day) ? `<button type="button" class="btn sm" data-run="${b.day}" data-on="0">Stop running anyway</button>` : b.orders < r.min_orders ? `<button type="button" class="btn sm" data-run="${b.day}" data-on="1">Run anyway</button>` : "") : ""}</td></tr>`).join("")}</tbody></table></div>
          </section>
          <section class="panel stack"><h2>The evening before</h2>
            <p class="small muted">The next day's run is planned zone by zone, and each customer is told a one-hour arrival time inside the window they booked. On the day, the customer two stops on gets a "your driver is two stops away" text. See the run on Today.</p>
            <div class="form-grid">
              <label>Minutes per stop (door and drive)<input name="minutes_per_stop" type="number" min="5" value="${r.minutes_per_stop}" ${dis}></label>
              <label>Send arrival times at<input name="send_eta_at" type="time" value="${esc(r.send_eta_at)}" ${dis}></label>
            </div>
            <h3>Partner turnaround</h3>
            <p class="small muted">Bags reach the partner's evening drop-off on the collection day. A return booked before they can be back shows on Today as at risk, with the route day it can really make.</p>
            <div class="form-grid">
              <label>Hand-off time on the collection day<input name="handover_time" type="time" value="${esc(r.handover_time)}" ${dis}></label>
              <label>Partner turnaround (hours)<input name="partner_hours" type="number" min="1" value="${r.partner_hours}" ${dis}></label>
            </div>
          </section>
          <h2>Zones</h2>
          ${zones.map(zoneForm).join("")}
          <h2>Partner buildings</h2>
          <p class="small muted">Concierge buildings get fixed visits instead of their zone's route days, and always run (no 8-collection rule). Residents are recognised by the building's postcode, can choose "Leave at concierge", and book by the cut-off.</p>
          ${buildings.map(buildingForm).join("") || `<p class="empty">No partner buildings yet.</p>`}
          ${isAdmin ? `<div class="row"><button type="button" class="btn" id="zone-add">Add a zone</button><button type="button" class="btn" id="building-add">Add a building</button><button class="btn primary">Save</button></div>` : ""}
        </form>
        <section class="panel stack"><h2>How the area splits</h2>
          ${r.coverage.unassigned.length ? `<p class="notice">Not in any zone, so customers there see every route day at any time: ${r.coverage.unassigned.map(esc).join(", ")}</p>` : `<p class="ok small">Every sector in the area is in a zone.</p>`}
          ${r.coverage.outside_area.length ? `<p class="notice small">In a zone but not in the service area: ${r.coverage.outside_area.map(esc).join(", ")}</p>` : ""}
          <div class="table-wrap"><table><thead><tr><th>Sector</th><th class="num">Postcodes</th><th>Zone</th></tr></thead>
            <tbody>${r.coverage.sectors.map((x) => `<tr><td class="tag">${esc(x.sector)}</td><td class="num">${x.postcodes}</td><td>${x.zone ? esc(x.zone + " · " + (zones.find((z) => z.code === x.zone)?.name || "")) : `<span class="muted">None</span>`}</td></tr>`).join("")}</tbody></table></div>
        </section>`;
        const f = pane.querySelector("#routes");
        const read = () => zones.map((_, i) => {
          const box = f.querySelector(`[data-zone="${i}"]`), v = (n) => box.querySelector(`[name="${n}"]`).value;
          return { code: v("code"), name: v("name"), area: v("area"), start: v("start"), end: v("end"),
            sectors: v("sectors").split("\n").map((x) => x.trim()).filter(Boolean),
            days: [...box.querySelectorAll(`[name="zdays${i}"]:checked`)].map((x) => Number(x.value)) };
        });
        const readB = () => buildings.map((_, i) => {
          const box = f.querySelector(`[data-building="${i}"]`), v = (n) => box.querySelector(`[name="${n}"]`).value;
          return { name: v("name"), slug: v("slug"), address: v("address"), start: v("start"), end: v("end"), cutoff_hours: Number(v("cutoff_hours")),
            concierge: v("concierge"), concierge_phone: v("concierge_phone"), active: box.querySelector('[name="active"]').checked,
            postcodes: v("postcodes").split("\n").map((x) => x.trim()).filter(Boolean),
            days: [...box.querySelectorAll(`[name="bdays${i}"]:checked`)].map((x) => Number(x.value)) };
        });
        f.querySelector("#zone-add")?.addEventListener("click", () => { zones = read(); buildings = readB(); zones.push({ code: "", name: "", start: "07:00", end: "12:00", sectors: [], days: [] }); draw(); });
        f.querySelector("#building-add")?.addEventListener("click", () => { zones = read(); buildings = [...readB(), { name: "", start: "10:00", end: "12:00", cutoff_hours: 24, postcodes: [], days: [1, 3], active: true }]; draw(); });
        f.querySelectorAll("[data-building-del]").forEach((b) => b.addEventListener("click", () => { zones = read(); buildings = readB().filter((_, i) => i !== Number(b.dataset.buildingDel)); draw(); }));
        f.querySelectorAll("[data-pack]").forEach((btn) => btn.addEventListener("click", async () => {
          const out = f.querySelector(`[data-pack-out="${btn.dataset.pack}"]`);
          try {
            const v = await api("GET", `/api/staff/buildings/${btn.dataset.pack}/visits`);
            out.innerHTML = v.visits.map((x) => `<h3>${esc(D.format(parse(x.day)))}</h3>${x.stops.length ? `<div class="table-wrap"><table><thead><tr><th>Resident</th><th>Flat</th><th>Take</th><th>Bags</th><th>Concierge</th><th>Order</th></tr></thead>
              <tbody>${x.stops.map((s) => `<tr><td>${esc(s.client)}</td><td>${esc(s.flat)}</td><td>${s.kind === "collection" ? "Collect" : "Return"}</td><td class="small">${s.bag_codes.map(esc).join(", ") || "–"}</td><td>${s.concierge ? "Leave at desk" : "Hand to resident"}</td>
                <td>${s.order_id ? `<a href="#/orders/${s.order_id}">${esc(s.order_ref)}</a>` : ""}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty small">Nothing booked yet.</p>`}`).join("");
          } catch (e) { toast(e.message, true); }
        }));
        f.querySelectorAll("[data-zone-del]").forEach((b) => b.addEventListener("click", () => { buildings = readB(); zones = read().filter((_, i) => i !== Number(b.dataset.zoneDel)); draw(); }));
        f.addEventListener("submit", act((e) => {
          e.preventDefault();
          return api("PUT", "/api/staff/routes", { enabled: f.enabled.checked, zones: read(), buildings: readB(),
            days: [...f.querySelectorAll('[name="days"]:checked')].map((x) => Number(x.value)),
            min_orders: Number(f.min_orders.value), confirm_days_before: Number(f.confirm_days_before.value), confirm_time: f.confirm_time.value,
            popular_at: Number(f.popular_at.value), quiet_below: Number(f.quiet_below.value), quiet_surcharge_pence: toPence(f.quiet_surcharge.value),
            minutes_per_stop: Number(f.minutes_per_stop.value), send_eta_at: f.send_eta_at.value,
            handover_time: f.handover_time.value, partner_hours: Number(f.partner_hours.value) });
        }, "Zones and route days saved"));
        f.querySelectorAll("[data-run]").forEach((b) => b.addEventListener("click", act(() => {
          const days = new Set(r.run_anyway);
          if (b.dataset.on === "1") days.add(b.dataset.run); else days.delete(b.dataset.run);
          return api("PUT", "/api/staff/routes", { run_anyway: [...days] });
        }, "Saved")));
      };
      draw();
    }

    if (tab === "area") {
      const [a, wl] = await Promise.all([api("GET", "/api/staff/area"), api("GET", "/api/staff/area/waitlist")]);
      pane.innerHTML = `<section class="panel stack"><h2>Where we collect and deliver</h2>
          <p>${a.postcodes.toLocaleString("en-GB")} postcodes: ${a.districts.map((x) => `${esc(x.district)} (${x.postcodes})`).join(", ")}${a.sectors.length ? `, plus whole sectors ${a.sectors.map((x) => esc(x.sector)).join(", ")}` : ""}.</p>
          <form id="area-check" class="row"><input name="postcode" placeholder="Check a postcode" aria-label="Postcode"><button class="btn">Check</button><span class="small" id="area-result" role="status"></span></form>
          ${isAdmin ? `<form id="area-add" class="stack"><label>Add postcodes or whole sectors (one per line, e.g. SW4 9AS or SW4 9)<textarea name="entries" rows="3"></textarea></label><div><button class="btn primary">Add to the area</button></div></form>` : ""}
          ${a.sectors.length || a.added.length ? `<div class="table-wrap"><table><thead><tr><th>Added</th><th>By</th><th></th></tr></thead><tbody>
            ${[...a.sectors.map((x) => [x.sector + " (whole sector)", x.added_by, x.sector]), ...a.added.map((x) => [x.postcode, x.added_by, x.postcode])].map(([l, by, key]) =>
              `<tr><td>${esc(l)}</td><td class="small muted">${esc(by)}</td><td>${isAdmin ? `<button class="link small" data-area-del="${esc(key)}">Remove</button>` : ""}</td></tr>`).join("")}</tbody></table></div>` : ""}
        </section>
        <section class="panel stack"><h2>Waitlist</h2>
          ${a.waitlist_by_district.length ? `<p>Demand by district: ${a.waitlist_by_district.map((x) => `<strong>${esc(x.district)}</strong> ${x.people}`).join(" · ")}</p>` : ""}
          ${wl.length ? `<div class="table-wrap"><table><thead><tr><th>Date</th><th>Name</th><th>Email</th><th>Phone</th><th>Postcode</th><th>Wants</th></tr></thead><tbody>
            ${wl.map((w) => `<tr><td class="small">${D.format(parse(w.created_at))}</td><td>${esc(w.name)}</td><td>${esc(w.email)}</td><td>${esc(w.phone)}</td><td>${esc(w.postcode)}</td><td class="small">${esc(w.services.join(", "))}</td></tr>`).join("")}</tbody></table></div>`
            : `<p class="empty">No one on the waitlist yet.</p>`}
        </section>`;
      pane.querySelector("#area-check").addEventListener("submit", async (e) => {
        e.preventDefault();
        const r = await api("GET", "/api/staff/area/check?postcode=" + encodeURIComponent(e.target.postcode.value));
        pane.querySelector("#area-result").textContent = `${r.postcode}: ${r.in_zone ? "in our area" : "not yet in our area"}`;
      });
      pane.querySelector("#area-add")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const r = await api("POST", "/api/staff/area", { entries: e.target.entries.value });
          toast(`Added ${r.postcodes.length} postcode${r.postcodes.length === 1 ? "" : "s"}${r.sectors.length ? ` and ${r.sectors.length} sector${r.sectors.length === 1 ? "" : "s"}` : ""}${r.skipped.length ? `. Not postcodes: ${r.skipped.join(", ")}` : ""}`, !!r.skipped.length);
          route();
        } catch (ex) { toast(ex.message, true); }
      });
      pane.querySelectorAll("[data-area-del]").forEach((b) => b.addEventListener("click", act(() => api("DELETE", "/api/staff/area/" + encodeURIComponent(b.dataset.areaDel)), "Removed from the area")));
    }

    if (tab === "ateliers") {
      const list = await api("GET", "/api/staff/ateliers");
      const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
      const form = (a = {}) => `
        <div class="form-grid">
          <label style="grid-column:span 2">Name<input name="name" required value="${esc(a.name || "")}" placeholder="LAVE Atelier, Battersea Power Station" ${dis}></label>
          <label style="grid-column:span 2">Address<input name="address" value="${esc(a.address || "")}" ${dis}></label>
          <label>Postcode<input name="postcode" value="${esc(a.postcode || "")}" ${dis}></label>
          <label>Status<select name="status" ${dis}>${["active", "paused", "retired"].map((s) => `<option ${a.status === s ? "selected" : ""}>${s}</option>`).join("")}</select></label>
          <label>Open from<input type="date" name="available_from" value="${a.available_from || ""}" ${dis}></label>
          <label>Open until<input type="date" name="available_to" value="${a.available_to || ""}" ${dis}></label>
          <label>Drop-offs a day (blank: no limit)<input type="number" min="0" name="daily_capacity" value="${a.daily_capacity ?? ""}" ${dis}></label>
          <label class="check-label"><input type="checkbox" name="members_only" ${a.members_only !== false ? "checked" : ""} ${dis}> Members only</label>
          <label style="grid-column:span 2">Map link<input name="map_link" value="${esc(a.map_link || "")}" ${dis}></label>
          <label style="grid-column:1/-1">Access instructions<input name="access_instructions" value="${esc(a.access_instructions || "")}" placeholder="Concierge desk, Building 3. Ask for the LAVE drop box." ${dis}></label>
        </div>
        <div class="table-wrap"><table><thead><tr><th>Opening hours</th><th>Opens</th><th>Closes</th></tr></thead><tbody>
          ${DAYS.map((d, i) => { const h = (a.weekly_hours || {})[i] || []; return `<tr><td>${d}</td><td><input type="time" name="open_${i}" value="${h[0] || ""}" ${dis}></td><td><input type="time" name="close_${i}" value="${h[1] || ""}" ${dis}></td></tr>`; }).join("")}
        </tbody></table></div>
        <label>Closed on (one date per line, YYYY-MM-DD)<textarea name="closure_dates" rows="2" ${dis}>${esc((a.closure_dates || []).join("\n"))}</textarea></label>`;
      const body = (f) => {
        const hours = {};
        for (let i = 0; i < 7; i++) if (f["open_" + i].value && f["close_" + i].value) hours[i] = [f["open_" + i].value, f["close_" + i].value];
        return { name: f.name.value, address: f.address.value, postcode: f.postcode.value, status: f.status.value,
          available_from: f.available_from.value || null, available_to: f.available_to.value || null,
          daily_capacity: f.daily_capacity.value ? Number(f.daily_capacity.value) : 0, members_only: f.members_only.checked,
          map_link: f.map_link.value, access_instructions: f.access_instructions.value, weekly_hours: hours,
          closure_dates: f.closure_dates.value.split(/[\n,]+/).map((x) => x.trim()).filter(Boolean) };
      };
      pane.innerHTML = `<p class="muted">Members can drop items off at these ateliers instead of booking a home collection. Ateliers don't hand items back: everything comes home by delivery.</p>
        ${list.map((a) => `<details class="panel"><summary><strong>${esc(a.name)}</strong> <span class="pill ${{ active: "ok", paused: "warn", retired: "err" }[a.status] || ""}">${esc(a.status)}</span> <span class="small muted">${esc(a.hours_text || "No opening hours")}</span></summary>
          <form class="stack" data-atelier="${a.id}" style="margin-top:12px">${form(a)}
            <div class="warn-box" hidden></div>
            ${isAdmin ? `<div class="row"><button class="btn primary">Save</button><button class="btn ghost" type="button" data-history>Change history</button><button class="btn danger" type="button" data-delete>Delete</button></div>` : ""}
            <div class="history small" hidden></div></form></details>`).join("") || `<p class="empty">No ateliers yet.</p>`}
        ${isAdmin ? `<details class="panel"><summary><strong>+ Add an atelier</strong></summary><form id="atelier-add" class="stack" style="margin-top:12px">${form({ status: "active", members_only: true })}<div><button class="btn primary">Add atelier</button></div></form></details>` : ""}`;
      pane.querySelector("#atelier-add")?.addEventListener("submit", act((e) => { e.preventDefault(); return api("POST", "/api/staff/ateliers", body(e.target)); }, "Atelier added"));
      pane.querySelectorAll("form[data-atelier]").forEach((f) => {
        const id = f.dataset.atelier, warn = f.querySelector(".warn-box");
        const save = async (confirm) => {
          try {
            const r = await api("PATCH", `/api/staff/ateliers/${id}`, { ...body(f), confirm });
            if (!r.applied) {
              warn.hidden = false;
              warn.innerHTML = `<p class="notice"><strong>${r.affected.length} booked drop-off${r.affected.length === 1 ? "" : "s"} would be affected.</strong> Offer these members another atelier or a home collection:</p>
                <ul class="plain-list">${r.affected.map((x) => `<li>${esc(x.client)} · ${D.format(parse(x.day))} · ${esc(x.ref)} · ${esc(x.email)}${x.phone ? " · " + esc(x.phone) : ""}</li>`).join("")}</ul>
                <div class="row"><button class="btn danger" type="button" data-apply>Save anyway</button></div>`;
              warn.querySelector("[data-apply]").addEventListener("click", () => save(true));
              return;
            }
            toast(r.affected.length ? `Saved. ${r.affected.length} members need another arrangement.` : "Atelier saved", !!r.affected.length);
            route();
          } catch (ex) { toast(ex.message, true); }
        };
        f.addEventListener("submit", (e) => { e.preventDefault(); save(false); });
        f.querySelector("[data-delete]")?.addEventListener("click", act(() => api("DELETE", `/api/staff/ateliers/${id}`), "Atelier deleted"));
        f.querySelector("[data-history]")?.addEventListener("click", async () => {
          const h = f.querySelector(".history");
          const rows = await api("GET", `/api/staff/ateliers/${id}/history`);
          h.hidden = false;
          h.innerHTML = rows.map((x) => `<p><span class="muted">${x.at ? DT.format(parse(x.at)) : ""} · ${esc(x.by)}</span><br>${esc(x.what)}</p>`).join("") || "No changes yet.";
        });
      });
    }

    if (tab === "closures") {
      const rows = await api("GET", "/api/staff/slots/blackouts");
      pane.innerHTML = `${isAdmin ? `<form id="close-add" class="panel form-grid"><label>Day<input type="date" name="day" required></label><label style="grid-column:span 2">Reason<input name="reason" placeholder="Bank holiday"></label><button class="btn primary">Close this day</button></form>` : ""}
        ${rows.length ? `<div class="table-wrap"><table><thead><tr><th>Day</th><th>Reason</th><th></th></tr></thead><tbody>${rows.map((b) => `<tr><td>${D.format(parse(b.day))}</td><td>${esc(b.reason)}</td><td>${isAdmin ? `<button class="link small" data-reopen="${b.id}">Reopen</button>` : ""}</td></tr>`).join("")}</tbody></table></div>` : `<p class="empty">No upcoming closures.</p>`}`;
      pane.querySelector("#close-add")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const r = await api("POST", "/api/staff/slots/blackouts", Object.fromEntries(new FormData(e.target).entries()));
          toast(r.existing_bookings ? `Closed. ${r.existing_bookings} existing bookings on that day need rearranging.` : "Day closed", !!r.existing_bookings);
          route();
        } catch (ex) { toast(ex.message, true); }
      });
      pane.querySelectorAll("[data-reopen]").forEach((b) => b.addEventListener("click", act(() => api("DELETE", `/api/staff/slots/blackouts/${b.dataset.reopen}`), "Reopened")));
    }

    if (tab === "security") {
      const who = await api("GET", "/api/staff/me");
      me = { ...me, ...who };
      if (!who.two_step) { await twoStepSetup(pane); return; }
      pane.innerHTML = `<section class="panel stack" style="max-width:560px"><h2>Two-step sign-in</h2>
          <p class="ok">On. You'll be asked for a code from your authenticator app each time you sign in.</p>
          <p class="small muted">${who.recovery_codes_left} recovery code${who.recovery_codes_left === 1 ? "" : "s"} left.</p>
          ${who.two_step_required ? `<p class="small muted">Required for everyone. To move it to a new phone, ask an admin to reset it.</p>`
            : `<form id="ts-off" class="row"><input name="code" placeholder="Current code" inputmode="numeric" aria-label="Current code"><button class="btn">Turn off</button></form>`}
        </section>`;
      pane.querySelector("#ts-off")?.addEventListener("submit", act((e) => { e.preventDefault(); return api("POST", "/api/staff/auth/two-step/off", { code: e.target.code.value }).then((x) => { me = { ...me, ...x }; }); }, "Two-step sign-in turned off"));
    }

    if (tab === "system" && isAdmin) {
      const x = await api("GET", "/api/staff/system"), b = x.backup;
      const on = (v, yes, no) => v ? `<span class="ok">${yes}</span>` : `<span class="warn-text">${no}</span>`;
      const size = (n) => n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : (n / 1e6).toFixed(1) + " MB";
      pane.innerHTML = `<section class="panel stack"><h2>Visitors</h2>
          <p>${on(x.analytics, "Cloudflare Web Analytics is on.", "Not set up yet.")} ${x.analytics ? `See visitors at dash.cloudflare.com → Analytics &amp; Logs → Web Analytics.` : `Add LAVE_CF_ANALYTICS_TOKEN in Render (see LAUNCH.md, "Analytics").`}</p></section>
        <section class="panel stack"><h2>Alerts</h2>
          <p>Website errors and failed background jobs are emailed to <strong>${esc(x.alert_email)}</strong>, at most once every 30 minutes for each kind of problem.${x.email ? "" : ` <span class="warn-text">Email sending isn't set up, so alerts can't go out.</span>`}</p>
          <div class="row"><button class="btn sm" id="test-alert">Send a test alert</button></div>
          <p class="small">Is the website up? That needs a watcher outside it: a free UptimeRobot monitor on <span class="tag">${esc(x.health_url)}</span> every 5 minutes (LAUNCH.md, "Uptime").</p>
          <h3>Recent problems</h3>
          ${x.problems.length ? `<ul class="timeline">${x.problems.map((p) => `<li><span class="small muted">${DT.format(parse(p.at))}</span><span><strong>${esc(p.kind)}</strong><br><span class="small">${esc(p.detail.split("\n").slice(0, 3).join(" · "))}</span></span></li>`).join("")}</ul>` : `<p class="small muted">None since the website last restarted.</p>`}</section>
        <section class="panel stack"><h2>Photo backups</h2>
          ${!x.photos_in_bucket ? `<p class="small muted">Photos aren't in R2 on this machine.</p>` : b.configured
            ? `<p>${on(!b.error, "Weekly copy to", "The last copy failed:")} ${b.error ? esc(b.error) : `<strong>${esc(b.bucket)}</strong>, keeping the newest ${b.keep}.`}</p>
               ${b.finished_at ? `<p class="small">Last copy: ${DT.format(parse(b.finished_at))}, ${b.photos} photos (${size(b.bytes || 0)})${b.removed_folders?.length ? `; removed ${b.removed_folders.length} older cop${b.removed_folders.length === 1 ? "y" : "ies"}` : ""}.</p>` : `<p class="small muted">${b.running ? "Copying now…" : "No copy yet: the first runs within a day."}</p>`}
               <div class="row"><button class="btn sm" id="backup-now">Back up now</button></div>`
            : `<p class="warn-text">Not set up yet.</p><p class="small">Create a second R2 bucket (e.g. lave-media-backup), give the R2 API token access to it, then add LAVE_STORAGE_BACKUP_BUCKET in Render (LAUNCH.md, "Photo backups").</p>`}</section>
        <section class="panel"><h2>Other services</h2><dl class="kv">
          <dt>Email</dt><dd>${on(x.email, "Sending (Resend)", "Not set up")}</dd>
          <dt>Text messages</dt><dd>${on(x.texts, "Sending (Twilio)", "Not set up: driver messages go by email")}</dd>
          <dt>Sign-up bot check</dt><dd>${on(x.turnstile, "Cloudflare Turnstile on", "Turnstile off (other checks still run)")}</dd></dl></section>`;
      pane.querySelector("#test-alert").addEventListener("click", async () => {
        try { const r = await api("POST", "/api/staff/system/test-alert"); toast(r.sent ? `Test alert sent to ${r.to}` : "Not sent: check email settings", !r.sent); } catch (e) { toast(e.message, true); }
      });
      pane.querySelector("#backup-now")?.addEventListener("click", act(() => api("POST", "/api/staff/system/backup"), "Backup started. Refresh in a minute."));
    }

    if (tab === "team" && isAdmin) {
      const rows = await api("GET", "/api/staff/team");
      const who = await api("GET", "/api/staff/me");
      pane.innerHTML = `<section class="panel row between"><span><strong>Two-step sign-in</strong> <span class="small muted">${who.two_step_required ? "Required for everyone: anyone without it sets it up at their next sign-in." : "Optional: each person turns it on under Settings → Two-step sign-in."}</span></span>
          <button class="btn sm" id="ts-require">${who.two_step_required ? "Make it optional" : "Require it for everyone"}</button></section>
        <div class="table-wrap"><table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Active</th><th>Two-step</th></tr></thead>
        <tbody>${rows.map((s) => `<tr><td>${esc(s.name)}</td><td>${esc(s.email)}</td>
          <td><select data-role="${s.id}" aria-label="Role">${["admin", "operator", "driver"].map((r) => `<option ${s.role === r ? "selected" : ""}>${r}</option>`).join("")}</select></td>
          <td><input type="checkbox" data-active="${s.id}" ${s.active ? "checked" : ""} aria-label="Active"></td>
          <td>${s.two_step ? `${pill("on")} <button class="link small" data-ts-reset="${s.id}">Reset</button>` : `<span class="muted small">Off</span>`}</td></tr>`).join("")}</tbody></table></div>
        <form id="team-add" class="panel form-grid"><label>Name<input name="name" required></label><label>Email<input name="email" type="email" required></label>
          <label>Temporary password<input name="password" type="text" minlength="10" required></label>
          <label>Role<select name="role"><option>operator</option><option>driver</option><option>admin</option></select></label><button class="btn primary">Add team member</button></form>`;
      pane.querySelectorAll("[data-role]").forEach((s) => s.addEventListener("change", act(() => api("PATCH", `/api/staff/team/${s.dataset.role}`, { role: s.value }), "Role updated")));
      pane.querySelector("#ts-require").addEventListener("click", act(() => api("PUT", "/api/staff/team/two-step-required", { on: !who.two_step_required }), who.two_step_required ? "Two-step sign-in is now optional" : "Two-step sign-in is now required"));
      pane.querySelectorAll("[data-ts-reset]").forEach((b) => b.addEventListener("click", act(() => api("POST", `/api/staff/team/${b.dataset.tsReset}/two-step/reset`), "Reset: they'll set it up again")));
      pane.querySelectorAll("[data-active]").forEach((i) => i.addEventListener("change", act(() => api("PATCH", `/api/staff/team/${i.dataset.active}`, { active: i.checked }), "Updated")));
      pane.querySelector("#team-add").addEventListener("submit", act((e) => { e.preventDefault(); return api("POST", "/api/staff/team", Object.fromEntries(new FormData(e.target).entries())); }, "Team member added"));
    }
  }

  /* Profitability: what orders earn, what route days cost, and the settings that move both. */

  async function viewJourney() {
    const c = shell("journey", "Customer journey");
    const [J, E] = await Promise.all([api("GET", "/api/staff/journey"), api("GET", "/api/staff/journey/emails")]);
    const F = J.feedback, S = J.settings, isAdmin = me.role === "admin";
    const stars = (n) => "★".repeat(n) + "☆".repeat(5 - n);
    const when = (iso) => iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
    const tile = (value, label, note) => `<div class="stat-tile"><strong>${value ?? "–"}</strong><span>${esc(label)}</span>${note ? `<small class="muted">${esc(note)}</small>` : ""}</div>`;
    c.innerHTML = `
      <section class="stack"><h2>At a glance</h2>
        <div class="stat-tiles">
          ${tile(F.average == null ? null : F.average.toFixed(1) + " / 5", "Average feedback", `${F.answered} of ${F.asked} answered`)}
          ${tile(`${J.founding.taken} / ${J.founding.cap}`, "Founding members", J.founding.open ? `${J.founding.left} places left` : "All places taken")}
          ${tile(J.referrals.joined, "Joined through an invite", `${J.referrals.rewarded} ${J.referrals.rewarded === 1 ? "inviter" : "inviters"} thanked`)}
        </div>
      </section>
      <section class="panel"><h2>How did we do?</h2>
        <p class="small muted">Asked once per order, 24 hours after delivery. A score of 3 or less is also emailed to you.</p>
        ${F.items.length ? `<div class="table-wrap"><table><thead><tr><th>Answered</th><th>Order</th><th>Client</th><th>Score</th><th>Note</th></tr></thead><tbody>
          ${F.items.map((r) => `<tr class="${r.score <= 3 ? "warn-row" : ""}"><td>${when(r.answered_at)}</td><td><a class="link" href="#/orders/${r.order_id}">${esc(r.ref)}</a></td>
            <td><a class="link" href="#/clients/${r.client_id}">${esc(r.client)}</a></td><td title="${r.score} out of 5">${stars(r.score)}</td><td>${esc(r.note || "")}</td></tr>`).join("")}
        </tbody></table></div>` : `<p class="muted">No answers yet.</p>`}
      </section>
      <section class="panel"><h2>Emails</h2>
        <p class="small muted">The emails clients get along the way. Open one to change its wording and see how it looks.</p>
        <div class="table-wrap"><table><thead><tr><th>Email</th><th>Sent</th><th></th></tr></thead><tbody>
          ${E.emails.map((m) => `<tr><td><a class="link" href="#/journey/emails/${m.key}">${esc(m.name)}</a>${m.edited ? ` <span class="pill">Edited</span>` : ""}</td>
            <td class="muted">${esc(m.when)}</td><td><a class="btn sm" href="#/journey/emails/${m.key}">${isAdmin ? "Edit" : "View"}</a></td></tr>`).join("")}
        </tbody></table></div>
      </section>
      <section class="panel"><h2>Settings</h2>
        <form id="journey-settings" class="stack">
          <div class="row">
            <label>Founding places<input name="founding_cap" type="number" min="0" value="${S.founding_cap}" ${isAdmin ? "" : "disabled"}></label>
            <label>Friend's credit (£)<input name="friend" type="number" min="0" step="0.01" value="${(S.friend_credit_pence / 100).toFixed(2)}" ${isAdmin ? "" : "disabled"}></label>
            <label>Inviter's credit (£)<input name="inviter" type="number" min="0" step="0.01" value="${(S.inviter_credit_pence / 100).toFixed(2)}" ${isAdmin ? "" : "disabled"}></label>
          </div>
          <p class="small muted">Google review link: ${S.google_review_url ? `<a class="link" href="${esc(S.google_review_url)}" target="_blank" rel="noopener">set</a>` : "not set"}. Founding members keep their Stripe price while they stay.</p>
          ${isAdmin ? `<div><button class="btn">Save</button></div>` : ""}
        </form>
      </section>`;
    if (isAdmin) document.getElementById("journey-settings").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.target;
      act(() => api("PUT", "/api/staff/journey/settings", { founding_cap: Number(f.founding_cap.value),
        friend_credit_pence: Math.round(Number(f.friend.value) * 100), inviter_credit_pence: Math.round(Number(f.inviter.value) * 100) }), "Saved")();
    });
  }

  /* Partners: outsourcing processors. Profiles and onboarding (phase 1); terms and rate cards are admin-only. */

  const PARTNER_STATUS = { prospect: "Prospect", onboarding: "Onboarding", testing: "Testing", approved: "Approved", paused: "Paused", ended: "Ended" };
  const PARTNER_ROLE = { primary: "Primary", secondary: "Secondary / continuity", specialist: "Specialist" };
  const partnerPill = (s) => `<span class="pill ${s === "approved" ? "ok" : s === "paused" || s === "ended" ? "" : "warn"}">${esc(PARTNER_STATUS[s] || s)}</span>`;
  const shortDate = (iso) => iso ? new Date(iso + (iso.length === 10 ? "T12:00:00" : "")).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "";

  async function viewPartners() {
    const P = await api("GET", "/api/staff/partners");
    const c = shell("partners", "Partners", `<a class="btn primary" href="#/partners/batches">Batches</a>${P.admin ? ` <a class="btn" href="#/partners/statements">Statements</a> <button class="btn" id="partner-new">Add partner</button>` : ""}`);
    c.innerHTML = `
      ${P.expiring.length ? `<div class="notice stack"><strong>Expiring soon</strong>${P.expiring.map((e) =>
        `<span><a class="link" href="#/partners/${e.partner_id}">${esc(e.partner)}</a>: ${esc(e.what)} ${e.expired ? "expired" : "expires"} ${shortDate(e.expires)}</span>`).join("")}</div>` : ""}
      <section class="panel"><h2>Processing partners</h2>
        <p class="small muted">Dry cleaners and specialists LAVE sends items to. Partners never see client details: only LAVE tags. A partner can receive items once it's approved.</p>
        ${P.partners.length ? `<div class="table-wrap"><table><thead><tr><th>Partner</th><th>Role</th><th>Status</th><th>Onboarding</th><th>Turnaround</th><th>At partner</th>${P.admin ? "<th>Pricing</th>" : ""}<th>Contact</th></tr></thead><tbody>
          ${P.partners.map((p) => `<tr><td><a class="link" href="#/partners/${p.id}">${esc(p.name)}</a></td><td>${esc(PARTNER_ROLE[p.role] || p.role)}</td>
            <td>${partnerPill(p.status)}</td><td>${p.onboarding.done} of ${p.onboarding.of}</td><td>${p.turnaround_days ? `${p.turnaround_days} days` : "–"}</td>
            <td>${p.at_partner || "–"}${p.overdue ? ` <span class="pill err">${p.overdue} overdue</span>` : ""}</td>
            ${P.admin ? `<td>${p.percent_bp != null ? `${p.percent_bp / 100}%` : "–"}${p.rates ? ` + ${p.rates} rate${p.rates === 1 ? "" : "s"}` : ""}</td>` : ""}
            <td>${esc(p.contact || "")}</td></tr>`).join("")}
        </tbody></table></div>` : `<p class="muted">No partners yet.</p>`}
      </section>
      <div id="partner-new-form"></div>`;
    const btn = document.getElementById("partner-new");
    if (btn) btn.addEventListener("click", () => {
      const box = document.getElementById("partner-new-form");
      box.innerHTML = `<form class="panel stack" id="pnew"><h2>Add partner</h2>
        <div class="row"><label>Name<input name="name" required></label>
        <label>Role<select name="role">${Object.entries(PARTNER_ROLE).map(([k, v]) => `<option value="${k}" ${k === "secondary" ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label></div>
        <div><button class="btn primary">Add</button></div></form>`;
      box.querySelector("form").addEventListener("submit", async (e) => {
        e.preventDefault();
        try { const p = await api("POST", "/api/staff/partners", { name: e.target.name.value, role: e.target.role.value }); location.hash = `#/partners/${p.id}`; }
        catch (err) { if (err.message !== "Signed out") toast(err.message, true); }
      });
      box.querySelector("input").focus();
    });
  }

  async function viewPartner(id) {
    const p = await api("GET", `/api/staff/partners/${encodeURIComponent(id)}`);
    const A = p.admin, url = `/api/staff/partners/${p.id}`;
    const c = shell("partners", p.name, A ? `<select id="partner-status">${Object.entries(PARTNER_STATUS).map(([k, v]) => `<option value="${k}" ${k === p.status ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>
      <button class="btn" id="partner-status-save">Set status</button>` : "");
    const field = (name, label, value, attrs = "") => `<label>${esc(label)}<input name="${name}" value="${esc(value ?? "")}" ${attrs}></label>`;
    const area = (name, label, value, rows = 2) => `<label>${esc(label)}<textarea name="${name}" rows="${rows}">${esc(value || "")}</textarea></label>`;
    const contacts = [...(p.contacts || []), {}];
    const byCat = {};
    (p.services || []).forEach((s) => (byCat[s.category] = byCat[s.category] || []).push(s));
    const serviceOptions = Object.entries(byCat).map(([cat, list]) => `<optgroup label="${esc(cat)}">${list.map((s) => `<option value="${s.id}">${esc(s.name)} (${money(s.price_pence)})</option>`).join("")}</optgroup>`).join("");
    c.innerHTML = `
      <p><a class="link" href="#/partners">← Partners</a></p>
      <div class="row between"><div class="row">${partnerPill(p.status)} <span class="muted">${esc(PARTNER_ROLE[p.role] || p.role)} · onboarding ${p.onboarding.done} of ${p.onboarding.of}</span></div>
        <span class="small muted">${p.can_receive ? "Can receive LAVE items." : "Can't receive items until approved."}</span></div>
      <div class="cols">
        <div class="stack">
          <form class="panel stack" id="partner-profile"><h2>Profile</h2>
            <div class="row">${field("name", "Trading name", p.name, "required")}${field("legal_entity", "Legal entity", p.legal_entity)}${field("company_number", "Company number", p.company_number)}</div>
            ${field("address", "Processing address", p.address)}
            ${area("other_sites", "Other sites or subcontractors", p.other_sites)}
            <fieldset class="stack"><legend class="small muted">Contacts</legend>
              ${contacts.map((ct, i) => `<div class="row contact-row" data-i="${i}">${field(`c_name_${i}`, "Name", ct.name)}${field(`c_role_${i}`, "Role", ct.role)}${field(`c_phone_${i}`, "Phone", ct.phone)}${field(`c_email_${i}`, "Email", ct.email, 'type="email"')}</div>`).join("")}
            </fieldset>
            ${field("accepts", "Categories they take (comma separated)", (p.accepts || []).join(", "))}
            ${area("refuses", "Refused or assess first", p.refuses)}
            <div class="row">${field("cutoff", "Hand-off cut-off", p.cutoff)}${field("turnaround_days", "Turnaround (days)", p.turnaround_days, 'type="number" min="0"')}${field("express_days", "Express (days)", p.express_days, 'type="number" min="0"')}</div>
            ${area("service_notes", "Weekends, bank holidays, blackout dates", p.service_notes)}
            <div class="row">${field("capacity_week", "Items a normal week", p.capacity_week, 'type="number" min="0"')}${field("capacity_peak", "Items at peak", p.capacity_peak, 'type="number" min="0"')}</div>
            ${area("notes", "Notes", p.notes, 3)}
            <div><button class="btn primary">Save profile</button></div>
          </form>
          ${A ? `<form class="panel stack" id="partner-terms"><h2>Commercial terms</h2>
            <p class="small muted">Hybrid pricing: an item on the rate card uses that rate; anything else costs the percentage of its LAVE price (for members, the price-list price). Only admins see this.</p>
            <div class="row"><label>Share of LAVE price (%)<input name="percent" type="number" min="0" max="100" step="0.1" value="${p.percent_bp != null ? p.percent_bp / 100 : ""}"></label>
              <label>Invoice cycle<select name="invoice_cycle"><option value="weekly" ${p.invoice_cycle === "weekly" ? "selected" : ""}>Weekly</option><option value="monthly" ${p.invoice_cycle !== "weekly" ? "selected" : ""}>Monthly</option></select></label>
              ${field("payment_terms_days", "Payment terms (days)", p.payment_terms_days, 'type="number" min="0"')}</div>
            <label class="check"><input type="checkbox" name="vat_registered" ${p.vat_registered ? "checked" : ""}> VAT registered</label>
            <div class="row">${field("express_surcharge", "Express surcharge", p.express_surcharge, 'placeholder="e.g. +50% or £3 an item"')}
              <label>Liability cap per item (£)<input name="liability_cap" type="number" min="0" step="0.01" value="${p.liability_cap_pence != null ? (p.liability_cap_pence / 100).toFixed(2) : ""}"></label></div>
            ${area("rework_terms", "Rework and incidents", p.rework_terms)}
            ${area("insurance", "Insurance (provider, cover, exclusions)", p.insurance)}
            <div class="row">${field("insurance_expires", "Insurance expires", p.insurance_expires, 'type="date"')}${field("agreement_expires", "Agreement expires", p.agreement_expires, 'type="date"')}</div>
            ${area("commercial_notes", "Other terms (minimum volume, notice for rate changes…)", p.commercial_notes, 3)}
            <div><button class="btn primary">Save terms</button></div>
          </form>` : ""}
        </div>
        <div class="stack">
          <section class="panel stack"><h2>Onboarding</h2>
            <p class="small muted">From the open items in the partner's schedule. ${A ? "Tick each step when it's done; approve once all are ticked." : "Admins tick these off."}</p>
            <ul class="checklist">${p.checklist.map((s) => `<li><label class="check"><input type="checkbox" data-step="${s.key}" ${s.done ? "checked" : ""} ${A ? "" : "disabled"}> ${esc(s.label)}${s.done ? ` <span class="muted small">${shortDate(s.done)}</span>` : ""}</label></li>`).join("")}</ul>
          </section>
          ${A ? `<section class="panel stack"><h2>Rate card</h2>
            <p class="small muted">Fixed rates that beat the percentage: for one service, or a whole category.</p>
            ${p.rate_card.length ? `<div class="table-wrap"><table><thead><tr><th>For</th><th>Partner rate</th><th>LAVE price</th><th></th></tr></thead><tbody>
              ${p.rate_card.map((r) => `<tr><td>${esc(r.label)}</td><td>${money(r.price_pence)}</td><td class="muted">${r.list_price_pence != null ? money(r.list_price_pence) : "–"}</td>
                <td><button class="btn sm ghost" data-rate="${r.id}">Remove</button></td></tr>`).join("")}</tbody></table></div>` : `<p class="muted">No fixed rates: everything uses the percentage.</p>`}
            <form class="stack" id="rate-add">
              <div class="row"><label>Service<select name="service_id"><option value="">A whole category…</option>${serviceOptions}</select></label>
                <label>or category<input name="category" list="partner-cats" placeholder="e.g. Shirts"></label>
                <label>Rate (£)<input name="price" type="number" min="0" step="0.01" required></label></div>
              <datalist id="partner-cats">${Object.keys(byCat).map((k) => `<option value="${esc(k)}">`).join("")}</datalist>
              <div><button class="btn">Add rate</button></div>
            </form>
            <form class="row" id="price-check"><label>Check a price<select name="service_id">${serviceOptions}</select></label><button class="btn ghost">Check</button></form>
            <p id="price-check-result" class="small"></p>
          </section>` : ""}
          <section class="panel stack"><h2>Scorecard</h2>${scorecardHtml(p.scorecard, A)}</section>
          ${A ? `<section class="panel stack"><div class="row between"><h2>Statements</h2><a class="btn sm" href="#/partners/statements">All statements</a></div>
            <p class="small muted">${p.invoice_cycle === "weekly" ? "Weekly" : "Monthly"} statements, drawn up the day after each period ends.</p>${statementRows(p.statements)}</section>` : ""}
          <section class="panel stack"><div class="row between"><h2>Batches</h2>${p.can_receive ? `<a class="btn sm" href="#/partners/batches">New batch</a>` : ""}</div>
            ${batchRows(p.batches, A)}</section>
          ${p.incidents.length ? `<section class="panel stack"><h2>Incidents</h2>${incidentRows(p.incidents, A)}</section>` : ""}
          <section class="panel stack"><h2>Documents</h2>
            ${p.documents.length ? `<ul class="plain">${p.documents.map((d) => `<li class="row between"><span>${d.url ? `<a class="link" href="${esc(d.url)}" target="_blank" rel="noopener">${esc(d.title)}</a>` : esc(d.title)}${d.expires_on ? ` <span class="muted small">expires ${shortDate(d.expires_on)}</span>` : ""}</span>
              ${A ? `<button class="btn sm ghost" data-doc="${d.id}">Remove</button>` : ""}</li>`).join("")}</ul>` : `<p class="muted">No documents yet: add the signed schedule, insurance certificate and price list.</p>`}
            ${A ? `<form class="stack" id="doc-add"><div class="row"><label>Title<input name="title" required placeholder="e.g. OPS-012A signed schedule"></label>
              <label>Link<input name="url" type="url" placeholder="https://drive.google.com/…"></label><label>Expires<input name="expires_on" type="date"></label></div>
              <div><button class="btn">Add document</button></div></form>` : ""}
          </section>
          <section class="panel stack"><h2>Log</h2>
            <form class="row" id="log-add"><label class="grow">Note<input name="text" placeholder="A call, a decision, a change of terms…" required></label><button class="btn">Add</button></form>
            <ul class="plain log">${p.log.map((l) => `<li><span class="muted small">${l.at ? new Date(l.at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : ""}${l.by ? " · " + esc(l.by) : ""}</span><br>${esc(l.text)}</li>`).join("")}</ul>
          </section>
        </div>
      </div>`;
    const num = (v) => v === "" ? null : Number(v);
    c.querySelector("#partner-profile").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.target, body = {};
      ["name", "legal_entity", "company_number", "address", "other_sites", "accepts", "refuses", "cutoff", "service_notes", "notes"].forEach((k) => (body[k] = f[k].value));
      ["turnaround_days", "express_days", "capacity_week", "capacity_peak"].forEach((k) => (body[k] = num(f[k].value)));
      body.contacts = contacts.map((_, i) => ({ name: f[`c_name_${i}`].value, role: f[`c_role_${i}`].value, phone: f[`c_phone_${i}`].value, email: f[`c_email_${i}`].value }));
      act(() => api("PUT", url, body), "Profile saved")();
    });
    const terms = c.querySelector("#partner-terms");
    if (terms) terms.addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.target;
      act(() => api("PUT", url, {
        percent_bp: f.percent.value === "" ? null : Math.round(Number(f.percent.value) * 100), invoice_cycle: f.invoice_cycle.value,
        payment_terms_days: num(f.payment_terms_days.value), vat_registered: f.vat_registered.checked, express_surcharge: f.express_surcharge.value,
        liability_cap_pence: f.liability_cap.value === "" ? null : Math.round(Number(f.liability_cap.value) * 100), rework_terms: f.rework_terms.value,
        insurance: f.insurance.value, insurance_expires: f.insurance_expires.value || null, agreement_expires: f.agreement_expires.value || null,
        commercial_notes: f.commercial_notes.value }), "Terms saved")();
    });
    if (A) {
      c.querySelectorAll("[data-step]").forEach((box) => box.addEventListener("change", () =>
        act(() => api("PUT", `${url}/checklist/${box.dataset.step}`, { done: box.checked }))()));
      document.getElementById("partner-status-save").addEventListener("click", () =>
        act(() => api("PUT", `${url}/status`, { status: document.getElementById("partner-status").value }), "Status updated")());
      c.querySelector("#rate-add").addEventListener("submit", (e) => {
        e.preventDefault();
        const f = e.target;
        act(() => api("POST", `${url}/rates`, { service_id: f.service_id.value ? Number(f.service_id.value) : null, category: f.category.value,
          price_pence: Math.round(Number(f.price.value) * 100) }), "Rate saved")();
      });
      c.querySelectorAll("[data-rate]").forEach((b) => b.addEventListener("click", () => act(() => api("DELETE", `${url}/rates/${b.dataset.rate}`), "Rate removed")()));
      c.querySelector("#price-check").addEventListener("submit", async (e) => {
        e.preventDefault();
        const out = c.querySelector("#price-check-result");
        try {
          const r = await api("POST", `${url}/price-check`, { service_id: Number(e.target.service_id.value) });
          out.innerHTML = r.pence == null ? `<span class="muted">${esc(r.detail)}.</span>`
            : `<strong>${money(r.pence)}</strong> to ${esc(p.name)} (${esc(r.detail)}). LAVE price ${money(r.list_price_pence)}, leaving ${money(r.list_price_pence - r.pence)}.`;
        } catch (err) { if (err.message !== "Signed out") toast(err.message, true); }
      });
      const docForm = c.querySelector("#doc-add");
      docForm.addEventListener("submit", (e) => {
        e.preventDefault();
        act(() => api("POST", `${url}/documents`, { title: docForm.title.value, url: docForm.url.value, expires_on: docForm.expires_on.value || null }), "Document added")();
      });
      c.querySelectorAll("[data-doc]").forEach((b) => b.addEventListener("click", () => act(() => api("DELETE", `${url}/documents/${b.dataset.doc}`), "Document removed")()));
    }
    wireIncidents(c);
    c.querySelector("#log-add").addEventListener("submit", (e) => {
      e.preventDefault();
      act(() => api("POST", `${url}/log`, { text: e.target.text.value }), "Note added")();
    });
  }

  /* Partner batches (phase 2): pack, send, confirm, scan back, quality check, rework and incidents. Costs are admin-only. */

  const BATCH_STATUS = { draft: "Packing", sent: "With partner", back: "Back", cancelled: "Cancelled" };
  const batchPill = (b) => `<span class="pill ${b.overdue ? "err" : b.status === "back" ? "ok" : b.status === "sent" ? "warn" : ""}">${b.overdue ? "Overdue" : esc(BATCH_STATUS[b.status] || b.status)}</span>`;
  const INCIDENT_KIND = { damage: "Damage", loss: "Loss", treatment: "Treatment failure", other: "Other" };
  const INCIDENT_STATUS = { open: "Open", agreed: "Credit agreed", declined: "Declined", closed: "Closed" };
  const pounds = (v) => v === "" || v == null ? null : Math.round(Number(v) * 100);

  function batchRows(list, admin) {
    return list.length ? `<div class="table-wrap"><table><thead><tr><th>Batch</th><th>Partner</th><th>Status</th><th>Items</th><th>Out</th><th>Sent</th><th>Due back</th>${admin ? "<th>Cost</th>" : ""}</tr></thead><tbody>
      ${list.map((b) => `<tr><td><a class="link" href="#/partners/batches/${b.id}">${esc(b.ref)}</a>${b.express ? ' <span class="pill ink">Express</span>' : ""}</td><td>${esc(b.partner)}</td>
        <td>${batchPill(b)}${b.mismatch ? ' <span class="pill err">Count</span>' : ""}</td><td>${b.items}</td><td>${b.outstanding || "–"}</td>
        <td>${b.sent_at ? shortDate(b.sent_at.slice(0, 10)) : "–"}</td><td>${b.due_on ? shortDate(b.due_on) : "–"}</td>
        ${admin ? `<td>${b.status === "draft" ? "–" : money(b.cost_pence)}</td>` : ""}</tr>`).join("")}</tbody></table></div>` : `<p class="muted">No batches.</p>`;
  }

  function incidentRows(list, admin) {
    return list.length ? `<ul class="plain log">${list.map((i) => `<li class="stack" style="gap:6px">
      <div class="row between"><span><strong>${esc(i.kind_label)}</strong>${i.tag ? ` · <span class="tag">${esc(i.tag)}</span>` : ""}${i.batch_ref ? ` · <a class="link" href="#/partners/batches/${i.batch_id}">${esc(i.batch_ref)}</a>` : ""} · ${esc(i.partner)}</span>
        <span class="pill ${i.status === "open" ? "warn" : i.status === "agreed" ? "ok" : ""}">${esc(INCIDENT_STATUS[i.status] || i.status)}</span></div>
      <span>${esc(i.description)}</span>
      <span class="small muted">${i.at ? new Date(i.at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : ""}${i.by ? " · " + esc(i.by) : ""}${admin && i.credit_pence != null ? ` · credit ${money(i.credit_pence)}` : ""}</span>
      ${admin ? `<form class="row incident-edit" data-incident="${i.id}"><label>Credit (£)<input name="credit" type="number" min="0" step="0.01" value="${i.credit_pence != null ? (i.credit_pence / 100).toFixed(2) : ""}" ${i.status === "agreed" ? "disabled" : ""}></label>
        <label>Outcome<select name="status">${Object.entries(INCIDENT_STATUS).map(([k, v]) => `<option value="${k}" ${k === i.status ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
        <label class="grow">Note<input name="note" placeholder="What was agreed with the partner"></label><button class="btn sm">Save</button></form>` : ""}
    </li>`).join("")}</ul>` : `<p class="muted">No incidents.</p>`;
  }

  function wireIncidents(c) {
    c.querySelectorAll(".incident-edit").forEach((f) => f.addEventListener("submit", (e) => {
      e.preventDefault();
      const body = { status: f.status.value, note: f.note.value };
      if (!f.credit.disabled) body.credit_pence = pounds(f.credit.value);
      act(() => api("PUT", `/api/staff/partner-incidents/${f.dataset.incident}`, body), "Incident updated")();
    }));
  }

  async function viewBatches(params) {
    const filter = params.get("status") || "open";
    const B = await api("GET", "/api/staff/partner-batches" + (filter === "all" ? "" : `?status=${filter}`));
    const c = shell("partners", "Partner batches");
    const ready = B.partners.filter((p) => p.can_receive);
    const due = B.due;
    c.innerHTML = `
      <p><a class="link" href="#/partners">← Partners</a></p>
      ${due.overdue.length || due.due_today.length || due.open_incidents ? `<div class="alerts">
        ${due.overdue.map((r) => `<a class="alert" href="#/partners/batches/${r.id}">${esc(r.ref)} overdue at ${esc(r.partner)}: ${r.outstanding} still out</a>`).join("")}
        ${due.due_today.map((r) => `<a class="alert" href="#/partners/batches/${r.id}">${esc(r.ref)} due back today from ${esc(r.partner)}</a>`).join("")}
      </div>` : ""}
      <div class="cols">
        <section class="panel stack"><div class="row between"><h2>Batches</h2>
          <div class="row">${[["open", "Open"], ["back", "Back"], ["all", "All"]].map(([k, l]) => `<a class="btn sm ${k === filter ? "primary" : "ghost"}" href="#/partners/batches?status=${k}">${l}</a>`).join("")}</div></div>
          ${batchRows(B.batches, B.admin)}
        </section>
        <div class="stack">
          <form class="panel stack" id="batch-new"><h2>New batch</h2>
            ${ready.length ? `<p class="small muted">One hand-off to one partner. A LAVE driver takes it and brings it back; the partner only ever sees LAVE tags.</p>
              <label>Partner<select name="partner_id">${ready.map((p) => `<option value="${p.id}" ${p.id === B.suggested_partner_id ? "selected" : ""}>${esc(p.name)} (${esc(PARTNER_ROLE[p.role] || p.role)})</option>`).join("")}</select></label>
              <label class="check"><input type="checkbox" name="express"> Express</label>
              <label>Notes for the partner<textarea name="notes" rows="2"></textarea></label>
              <div><button class="btn primary">Start packing</button></div>`
              : `<p class="muted">No partner is approved yet. Finish a partner's onboarding and set it to Approved, then batches can go out.</p>`}
          </form>
          <section class="panel stack"><h2>Open incidents</h2>${incidentRows(B.incidents, B.admin)}</section>
        </div>
      </div>`;
    const f = c.querySelector("#batch-new");
    if (ready.length) f.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { const b = await api("POST", "/api/staff/partner-batches", { partner_id: Number(f.partner_id.value), express: f.express.checked, notes: f.notes.value }); location.hash = `#/partners/batches/${b.id}`; }
      catch (err) { if (err.message !== "Signed out") toast(err.message, true); }
    });
    wireIncidents(c);
  }

  function printManifest(m) {
    const line = (x) => `<tr><td class="t">${esc(x.tag)}</td><td>${esc(x.description)}${x.service ? `<br><small>${esc(x.service)}</small>` : ""}</td><td>${esc([x.colour, x.fibre].filter(Boolean).join(", "))}</td>
      <td>${esc(x.instructions || "")}${x.rework ? `<br><b>REWORK</b>${x.rework_note ? ": " + esc(x.rework_note) : ""}` : ""}</td><td class="box"></td></tr>`;
    const table = (items) => `<table><thead><tr><th>Tag</th><th>Item</th><th>Colour, fibre</th><th>Notes</th><th>✓</th></tr></thead><tbody>${items.map(line).join("")}</tbody></table>`;
    const w = window.open("", "_blank");
    if (!w) { toast("Allow pop-ups to print the manifest.", true); return; }
    w.document.write(`<!doctype html><html><head><title>Manifest ${esc(m.ref)}</title><style>
      @font-face{font-family:"Century Gothic";src:url("${location.origin}/static/site/fonts/century-gothic-400.woff2") format("woff2");font-weight:400}
      @font-face{font-family:"Century Gothic";src:url("${location.origin}/static/site/fonts/century-gothic-700.woff2") format("woff2");font-weight:600 700}
      body{font:13px/1.4 "Century Gothic","Questrial",Arial,sans-serif;margin:28px;color:#192033} h1{font-size:20px;letter-spacing:.2em;margin:0 0 4px} h2{font-size:14px;margin:22px 0 6px}
      table{width:100%;border-collapse:collapse} th,td{border-bottom:1px solid #ccc;padding:6px;text-align:left;vertical-align:top} td.t{font-family:monospace;white-space:nowrap} td.box{width:28px;border:1px solid #192033}
      .meta{display:flex;gap:28px;flex-wrap:wrap;margin:10px 0} .sign{display:flex;gap:40px;margin-top:36px} .sign div{flex:1;border-top:1px solid #192033;padding-top:4px}</style></head><body>
      <h1>LAVE</h1><div>Manifest <b>${esc(m.ref)}</b> · ${esc(m.partner)}</div>
      <div class="meta"><span>Sent: <b>${m.sent ? shortDate(m.sent) : "not yet"}</b></span><span>Due back: <b>${m.due_on ? shortDate(m.due_on) : "–"}</b>${m.express ? " (EXPRESS)" : ""}</span><span>Items: <b>${m.count}</b></span></div>
      ${m.notes ? `<p>${esc(m.notes)}</p>` : ""}
      ${m.bags.map((b) => `<h2>Bag ${esc(b.code)}${b.seal ? ` · seal ${esc(b.seal)}` : ""} · ${b.items.length} items</h2>${table(b.items)}`).join("")}
      ${m.loose.length ? `<h2>Loose items · ${m.loose.length}</h2>${table(m.loose)}` : ""}
      <p>Please count on receipt and confirm the total to LAVE. Keep every LAVE tag attached.</p>
      <div class="sign"><div>Handed over by (LAVE)</div><div>Received by (partner), count</div><div>Date and time</div></div>
      </body></html>`);
    w.document.close();
    w.focus();
    w.print();
  }

  async function viewBatch(id) {
    const b = await api("GET", `/api/staff/partner-batches/${encodeURIComponent(id)}`);
    const A = b.admin, url = `/api/staff/partner-batches/${b.id}`, draft = b.status === "draft";
    const c = shell("partners", `Batch ${b.ref}`, `${batchPill(b)}${b.status !== "draft" && b.status !== "cancelled" ? ` <button class="btn" id="manifest-print">Print manifest</button>` : ""}`);
    const lineActions = (l) => {
      if (draft) return `<button class="btn sm ghost" data-remove="${l.id}">Take out</button>`;
      const incident = `<details><summary class="small">Incident</summary><form class="stack incident-new" data-item="${l.id}">
        <label>What<select name="kind">${Object.entries(INCIDENT_KIND).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}</select></label>
        <label>Describe<textarea name="description" rows="2" required></textarea></label>
        ${A ? `<label>Credit to claim (£)<input name="credit" type="number" min="0" step="0.01"></label>` : ""}<div><button class="btn sm">Log incident</button></div></form></details>`;
      if (l.status === "at_partner") return `<div class="stack" style="gap:4px"><details><summary class="small">Refused</summary><form class="row refuse" data-item="${l.id}">
        <input name="reason" placeholder="Why the partner wouldn't take it" required><button class="btn sm">Record</button></form></details>${incident}</div>`;
      if (l.status === "back") return `<div class="stack" style="gap:4px"><button class="btn sm primary" data-pass="${l.id}">Pass</button>
        <details><summary class="small">Fail</summary><form class="stack fail" data-item="${l.id}"><input name="note" placeholder="What failed, for the partner" required>
          <label class="check"><input type="checkbox" name="fault" checked> Partner's fault (rework is free)</label><div><button class="btn sm">Send back as rework</button></div></form></details>${incident}</div>`;
      return "";
    };
    const lines = b.lines.map((l) => `<tr><td><a class="tag" href="#/tag/${encodeURIComponent(l.tag)}">${esc(l.tag)}</a>${l.rework ? ' <span class="pill warn">Rework</span>' : ""}</td>
      <td>${esc(l.description)}${l.service ? `<br><span class="small muted">${esc(l.service)}</span>` : ""}${l.instructions ? `<br><span class="small">${esc(l.instructions)}</span>` : ""}${l.note ? `<br><span class="small warn-text">${esc(l.note)}</span>` : ""}</td>
      <td><a class="small" href="#/orders/${l.order_id}">${esc(l.order_ref)}</a></td><td class="small">${esc(l.bag || "Loose")}</td>
      <td><span class="pill ${l.status === "passed" ? "ok" : ["rework", "incident", "rejected"].includes(l.status) ? "err" : l.status === "back" ? "warn" : ""}">${esc(l.status_label)}</span></td>
      ${A ? `<td>${l.cost_pence != null ? money(l.cost_pence) : draft ? (l.quote_pence != null ? `quote ${money(l.quote_pence)}` : "–") : "–"}${l.cost_basis ? `<br><span class="small muted">${esc(l.cost_basis)}</span>` : ""}</td>` : ""}
      <td>${lineActions(l)}</td></tr>`).join("");
    c.innerHTML = `
      <p><a class="link" href="#/partners/batches">← Batches</a> · <a class="link" href="#/partners/${b.partner_id}">${esc(b.partner)}</a></p>
      ${b.overdue ? `<div class="alerts"><span class="alert">Overdue: ${b.outstanding} item${b.outstanding === 1 ? "" : "s"} still at ${esc(b.partner)} since ${shortDate(b.due_on)}.</span></div>` : ""}
      ${b.mismatch ? `<div class="alerts"><span class="alert">${esc(b.partner)} counted ${b.confirmed_count}; LAVE sent ${b.items - (b.counts.packed || 0)}. Check before anything else moves.</span></div>` : ""}
      <div class="cols">
          <form class="panel stack" id="batch-meta"><h2>${esc(b.partner)}${b.express ? ' <span class="pill ink">Express</span>' : ""}</h2>
            <div class="row"><label>Due back<input name="due_on" type="date" value="${esc(b.due_on || "")}" ${["back", "cancelled"].includes(b.status) ? "disabled" : ""}></label>
              ${draft ? `<label class="check"><input type="checkbox" name="express" ${b.express ? "checked" : ""}> Express</label>` : ""}</div>
            <label>Notes for the partner (on the manifest)<textarea name="notes" rows="2" ${["back", "cancelled"].includes(b.status) ? "disabled" : ""}>${esc(b.notes || "")}</textarea></label>
            <p class="small muted">${b.sent_at ? `Sent ${new Date(b.sent_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}${b.sent_by ? " by " + esc(b.sent_by) : ""}.` : "Not sent yet."}
              ${b.emailed_at ? ` Manifest emailed ${shortDate(b.emailed_at.slice(0, 10))}.` : ""}${b.back_at ? ` Everything back ${shortDate(b.back_at.slice(0, 10))}.` : ""}
              ${A && !draft ? ` Cost to LAVE: <strong>${money(b.cost_pence)}</strong>.` : ""}</p>
            ${["back", "cancelled"].includes(b.status) ? "" : `<div><button class="btn">Save</button></div>`}
          </form>
        <div class="stack">
          ${draft ? `<section class="panel stack"><h2>Pack</h2>
            <p class="small muted">Scan each tag. Put items in a sealed, numbered bag, or leave them loose (on hangers). The partner's notes start from the condition notes taken at inspection.</p>
            <form class="stack" id="pack"><div class="row"><label class="grow">Tag<input name="tag" placeholder="Scan or type a tag" autocomplete="off" required></label>
              <label>Bag<select name="bag"><option value="">Loose</option>${b.bags.map((x) => `<option value="${esc(x.code)}">${esc(x.code)}${x.seal ? " · seal " + esc(x.seal) : ""}</option>`).join("")}</select></label>
              ${A ? `<label>Agreed quote (£)<input name="quote" type="number" min="0" step="0.01" placeholder="optional"></label>` : ""}</div>
              <div><button class="btn primary">Add to batch</button></div></form>
            <p id="pack-warn" class="small warn-text"></p>
            <form class="row" id="bag-add"><label>New bag: seal number<input name="seal" placeholder="optional"></label><button class="btn">Add bag</button></form>
            <details id="eligible"><summary class="small">Pieces that could go out</summary><p class="loading">Loading…</p></details>
          </section>` : ""}
          ${b.status === "sent" ? `<section class="panel stack"><h2>With the partner</h2>
            <form class="row" id="confirm"><label>Count the partner confirmed<input name="count" type="number" min="0" value="${b.confirmed_count ?? ""}" required></label><button class="btn">Record count</button></form>
            <form class="row" id="scan-back"><label class="grow">Back from the partner: scan each tag<input name="tag" placeholder="Scan or type a tag" autocomplete="off" required></label><button class="btn primary">Scan back</button></form>
            <div class="row"><button class="btn ghost" id="manifest-email" ${b.contact_email ? "" : "disabled"}>Email manifest${b.contact_email ? " to " + esc(b.contact_email) : ""}</button>
              ${b.contact_email ? "" : '<span class="small muted">Add a contact email on the partner\'s profile to email manifests.</span>'}</div>
          </section>` : ""}
        </div>
      </div>
      <div class="stack batch-items">
          <section class="panel stack"><div class="row between"><h2>Items</h2><span class="muted">${b.items}</span></div>
            ${b.lines.length ? `<div class="table-wrap"><table><thead><tr><th>Tag</th><th>Item</th><th>Order</th><th>Bag</th><th>Status</th>${A ? "<th>Cost</th>" : ""}<th></th></tr></thead><tbody>${lines}</tbody></table></div>`
              : `<p class="muted">Nothing packed yet.</p>`}
            ${draft ? `<div class="row"><button class="btn primary" id="batch-send" ${b.lines.length ? "" : "disabled"}>Send ${b.lines.length} item${b.lines.length === 1 ? "" : "s"} to ${esc(b.partner)}</button>
              <button class="btn ghost" id="batch-cancel">Cancel batch</button></div>
              <p class="small muted">Sending fixes each item's cost and moves the pieces into care. Clients only ever see "In care".</p>` : ""}
          </section>
          ${b.incidents.length ? `<section class="panel stack"><h2>Incidents</h2>${incidentRows(b.incidents, A)}</section>` : ""}
      </div>`;
    const mp = document.getElementById("manifest-print");
    if (mp) mp.addEventListener("click", () => printManifest(b.manifest));
    c.querySelector("#batch-meta").addEventListener("submit", (e) => {
      e.preventDefault();
      const f = e.target, body = { notes: f.notes.value };
      if (f.due_on.value) body.due_on = f.due_on.value;
      if (f.express) { body.express = f.express.checked; if (f.express.checked !== b.express) delete body.due_on; }
      act(() => api("PUT", url, body), "Saved")();
    });
    if (draft) {
      const pack = c.querySelector("#pack");
      pack.tag.focus();
      pack.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const r = await api("POST", `${url}/items`, { tag: tagFrom(pack.tag.value), bag: pack.bag.value, ...(A && pack.quote.value !== "" ? { quote_pence: pounds(pack.quote.value) } : {}) });
          const bag = pack.bag.value;
          await route();
          const again = document.getElementById("pack");
          if (again) { again.bag.value = bag; again.tag.focus(); }
          if (r.warnings?.length) document.getElementById("pack-warn").textContent = r.warnings.join(" ");
          else toast("Added");
        } catch (err) { if (err.message !== "Signed out") toast(err.message, true); pack.tag.select(); }
      });
      c.querySelector("#bag-add").addEventListener("submit", (e) => { e.preventDefault(); act(() => api("POST", `${url}/bags`, { seal: e.target.seal.value }), "Bag added")(); });
      c.querySelectorAll("[data-remove]").forEach((x) => x.addEventListener("click", act(() => api("DELETE", `${url}/items/${x.dataset.remove}`), "Taken out")));
      document.getElementById("batch-send").addEventListener("click", act(() => api("POST", `${url}/send`), "Sent"));
      document.getElementById("batch-cancel").addEventListener("click", act(() => api("POST", `${url}/cancel`), "Batch cancelled"));
      const el = c.querySelector("#eligible");
      el.addEventListener("toggle", async () => {
        if (!el.open || el.dataset.loaded) return;
        el.dataset.loaded = "1";
        const list = await api("GET", "/api/staff/partner-batches/eligible");
        el.innerHTML = `<summary class="small">Pieces that could go out (${list.length})</summary>${list.length ? `<ul class="plain">${list.map((x) => `<li class="row between"><span><span class="tag">${esc(x.tag)}</span> ${esc(x.description)}${x.service ? ` <span class="muted small">${esc(x.service)}</span>` : ""}${x.rework ? ' <span class="pill warn">Rework</span>' : ""}</span>
          <button class="btn sm" data-pick="${esc(x.tag)}">Add</button></li>`).join("")}</ul>` : `<p class="muted small">Nothing inspected or in care that isn't already out.</p>`}`;
        el.querySelectorAll("[data-pick]").forEach((x) => x.addEventListener("click", () => { pack.tag.value = x.dataset.pick; pack.requestSubmit(); }));
      });
    }
    if (b.status === "sent") {
      c.querySelector("#confirm").addEventListener("submit", (e) => { e.preventDefault(); act(() => api("POST", `${url}/confirm`, { count: Number(e.target.count.value) }), "Count recorded")(); });
      const sb = c.querySelector("#scan-back");
      sb.tag.focus();
      sb.addEventListener("submit", async (e) => {
        e.preventDefault();
        try { await api("POST", `${url}/scan-back`, { tag: tagFrom(sb.tag.value) }); toast("Back: to quality check"); await route(); document.querySelector("#scan-back input")?.focus(); }
        catch (err) { if (err.message !== "Signed out") toast(err.message, true); sb.tag.select(); }
      });
      const em = document.getElementById("manifest-email");
      if (b.contact_email) em.addEventListener("click", act(() => api("POST", `${url}/email`), "Manifest emailed"));
    }
    c.querySelectorAll(".refuse").forEach((f) => f.addEventListener("submit", (e) => { e.preventDefault(); act(() => api("POST", `${url}/items/${f.dataset.item}/refuse`, { reason: f.reason.value }), "Recorded")(); }));
    c.querySelectorAll("[data-pass]").forEach((x) => x.addEventListener("click", act(() => api("POST", `${url}/items/${x.dataset.pass}/check`, { passed: true }), "Passed: ready")));
    c.querySelectorAll(".fail").forEach((f) => f.addEventListener("submit", (e) => { e.preventDefault(); act(() => api("POST", `${url}/items/${f.dataset.item}/check`, { passed: false, note: f.note.value, partner_fault: f.fault.checked }), "Back into care for rework")(); }));
    c.querySelectorAll(".incident-new").forEach((f) => f.addEventListener("submit", (e) => {
      e.preventDefault();
      act(() => api("POST", `${url}/items/${f.dataset.item}/incident`, { kind: f.kind.value, description: f.description.value, ...(f.credit ? { credit_pence: pounds(f.credit.value) } : {}) }), "Incident logged")();
    }));
    wireIncidents(c);
  }

  /* Partner statements (phase 3, admins only): what LAVE owes each partner per period, checked against their invoice. */

  const period = (s) => `${shortDate(s.period_start)} – ${shortDate(s.period_end)}`;
  const stmtPill = (s) => `<span class="pill ${s.status === "paid" ? "ok" : s.overdue ? "err" : "warn"}">${s.status === "paid" ? "Paid" : s.overdue ? "Overdue" : "To pay"}</span>`;

  function statementRows(list) {
    return list.length ? `<div class="table-wrap"><table><thead><tr><th>Statement</th><th>Partner</th><th>Period</th><th>Items</th><th>Gross</th><th>Due</th><th>Status</th><th>Their invoice</th></tr></thead><tbody>
      ${list.map((s) => `<tr><td><a class="link" href="#/partners/statements/${s.id}">${esc(s.ref)}</a></td><td>${esc(s.partner)}</td><td>${period(s)}</td><td>${s.items}</td>
        <td>${money(s.gross_pence)}</td><td>${s.due_on ? shortDate(s.due_on) : "–"}</td><td>${stmtPill(s)}</td>
        <td>${s.invoice_ref ? esc(s.invoice_ref) + (s.invoice_total_pence != null && s.invoice_total_pence !== s.gross_pence ? ' <span class="pill err">Differs</span>' : s.invoice_total_pence != null ? ' <span class="pill ok">Matches</span>' : "") : "–"}</td></tr>`).join("")}</tbody></table></div>` : `<p class="muted">No statements yet.</p>`;
  }

  async function viewStatements(params) {
    const filter = params.get("status") || "";
    const S = await api("GET", "/api/staff/partner-statements" + (filter ? `?status=${filter}` : ""));
    const c = shell("partners", "Partner statements");
    c.innerHTML = `
      <p><a class="link" href="#/partners">← Partners</a></p>
      <div class="cols">
        <section class="panel stack"><div class="row between"><h2>Statements</h2>
          <div class="row">${[["", "All"], ["open", "To pay"], ["paid", "Paid"]].map(([k, l]) => `<a class="btn sm ${k === filter ? "primary" : "ghost"}" href="#/partners/statements${k ? "?status=" + k : ""}">${l}</a>`).join("")}</div></div>
          ${S.owed_pence ? `<p>Owed on open statements: <strong>${money(S.owed_pence)}</strong></p>` : ""}
          ${statementRows(S.statements)}
        </section>
        <form class="panel stack" id="stmt-new"><h2>Draw up a statement</h2>
          <p class="small muted">LAVE OS draws up each partner's statement by itself the day after its period ends (weekly or monthly, from the partner's terms). Draw one up early here, for example to check a partner's invoice.</p>
          ${S.partners.length ? `<label>Partner<select name="partner_id">${S.partners.map((p) => `<option value="${p.id}">${esc(p.name)} (${p.cycle}, ${p.unbilled} item${p.unbilled === 1 ? "" : "s"} not yet on a statement)</option>`).join("")}</select></label>
            <label>Period<select name="which"><option value="last">Last period</option><option value="current">This period so far</option></select></label>
            <div><button class="btn primary">Draw up</button></div>` : `<p class="muted">No partners yet.</p>`}
        </form>
      </div>`;
    const f = c.querySelector("#stmt-new");
    if (S.partners.length) f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const p = S.partners.find((x) => x.id === Number(f.partner_id.value));
      try { const st = await api("POST", "/api/staff/partner-statements", { partner_id: p.id, period_start: p[f.which.value][0] }); location.hash = `#/partners/statements/${st.id}`; }
      catch (err) { if (err.message !== "Signed out") toast(err.message, true); }
    });
  }

  async function viewStatement(id) {
    const s = await api("GET", `/api/staff/partner-statements/${encodeURIComponent(id)}`);
    const url = `/api/staff/partner-statements/${s.id}`, open = s.status === "open";
    const c = shell("partners", `Statement ${s.ref}`, `${stmtPill(s)} <a class="btn" href="${url}/csv">Export CSV</a>${open ? ` <button class="btn" id="stmt-refresh">Refresh</button>` : ""}`);
    const cmp = s.compare;
    c.innerHTML = `
      <p><a class="link" href="#/partners/statements">← Statements</a> · <a class="link" href="#/partners/${s.partner_id}">${esc(s.partner)}</a></p>
      ${s.unpriced.length ? `<div class="alerts"><span class="alert">${s.unpriced.length} item${s.unpriced.length === 1 ? " has" : "s have"} no agreed rate, so count as £0: ${s.unpriced.map(esc).join(", ")}. Add a rate or percentage on the partner's terms, or an adjustment here.</span></div>` : ""}
      <div class="cols">
        <section class="panel stack"><h2>${esc(s.partner)} · ${period(s)}</h2>
          <table class="totals"><tbody>
            <tr><td>${s.items} item${s.items === 1 ? "" : "s"} returned</td><td>${money(s.lines_pence)}</td></tr>
            <tr><td>Agreed credits</td><td>${s.credits_pence ? "−" + money(s.credits_pence) : "–"}</td></tr>
            ${s.adjustments.map((a, i) => `<tr><td>${esc(a.label)} ${open ? `<button class="link small" data-unadjust="${i}">remove</button>` : ""}</td><td>${a.pence < 0 ? "−" : ""}${money(Math.abs(a.pence))}</td></tr>`).join("")}
            <tr><th>Net</th><th>${money(s.net_pence)}</th></tr>
            <tr><td>VAT ${s.vat_rate_bp ? s.vat_rate_bp / 100 + "%" : "(partner not VAT registered)"}</td><td>${money(s.vat_pence)}</td></tr>
            <tr><th>Total to pay</th><th>${money(s.gross_pence)}</th></tr>
          </tbody></table>
          <p class="small muted">Due ${s.due_on ? shortDate(s.due_on) : "–"}${s.payment_terms_days == null ? " (30 days: no payment terms set on the partner)" : ` (${s.payment_terms_days} days after the period ends)`}.
            ${s.status === "paid" ? ` Paid ${shortDate(s.paid_on)}${s.paid_ref ? ", ref " + esc(s.paid_ref) : ""}${s.paid_by ? " by " + esc(s.paid_by) : ""}. Locked.` : ""}</p>
          ${open ? `<form class="row" id="adjust"><label class="grow">Adjustment<input name="label" placeholder="e.g. Express surcharge, 4 items" required></label>
            <label>£ (negative takes off)<input name="amount" type="number" step="0.01" required></label><button class="btn">Add</button></form>` : ""}
        </section>
        <section class="panel stack"><h2>Their invoice</h2>
          ${open ? `<form class="stack" id="invoice">
            <div class="row"><label>Invoice number<input name="ref" value="${esc(s.invoice_ref)}"></label>
              <label>Invoice total, incl. VAT (£)<input name="total" type="number" step="0.01" min="0" value="${s.invoice_total_pence != null ? (s.invoice_total_pence / 100).toFixed(2) : ""}"></label></div>
            <label>Their lines, optional: one per item, tag and amount<textarea name="lines" rows="4" placeholder="LV-7K2M9P-01, 4.95">${esc(s.invoice_lines.map((l) => `${l.tag}, ${(l.pence / 100).toFixed(2)}`).join("\n"))}</textarea></label>
            <div><button class="btn">Check invoice</button></div></form>` : `<p>${s.invoice_ref ? `Invoice ${esc(s.invoice_ref)}` : "No invoice recorded"}${s.invoice_total_pence != null ? `: ${money(s.invoice_total_pence)}` : ""}</p>`}
          ${cmp.difference_pence != null ? (cmp.difference_pence === 0 && !cmp.lines.length ? `<p class="notice"><strong>Matches.</strong> Their invoice agrees with this statement.</p>`
            : `<div class="notice stack"><strong>${cmp.difference_pence === 0 ? "Totals match, but some lines differ" : `Their invoice is ${money(Math.abs(cmp.difference_pence))} ${cmp.difference_pence > 0 ? "more" : "less"} than this statement`}.</strong>
              ${cmp.lines.length ? `<table><thead><tr><th>Tag</th><th>Ours</th><th>Theirs</th><th></th></tr></thead><tbody>${cmp.lines.map((l) => `<tr><td class="tag">${esc(l.tag)}</td><td>${l.ours_pence != null ? money(l.ours_pence) : "–"}</td><td>${l.theirs_pence != null ? money(l.theirs_pence) : "–"}</td><td class="small">${esc(l.problem)}</td></tr>`).join("")}</tbody></table>` : ""}</div>`) : ""}
          ${open ? `<form class="row" id="paid"><label>Paid on<input name="paid_on" type="date" value="${isoDay(new Date())}"></label><label class="grow">Payment reference<input name="ref" placeholder="e.g. BACS 88812"></label>
            <button class="btn primary">Mark paid</button></form><p class="small muted">Marking it paid locks the statement.</p>` : ""}
        </section>
      </div>
      <section class="panel stack" style="margin-top:20px"><div class="row between"><h2>Items</h2><span class="muted">${s.items}</span></div>
        ${s.lines.length ? `<div class="table-wrap"><table><thead><tr><th>Back</th><th>Tag</th><th>Item</th><th>Order</th><th>Batch</th><th>LAVE price</th><th>Cost</th><th></th></tr></thead><tbody>
          ${s.lines.map((l) => `<tr><td class="small">${l.back_at ? shortDate(l.back_at.slice(0, 10)) : ""}</td><td><a class="tag" href="#/tag/${encodeURIComponent(l.tag)}">${esc(l.tag)}</a>${l.rework ? ' <span class="pill warn">Rework</span>' : ""}</td>
            <td>${esc(l.description)}${l.service ? `<br><span class="small muted">${esc(l.service)}</span>` : ""}</td><td><a class="small" href="#/orders/${l.order_id}">${esc(l.order_ref)}</a></td>
            <td><a class="small" href="#/partners/batches/${l.batch_id}">${esc(l.batch_ref)}</a></td><td>${l.revenue_pence != null ? money(l.revenue_pence) : "–"}</td>
            <td>${l.cost_pence != null ? money(l.cost_pence) : '<span class="warn-text">No rate</span>'}<br><span class="small muted">${esc(l.cost_basis)}</span></td>
            <td>${open ? `<button class="btn sm ghost" data-hold="${l.id}">Hold over</button>` : ""}</td></tr>`).join("")}</tbody></table></div>` : `<p class="muted">No items returned in this period.</p>`}
        ${s.credits.length ? `<h2>Agreed credits</h2><ul class="plain">${s.credits.map((x) => `<li class="row between"><span>${x.tag ? `<span class="tag">${esc(x.tag)}</span> ` : ""}${esc(x.description)}</span><strong>−${money(x.credit_pence)}</strong></li>`).join("")}</ul>` : ""}
      </section>`;
    if (open) {
      document.getElementById("stmt-refresh").addEventListener("click", act(() => api("POST", `${url}/refresh`), "Refreshed"));
      c.querySelector("#adjust").addEventListener("submit", (e) => { e.preventDefault(); act(() => api("POST", `${url}/adjustments`, { label: e.target.label.value, pence: pounds(e.target.amount.value) }), "Adjustment added")(); });
      c.querySelectorAll("[data-unadjust]").forEach((b) => b.addEventListener("click", act(() => api("DELETE", `${url}/adjustments/${b.dataset.unadjust}`), "Removed")));
      c.querySelectorAll("[data-hold]").forEach((b) => b.addEventListener("click", act(() => api("DELETE", `${url}/items/${b.dataset.hold}`), "Held over to the next statement")));
      c.querySelector("#invoice").addEventListener("submit", (e) => { e.preventDefault(); const f = e.target; act(() => api("PUT", `${url}/invoice`, { invoice_ref: f.ref.value, invoice_total_pence: pounds(f.total.value), lines: f.lines.value }))(); });
      c.querySelector("#paid").addEventListener("submit", (e) => { e.preventDefault(); act(() => api("POST", `${url}/paid`, { paid_on: e.target.paid_on.value, ref: e.target.ref.value }), "Marked paid")(); });
    }
  }

  function scorecardHtml(cards, admin) {
    const pct = (v) => v == null ? "–" : v + "%";
    const rows = [["On time", (s) => pct(s.on_time_pct), (s) => `${s.items_back} back`],
      ["Count accuracy", (s) => pct(s.count_accuracy_pct), (s) => `${s.batches_counted} batch${s.batches_counted === 1 ? "" : "es"} counted`],
      ["Quality pass, first time", (s) => pct(s.quality_pass_pct), (s) => `${s.items_checked} checked`],
      ["Incidents per 100 items", (s) => s.incidents_per_100 ?? "–", (s) => `${s.incidents} incident${s.incidents === 1 ? "" : "s"}`],
      ...(admin ? [["Average cost per item", (s) => s.avg_cost_pence != null ? money(s.avg_cost_pence) : "–", (s) => s.cost_share_pct != null ? `${s.cost_share_pct}% of LAVE price` : ""],
        ["Spend", (s) => money(s.spend_per_month_pence) + " a month", (s) => `${money(s.spend_per_week_pence)} a week`]] : []),
      ["Volume", (s) => `${s.items_per_week} a week`, () => ""]];
    return `<table class="scorecard"><thead><tr><th></th>${cards.map((s) => `<th>Last ${s.days} days</th>`).join("")}</tr></thead><tbody>
      ${rows.map(([label, v, note]) => `<tr><td>${esc(label)}</td>${cards.map((s) => `<td><strong>${v(s)}</strong><br><span class="small muted">${esc(note(s))}</span></td>`).join("")}</tr>`).join("")}</tbody></table>`;
  }

  async function viewJourneyEmail(key) {
    const m = await api("GET", `/api/staff/journey/emails/${encodeURIComponent(key)}`);
    const isAdmin = me.role === "admin";
    const c = shell("journey", m.name);
    const dis = isAdmin ? "" : "disabled";
    const input = (f) => f.kind === "text"
      ? `<textarea name="${f.key}" rows="${Math.min(8, Math.max(3, Math.ceil(f.value.length / 70)))}" ${dis}>${esc(f.value)}</textarea>`
      : `<input name="${f.key}" value="${esc(f.value)}" maxlength="${f.kind === "button" ? 40 : 150}" ${dis}>`;
    const fillIns = m.fill_ins.length ? `Fill-ins you can use: ${m.fill_ins.map((n) => `<code>{${esc(n)}}</code>`).join(" ")}. ` : "";
    c.innerHTML = `
      <p><a class="link" href="#/journey">← Customer journey</a></p>
      <div class="email-editor">
        <form id="email-form" class="panel stack">
          <p class="small muted"><strong>Sent:</strong> ${esc(m.when)}.</p>
          <p class="small muted">${fillIns}The greeting ("Hello Leo,"), button links, signature and footer are added for you.
            ${m.note ? esc(m.note) + " " : ""}${m.extra.length ? `Also added automatically: ${m.extra.map(esc).join("; ").toLowerCase()}.` : ""}</p>
          ${m.fields.map((f) => `<label>${esc(f.label)}${f.only ? ` <span class="muted small">(${esc(f.only).toLowerCase()})</span>` : ""}${input(f)}</label>`).join("")}
          <p id="email-error" class="error" hidden></p>
          <div class="row">
            ${isAdmin ? `<button class="btn primary" type="submit">Save</button>` : ""}
            <button class="btn" type="button" id="email-test">Send me a test</button>
            ${isAdmin ? `<button class="btn ghost" type="button" id="email-reset" ${m.edited ? "" : "disabled"}>Reset to default</button>` : ""}
          </div>
          <p class="small muted">Tests go to ${esc(m.send_to || "your email")}, with sample details (Leo, order LV-7Q2K).</p>
        </form>
        <section class="panel stack email-preview-panel">
          <h2>Preview</h2>
          <p class="small"><span class="muted">Subject:</span> <strong id="email-subject"></strong></p>
          <iframe id="email-preview" title="Email preview" sandbox="allow-same-origin"></iframe>
        </section>
      </div>`;
    const form = c.querySelector("#email-form"), err = c.querySelector("#email-error");
    const fields = () => Object.fromEntries(m.fields.map((f) => [f.key, form[f.key].value]));
    let timer = null, seq = 0;
    const refresh = async () => {
      const mine = ++seq;
      try {
        const r = await api("POST", `/api/staff/journey/emails/${key}/preview`, { fields: fields() });
        if (mine !== seq) return;
        err.hidden = true;
        c.querySelector("#email-subject").textContent = r.subject;
        const frame = c.querySelector("#email-preview");
        frame.srcdoc = r.html;
        frame.onload = () => { try { frame.style.height = frame.contentDocument.documentElement.scrollHeight + "px"; } catch (_) { /* keep the default height */ } };
      } catch (e) {
        if (mine !== seq) return;
        err.textContent = e.message; err.hidden = false;
      }
    };
    form.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(refresh, 350); });
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      act(() => api("PUT", `/api/staff/journey/emails/${key}`, { fields: fields() }), "Saved. The next emails use this wording.")();
    });
    c.querySelector("#email-test").addEventListener("click", async () => {
      // Not act(): that reloads the page, which would throw away unsaved wording.
      try { const r = await api("POST", `/api/staff/journey/emails/${key}/test`, { fields: fields() }); toast(`Test sent to ${r.sent_to}.`); }
      catch (e) { if (e.message !== "Signed out") toast(e.message, true); }
    });
    const resetBtn = c.querySelector("#email-reset");
    if (resetBtn) resetBtn.addEventListener("click", () =>
      act(() => api("DELETE", `/api/staff/journey/emails/${key}`), "Back to the original wording.")());
    refresh();
  }

  async function viewProfit() {
    const c = shell("profit", "Profitability");
    const isAdmin = me.role === "admin";
    const P = await api("GET", "/api/staff/profit");
    const signed = (p) => (p < 0 ? "−" : "") + money(Math.abs(p));
    const a = P.assumptions, L = P.levers, W = P.weeks;
    const recent = W.slice(-4);
    const sum = (k) => recent.reduce((n, w) => n + (w[k] || 0), 0);
    const orders = sum("orders"), valued = sum("valued_orders"), days = sum("route_days"), jobs = sum("jobs");
    const weighted = (k) => valued ? Math.round(recent.reduce((n, w) => n + (w[k] || 0) * w.valued_orders, 0) / valued) : null;
    const tile = (value, label, good, note) => `<div class="stat-tile"><strong class="${value == null ? "" : good ? "ok" : "warn-text"}">${value ?? "–"}</strong><span>${esc(label)}</span>${note ? `<small class="muted">${esc(note)}</small>` : ""}</div>`;
    const perDay = days ? Math.round(jobs / days * 10) / 10 : null;
    const avg = weighted("average_order_pence"), feeShare = weighted("fee_share"), contrib = weighted("contribution_per_order_pence");
    const afterRoute = sum("after_route_pence");
    const day = (wd) => WEEKDAYS[wd];
    const goodBad = (v, target) => v == null ? "" : v >= target ? "ok" : "warn-text";
    const lever = (label, value, href, note) => `<tr><td>${label}</td><td><strong>${value}</strong></td><td class="small muted">${note}</td><td>${href ? `<a class="link small" href="${href}">Change</a>` : ""}</td></tr>`;

    c.innerHTML = `
      <section class="stack"><h2>Last 4 weeks</h2>
        <div class="stat-tiles">
          ${tile(perDay, "Jobs per route day", perDay != null && perDay >= a.target_jobs_per_day, `target ${a.target_jobs_per_day}+, run a day from ${a.min_jobs_per_day}`)}
          ${tile(avg == null ? null : money(avg), "Average order", avg != null && avg >= a.target_order_pence, `target ${money(a.target_order_pence)}+`)}
          ${tile(feeShare == null ? null : feeShare + "%", "Orders paying collection and delivery", feeShare != null && feeShare >= 50, "non-members on a home collection")}
          ${tile(contrib == null ? null : money(contrib), "Contribution per order", contrib != null && contrib >= a.target_contribution_pence, `target ${money(a.target_contribution_pence)}+, before route costs`)}
          ${tile(orders ? signed(afterRoute) : null, "After route-day costs", afterRoute >= 0, `${days} route day${days === 1 ? "" : "s"} at ${money(a.route_day_pence)}`)}
        </div>
        <p class="small muted">A job is one collection and its return (two stops). Contribution is what an order leaves after cleaning (${100 - a.margin_pct}% of item prices), packaging and card fees; a top-up to the minimum order has no cleaning cost. Orders booked without a list join the averages once they're itemised.</p>
      </section>

      <section class="panel"><h2>Week by week</h2><div class="table-wrap"><table>
        <thead><tr><th>Week of</th><th class="num">Route days</th><th class="num">Jobs</th><th class="num">Jobs / day</th><th class="num">Trip cost / job</th><th class="num">Orders</th><th class="num">Average order</th><th class="num">Paying delivery</th><th class="num">Contribution / order</th><th class="num">After route costs</th><th class="num">After fixed costs</th></tr></thead>
        <tbody>${W.slice().reverse().map((w) => `<tr${w.current ? ' class="muted"' : ""}><td>${D.format(parse(w.week))}${w.current ? " (this week)" : ""}</td>
          <td class="num">${w.route_days}</td><td class="num">${w.jobs}</td>
          <td class="num ${goodBad(w.jobs_per_route_day, a.target_jobs_per_day)}">${w.jobs_per_route_day ?? "–"}</td>
          <td class="num">${w.trip_cost_per_job_pence == null ? "–" : money(w.trip_cost_per_job_pence)}</td>
          <td class="num">${w.orders}</td><td class="num ${goodBad(w.average_order_pence, a.target_order_pence)}">${w.average_order_pence == null ? "–" : money(w.average_order_pence)}</td>
          <td class="num">${w.fee_share == null ? "–" : w.fee_share + "%"}</td>
          <td class="num ${goodBad(w.contribution_per_order_pence, a.target_contribution_pence)}">${w.contribution_per_order_pence == null ? "–" : money(w.contribution_per_order_pence)}</td>
          <td class="num">${w.orders || w.route_days ? signed(w.after_route_pence) : "–"}</td><td class="num">${w.orders || w.route_days ? signed(w.after_fixed_pence) : "–"}</td></tr>`).join("")}</tbody>
      </table></div><p class="small muted">Fixed costs are spread evenly: ${money(a.fixed_month_pence)} a month is ${money(Math.round(a.fixed_month_pence * 12 / 52))} a week.</p></section>

      <section class="panel"><h2>Your levers</h2><div class="table-wrap"><table><tbody>
        ${lever("1. Minimum order, home collection", money(L.home_minimum_pence), "#/settings?tab=delivery", "No home order earns less than this covers.")}
        ${lever("2. Minimum order, atelier drop-off", money(L.dropoff_minimum_pence), "#/settings?tab=delivery", "No collection or delivery charge on a drop-off.")}
        ${lever("3. Saver collection and return (non-members)", money(L.nonmember_saver_under_pence), "#/settings?tab=delivery", "On every non-member home order: there's no free-collection threshold.")}
        ${lever("5. One-hour window (non-members)", money(L.nonmember_one_hour_pence), "#/settings?tab=delivery", "Fixed-time stops break up routes, so they're always charged.")}
        ${lever("7. Essence one-hour", money(L.essence_one_hour_pence), "#/settings?tab=delivery", "Saver is free for members; one-hour is included for Elevate and Éclat.")}
        ${lever("12. Item margins", L.items_missing_cost ? `${L.items_missing_cost} items without a cost` : "All costed", isAdmin ? "#/products" : "", `${L.items_below_margin} below ${L.minimum_margin}%. Costs keep the ${a.margin_pct}% margin used here honest.`)}
        ${lever("13. Route days open", L.route_weekdays.length ? L.route_weekdays.map(day).join(", ") : "None", "#/settings?tab=slots", `${L.weekly_home_capacity} home bookings a week at most.`)}
        ${lever("15. Atelier drop-offs", L.dropoff_enabled ? `${L.ateliers_active} active atelier${L.ateliers_active === 1 ? "" : "s"}` : "Switched off", "#/settings?tab=ateliers", "One stop fewer per order.")}
      </tbody></table></div>
        <p class="small muted">Built in, nothing to set: 6. one charge per booking covers both legs · 8. quotes count towards the minimum at their "from" price · 9. booked without a list, we charge up to the minimum at review · 10. review sets the final figures · 11. curated packs can always be booked.</p></section>

      <div class="grid-2">
        <section class="panel"><h2>What one order earns now</h2><div class="table-wrap"><table>
          <thead><tr><th>Order</th><th class="num">Items</th><th class="num">Delivery</th><th class="num">Contribution</th></tr></thead>
          <tbody>${P.examples.map((x) => `<tr><td>${esc(x.label)}</td><td class="num">${money(x.items_pence)}</td><td class="num">${x.fee_pence ? money(x.fee_pence) : "Free"}</td><td class="num"><strong>${money(x.contribution_pence)}</strong></td></tr>`).join("")}</tbody>
        </table></div><p class="small muted">Compare with the trip cost of a job, opposite, and the ${money(a.target_contribution_pence)} target that also covers overheads.</p></section>
        <section class="panel"><h2>Trip cost per job</h2><div class="table-wrap"><table>
          <thead><tr><th class="num">Jobs on the day</th><th class="num">Cost per job</th></tr></thead>
          <tbody>${P.trip_costs.map((t) => `<tr><td class="num">${t.jobs}</td><td class="num">${money(t.per_job_pence)}</td></tr>`).join("")}</tbody>
        </table></div><p class="small muted">Driver and van hire (${money(a.route_day_pence)} a day) shared across the day's jobs, plus packaging.</p></section>
      </div>

      ${ROUTE_DAY_NOTE}

      <form id="assumptions" class="panel stack"><h2>Cost figures</h2>
        <p class="small muted">These come from the live plan${isAdmin ? ' (<a class="link" href="#/plan">Plan vs actual</a>)' : ""}. Saving here makes a new plan version, so the two never disagree.</p>
        <div class="form-grid">
          <label>Item margin after cleaning (%)<input name="margin_pct" type="number" min="0" max="100" value="${a.margin_pct}" ${isAdmin ? "" : "disabled"}></label>
          <label>Route day: driver and van hire (£)<input name="route_day_pence" data-pence value="${(a.route_day_pence / 100).toFixed(2)}" ${isAdmin ? "" : "disabled"}></label>
          <label>Packaging per order (£)<input name="packaging_pence" data-pence value="${(a.packaging_pence / 100).toFixed(2)}" ${isAdmin ? "" : "disabled"}></label>
          <label>Card fee (%)<input name="card_fee_pct" type="number" step="0.1" min="0" value="${a.card_fee_pct}" ${isAdmin ? "" : "disabled"}></label>
          <label>Card fee per payment (£)<input name="card_fee_fixed_pence" data-pence value="${(a.card_fee_fixed_pence / 100).toFixed(2)}" ${isAdmin ? "" : "disabled"}></label>
          <label>Fixed costs a month: overheads and storage unit (£)<input name="fixed_month_pence" data-pence value="${(a.fixed_month_pence / 100).toFixed(2)}" ${isAdmin ? "" : "disabled"}></label>
          <label>Target jobs per route day<input name="target_jobs_per_day" type="number" min="1" value="${a.target_jobs_per_day}" ${isAdmin ? "" : "disabled"}></label>
          <label>Fewest jobs to run a day<input name="min_jobs_per_day" type="number" min="1" value="${a.min_jobs_per_day}" ${isAdmin ? "" : "disabled"}></label>
          <label>Target average order (£)<input name="target_order_pence" data-pence value="${(a.target_order_pence / 100).toFixed(2)}" ${isAdmin ? "" : "disabled"}></label>
          <label>Target contribution per order (£)<input name="target_contribution_pence" data-pence value="${(a.target_contribution_pence / 100).toFixed(2)}" ${isAdmin ? "" : "disabled"}></label>
        </div>
        ${isAdmin ? `<div><button class="btn primary">Save figures</button></div>` : ""}
      </form>`;
    if (P.partner_costs) {
      const pc = P.partner_costs, row = (r) => `<tr><td>${esc(r.name)}</td><td>${r.items}</td><td>${money(r.revenue_pence)}</td><td>${money(r.cost_pence)}</td><td>${r.cost_share_pct ?? "–"}${r.cost_share_pct != null ? "%" : ""}</td><td>${money(r.left_pence)}</td></tr>`;
      c.insertAdjacentHTML("beforeend", `<section class="panel stack" style="margin-top:20px"><h2>Partner processing: real cost, last ${pc.days} days</h2>
        <p class="small muted">What partners charged for items they returned, at the cost fixed when each was sent, against LAVE's price for those items. Only admins see this.</p>
        ${pc.total.items ? `<div class="table-wrap"><table><thead><tr><th>Service</th><th>Items</th><th>LAVE price</th><th>Partner cost</th><th>Cost share</th><th>Left</th></tr></thead><tbody>
          ${pc.services.map(row).join("")}</tbody><tfoot>${row({ ...pc.total, name: "All services" })}</tfoot></table></div>
          ${pc.partners.length > 1 ? `<div class="table-wrap"><table><thead><tr><th>Partner</th><th>Items</th><th>LAVE price</th><th>Cost</th><th>Cost share</th><th>Left</th></tr></thead><tbody>${pc.partners.map(row).join("")}</tbody></table></div>` : ""}`
          : `<p class="muted">Nothing back from a partner in the last ${pc.days} days.</p>`}</section>`);
    }
    c.querySelector("#assumptions").addEventListener("submit", act((e) => {
      e.preventDefault();
      const body = {};
      e.target.querySelectorAll("input").forEach((i) => { body[i.name] = i.dataset.pence !== undefined ? toPence(i.value) : Number(i.value); });
      return api("PUT", "/api/staff/profit/assumptions", body);
    }, "Figures saved"));
  }

  /* Plan vs actual (admins): the live plan version against what LAVE OS records, the launch gate and the watchlist. */

  async function viewPlan(params) {
    const c = shell("plan", "Plan vs actual");
    if (me.role !== "admin") { c.innerHTML = `<p class="muted">Only admins see the plan.</p>`; return; }
    const P = await api("GET", "/api/staff/plan");
    const L = P.live, d = L.drivers, G = P.gate;
    const mode = params.get("view") === "monthly" ? "monthly" : "weekly";
    const signed = (p) => (p < 0 ? "−" : "") + money(Math.abs(p));
    const fmt = (unit, v) => v == null ? "–" : unit === "pence" ? signed(Math.round(v)) : unit === "pct" ? `${+(+v).toFixed(1)}%` : `${+(+v).toFixed(1)}`;
    const RAG = { green: "pill ok", amber: "pill warn", red: "pill err" };
    const ragCell = (unit, x) => x.actual == null ? `<span class="muted">–</span>` : x.rag ? `<span class="${RAG[x.rag]}">${fmt(unit, x.actual)}</span>` : fmt(unit, x.actual);
    const when = (iso) => iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "";
    const rows = P.compare[mode];
    const periods = rows[0].periods;
    const gateRow = (p, s) => `<tr><td>${esc(p.label)}</td>
      <td class="num">${fmt(p.unit, p.value)}</td><td class="num">${fmt(s.unit, s.value)}</td><td class="num">${fmt(p.unit, p.needs)}</td>
      <td>${s.met ? `<span class="pill ok">Met</span>` : `<span class="pill err">Not met</span>`}</td></tr>`;
    const groups = [...new Set(P.drivers.map((x) => x.group))];
    const driverInput = (x) => {
      const v = d[x.key];
      if (x.unit === "month") return `<label>${esc(x.label)}<input name="${x.key}" data-unit="month" type="month" value="${esc(v)}"></label>`;
      if (x.unit === "pence") return `<label>${esc(x.label)} (£)<input name="${x.key}" data-unit="pence" value="${(v / 100).toFixed(2)}"></label>`;
      return `<label>${esc(x.label)}${x.unit === "pct" ? " (%)" : ""}<input name="${x.key}" data-unit="${x.unit}" type="number" step="any" min="0" value="${v}"></label>`;
    };
    const B = L.bands;
    const bandInput = (k) => {
      const m = P.metrics.find((x) => x.key === k), b = B[k], pence = m.unit === "pence";
      const show = (v) => pence ? (v / 100).toFixed(2) : v;
      return `<fieldset class="form-grid"><legend>${esc(m.label)}${pence ? " (£)" : m.unit === "pct" ? " (%)" : ""}, ${b.better === "higher" ? "higher is better" : "lower is better"}</legend>
        <label>Green ${b.better === "higher" ? "from" : "up to"}<input name="${k}.green" data-pence="${pence ? 1 : ""}" value="${show(b.green)}"></label>
        <label>Amber ${b.better === "higher" ? "from" : "up to"}<input name="${k}.amber" data-pence="${pence ? 1 : ""}" value="${show(b.amber)}"></label></fieldset>`;
    };
    const months = P.months;
    const monthRow = (label, fn, unit = "pence") => `<tr><td>${label}</td>${months.map((m) => `<td class="num">${fmt(unit, fn(m))}</td>`).join("")}<td class="num"><strong>${unit === "pence" ? fmt(unit, months.reduce((n, m) => n + fn(m), 0)) : ""}</strong></td></tr>`;
    const metricOptions = (sel) => P.metrics.map((m) => `<option value="${m.key}" ${m.key === sel ? "selected" : ""}>${esc(m.label)}</option>`).join("");
    const windowOptions = (sel) => Object.entries(P.windows).map(([k, l]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${esc(l)}</option>`).join("");
    const unitOf = (k) => P.metrics.find((m) => m.key === k)?.unit;
    const thresholdShown = (w) => unitOf(w.metric) === "pence" ? (w.threshold / 100).toFixed(2) : w.threshold;
    function sliderText(s, v) { return s.unit === "pence" ? money(Number(v)) : s.unit === "pct" ? `${v}%` : `${v}`; }
    function monthName(n) { return n == null ? "Not within 12 months" : months[n - 1].label; }
    function tryRows(b, x) {
      const row = (label, f) => `<tr><td>${label}</td><td class="num">${f(b)}</td><td class="num"><strong>${f(x)}</strong></td></tr>`;
      const yes = (v) => v ? `<span class="pill ok">Met</span>` : `<span class="pill err">Not met</span>`;
      return [row("Month-one operating profit", (s) => signed(s.month_one_profit_pence)), row("Year-one operating profit", (s) => signed(s.year_profit_pence)),
        row("First month in profit", (s) => monthName(s.first_profitable_month)), row("Cumulative profit turns positive (after kits and acquisition)", (s) => monthName(s.payback_month)),
        row("Lowest cash in the year", (s) => signed(s.lowest_cash_pence)), row("Cash at month 12", (s) => signed(s.month_twelve_cash_pence)),
        row("Paid orders per route day, month one", (s) => s.orders_per_route_day ?? "–"), row("Gate 1: committed margin", (s) => yes(s.gate_margin_met)),
        row("Gate 2: paid orders per route day", (s) => yes(s.gate_route_met))].join("");
    }
    function cashHtml(C) {
      const line = (label, v) => `<tr><td>${label}</td><td class="num">${signed(v || 0)}</td></tr>`;
      const R = C.runway;
      return `<div class="stat-tiles">
          <div class="stat-tile"><strong>${R ? signed(R.balance_pence) : "–"}</strong><span>Bank balance</span><small class="muted">${R ? `on ${when(R.on)}` : "Not entered yet"}</small></div>
          <div class="stat-tile"><strong class="${R && R.in_90_days_pence < 0 ? "warn-text" : ""}">${R ? signed(R.in_90_days_pence) : "–"}</strong><span>Expected in 90 days</span></div>
          <div class="stat-tile"><strong>${!R ? "–" : R.cash_positive ? "Cash-positive" : `${R.weeks} weeks`}</strong><span>Runway</span><small class="muted">${R && !R.cash_positive ? `burning ${signed(R.weekly_burn_pence)} a week` : ""}</small></div>
          <div class="stat-tile"><strong>${R && R.fixed_weeks_covered != null ? R.fixed_weeks_covered + " weeks" : "–"}</strong><span>Fixed costs covered</span></div>
        </div>
        <div class="grid-2">
          <div class="table-wrap"><table><thead><tr><th>Last 30 days</th><th class="num"></th></tr></thead><tbody>
            ${line("Card payments for orders", C.last_30.orders_pence)}${line("Shop", C.last_30.shop_pence)}${line(`Membership fees (${C.members.total} members)`, C.last_30.membership_pence)}
            ${line("Partner statements paid", C.last_30.partners_pence)}${line("Route days", C.last_30.routes_pence)}${line("Fixed costs", C.last_30.fixed_pence)}</tbody>
            <tfoot>${line("<strong>Net</strong>", C.last_30.net_pence)}</tfoot></table></div>
          <div class="table-wrap"><table><thead><tr><th>Next 90 days (expected)</th><th class="num"></th></tr></thead><tbody>
            ${line("Membership fees", C.next_90.membership_pence)}${line("Orders", C.next_90.orders_pence)}${line("Shop", C.next_90.shop_pence)}
            ${line(`Partner statements already open (${C.statements_due.length})`, C.next_90.partners_open_pence)}${line("More partner costs", C.next_90.partners_more_pence)}
            ${line("Route days", C.next_90.routes_pence)}${line("Fixed costs", C.next_90.fixed_pence)}</tbody>
            <tfoot>${line("<strong>Net</strong>", C.next_90.net_pence)}</tfoot></table></div>
        </div>`;
    }

    c.innerHTML = `
      <p class="small muted">Measured against <strong>${esc(L.name)}</strong>, saved ${when(L.created_at)}${L.created_by ? ` by ${esc(L.created_by)}` : ""}.
        The plan starts ${new Date(P.compare.plan_starts).toLocaleDateString("en-GB", { month: "long", year: "numeric" })}. The Google Sheet is for trying scenarios; this is the plan LAVE is measured against.</p>

      <section class="panel stack"><h2>Launch gate: ${G.met} of 4 met${G.ready ? ", ready to launch" : ""}</h2>
        <p class="small muted">DOM-001's four gates. "As signed" works month one out with the ${G.members_signed.total} paying members signed so far
          (${G.members_signed.essence} Essence, ${G.members_signed.elevate} Elevate, ${G.members_signed.eclat} Éclat), against the plan's ${G.members_planned.total}.
          Founding places: ${G.founding.taken} of ${G.founding.cap} taken; pre-sale target ${G.presale_target}.</p>
        <div class="table-wrap"><table><thead><tr><th>Gate</th><th class="num">Plan, month one</th><th class="num">As signed</th><th class="num">Needs</th><th>As signed</th></tr></thead>
          <tbody>${G.plan.map((p, i) => gateRow(p, G.signed[i])).join("")}</tbody></table></div>
        <h3>Operations ready</h3>
        <div class="stack">${G.items.map((i) => `<label class="check"><input type="checkbox" data-gate="${i.key}" ${i.done ? "checked" : ""}> ${esc(i.label)}
          ${i.done && i.by ? `<span class="small muted">ticked by ${esc(i.by)}, ${when(i.at)}</span>` : ""}${i.hint ? ` <span class="small muted">${esc(i.hint)}</span>` : ""}</label>`).join("")}</div>
      </section>

      <section class="panel stack"><h2>Plan vs actual</h2>
        <div class="row"><a class="btn sm ${mode === "weekly" ? "primary" : ""}" href="#/plan?view=weekly">Week by week</a>
          <a class="btn sm ${mode === "monthly" ? "primary" : ""}" href="#/plan?view=monthly">Month by month</a></div>
        <div class="table-wrap"><table><thead><tr><th>Number</th><th class="num">Plan</th>${periods.map((x) => `<th class="num">${esc(x.label)}${x.current ? "<br><span class=\"small muted\">so far</span>" : ""}</th>`).join("")}</tr></thead>
          <tbody>${rows.map((r) => { const last = r.periods[r.periods.length - 1]; const planShown = last.plan ?? r.periods.map((x) => x.plan).filter((v) => v != null).pop();
            return `<tr><td>${esc(r.label)}</td><td class="num muted">${fmt(r.unit, planShown)}</td>${r.periods.map((x) => `<td class="num" title="Plan ${fmt(r.unit, x.plan)}">${ragCell(r.unit, x)}</td>`).join("")}</tr>`; }).join("")}</tbody></table></div>
        <p class="small muted">Green is on plan, amber is worth watching, red needs action. Hover a figure to see its plan.
          Members, new members and orders are counted against the plan's month (a week is the month × 12 ÷ 52), so they show no colour before the plan starts.
          "Members who booked" stands in for allowance use until bag-by-bag use is recorded; the plan assumes ${d.allowance_use_pct}% use.
          Operating profit is an estimate: membership allowances at the plan's cost, business accounts left out.</p>
      </section>

      <section class="panel stack"><h2>Watchlist</h2>
        <p class="small muted">Checked every morning. An email goes to ${P.alert_recipients.map(esc).join(" and ")} when a number crosses its threshold, and again when it recovers. Never every day in between.</p>
        <div class="table-wrap"><table><thead><tr><th>On</th><th>Number</th><th>Alert when</th><th>Over</th><th class="num">Last reading</th><th>State</th><th></th></tr></thead>
          <tbody>${P.watches.map((w) => `<tr data-watch="${w.id}">
            <td><input type="checkbox" name="active" ${w.active ? "checked" : ""}></td>
            <td><select name="metric">${metricOptions(w.metric)}</select></td>
            <td class="row"><select name="op"><option value="<" ${w.op === "<" ? "selected" : ""}>under</option><option value=">" ${w.op === ">" ? "selected" : ""}>over</option></select>
              <input name="threshold" size="7" value="${thresholdShown(w)}"></td>
            <td><select name="window">${windowOptions(w.window)}</select></td>
            <td class="num">${fmt(w.unit, w.last_value)}${w.checked_on ? `<br><span class="small muted">${when(w.checked_on)}</span>` : ""}</td>
            <td>${!w.active ? `<span class="pill">Off</span>` : w.crossed ? `<span class="pill err">Crossed</span>` : w.checked_on && w.last_value == null ? `<span class="pill">No data yet</span>` : w.checked_on ? `<span class="pill ok">OK</span>` : `<span class="pill">Not checked</span>`}</td>
            <td class="row"><button class="btn sm" data-save>Save</button><button class="btn sm danger" data-delete>Remove</button></td></tr>`).join("")}</tbody></table></div>
        <form id="watch-add" class="row"><select name="metric">${metricOptions("")}</select>
          <select name="op"><option value="<">under</option><option value=">">over</option></select><input name="threshold" size="7" placeholder="Threshold" required>
          <select name="window">${windowOptions("4w")}</select><button class="btn sm">Add a watch</button>
          <button class="btn sm" type="button" id="watch-check">Check all now</button></form>
        <form id="alert-to" class="row"><label>Also email<input name="alert_to" size="40" value="${esc(P.alert_to)}"></label><button class="btn sm">Save</button></form>
        <p class="small muted">Money thresholds are in pounds; shares in %.</p>
      </section>

      <section class="panel stack" id="try"><h2>Try a change</h2>
        <p class="small muted">Move a figure to see what it does to the plan. Nothing is saved unless you choose to.</p>
        <div class="form-grid">${P.sliders.map((s) => `<label>${esc(s.label)}: <strong data-show="${s.key}">${sliderText(s, s.value)}</strong>
          <input type="range" data-slider="${s.key}" min="${s.low}" max="${s.high}" step="${s.step}" value="${s.value}" data-start="${s.value}"></label>`).join("")}</div>
        <div class="table-wrap"><table><thead><tr><th></th><th class="num">Live plan</th><th class="num">With your change</th></tr></thead><tbody id="try-rows">${tryRows(P.sensitivity, P.sensitivity)}</tbody></table></div>
        <div class="row"><button class="btn sm" type="button" id="try-reset">Reset</button><button class="btn sm primary" type="button" id="try-save" disabled>Save as a new version</button></div>
      </section>

      <section class="panel stack"><h2>Cash and runway</h2>
        ${cashHtml(P.cash)}
        <form id="bank" class="row"><label>Bank balance (£)<input name="pounds" data-pence value="${P.cash.bank ? (P.cash.bank.pence / 100).toFixed(2) : ""}" required></label>
          <label>On<input name="on" type="date" value="${P.cash.bank ? P.cash.bank.on : new Date().toISOString().slice(0, 10)}"></label><button class="btn sm">Save balance</button></form>
        <p class="small muted">LAVE OS can't see the bank, so type the balance in (the 1st of each month works well). Money in counts card payments for orders and the shop, and membership fees at today's members.
          Money out counts partner statements, route days at the plan's cost and fixed costs. The next 90 days repeat the last 30, plus statements already open.</p>
      </section>

      <section class="panel"><h2>The plan's twelve months</h2><div class="table-wrap"><table>
        <thead><tr><th></th>${months.map((m) => `<th class="num">${esc(m.label)}</th>`).join("")}<th class="num">Year</th></tr></thead>
        <tbody>
          ${monthRow("Members", (m) => m.members.total, "num")}
          ${monthRow("Orders", (m) => m.orders, "num")}
          ${monthRow("Total contribution", (m) => m.contribution_pence)}
          ${monthRow("Route cost", (m) => m.route_cost_pence)}
          ${monthRow("One-hour windows", (m) => m.one_hour_cost_pence)}
          ${monthRow("Fixed costs", (m) => -m.fixed_pence)}
          ${monthRow("<strong>Operating profit</strong>", (m) => m.operating_profit_pence)}
          ${monthRow("Closing cash", (m) => m.closing_cash_pence)}
        </tbody></table></div></section>

      <form id="plan-form" class="panel stack"><h2>Plan figures</h2>
        <p class="small muted">Saving makes a new version and measures against it from then on; earlier versions stay below. Profitability's cost figures come from here too.</p>
        ${groups.map((g) => `<fieldset class="form-grid"><legend>${esc(g)}</legend>${P.drivers.filter((x) => x.group === g).map(driverInput).join("")}</fieldset>`).join("")}
        <h3>Green, amber and red</h3>
        ${Object.keys(B).filter((k) => typeof B[k] === "object" && P.metrics.some((x) => x.key === k)).map(bandInput).join("")}
        <label>Members, new members and orders: amber within (% below plan)<input name="count_tolerance_pct" type="number" step="any" min="0" value="${B.count_tolerance_pct}"></label>
        <div class="form-grid"><label>Version name<input name="name" placeholder="Plan v${P.versions[0].number + 1}"></label><label>What changed<input name="note"></label></div>
        <div><button class="btn primary">Save as a new version</button></div>
      </form>

      <section class="panel"><h2>Versions</h2><div class="table-wrap"><table><thead><tr><th>Version</th><th>Saved</th><th>By</th><th>Note</th><th></th></tr></thead>
        <tbody>${P.versions.map((v) => `<tr><td>${esc(v.name)}${v.live ? ` <span class="pill ok">Live</span>` : ""}</td><td>${when(v.created_at)}</td><td>${esc(v.created_by)}</td>
          <td class="small">${esc(v.note)}</td><td>${v.live ? "" : `<button class="btn sm" data-live="${v.id}">Make live</button>`}</td></tr>`).join("")}</tbody></table></div></section>`;

    c.querySelectorAll("[data-gate]").forEach((box) => box.addEventListener("change",
      act(() => api("PUT", "/api/staff/plan/gate", { key: box.dataset.gate, done: box.checked }), "Saved")));
    const watchBody = (el) => {
      const metric = el.querySelector("[name=metric]").value, raw = el.querySelector("[name=threshold]").value;
      return { metric, op: el.querySelector("[name=op]").value, window: el.querySelector("[name=window]").value,
        threshold: unitOf(metric) === "pence" ? toPence(raw) : Number(raw), active: el.querySelector("[name=active]")?.checked ?? true };
    };
    c.querySelectorAll("tr[data-watch]").forEach((tr) => {
      tr.querySelector("[data-save]").addEventListener("click", act(() => api("PUT", `/api/staff/plan/watches/${tr.dataset.watch}`, watchBody(tr)), "Watch saved"));
      tr.querySelector("[data-delete]").addEventListener("click", act(() => api("DELETE", `/api/staff/plan/watches/${tr.dataset.watch}`), "Watch removed"));
    });
    c.querySelector("#watch-add").addEventListener("submit", act((e) => { e.preventDefault(); return api("POST", "/api/staff/plan/watches", watchBody(e.target)); }, "Watch added"));
    c.querySelector("#watch-check").addEventListener("click", act(async () => {
      const r = await api("POST", "/api/staff/plan/watches/check");
      toast(r.sent.length ? `${r.sent.length} alert email${r.sent.length === 1 ? "" : "s"} sent` : "Checked: no change since the last emails");
    }));
    c.querySelector("#alert-to").addEventListener("submit", act((e) => { e.preventDefault(); return api("PUT", "/api/staff/plan/alert-to", { alert_to: e.target.alert_to.value }); }, "Saved"));
    c.querySelectorAll("[data-live]").forEach((b) => b.addEventListener("click", act(() => api("POST", `/api/staff/plan/versions/${b.dataset.live}/live`), "That version is live")));
    let tried = {};
    const changes = () => {
      const out = {};
      c.querySelectorAll("[data-slider]").forEach((r) => { if (r.value !== r.dataset.start) out[r.dataset.slider] = Number(r.value); });
      return out;
    };
    let timer = null;
    c.querySelectorAll("[data-slider]").forEach((r) => r.addEventListener("input", () => {
      const s = P.sliders.find((x) => x.key === r.dataset.slider);
      c.querySelector(`[data-show="${s.key}"]`).textContent = sliderText(s, r.value);
      clearTimeout(timer);
      timer = setTimeout(async () => {
        try {
          const ch = changes(), res = await api("POST", "/api/staff/plan/try", { changes: ch });
          tried = res.drivers;
          c.querySelector("#try-rows").innerHTML = tryRows(res.base, res.tried);
          c.querySelector("#try-save").disabled = !Object.keys(tried).length;
        } catch (ex) { toast(ex.message, true); }
      }, 250);
    }));
    c.querySelector("#try-reset").addEventListener("click", () => {
      c.querySelectorAll("[data-slider]").forEach((r) => { r.value = r.dataset.start; r.dispatchEvent(new Event("input")); });
    });
    c.querySelector("#try-save").addEventListener("click", act(() => {
      const note = "From Try a change: " + Object.keys(tried).map((k) => P.drivers.find((x) => x.key === k)?.label || k).join(", ");
      return api("POST", "/api/staff/plan/versions", { drivers: tried, note });
    }, "New plan version saved"));
    c.querySelector("#bank").addEventListener("submit", act((e) => {
      e.preventDefault();
      return api("PUT", "/api/staff/plan/bank", { pence: toPence(e.target.pounds.value), on: e.target.on.value });
    }, "Balance saved"));
    c.querySelector("#plan-form").addEventListener("submit", act((e) => {
      e.preventDefault();
      const f = e.target, drivers = {}, bands = {};
      f.querySelectorAll("input[data-unit]").forEach((i) => { drivers[i.name] = i.dataset.unit === "pence" ? toPence(i.value) : i.dataset.unit === "month" ? i.value : Number(i.value); });
      f.querySelectorAll("input[name*='.']").forEach((i) => {
        const [k, which] = i.name.split(".");
        (bands[k] = bands[k] || {})[which] = i.dataset.pence ? toPence(i.value) : Number(i.value);
      });
      bands.count_tolerance_pct = Number(f.count_tolerance_pct.value);
      return api("POST", "/api/staff/plan/versions", { drivers, bands, name: f.name.value, note: f.note.value });
    }, "New plan version saved"));
  }

  /* Concierge: the website chat. Read the chats, and keep the playbook it follows (its lessons). */

  async function viewConcierge(params) {
    const c = shell("concierge", "Concierge");
    const only = params.get("rating");
    const C = await api("GET", "/api/staff/concierge" + (only ? "?rating=" + only : "")), isAdmin = me.role === "admin";
    const when = (iso) => iso ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
    const mark = (r) => r > 0 ? "Helpful" : r < 0 ? "Not helpful" : "";
    c.innerHTML = `
      ${C.enabled ? "" : `<p class="notice">The concierge is off: set LAVE_ANTHROPIC_API_KEY on the server to switch it on.</p>`}
      <section class="panel"><h2>Playbook</h2>
        <p class="small muted">The concierge reads this before every chat. When a chat goes wrong, add a line here saying what to do instead and why, rather than what was wrong.</p>
        <form id="playbook" class="stack"><textarea name="text" rows="12" ${isAdmin ? "" : "readonly"}>${esc(C.playbook)}</textarea>
          ${isAdmin ? `<div><button class="btn primary">Save playbook</button></div>` : ""}</form>
      </section>
      <section class="panel"><h2>Chats</h2>
        <div class="row" style="margin-bottom:10px">${[["", "All"], ["-1", "Not helpful"], ["1", "Helpful"]].map(([v, l]) =>
          `<a class="btn sm ${String(only || "") === v ? "primary" : "ghost"}" href="#/concierge${v ? "?rating=" + v : ""}">${l}</a>`).join("")}</div>
        ${C.chats.length ? `<div class="table-wrap"><table><thead><tr><th>Last message</th><th>First question</th><th>Turns</th><th>Rating</th><th>Note</th></tr></thead><tbody>
          ${C.chats.map((r) => `<tr class="${r.rating < 0 && !r.reviewed ? "warn-row" : ""}"><td><a class="link" href="#/concierge/${r.id}">${when(r.updated_at)}</a></td>
            <td>${esc((r.first_message || "").slice(0, 90))}</td><td>${r.turns}</td><td>${mark(r.rating)}</td><td>${esc(r.feedback || "")}</td></tr>`).join("")}
        </tbody></table></div>` : `<p class="muted">No chats yet.</p>`}
      </section>`;
    if (isAdmin) c.querySelector("#playbook").addEventListener("submit", act((e) => {
      e.preventDefault();
      return api("PUT", "/api/staff/concierge/playbook", { text: e.target.text.value });
    }, "Playbook saved"));
  }

  async function viewConciergeChat(id) {
    const c = shell("concierge", "Concierge chat", `<a class="btn ghost" href="#/concierge">All chats</a>`);
    const C = await api("GET", "/api/staff/concierge/chats/" + id);
    c.innerHTML = `
      <section class="panel"><h2>${C.client_name ? `<a class="link" href="#/clients/${C.client_id}">${esc(C.client_name)}</a>` : "A visitor (not signed in)"}</h2>
        ${C.rating ? `<p><strong>${C.rating > 0 ? "Helpful" : "Not helpful"}</strong>${C.feedback ? `: “${esc(C.feedback)}”` : ""}</p>` : ""}
        <div class="stack">${C.transcript.map((m) => `<div class="${m.role === "user" ? "" : "notice"}" style="white-space:pre-wrap">
          <strong>${m.role === "user" ? "Client" : "Concierge"}</strong> <span class="small muted">${esc(m.at || "")}</span><br>${esc(m.text)}
          ${m.tools && m.tools.length ? `<div class="small muted">Looked up: ${esc(m.tools.join(", "))}</div>` : ""}
          ${m.actions && m.actions.length ? `<div class="small muted">Offered: ${esc(m.actions.map((a) => a.label).join(", "))}</div>` : ""}</div>`).join("")}</div>
        <p class="small muted">${C.tokens.input.toLocaleString()} tokens in, ${C.tokens.output.toLocaleString()} out.</p>
        ${C.reviewed ? `<p class="small muted">Reviewed.</p>` : `<button class="btn" id="reviewed">Mark as reviewed</button>`}
      </section>`;
    c.querySelector("#reviewed")?.addEventListener("click", act(() => api("POST", `/api/staff/concierge/chats/${id}/reviewed`), "Marked as reviewed"));
  }

  /* Router */

  async function route() {
    unsaved = null;
    saveShortcut = null;
    if (location.hash.startsWith("#/reset/")) { renderReset(location.hash.slice("#/reset/".length)); return; }
    if (!me) {
      try { me = await api("GET", "/api/staff/me"); } catch (_) { return; }
    }
    const [path, query] = (location.hash.slice(1) || "/today").split("?");
    const params = new URLSearchParams(query || "");
    const parts = path.split("/").filter(Boolean);
    if (me.setup_two_step) {
      app.innerHTML = `<div class="login" style="align-items:flex-start;padding-top:40px"><div id="forced" style="width:100%;max-width:560px"></div></div>`;
      try { await twoStepSetup(document.getElementById("forced"), { forced: true }); } catch (e) { toast(e.message, true); }
      return;
    }
    if (me.role === "driver" && parts[0] !== "today") { location.hash = "#/today"; return; }
    try {
      if (parts[0] === "tag" && parts[1]) await viewTag(decodeURIComponent(parts[1]), params);
      else if (parts[0] === "orders" && parts[1]) await viewOrder(parts[1]);
      else if (parts[0] === "orders") await viewOrders(params);
      else if (parts[0] === "clients" && parts[1]) await viewClient(parts[1]);
      else if (parts[0] === "clients") await viewClients(params);
      else if (parts[0] === "vault") await viewVault(params);
      else if (parts[0] === "shop") await viewShop(params);
      else if (parts[0] === "website" && parts[1] === "content" && parts[2]) await viewContent(parts[2]);
      else if (parts[0] === "website" && parts[1] === "services" && parts[2]) await viewServiceEdit(parts[2]);
      else if (parts[0] === "website" && parts[1] === "products" && parts[2]) await viewProductEdit(parts[2]);
      else if (parts[0] === "website" && parts[1] === "resell" && parts[2]) await viewResellEdit(parts[2]);
      else if (parts[0] === "website") await viewWebsite(params);
      else if (parts[0] === "products") await viewProducts(params);
      else if (parts[0] === "journal" && parts[1]) await viewPost(parts[1]);
      else if (parts[0] === "journal") await viewJournal(params);
      else if (parts[0] === "settings") await viewSettings(params);
      else if (parts[0] === "profit") await viewProfit();
      else if (parts[0] === "plan") await viewPlan(params);
      else if (parts[0] === "partners" && parts[1] === "statements" && parts[2]) await viewStatement(parts[2]);
      else if (parts[0] === "partners" && parts[1] === "statements") await viewStatements(params);
      else if (parts[0] === "partners" && parts[1] === "batches" && parts[2]) await viewBatch(parts[2]);
      else if (parts[0] === "partners" && parts[1] === "batches") await viewBatches(params);
      else if (parts[0] === "partners" && parts[1]) await viewPartner(parts[1]);
      else if (parts[0] === "partners") await viewPartners();
      else if (parts[0] === "journey" && parts[1] === "emails" && parts[2]) await viewJourneyEmail(parts[2]);
      else if (parts[0] === "journey") await viewJourney();
      else if (parts[0] === "concierge" && parts[1]) await viewConciergeChat(parts[1]);
      else if (parts[0] === "concierge") await viewConcierge(params);
      else await viewToday(params);
    } catch (e) {
      if (e.message === "Signed out") return;
      const c = document.getElementById("content");
      if (c) c.innerHTML = `<div class="error">${esc(e.message)}</div>`;
    }
  }

  // Leaving an editor with unsaved changes asks first, whether by the menu, the back button or closing the tab.
  let shownHash = location.hash;
  window.addEventListener("hashchange", () => {
    if (unsaved?.() && !confirm("You have unsaved changes. Leave without saving?")) {
      history.replaceState(null, "", shownHash || "#/today");
      return;
    }
    shownHash = location.hash;
    route();
  });
  window.addEventListener("beforeunload", (e) => {
    if (unsaved?.()) { e.preventDefault(); e.returnValue = ""; }
  });
  document.addEventListener("keydown", (e) => {
    if (saveShortcut && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") { e.preventDefault(); saveShortcut(); }
  });
  route();
})();
