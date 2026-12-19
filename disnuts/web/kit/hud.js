/* Disnuts HUD look (the default; Settings > Display > Classic look turns it off).
   Runs once after app.js and only moves the app's own controls into the HUD's three columns, so every
   button keeps its id and its wiring in app.js. Adds the mic level meter and the server menu.
   Costs nothing at rest: no animation loop; the meter ticks at 15 fps only while you're in voice with
   the window in front, and the voice card's ping / timer copy once a second in front only. */
(function () {
  "use strict";
  var html = document.documentElement;
  var classic = false;
  try { classic = localStorage.getItem("disnuts-look") === "classic"; } catch (_) { /* storage off: HUD */ }
  if (classic) { html.setAttribute("data-theme", "hotlunch"); return; }
  function $(id) { return document.getElementById(id); }
  var D = window.__disnuts || {};
  function mk(tag, cls, attrs) {
    var e = document.createElement(tag); if (cls) e.className = cls;
    if (attrs) Object.keys(attrs).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    return e;
  }
  var rail = $("rail"), side = document.querySelector(".side"), main = $("main");
  if (!rail || !side || !main) return;
  html.classList.add("hud-built");

  /* ---- left column: server header + menu ---- */
  var server = rail.querySelector(".server");
  var menuBtn = mk("button", "srv-menu-btn", { id: "srvMenuBtn", type: "button", "aria-haspopup": "menu", "aria-expanded": "false", title: "Server menu" });
  menuBtn.appendChild(server.querySelector("h1"));
  var caret = mk("span", "caret", { "aria-hidden": "true" }); caret.textContent = "▾"; menuBtn.appendChild(caret);
  server.insertBefore(menuBtn, server.firstChild);
  var srvMenu = mk("div", "hpop srv-menu", { id: "srvMenu", role: "menu", hidden: "" });
  var invItem = mk("button", "hp-i", { type: "button", role: "menuitem", "data-proxy": "inviteBtn" }); invItem.textContent = "Invite a friend";
  srvMenu.appendChild(invItem);
  var host = $("hostBtn"); host.classList.add("hp-i"); host.setAttribute("role", "menuitem"); srvMenu.appendChild(host);
  var joinItem = mk("button", "hp-i", { type: "button", role: "menuitem", "data-joinsrv": "1" }); joinItem.textContent = "Join or add another server";
  srvMenu.appendChild(joinItem);
  server.appendChild(srvMenu);
  function closeSrvMenu() { srvMenu.hidden = true; menuBtn.setAttribute("aria-expanded", "false"); }
  menuBtn.addEventListener("click", function (e) {
    e.stopPropagation();
    srvMenu.hidden = !srvMenu.hidden; menuBtn.setAttribute("aria-expanded", String(!srvMenu.hidden));
    if (!srvMenu.hidden) { var f = srvMenu.querySelector("button:not([hidden])"); if (f) f.focus(); }
  });
  srvMenu.addEventListener("click", function (e) {
    var b = e.target.closest("button"); if (!b) return;
    closeSrvMenu();
    if (b.dataset.proxy) $(b.dataset.proxy).click();
    else if (b.dataset.joinsrv) { var add = document.querySelector("#srvs .svicon.add"); if (add) add.click(); }
  });
  document.addEventListener("pointerdown", function (e) { if (!srvMenu.hidden && !e.target.closest("#srvMenu") && !e.target.closest("#srvMenuBtn")) closeSrvMenu(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !srvMenu.hidden) { closeSrvMenu(); menuBtn.focus(); } });

  /* the server strip only shows when you're on more than one server; the header shows this server's icon */
  var glyph = $("glyph");
  function syncServers() {
    var icons = document.querySelectorAll("#srvs .svicon:not(.add)");
    html.classList.toggle("multi-srv", icons.length > 1);
    var img = document.querySelector("#srvs .svicon.on img");
    var src = img ? img.getAttribute("src") : "/kit/disnuts-icon.svg";
    var cur = glyph.querySelector("img");
    if (!cur || cur.getAttribute("src") !== src) glyph.innerHTML = '<img alt="" src="' + src.replace(/"/g, "&quot;") + '">';
  }
  new MutationObserver(syncServers).observe($("srvs"), { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "src"] });
  // app.js draws its own pixel glyph into #glyph on start: put the icon back when that happens
  new MutationObserver(function () { if (!glyph.querySelector("img")) syncServers(); }).observe(glyph, { childList: true });
  syncServers();

  /* ---- left column, bottom: voice card, mic meter, you, mute / deafen / settings ---- */
  var dock = $("dock"), me = rail.querySelector(".me");
  var conn = dock.querySelector(".conn");
  var stats = mk("div", "vc-stats");
  stats.innerHTML = '<span class="vc-srv"></span><span class="grow"></span><span id="hudPing">-</span> ms · <span id="hudTimer">0:00</span>';
  conn.parentNode.insertBefore(stats, conn.nextSibling);
  stats.querySelector(".vc-srv").textContent = ($("srvName") || {}).textContent || "";   // this server's name (Disnuts is the app)

  var vu = mk("div", "hud-vu", { id: "hudVu", role: "meter", "aria-label": "Your mic level", "aria-valuemin": "0", "aria-valuemax": "16", "aria-valuenow": "0" });
  vu.innerHTML = '<span class="vu-ic" aria-hidden="true"></span><span class="vu-leds"></span><span class="vu-t" id="hudVuT">NOT IN VOICE</span>';
  var leds = vu.querySelector(".vu-leds"), L = [];
  for (var i = 0; i < 16; i++) { var d = mk("i"); leds.appendChild(d); L.push(d); }
  me.parentNode.insertBefore(vu, me);

  var acct = document.querySelector(".acct"), acctBtn = $("acctBtn");
  acctBtn.title = "Your profile"; acctBtn.setAttribute("aria-label", "Your profile");
  var shownName = $("acctName") ? $("acctName").textContent : "";   // text, never HTML (display names are free text)
  acctBtn.innerHTML = '<span class="ab-n" id="acctName"></span><span class="ab-s"><i class="pres" aria-hidden="true"></i><span id="hudState">Online</span></span>';
  $("acctName").textContent = shownName;
  me.insertBefore(acct, $("meAv").nextSibling);
  var btns = mk("div", "hud-btns");
  btns.appendChild($("muteBtn")); btns.appendChild($("deafBtn")); btns.appendChild($("ovBtn")); btns.appendChild($("gearBtn"));
  me.parentNode.insertBefore(btns, me.nextSibling);
  // your own state line under your name follows the app's (online / in Squad / reconnecting)
  var meState = $("meState"), hs = $("hudState");
  function syncState() { var t = meState.textContent || "online"; hs.textContent = t.charAt(0).toUpperCase() + t.slice(1); }
  new MutationObserver(syncState).observe(meState, { childList: true, characterData: true, subtree: true });
  syncState();
  // app.js re-creates #meAv when your picture changes: keep the account button right after it
  new MutationObserver(function () { var av = $("meAv"); if (av && av.nextSibling !== acct) me.insertBefore(acct, av.nextSibling); }).observe(me, { childList: true });

  /* ---- middle: banners and toasts sit under the chat header ---- */
  var chead = main.querySelector(".chead");
  ["toast", "soundBar", "verBar", "netBar"].forEach(function (id) { var el = $(id); if (el) chead.parentNode.insertBefore(el, chead.nextSibling); });

  /* ---- right column: People header with Invite; Leave your mark + connection line at the bottom ---- */
  var peopleHd = mk("div", "side-hd");
  peopleHd.innerHTML = '<span class="lbl">People</span><span class="grow"></span>';
  var inv = $("inviteBtn"); inv.querySelector("span").textContent = "Invite a friend";
  peopleHd.appendChild(inv);
  side.insertBefore(peopleHd, side.firstChild);
  var foot = mk("div", "side-foot");
  foot.appendChild($("carveTg"));
  var mini = document.querySelector(".ro-mini"); if (mini) foot.appendChild(mini);
  side.appendChild(foot);

  /* ---- sliders: amber up to the fader cap (WebKit can't fill a range track by itself) ---- */
  function fill(r) {
    var lo = +r.min || 0, hi = r.max === "" ? 100 : +r.max, v = +r.value;
    var p = hi > lo ? Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100)) : 0;
    r.style.setProperty("--p", p.toFixed(1) + "%");
  }
  function fillAll(root) { Array.prototype.forEach.call((root || document).querySelectorAll("input[type=range]"), fill); }
  document.addEventListener("input", function (e) { if (e.target.type === "range") fill(e.target); }, true);
  ["setBody", "pmenu", "tiles", "chs"].forEach(function (id) {
    var el = $(id); if (el) new MutationObserver(function () { fillAll(el); }).observe(el, { childList: true, subtree: true });
  });
  fillAll();

  /* ---- voice card numbers, once a second while in front ---- */
  function syncCard() {
    if (!D.inVoice) return;
    var p = $("roPing"), t = $("vTimer");
    if (p && $("hudPing").textContent !== p.textContent) $("hudPing").textContent = p.textContent;
    if (t) { var v = t.textContent.replace(/^0(\d:)/, "$1"); if ($("hudTimer").textContent !== v) $("hudTimer").textContent = v; }
    var vs = stats.querySelector(".vc-srv"), name = ($("srvName") || {}).textContent || "";
    if (vs.textContent !== name) vs.textContent = name;
  }

  /* ---- mic level meter: 16 LEDs + a peak LED that holds 0.8 s; green = your live voice ---- */
  var lastLv = -1, lastPk = -1, pk = 0, pkAt = 0, mode = "", vuTimer = 0;
  function setMode(m, text) {
    if (m === mode) return;
    mode = m; vu.className = "hud-vu vu-" + m; $("hudVuT").textContent = text;
    if (m !== "live") paint(0, -1);
  }
  function paint(lv, p) {
    if (lv === lastLv && p === lastPk) return;
    for (var j = 0; j < 16; j++) { L[j].className = j < lv ? "on" : j === p ? "pk" : ""; }
    lastLv = lv; lastPk = p; vu.setAttribute("aria-valuenow", String(lv));
  }
  function status() {   // the meter's words; true when the LEDs should move
    if (!D.inVoice) { setMode("out", "NOT IN VOICE"); return false; }
    var st = D.micState;
    if (st === "blocked") { setMode("blocked", "MIC BLOCKED"); return false; }
    if (st === "nodevice") { setMode("blocked", "NO MIC FOUND"); return false; }
    if (st !== "ok") { setMode("wait", st === "asking" ? "WAITING FOR MIC" : "NO MIC"); return false; }
    if (!D.micOn || D.deaf) { setMode("muted", "MUTED"); return false; }
    setMode("live", "");
    return true;
  }
  function vuTick() {
    if (!D.inVoice || D.background) { stopVu(); return; }
    if (!status()) return;
    var lvl = D.micLevel || 0, db = 20 * Math.log10(Math.max(lvl, 1e-6));
    var lv = Math.max(0, Math.min(16, Math.round((db + 60) / 60 * 16)));
    var now = performance.now();
    if (lv >= pk || now - pkAt > 800) { pk = lv; pkAt = now; }
    paint(lv, pk > lv ? pk - 1 : -1);
  }
  function startVu() { if (!vuTimer) vuTimer = setInterval(vuTick, 66); }
  function stopVu() { clearInterval(vuTimer); vuTimer = 0; if (!D.inVoice) setMode("out", "NOT IN VOICE"); }
  function everySecond() {
    syncCard(); status();
    if (D.inVoice && !D.background) startVu(); else stopVu();
  }
  setMode("out", "NOT IN VOICE");
  if (typeof D.fgEvery === "function") D.fgEvery(1000, everySecond);
  // react at once to join / leave / mute instead of waiting for the next second
  ["muteBtn", "deafBtn", "leaveBtn"].forEach(function (id) { $(id).addEventListener("click", function () { setTimeout(everySecond, 0); }); });
  var kick = function () { setTimeout(everySecond, 0); };
  new MutationObserver(kick).observe(dock, { attributes: true, attributeFilter: ["hidden"] });
  new MutationObserver(kick).observe($("micWarn"), { attributes: true, childList: true, subtree: true, characterData: true });
  new MutationObserver(kick).observe($("muteBtn"), { attributes: true, attributeFilter: ["class"] });
})();
