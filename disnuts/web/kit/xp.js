/* Disnuts reactions + EBT-REWARDS (design: Design Bench page 68 / 72).
   The server decides every point (disnuts/xp.py); this file only shows them:
     - a reactions row under each message (click a chip to add / take back yours; React in the
       message's hover bar opens the seven reactions),
     - the EBT-REWARDS block in the right column: chrome tube, "n / next" above it, LV plate,
       one short glint when you earn,
     - a small "+n" beside that message's reactions row when you earn (never over the text),
     - the level on the people card ("LVL n").
   Runs after app.js and hud.js. No timers or animation loops at rest; app.js hands it live socket
   messages through window.DisnutsXP.onSocket. */
(function () {
  "use strict";
  var EMOJI = [["👍", "thumbs up"], ["😂", "laughing"], ["🔥", "fire"], ["💀", "skull"],
               ["🧾", "receipt"], ["🐄", "cow"], ["🏝", "island"]];
  var NAME = {}; EMOJI.forEach(function (e) { NAME[e[0]] = e[1]; });
  var msgs = document.getElementById("msgs"), pmenu = document.getElementById("pmenu");
  if (!msgs) return;
  var D = window.__disnuts || {};
  var rx = {}, want = {}, wantT = 0, levels = {}, me = null, block = null, html = document.documentElement;

  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function shown(n) { return D.dn ? D.dn(n) : n; }   // display name (the reaction lists keep logins)
  function myName() { var m = D.me; return m && m.name ? m.name.toLowerCase() : ""; }
  function api(method, path, body) {
    var o = { method: method, credentials: "same-origin", headers: {} };
    if (body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(body); }
    return fetch(path, o).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.error || r.statusText); return j; });
    });
  }
  function calm() { return html.classList.contains("bg") || matchMedia("(prefers-reduced-motion: reduce)").matches; }

  /* ---------------------------------------------------------------- reactions row */
  function rowHTML(id) {
    var r = rx[id] || {}, mine = myName(), h = "";
    EMOJI.forEach(function (e) {
      var who = r[e[0]]; if (!who || !who.length) return;
      var on = who.some(function (n) { return n.toLowerCase() === mine; });
      h += '<button type="button" class="rx-c' + (on ? " on" : "") + '" data-rx="' + e[0] + '" aria-pressed="' + on + '" title="' +
        esc(who.map(shown).join(", ")) + " · " + e[1] + '">' + e[0] + "<em>" + who.length + "</em></button>";
    });
    return h;
  }
  function holder(row) { var b = row.querySelector(".txt, .clip"); return b ? b.parentNode : null; }
  function paintRow(row) {
    var id = +row.dataset.id, box = row.querySelector(".rx"), h = rowHTML(id), pop = box && box.querySelector(".xp-plus");
    if (!h && !pop) { if (box) box.remove(); return; }
    if (!box) { var hd = holder(row); if (!hd) return; box = document.createElement("div"); box.className = "rx"; hd.appendChild(box); }
    box.innerHTML = h; if (pop) box.appendChild(pop);
  }
  function addReactBtn(row) {
    var bar = row.querySelector(".mact"); if (!bar || bar.querySelector("[data-xp-react]")) return;
    var b = document.createElement("button"); b.type = "button"; b.setAttribute("data-xp-react", "1"); b.title = "React"; b.textContent = "React";
    b.setAttribute("aria-haspopup", "true"); b.setAttribute("aria-expanded", "false");
    bar.insertBefore(b, bar.firstChild);
  }
  function scan() {
    var rows = msgs.querySelectorAll(".msg[data-id]:not(.gone)");
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i], id = +row.dataset.id;
      if (!id) continue;
      addReactBtn(row);
      if (id in rx) { if (rx[id] && !row.querySelector(".rx")) paintRow(row); }
      else want[id] = 1;
    }
    if (!wantT && Object.keys(want).length) wantT = setTimeout(fetchWanted, 40);
  }
  function fetchWanted() {
    wantT = 0;
    var ids = Object.keys(want).slice(0, 200); ids.forEach(function (k) { delete want[k]; });
    if (!ids.length) return;
    api("GET", "/api/reactions?ids=" + ids.join(",")).then(function (j) {
      ids.forEach(function (k) { rx[k] = (j.reactions || {})[k] || null; });
      ids.forEach(function (k) { var row = msgs.querySelector('.msg[data-id="' + k + '"]'); if (row) paintRow(row); });
      if (Object.keys(want).length) fetchWanted();
    }).catch(function () { ids.forEach(function (k) { delete rx[k]; }); });
  }
  new MutationObserver(scan).observe(msgs, { childList: true });

  function toggle(id, emoji) {
    api("POST", "/api/messages/" + id + "/reactions", { emoji: emoji }).then(function (j) {
      rx[id] = j.reactions; var row = msgs.querySelector('.msg[data-id="' + id + '"]'); if (row) paintRow(row);
    }).catch(function (e) { var t = document.getElementById("toast"); if (t) { t.textContent = "Couldn't react: " + e.message; t.classList.add("show"); setTimeout(function () { t.classList.remove("show"); }, 2600); } });
  }

  /* the picker: seven reactions in a small pop-up beside the hover bar */
  var pick = document.createElement("div"); pick.className = "rx-pick"; pick.hidden = true; pick.setAttribute("role", "menu"); pick.setAttribute("aria-label", "React");
  pick.innerHTML = EMOJI.map(function (e) { return '<button type="button" role="menuitem" data-rx="' + e[0] + '" title="' + e[1] + '" aria-label="' + e[1] + '">' + e[0] + "</button>"; }).join("");
  document.body.appendChild(pick);
  var pickFor = null, pickBtn = null;
  function closePick(focusBack) {
    if (pick.hidden) return; pick.hidden = true;
    if (pickBtn) { pickBtn.setAttribute("aria-expanded", "false"); if (focusBack) pickBtn.focus(); }
    pickFor = pickBtn = null;
  }
  function openPick(btn, id) {
    pickFor = id; pickBtn = btn; btn.setAttribute("aria-expanded", "true"); pick.hidden = false;
    var r = btn.getBoundingClientRect(), w = pick.offsetWidth, h = pick.offsetHeight;
    pick.style.left = Math.max(4, Math.min(r.right - w, innerWidth - w - 4)) + "px";
    pick.style.top = (r.top - h - 6 > 4 ? r.top - h - 6 : r.bottom + 6) + "px";
    pick.querySelector("button").focus();
  }
  msgs.addEventListener("click", function (e) {
    var b = e.target.closest("[data-xp-react]");
    if (b) { e.stopPropagation(); var row = b.closest(".msg"); if (pickBtn === b) closePick(true); else { closePick(); openPick(b, +row.dataset.id); } return; }
    var c = e.target.closest(".rx-c");
    if (c) toggle(+c.closest(".msg").dataset.id, c.dataset.rx);
  });
  pick.addEventListener("click", function (e) {
    var b = e.target.closest("[data-rx]"); if (!b || !pickFor) return;
    toggle(pickFor, b.dataset.rx); closePick(true);
  });
  pick.addEventListener("keydown", function (e) {
    var bs = Array.prototype.slice.call(pick.querySelectorAll("button")), i = bs.indexOf(document.activeElement);
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); bs[(i + (e.key === "ArrowRight" ? 1 : bs.length - 1)) % bs.length].focus(); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closePick(true); }
    else if (e.key === "Tab") closePick();
  });
  document.addEventListener("pointerdown", function (e) { if (!pick.hidden && !pick.contains(e.target) && !e.target.closest("[data-xp-react]")) closePick(); });
  msgs.addEventListener("scroll", function () { closePick(); }, { passive: true });

  /* ---------------------------------------------------------------- EBT-REWARDS block */
  function buildBlock() {
    var side = document.querySelector(".side"); if (!side) return;
    block = document.createElement("div"); block.className = "ebt"; block.id = "ebtBlock";
    block.setAttribute("role", "group"); block.setAttribute("aria-label", "EBT-REWARDS");
    block.title = "Earn EBT-REWARDS when friends react to your messages and clips, when you post clips, and with your first message each day.";
    block.innerHTML = '<div class="ebt-hd"><span class="ebt-star" aria-hidden="true"></span><span class="ebt-name">EBT-REWARDS</span>' +
      '<span class="ebt-num" id="ebtNum">0 / 100</span></div>' +
      '<div class="ebt-row"><span class="ebt-lv" id="ebtLv">LV 1</span>' +
      '<span class="ebt-tube" id="ebtTube" role="progressbar" aria-label="Progress to the next level" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><i></i></span></div>';
    var foot = side.querySelector(".side-foot");
    if (foot) foot.insertBefore(block, foot.querySelector(".ro-mini"));   // HUD: above the connection line
    else side.appendChild(block);                                          // Classic look: bottom of the column
  }
  function show(st, earned) {
    if (!block || !st) return;
    me = st;
    var pct = st.next ? Math.max(0, Math.min(100, st.xp / st.next * 100)) : 100;
    block.querySelector("#ebtNum").textContent = st.next ? st.xp.toLocaleString("en-US") + " / " + st.next.toLocaleString("en-US") : st.total.toLocaleString("en-US") + " · MAX";
    block.querySelector("#ebtLv").textContent = "LV " + st.level;
    var tube = block.querySelector("#ebtTube"); tube.setAttribute("aria-valuenow", String(Math.round(pct)));
    tube.firstChild.style.width = pct.toFixed(2) + "%";
    if (earned && !calm()) { block.classList.remove("glint"); void block.offsetWidth; block.classList.add("glint"); }
    var n = myName(); if (n) levels[n] = st.level;
  }
  buildBlock();
  if (block) block.addEventListener("animationend", function (e) { if (e.animationName === "ebt-glint") block.classList.remove("glint"); });

  /* "+n" beside the reactions row of the message that earned it (or beside your name on a fresh post) */
  function plus(m) {
    var row = msgs.querySelector('.msg[data-id="' + m.message_id + '"]'); if (!row || calm()) return;
    var box = row.querySelector(".rx"), temp = false;
    if (!box) {
      box = row.querySelector(".who");
      if (!box) { var hd = holder(row); if (!hd) return; box = document.createElement("div"); box.className = "rx"; hd.appendChild(box); temp = true; }
    }
    var p = document.createElement("span"); p.className = "xp-plus"; p.textContent = "+" + m.gain; p.setAttribute("aria-hidden", "true");
    box.appendChild(p);
    p.addEventListener("animationend", function () { p.remove(); if (temp && !box.querySelector(".rx-c") && !box.children.length) box.remove(); });
  }

  /* ---------------------------------------------------------------- people card: LVL n */
  function decorateCard() {
    if (!pmenu || pmenu.hidden || !pmenu.classList.contains("pcard") || pmenu.querySelector(".pc-lv")) return;
    var h = pmenu.querySelector(".pm-h"), s = pmenu.querySelector(".pc-s"); if (!h || !s) return;
    var name = (h.dataset.login || h.textContent).trim(), lv = levels[name.toLowerCase()] || 1;
    var d = document.createElement("div"); d.className = "pc-lv"; d.textContent = "LVL " + lv;
    s.parentNode.insertBefore(d, s.nextSibling);
  }
  if (pmenu) new MutationObserver(decorateCard).observe(pmenu, { childList: true, attributes: true, attributeFilter: ["hidden", "class"] });
  function loadLevels() {
    return api("GET", "/api/xp/levels").then(function (j) {
      levels = {}; Object.keys(j.levels || {}).forEach(function (k) { levels[k.toLowerCase()] = j.levels[k]; });
    }).catch(function () {});
  }
  function loadMine() { return api("GET", "/api/xp").then(function (st) { show(st, false); }).catch(function () {}); }

  /* ---------------------------------------------------------------- live */
  function onSocket(m) {
    if (!m || !m.type) return;
    if (m.type === "reactions") {
      rx[m.id] = m.reactions && Object.keys(m.reactions).length ? m.reactions : null;
      var row = msgs.querySelector('.msg[data-id="' + m.id + '"]'); if (row) paintRow(row);
    } else if (m.type === "xp") {
      show(m.state, true); plus(m);
    } else if (m.type === "xp-level") {
      levels[String(m.name).toLowerCase()] = m.level;
    } else if (m.type === "hello") {   // (re)connected: anything could have changed while away
      rx = {}; scan(); loadMine(); loadLevels();
    }
  }
  window.DisnutsXP = { onSocket: onSocket, get state() { return me; }, get levels() { return Object.assign({}, levels); } };
  scan();
})();
