/* Disnuts web app: login, channels + live chat, clips, voice + screen share, themes, stall walls.
   Everything talks only to this Disnuts server. Nothing is logged or sent anywhere else. */
(function () {
"use strict";
var $ = function (id) { return document.getElementById(id); };

/* ---------------------------------------------------------------- helpers */
function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
function fmtTime(ts) { var d = new Date(ts * 1000), h = d.getHours(), m = d.getMinutes(), ap = h >= 12 ? "PM" : "AM"; h = h % 12 || 12; return h + ":" + (m < 10 ? "0" : "") + m + " " + ap; }
function fmtDay(ts) {
  var d = new Date(ts * 1000), now = new Date(), y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === now.toDateString()) return "Today";
  if (d.toDateString() === y.toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: d.getFullYear() === now.getFullYear() ? undefined : "numeric" });
}
function fmtDur(s) { s = Math.floor(s); var m = Math.floor(s / 60), r = s % 60; return m + ":" + (r < 10 ? "0" : "") + r; }
function fmtSize(n) { var u = ["B", "KB", "MB", "GB", "TB"], i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; }
function linkify(s) { return esc(s).replace(/\bhttps?:\/\/[^\s<]+/g, function (u) { return '<a href="' + u + '" target="_blank" rel="noopener noreferrer">' + u + "</a>"; }); }

var toastT = null;
function toast(msg) {
  var el = $("toast"); el.textContent = msg; el.classList.add("show");
  clearTimeout(toastT); toastT = setTimeout(function () { el.classList.remove("show"); }, 2600);
}

function api(method, path, body, headers) {
  var opt = { method: method, credentials: "same-origin", headers: headers || {} };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  return fetch(path, opt).then(function (r) {
    return r.json().catch(function () { return {}; }).then(function (j) {
      if (!r.ok) { var e = new Error(j.error || ("error " + r.status)); e.status = r.status; throw e; }
      return j;
    });
  });
}

/* ---------------------------------------------------------------- icons (from the approved mockup) */
var I = {
  spk: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M2 6h3l4-3v10l-4-3H2z"/><path d="M11.5 5.5a3.5 3.5 0 0 1 0 5"/></svg>',
  mic: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="5.5" y="1.5" width="5" height="8"/><path d="M3 8a5 5 0 0 0 10 0M8 13v2"/></svg>',
  micOff: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="5.5" y="1.5" width="5" height="8"/><path d="M3 8a5 5 0 0 0 10 0M8 13v2M2 2l12 12"/></svg>',
  head: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M2.5 11V8a5.5 5.5 0 0 1 11 0v3"/><rect x="1.5" y="9.5" width="3" height="5"/><rect x="11.5" y="9.5" width="3" height="5"/></svg>',
  headOff: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M2.5 11V8a5.5 5.5 0 0 1 11 0v3"/><rect x="1.5" y="9.5" width="3" height="5"/><rect x="11.5" y="9.5" width="3" height="5"/><path d="M1 1l14 14"/></svg>',
  screen: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="1.5" y="2.5" width="13" height="9"/><path d="M5 14.5h6M8 11.5v3"/></svg>',
  hang: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M1.5 9.5v-2c4-3 9-3 13 0v2l-3 .5-.5-2a8 8 0 0 0-6 0l-.5 2z"/></svg>'
};
$("muteBtn").querySelector(".ic").innerHTML = I.mic;
$("deafBtn").querySelector(".ic").innerHTML = I.head;
$("shareBtn").querySelector(".ic").innerHTML = I.screen;
$("leaveBtn").querySelector(".ic").innerHTML = I.hang;

/* ---------------------------------------------------------------- state */
var ME = null;                       // {id, name, is_admin, needs_password, theme}
var members = [];                    // [{name, is_admin}]
var online = [];                     // names with the app open
var voiceRoster = [];                // [{name, mic, sharing}] from the server
var DEFAULT_CHANNELS = ["general", "clips", "plans"];
var TOPICS = { general: "Hang out. Drop a clip anywhere to share it.", clips: "Uploads stay on the Disnuts server. Full quality, no compression.", plans: "Schedule + loadouts" };
var channelList = DEFAULT_CHANNELS.slice();
var cur = "general";
var msgsBy = {};                     // channel -> [message]
var unread = {};
var sock = null, sockDelay = 1000, pingSent = 0, rtt = null;

function avClass(name) {
  var i = members.findIndex(function (m) { return m.name.toLowerCase() === String(name).toLowerCase(); });
  return (i < 0 ? name.length : i) % 2 ? "c" : "e";
}
function initial(name) { return esc(String(name || "?").charAt(0).toUpperCase()); }

/* ================================================================ LOGIN */
function showGate(mode, note) {
  $("app").hidden = true; $("gate").hidden = false;
  $("gateTabs").hidden = mode === "password";
  $("loginForm").hidden = mode !== "login";
  $("signupForm").hidden = mode !== "signup";
  $("pwForm").hidden = mode !== "password";
  document.querySelectorAll("#gateTabs button").forEach(function (b) { b.classList.toggle("on", b.dataset.tab === mode); });
  if (mode === "password") {
    $("pwNote").textContent = note || "Pick a password so you can log in from any device.";
    $("pwForm").elements.name.value = ME ? ME.name : "";
  }
  var f = mode === "login" ? $("loginForm") : mode === "signup" ? $("signupForm") : $("pwForm");
  var first = f.querySelector("input:not([hidden])"); if (first) setTimeout(function () { first.focus(); }, 0);
}
$("gateTabs").addEventListener("click", function (e) { var b = e.target.closest("button"); if (b) showGate(b.dataset.tab); });

function busy(form, on) { form.querySelector(".go").disabled = on; }

$("loginForm").addEventListener("submit", function (e) {
  e.preventDefault();
  var f = this; busy(f, true); $("loginErr").textContent = "";
  api("POST", "/api/login", { name: f.elements.name.value.trim(), password: f.elements.password.value })
    .then(function (j) { f.reset(); afterLogin(j.me); })
    .catch(function (err) { $("loginErr").textContent = err.message; })
    .then(function () { busy(f, false); });
});
$("signupForm").addEventListener("submit", function (e) {
  e.preventDefault();
  var f = this; $("signupErr").textContent = "";
  if (f.elements.password.value !== f.elements.password2.value) { $("signupErr").textContent = "the two passwords don't match"; return; }
  busy(f, true);
  api("POST", "/api/signup", { code: f.elements.code.value.trim(), name: f.elements.name.value.trim(), password: f.elements.password.value })
    .then(function (j) { f.reset(); afterLogin(j.me); })
    .catch(function (err) { $("signupErr").textContent = err.message; })
    .then(function () { busy(f, false); });
});
$("pwForm").addEventListener("submit", function (e) {
  e.preventDefault();
  var f = this; $("pwErr").textContent = "";
  if (f.elements.password.value !== f.elements.password2.value) { $("pwErr").textContent = "the two passwords don't match"; return; }
  busy(f, true);
  api("POST", "/api/password", { password: f.elements.password.value })
    .then(function (j) { f.reset(); toast("Password saved"); afterLogin(j.me); })
    .catch(function (err) { $("pwErr").textContent = err.message; })
    .then(function () { busy(f, false); });
});

function afterLogin(me) {
  ME = me;
  if (me.needs_password) {
    showGate("password", me.must_change ? "The host reset your password. Pick a new one." :
      "Welcome back, " + me.name + ". Pick a password so you can log in from any device (phone too).");
    return;
  }
  startApp();
}

function boot() {
  var steps = Promise.resolve();
  var k = location.hash.match(/[#&]k=([^&]+)/), t = location.hash.match(/[#&]t=([^&]+)/);
  var inv = location.hash.match(/[#&]i=([^&]+)/), invName = location.hash.match(/[#&]n=([^&]+)/);
  if (k || t || inv) history.replaceState(null, "", location.pathname);   // never leave secrets in the address bar
  if (k) steps = steps.then(function () {
    return api("POST", "/api/session", undefined, { Authorization: "Bearer " + decodeURIComponent(k[1]) })
      .catch(function (e) { toast("That login link doesn't work any more (" + e.message + ")"); });
  });
  if (t) steps = steps.then(function () {
    return api("POST", "/api/session/code", { code: decodeURIComponent(t[1]) })
      .catch(function (e) { toast("Login link: " + e.message); });
  });
  steps.then(function () { return api("GET", "/api/me"); })
    .then(afterLogin)
    .catch(function () {
      // An older browser login (the /hangout page keeps a token here): swap it for a real login once.
      var tok = null; try { tok = localStorage.getItem("disnuts-token"); } catch (_) {}
      if (!tok && inv) {   // a friend's disnuts-NAME.exe with an invite: sign-up form, code filled in
        showGate("signup");
        $("signupForm").elements.code.value = decodeURIComponent(inv[1]);
        if (invName) $("signupForm").elements.name.value = decodeURIComponent(invName[1]);
        var pw = $("signupForm").elements.password; setTimeout(function () { pw.focus(); }, 0);
        return;
      }
      if (!tok) { showGate("login"); return; }
      api("POST", "/api/session", undefined, { Authorization: "Bearer " + tok })
        .then(function (j) { afterLogin(j.me); })
        .catch(function () { try { localStorage.removeItem("disnuts-token"); } catch (_) {} showGate("login"); });
    });
}

function logout() {
  leaveVoice(true);
  try { localStorage.removeItem("disnuts-token"); sessionStorage.removeItem("disnuts-session"); } catch (_) {}
  var s = sock; sock = null; if (s) s.close();
  api("POST", "/api/logout").catch(function () {}).then(function () { location.replace("/"); });
}

/* ================================================================ APP START */
var started = false;
function startApp() {
  $("gate").hidden = true; $("app").hidden = false;
  $("acctName").textContent = ME.name;
  $("meName").textContent = ME.name;
  $("meAv").textContent = ME.name.charAt(0).toUpperCase();
  $("hostBtn").hidden = !ME.is_admin;
  $("inviteBtn").hidden = !ME.is_admin;
  applyTheme();
  $("roHost").textContent = location.hostname;
  $("roAddr").textContent = location.host;
  $("roLink").textContent = location.protocol === "https:" ? "https · own cert" : "http (local)";
  if (started) return;
  started = true;
  loadMembers();
  loadClipsSummary();
  api("GET", "/api/channels").then(function (j) {
    j.channels.forEach(function (c) { if (channelList.indexOf(c.channel) < 0) channelList.push(c.channel); });
    renderRail();
  }).catch(function () {});
  switchCh("general");
  connect();
  loadWall();
}

function loadMembers() {
  return api("GET", "/api/members").then(function (j) { members = j.members; renderMembers(); renderRail(); }).catch(function () {});
}

/* ================================================================ LIVE SOCKET */
function connect() {
  var proto = location.protocol === "https:" ? "wss:" : "ws:";
  var ws = sock = new WebSocket(proto + "//" + location.host + "/ws");
  ws.onopen = function () {
    sockDelay = 1000;
    ws.send(JSON.stringify({ type: "watch" }));
    $("roDot").style.background = ""; $("roHead").textContent = "PRIVATE · OWN SERVER";
    // catch up on anything missed while disconnected
    var list = msgsBy[cur];
    if (list) fetchMessages(cur, list.length ? list[list.length - 1].id : null);
    loadWall();
    sendPing();
  };
  ws.onmessage = function (ev) {
    var m; try { m = JSON.parse(ev.data); } catch (_) { return; }
    if (m.type === "message") onMessage(m.message);
    else if (m.type === "presence") {
      online = m.online; renderMembers(); updateReadout();
      var known = {}; members.forEach(function (x) { known[x.name.toLowerCase()] = 1; });
      if (online.some(function (n) { return !known[n.toLowerCase()]; })) loadMembers();   // someone new signed up
    }
    else if (m.type === "voice") { voiceRoster = m.peers; renderRail(); renderMembers(); updateReadout(); }
    else if (m.type === "wall") wallEvent(m);
    else if (m.type === "pong") { rtt = Math.round(performance.now() - m.t); updateReadout(); }
    else if (m.type === "error") toast(m.error);
  };
  ws.onclose = function () {
    if (sock !== ws) return;
    sock = null;
    $("roDot").style.background = "var(--warn)"; $("roHead").textContent = "RECONNECTING…";
    api("GET", "/api/me").then(function () {
      setTimeout(connect, sockDelay); sockDelay = Math.min(sockDelay * 2, 15000);
    }).catch(function (e) {
      if (e.status === 401) { toast("You were logged out"); setTimeout(function () { location.replace("/"); }, 1200); }
      else { setTimeout(connect, sockDelay); sockDelay = Math.min(sockDelay * 2, 15000); }
    });
  };
}
function sendPing() { if (sock && sock.readyState === 1) sock.send(JSON.stringify({ type: "ping", t: performance.now() })); }
setInterval(sendPing, 5000);

/* ================================================================ CHANNELS + CHAT */
function renderRail() {
  var h = '<div class="grp"><span class="lbl">Text</span><span class="lbl">' + channelList.length + "</span></div>";
  channelList.forEach(function (k) {
    h += '<button class="ch' + (cur === k ? " on" : "") + '" data-ch="' + esc(k) + '"><span class="ico">#</span><span class="nm">' + esc(k) + "</span>" +
      (unread[k] && cur !== k ? '<span class="unread"></span>' : "") + "</button>";
  });
  h += '<button class="ch add" data-add="1"><span class="ico">+</span><span class="nm">new channel</span></button>';
  h += '<div class="grp"><span class="lbl">Voice</span><span class="lbl">1</span></div>';
  h += '<button class="ch' + (inVoice ? " on" : "") + '" data-voice="squad"><span class="ico">' + I.spk + '</span><span class="nm">Squad</span><span class="ct">' + voiceRoster.length + "/4</span></button>";
  h += '<div class="vusers">';
  voiceRoster.forEach(function (u) {
    var flags = "";
    if (!u.mic) flags += I.micOff;
    if (u.name === ME.name && deaf) flags += I.headOff;
    if (u.sharing) flags += '<span class="live">LIVE</span>';
    h += '<div class="vu"><div class="av ' + avClass(u.name) + '" data-talkname="' + esc(u.name) + '">' + initial(u.name) + "</div>" + esc(u.name) + '<span class="flags">' + flags + "</span></div>";
  });
  h += "</div>";
  $("chs").innerHTML = h;
  $("memberCount").textContent = members.length + " member" + (members.length === 1 ? "" : "s");
  document.documentElement.classList.toggle("in-voice", voiceRoster.length > 0);
}
$("chs").addEventListener("click", function (e) {
  var b = e.target.closest("button"); if (!b) return;
  if (b.dataset.ch) { switchCh(b.dataset.ch); closeNav(); }
  else if (b.dataset.add) {
    var n = (prompt("New channel name (a-z, 0-9, - and _):") || "").trim().replace(/^#/, "").toLowerCase();
    if (!n) return;
    if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(n)) { toast("Channel names: a-z, 0-9, - and _ (up to 32)"); return; }
    if (channelList.indexOf(n) < 0) channelList.push(n);
    switchCh(n); closeNav();
  }
  else if (b.dataset.voice === "squad") { if (!inVoice) joinVoice(); closeNav(); }
});

function switchCh(k) {
  cur = k; unread[k] = false;
  $("chName").textContent = "# " + k;
  $("chTopic").textContent = TOPICS[k] || "";
  $("input").placeholder = "Message #" + k;
  renderRail();
  if (msgsBy[k]) renderMsgs(); else { $("msgs").innerHTML = '<div class="sys">loading…</div>'; fetchMessages(k, null); }
}

function fetchMessages(ch, after) {
  var q = "/api/messages?channel=" + encodeURIComponent(ch) + "&limit=" + (after ? 500 : 200) + (after ? "&after=" + after : "");
  return api("GET", q).then(function (j) {
    var list = msgsBy[ch] = msgsBy[ch] || [];
    var have = {}; list.forEach(function (m) { have[m.id] = 1; });
    j.messages.forEach(function (m) { if (!have[m.id]) list.push(m); });
    list.sort(function (a, b) { return a.id - b.id; });
    if (ch === cur) renderMsgs();
  }).catch(function (e) { if (ch === cur) $("msgs").innerHTML = '<div class="sys">couldn\'t load messages: ' + esc(e.message) + "</div>"; });
}

function onMessage(m) {
  if (channelList.indexOf(m.channel) < 0) { channelList.push(m.channel); }
  var list = msgsBy[m.channel];
  if (list) {
    if (list.some(function (x) { return x.id === m.id; })) return;
    list.push(m);
  }
  if (m.kind === "clip") loadClipsSummary();
  if (m.channel === cur) {
    if (list) appendMsg(m); else fetchMessages(cur, null);
  } else { unread[m.channel] = true; }
  renderRail();
  if (document.hidden && m.user !== ME.name) document.title = "(new) Disnuts";
}
document.addEventListener("visibilitychange", function () { if (!document.hidden) document.title = "Disnuts"; });

function clipInfo(m) {
  var mm = /^posted a clip: (.*) \(([^()]*)\)\s+->/.exec(m.text || "");
  return { id: m.clip_id, name: mm ? mm[1] : "clip", size: mm ? mm[2] : "" };
}
var VIDEO_EXT = /\.(mp4|m4v|webm|mov|ogv|ogg)$/i, IMG_EXT = /\.(png|jpe?g|gif|webp)$/i, AUDIO_EXT = /\.(mp3|m4a|wav|opus|flac|aac)$/i;
function clipHTML(c) {
  var src = "/api/clips/" + encodeURIComponent(c.id), media = "";
  if (VIDEO_EXT.test(c.name)) media = '<video controls preload="none" playsinline src="' + src + '?inline=1"></video>';
  else if (IMG_EXT.test(c.name)) media = '<img alt="" style="display:block;max-width:100%;max-height:300px" src="' + src + '?inline=1">';
  else if (AUDIO_EXT.test(c.name)) media = '<audio controls preload="none" style="width:100%" src="' + src + '?inline=1"></audio>';
  return '<div class="clip" data-clip="' + esc(c.id) + '">' + media +
    '<div class="meta"><span class="fn" title="' + esc(c.name) + '">' + esc(c.name) + '</span><span class="sz">' + esc(c.size) + "</span>" +
    '<a href="' + src + '" download="' + esc(c.name) + '">Save</a></div></div>';
}

function msgHTML(m, prev) {
  var cont = prev && prev.user === m.user && m.created_at - prev.created_at < 300 && fmtDay(prev.created_at) === fmtDay(m.created_at);
  var body = m.kind === "clip" ? clipHTML(clipInfo(m)) : '<div class="txt">' + linkify(m.text) + "</div>";
  var day = !prev || fmtDay(prev.created_at) !== fmtDay(m.created_at) ? '<div class="day"><span class="lbl">' + esc(fmtDay(m.created_at)) + "</span></div>" : "";
  return day + '<div class="msg' + (cont ? " cont" : "") + '" data-id="' + m.id + '"><div class="av ' + avClass(m.user) + '">' + initial(m.user) + "</div><div>" +
    (cont ? "" : '<div class="who"><b>' + esc(m.user) + "</b><time>" + fmtTime(m.created_at) + "</time></div>") + body + "</div></div>";
}
function renderMsgs() {
  var list = msgsBy[cur] || [], h = '<div class="sys">Start of <b>#' + esc(cur) + "</b> · private server</div>";
  list.forEach(function (m, i) { h += msgHTML(m, list[i - 1]); });
  var keep = Array.prototype.slice.call($("msgs").querySelectorAll(".upl-wrap"));
  $("msgs").innerHTML = h;
  keep.forEach(function (u) { if (u.dataset.ch === cur) $("msgs").appendChild(u); });
  $("chCount").textContent = list.length + " msgs";
  scrollEnd(true);
}
function appendMsg(m) {
  var list = msgsBy[cur], el = $("msgs");
  var near = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  var tmp = document.createElement("div"); tmp.innerHTML = msgHTML(m, list[list.length - 2]);
  var firstUpl = el.querySelector(".upl-wrap");
  while (tmp.firstChild) el.insertBefore(tmp.firstChild, firstUpl);
  $("chCount").textContent = list.length + " msgs";
  if (near || m.user === ME.name) scrollEnd(true);
}
function scrollEnd() { var el = $("msgs"); el.scrollTop = el.scrollHeight; }
$("msgs").addEventListener("load", function (e) { if (e.target.tagName === "IMG") scrollEnd(); }, true);

function send() {
  var v = $("input").value.trim(); if (!v) return;
  if (sock && sock.readyState === 1) {
    sock.send(JSON.stringify({ type: "say", channel: cur, text: v }));
    $("input").value = "";
  } else {
    api("POST", "/api/messages", { channel: cur, text: v }).then(function () { $("input").value = ""; })
      .catch(function (e) { toast("Not sent: " + e.message); });
  }
}
$("input").addEventListener("keydown", function (e) { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
$("sendBtn").addEventListener("click", send);

/* ================================================================ CLIPS: upload with progress */
var clipsTotal = { n: 0, bytes: 0 };
function loadClipsSummary() {
  api("GET", "/api/clips?limit=1000").then(function (j) {
    clipsTotal.n = j.clips.length; clipsTotal.bytes = j.clips.reduce(function (a, c) { return a + c.size; }, 0);
    updateReadout();
  }).catch(function () {});
}
var uploadSeq = 0;
function upload(file) {
  var ch = cur, id = "up" + (++uploadSeq);
  var card = document.createElement("div");
  card.className = "msg"; card.innerHTML = '<div class="av ' + avClass(ME.name) + '">' + initial(ME.name) + '</div><div><div class="who"><b>' + esc(ME.name) + "</b><time>uploading</time></div>" +
    '<div class="upl" id="' + id + '"><div class="r"><span>' + esc(file.name) + '</span><span class="pct">0%</span></div><div class="track"><i></i></div>' +
    '<div class="sub"><span class="st">uploading to the Disnuts server</span><button class="x">Cancel</button></div></div></div>';
  var wrap = document.createElement("div"); wrap.className = "upl-wrap"; wrap.appendChild(card);
  wrap.dataset.ch = ch;
  $("msgs").appendChild(wrap); scrollEnd();
  var xhr = new XMLHttpRequest(), started = Date.now();
  xhr.open("POST", "/api/clips?channel=" + encodeURIComponent(ch) + "&name=" + encodeURIComponent(file.name));
  xhr.setRequestHeader("X-File-Size", String(file.size));
  xhr.upload.onprogress = function (e) {
    if (!e.lengthComputable) return;
    var p = e.loaded / e.total * 100, el = $(id); if (!el) return;
    var rate = e.loaded / Math.max(0.5, (Date.now() - started) / 1000);
    el.querySelector(".track i").style.width = p + "%";
    el.querySelector(".pct").textContent = Math.floor(p) + "% · " + fmtSize(e.loaded) + " / " + fmtSize(e.total);
    el.querySelector(".st").textContent = fmtSize(rate) + "/s" + (p < 100 ? " · " + fmtDur((e.total - e.loaded) / rate) + " left" : " · checking");
  };
  function fail(msg) {
    var el = $(id); if (!el) return;
    el.classList.add("err"); el.querySelector(".st").textContent = msg; el.querySelector(".x").textContent = "Close";
    el.querySelector(".x").onclick = function () { wrap.remove(); };
  }
  xhr.onload = function () {
    if (xhr.status >= 200 && xhr.status < 300) { wrap.remove(); toast("Clip uploaded"); }
    else { var j = {}; try { j = JSON.parse(xhr.responseText); } catch (_) {} fail("Failed: " + (j.error || xhr.status)); }
  };
  xhr.onerror = function () { fail("Failed: connection lost"); };
  xhr.onabort = function () { wrap.remove(); toast("Upload canceled"); };
  card.querySelector(".x").onclick = function () { xhr.abort(); };
  xhr.send(file);
}
$("attachBtn").addEventListener("click", function () { $("fileIn").click(); });
$("fileIn").addEventListener("change", function () { Array.prototype.forEach.call(this.files, upload); this.value = ""; });
var dragDepth = 0;
function hasFiles(e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0; }
window.addEventListener("dragenter", function (e) { if (!hasFiles(e) || $("app").hidden) return; e.preventDefault(); dragDepth++; $("dropHint").hidden = false; });
window.addEventListener("dragover", function (e) { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener("dragleave", function () { if (--dragDepth <= 0) { dragDepth = 0; $("dropHint").hidden = true; } });
window.addEventListener("drop", function (e) {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth = 0; $("dropHint").hidden = true;
  if ($("app").hidden) return;
  Array.prototype.forEach.call(e.dataTransfer.files, upload);
});

/* ================================================================ VOICE + SCREEN SHARE
   Folded in from /hangout: WebRTC mesh straight between browsers over the private network,
   signaling via /hangout/ws, mic noise gate, quality picker, no echo from shared screen audio. */
var QUALITY = {
  "720p30":  { w: 1280, h: 720,  fps: 30, bitrate: 4000000 },
  "1080p30": { w: 1920, h: 1080, fps: 30, bitrate: 8000000 },
  "1080p60": { w: 1920, h: 1080, fps: 60, bitrate: 12000000 }
};
var RTC_CONFIG = { iceServers: [] };   // no STUN/TURN: no third parties
var inVoice = false, vws = null, vsession = null, myId = null;
var micStream = null, rawMic = null, micOn = true, deaf = false, screenStream = null, audioCtx = null, gateTimer = null;
var peers = new Map(), watchingId = null, voiceStart = 0, clockTimer = null;
var gateLevel = parseFloat(localStorage.getItem("disnuts-gate") || "0.04");
var screenVideo = document.createElement("video");
screenVideo.autoplay = true; screenVideo.playsInline = true; screenVideo.muted = true;
screenVideo.addEventListener("dblclick", fullscreen);
$("gateLvl").value = gateLevel;
$("gateLvl").addEventListener("input", function () { gateLevel = +this.value; try { localStorage.setItem("disnuts-gate", gateLevel); } catch (_) {} });

var vbuf = new Uint8Array(512);
function level(an) { an.getByteTimeDomainData(vbuf); var s = 0; for (var i = 0; i < vbuf.length; i++) { var x = (vbuf[i] - 128) / 128; s += x * x; } return Math.sqrt(s / vbuf.length); }

function gateMic(raw) {   // only send the mic while you're louder than GATE (all local; nothing measured is sent or saved)
  var src = audioCtx.createMediaStreamSource(raw);
  var an = audioCtx.createAnalyser(); an.fftSize = 512; src.connect(an);
  var gain = audioCtx.createGain(); gain.gain.value = 0;
  var dest = audioCtx.createMediaStreamDestination();
  src.connect(gain); gain.connect(dest);
  var open = false, lastLoud = 0;
  gateTimer = setInterval(function () {
    var now = performance.now();
    if (level(an) > gateLevel) lastLoud = now;
    var want = gateLevel <= 0 || now - lastLoud < 350;
    if (want !== open) { open = want; gain.gain.setTargetAtTime(open ? 1 : 0, audioCtx.currentTime, open ? 0.005 : 0.06); }
  }, 20);
  meAnalyser = an;
  return dest.stream;
}

function joinVoice() {
  if (inVoice) return;
  if (!window.isSecureContext || !navigator.mediaDevices) {
    toast("Voice needs HTTPS: open Disnuts at its https:// address"); return;
  }
  inVoice = true;
  audioCtx = audioCtx || new AudioContext();
  audioCtx.resume().catch(function () {});
  $("dock").hidden = false; $("stage").classList.add("show");
  $("dockT").textContent = "Connecting…"; $("meState").textContent = "joining Squad";
  renderRail(); renderTiles(); syncCtrls();
  api("POST", "/api/hangout/session").then(function (j) {
    vsession = j.session;
    // If the browser never answers the mic request (prompt ignored), join listen-only after 12 s instead of hanging.
    var ask = navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }, video: false });
    var late = new Promise(function (_, no) { setTimeout(function () { var e = new Error("no answer"); e.name = "mic request timed out"; no(e); }, 12000); });
    ask.then(function (raw) { if (!micStream && !inVoice) raw.getTracks().forEach(function (t) { t.stop(); }); }, function () {});
    return Promise.race([ask, late])
      .then(function (raw) { rawMic = raw; micStream = gateMic(raw); micStream.getAudioTracks().forEach(function (t) { t.enabled = micOn && !deaf; }); })
      .catch(function (e) { micStream = null; toast("No microphone (" + e.name + "): you can still listen"); });
  }).then(function () {
    if (!inVoice) return;
    var proto = location.protocol === "https:" ? "wss:" : "ws:";
    vws = new WebSocket(proto + "//" + location.host + "/hangout/ws?s=" + encodeURIComponent(vsession));
    vws.onmessage = function (ev) { onVoice(JSON.parse(ev.data)); };
    vws.onclose = function () { if (vws) { toast("Voice disconnected"); leaveVoice(true); } };
  }).catch(function (e) { toast("Couldn't join voice: " + e.message); leaveVoice(true); });
}

function leaveVoice(quiet) {
  if (!inVoice) return;
  var s = vws; vws = null; if (s && s.readyState <= 1) s.close();
  stopShare(true);
  Array.from(peers.keys()).forEach(dropPeer);
  [micStream, rawMic].forEach(function (st) { if (st) st.getTracks().forEach(function (t) { t.stop(); }); });
  if (gateTimer) clearInterval(gateTimer);
  clearInterval(clockTimer);
  micStream = rawMic = gateTimer = meAnalyser = null; myId = null; inVoice = false; watchingId = null;
  $("dock").hidden = true; $("stage").classList.remove("show"); $("vTimer").textContent = "00:00";
  $("meState").textContent = "online";
  renderRail(); syncCtrls(); updateReadout();
  if (!quiet) toast("Left Squad");
}

function vsend(o) { if (vws && vws.readyState === 1) vws.send(JSON.stringify(o)); }
function sendState() { vsend({ type: "state", mic: micOn && !deaf && !!micStream, sharing: !!screenStream, screen_stream: screenStream ? screenStream.id : null }); }

function onVoice(msg) {
  if (msg.type === "welcome") {
    myId = msg.id; voiceStart = Date.now();
    $("dockT").textContent = "Voice connected"; $("meState").textContent = "in Squad";
    clockTimer = setInterval(function () { $("vTimer").textContent = ("0" + fmtDur((Date.now() - voiceStart) / 1000)).slice(-5); }, 1000);
    sendState();
    msg.peers.forEach(function (p) { startPeer(getPeer(p.id, p)); });   // newcomer calls everyone already here
    renderTiles(); updateReadout();
  } else if (msg.type === "peer-joined") { getPeer(msg.peer.id, msg.peer); renderTiles(); }
  else if (msg.type === "peer-left") { dropPeer(msg.id); renderTiles(); }
  else if (msg.type === "state") {
    var rec = getPeer(msg.peer.id, msg.peer); Object.assign(rec.info, msg.peer);
    if (!rec.info.sharing && watchingId === rec.id) watchingId = null;
    renderTiles();
  } else if (msg.type === "signal") {
    var r = getPeer(msg.from); if (!r.pc) startPeer(r); onSignal(r, msg.data);
  } else if (msg.type === "error") toast(msg.error);
}

function getPeer(id, info) {
  var rec = peers.get(id);
  if (!rec) {
    rec = { id: id, info: info || { id: id, name: "?" }, pc: null, polite: myId < id, makingOffer: false, ignoreOffer: false,
            streams: new Map(), audioEls: new Map(), analysers: new Map(), screenSenders: [], volume: 1, speaking: false };
    peers.set(id, rec);
  } else if (info) Object.assign(rec.info, info);
  return rec;
}
function startPeer(rec) {
  var pc = rec.pc = new RTCPeerConnection(RTC_CONFIG);
  pc.onicecandidate = function (e) { vsend({ type: "signal", to: rec.id, data: { candidate: e.candidate } }); };
  pc.onnegotiationneeded = function () {
    rec.makingOffer = true;
    pc.setLocalDescription().then(function () { vsend({ type: "signal", to: rec.id, data: { description: pc.localDescription } }); })
      .catch(function (e) { console.warn(e); }).then(function () { rec.makingOffer = false; });
  };
  pc.ontrack = function (e) { onTrack(rec, e); };
  pc.onconnectionstatechange = function () {
    if (pc.connectionState === "failed") { toast("Can't reach " + rec.info.name + " directly. Is the VPN on for both of you?"); pc.restartIce(); }
    renderTiles();
  };
  if (micStream) micStream.getAudioTracks().forEach(function (t) { pc.addTrack(t, micStream); });
  else pc.addTransceiver("audio", { direction: "recvonly" });
  if (screenStream) addScreenTo(rec);
}
function onSignal(rec, d) {
  var pc = rec.pc;
  if (d.description) {
    var collision = d.description.type === "offer" && (rec.makingOffer || pc.signalingState !== "stable");
    rec.ignoreOffer = !rec.polite && collision;
    if (rec.ignoreOffer) return;
    pc.setRemoteDescription(d.description).then(function () {
      if (d.description.type === "offer") return pc.setLocalDescription().then(function () { vsend({ type: "signal", to: rec.id, data: { description: pc.localDescription } }); });
    }).catch(function (e) { console.warn(e); });
  } else if (d.candidate !== undefined) {
    pc.addIceCandidate(d.candidate).catch(function (e) { if (!rec.ignoreOffer) console.warn(e); });
  }
}
function onTrack(rec, e) {
  var stream = e.streams[0] || new MediaStream([e.track]);
  rec.streams.set(stream.id, stream);
  if (e.track.kind === "audio") {
    var el = rec.audioEls.get(e.track.id);
    if (!el) { el = document.createElement("audio"); el.autoplay = true; $("audios").appendChild(el); rec.audioEls.set(e.track.id, el); }
    el.volume = rec.volume; el.muted = deaf;
    el.srcObject = new MediaStream([e.track]); el.play().catch(function () {});
    if (audioCtx) {
      var src = audioCtx.createMediaStreamSource(new MediaStream([e.track]));
      var an = audioCtx.createAnalyser(); an.fftSize = 512; src.connect(an);
      rec.analysers.set(e.track.id, { an: an, streamId: stream.id, track: e.track });
    }
    e.track.addEventListener("ended", function () { el.remove(); rec.audioEls.delete(e.track.id); rec.analysers.delete(e.track.id); });
  }
  stream.onremovetrack = renderTiles;
  e.track.onunmute = renderTiles;
  renderTiles();
}
function dropPeer(id) {
  var rec = peers.get(id); if (!rec) return;
  if (rec.pc) rec.pc.close();
  rec.audioEls.forEach(function (el) { el.remove(); });
  peers.delete(id);
  if (watchingId === id) watchingId = null;
}

function share() {
  if (screenStream) { stopShare(); return; }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) { toast("This browser can't share its screen (phones can watch, not share)"); return; }
  var q = QUALITY[$("quality").value];
  navigator.mediaDevices.getDisplayMedia({
    video: { width: { ideal: q.w, max: q.w }, height: { ideal: q.h, max: q.h }, frameRate: { ideal: q.fps, max: q.fps } },
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, restrictOwnAudio: true, suppressLocalAudioPlayback: false },
    systemAudio: "include", surfaceSwitching: "include",
    restrictOwnAudio: true   // don't send the call's own voices back out with the shared sound (echo)
  }).then(function (st) {
    if (!inVoice) { st.getTracks().forEach(function (t) { t.stop(); }); return; }
    screenStream = st; screenStream.quality = q;
    var v = st.getVideoTracks()[0];
    if (v) { v.contentHint = "motion"; v.addEventListener("ended", function () { stopShare(); }); }
    if (!st.getAudioTracks().length) toast("Sharing without sound. Tick 'Share audio' in the share dialog for game sound.");
    peers.forEach(function (rec) { if (rec.pc) addScreenTo(rec); });
    $("quality").disabled = true; watchingId = "me";
    sendState(); syncCtrls(); renderTiles();
  }).catch(function (e) { if (e.name !== "NotAllowedError") toast("Screen share failed: " + e.message); });
}
function addScreenTo(rec) {
  var q = screenStream.quality;
  screenStream.getTracks().forEach(function (t) {
    var enc = t.kind === "video" ? [{ maxBitrate: q.bitrate, maxFramerate: q.fps }] : [{ maxBitrate: 128000 }];
    var tr = rec.pc.addTransceiver(t, { direction: "sendonly", streams: [screenStream], sendEncodings: enc });
    if (t.kind === "video") {
      try {
        var p = tr.sender.getParameters(); p.degradationPreference = "maintain-framerate";
        if (p.encodings && p.encodings[0]) { p.encodings[0].maxBitrate = q.bitrate; p.encodings[0].maxFramerate = q.fps; }
        tr.sender.setParameters(p).catch(function () {});
      } catch (_) {}
    }
    rec.screenSenders.push(tr);
  });
}
function stopShare(quiet) {
  if (!screenStream) return;
  screenStream.getTracks().forEach(function (t) { t.stop(); });
  peers.forEach(function (rec) { rec.screenSenders.forEach(function (tr) { try { rec.pc.removeTrack(tr.sender); } catch (_) {} }); rec.screenSenders = []; });
  screenStream = null; $("quality").disabled = false;
  if (watchingId === "me") watchingId = null;
  if (!quiet) sendState();
  syncCtrls(); renderTiles();
}
function screenOf(rec) {
  if (!rec.info.sharing) return null;
  var s = rec.info.screen_stream && rec.streams.get(rec.info.screen_stream);
  var found = s || Array.from(rec.streams.values()).find(function (st) { return st.getVideoTracks().length; });
  return found && found.getVideoTracks().some(function (t) { return t.readyState === "live"; }) ? found : null;
}
function fullscreen() {
  var v = screenVideo;
  if (document.fullscreenElement) document.exitFullscreen();
  else if (v.requestFullscreen) v.requestFullscreen(); else if (v.webkitEnterFullscreen) v.webkitEnterFullscreen();
}

function renderTiles() {
  if (!inVoice) return;
  if (!watchingId) peers.forEach(function (rec) { if (!watchingId && screenOf(rec)) watchingId = rec.id; });
  var stream = null, who = "";
  if (watchingId === "me" && screenStream) { stream = screenStream; who = "You're sharing · " + $("quality").value.replace("p", "p "); }
  else if (watchingId && peers.get(watchingId)) {
    var r = peers.get(watchingId); stream = screenOf(r);
    who = r.info.name + (stream ? " is sharing" : " (waiting for video)");
  }
  var h = "";
  if (watchingId) h += '<div class="tile screen" id="screenTile" title="Double-click for fullscreen"><span class="cap"><span class="live">LIVE</span>' + esc(who) + "</span></div>";
  var rows = [{ id: "me", name: ME.name, mic: micOn && !deaf && !!micStream, sharing: !!screenStream, self: true }];
  peers.forEach(function (rec) { rows.push({ id: rec.id, name: rec.info.name, mic: rec.info.mic, sharing: rec.info.sharing, rec: rec, st: rec.pc ? rec.pc.connectionState : "new" }); });
  rows.forEach(function (u) {
    var flags = !u.mic ? I.micOff : "";
    if (u.self && deaf) flags += I.headOff;
    var st = u.st && u.st !== "connected" ? " · " + u.st : "";
    h += '<div class="tile" data-tile="' + esc(u.id) + '"><div class="av big ' + avClass(u.name) + '" data-talk="' + esc(u.id) + '">' + initial(u.name) + "</div>" +
      '<span class="cap' + (u.mic ? "" : " muted") + '">' + esc(u.name) + (u.self ? " (you)" : "") + esc(st) + flags + "</span>" +
      (u.sharing && watchingId !== u.id ? '<button class="watch" data-watch="' + esc(u.id) + '">' + (u.self ? "PREVIEW" : "WATCH") + "</button>" : "") +
      (u.rec ? '<input class="vol" type="range" min="0" max="1" step="0.05" value="' + u.rec.volume + '" data-vol="' + esc(u.id) + '" title="Volume">' : "") + "</div>";
  });
  var t = $("tiles"); t.className = "tiles" + (watchingId ? " sharing" : ""); t.innerHTML = h;
  if (watchingId) {
    $("screenTile").insertBefore(screenVideo, $("screenTile").firstChild);
    if (screenVideo.srcObject !== stream) screenVideo.srcObject = stream;
    screenVideo.play().catch(function () {});
  } else screenVideo.srcObject = null;
  updateReadout();
}
$("tiles").addEventListener("click", function (e) {
  var b = e.target.closest("[data-watch]"); if (b) { watchingId = b.dataset.watch; renderTiles(); }
});
$("tiles").addEventListener("dblclick", function (e) { if (e.target.closest("#screenTile")) fullscreen(); });
$("tiles").addEventListener("input", function (e) {
  var id = e.target.dataset.vol, rec = id && peers.get(id); if (!rec) return;
  rec.volume = +e.target.value; rec.audioEls.forEach(function (el) { el.volume = rec.volume; });
});

function toggleMute() {
  if (!inVoice) return;
  if (deaf) { deaf = false; micOn = true; } else micOn = !micOn;
  applyAudio();
}
function toggleDeaf() {
  if (!inVoice) return;
  deaf = !deaf; applyAudio();
}
function applyAudio() {
  if (micStream) micStream.getAudioTracks().forEach(function (t) { t.enabled = micOn && !deaf; });
  peers.forEach(function (rec) { rec.audioEls.forEach(function (el) { el.muted = deaf; }); });
  sendState(); syncCtrls(); renderTiles();
}
function syncCtrls() {
  var muted = !micOn || deaf;
  $("muteBtn").classList.toggle("on", muted); $("deafBtn").classList.toggle("on", deaf); $("shareBtn").classList.toggle("on", !!screenStream);
  $("muteBtn").querySelector(".ic").innerHTML = muted ? I.micOff : I.mic;
  $("deafBtn").querySelector(".ic").innerHTML = deaf ? I.headOff : I.head;
  $("muteBtn").lastElementChild.textContent = muted ? "Unmute" : "Mute";
  $("deafBtn").lastElementChild.textContent = deaf ? "Undeafen" : "Deafen";
  $("shareBtn").lastElementChild.textContent = screenStream ? "Stop" : "Share";
  $("dockSub").textContent = "Squad · " + (screenStream ? "streaming " + $("quality").value : "voice");
  document.querySelectorAll("#sctrls .sc").forEach(function (b) {
    var src = $(b.dataset.proxy);
    b.innerHTML = src.querySelector(".ic").innerHTML;
    b.className = "sc" + (b.dataset.proxy === "shareBtn" ? " share" : "") + (src.classList.contains("on") ? " on" : "");
    b.title = src.lastElementChild.textContent;
  });
}
$("muteBtn").addEventListener("click", toggleMute);
$("deafBtn").addEventListener("click", toggleDeaf);
$("shareBtn").addEventListener("click", share);
$("leaveBtn").addEventListener("click", function () { leaveVoice(false); });
$("sctrls").addEventListener("click", function (e) { var b = e.target.closest("[data-proxy]"); if (b) $(b.dataset.proxy).click(); });
window.addEventListener("beforeunload", function () { if (vws) { var s = vws; vws = null; s.close(); } });
setInterval(function () { vsend({ type: "ping" }); }, 25000);

/* speaking rings (all local; nothing is recorded or sent) */
var meAnalyser = null;
setInterval(function () {
  if (!inVoice) return;
  var talk = {}, byName = {};
  talk.me = !!(meAnalyser && micOn && !deaf && level(meAnalyser) > Math.max(gateLevel, 0.02));
  byName[ME.name] = talk.me;
  peers.forEach(function (rec) {
    var s = false;
    rec.analysers.forEach(function (a) { if (a.track.readyState === "live" && a.streamId !== rec.info.screen_stream && level(a.an) > 0.02) s = true; });
    talk[rec.id] = s && !deaf; byName[rec.info.name] = talk[rec.id];
  });
  document.querySelectorAll("[data-talk]").forEach(function (el) { el.classList.toggle("talk", !!talk[el.dataset.talk]); });
  document.querySelectorAll("[data-talkname]").forEach(function (el) { el.classList.toggle("talk", !!byName[el.dataset.talkname]); });
}, 120);

/* ================================================================ MEMBERS + READOUT */
function renderMembers() {
  var inV = {}; voiceRoster.forEach(function (p) { inV[p.name.toLowerCase()] = p; });
  var on = {}; online.forEach(function (n) { on[n.toLowerCase()] = 1; });
  var h = "";
  members.forEach(function (m) {
    var k = m.name.toLowerCase(), v = inV[k];
    var st = v ? "in Squad" + (v.sharing ? " · sharing" : "") : on[k] ? "online" : "offline";
    if (m.is_admin) st += " · host";
    h += '<div class="mem"' + (on[k] || v ? "" : ' style="opacity:.55"') + '><div class="av ' + avClass(m.name) + '">' + initial(m.name) + '</div><div><div class="n">' + esc(m.name) +
      (m.name === ME.name ? " (you)" : "") + '</div><div class="s">' + esc(st) + "</div></div></div>";
  });
  $("memList").innerHTML = h;
  $("memLbl").textContent = "Members — " + members.length;
}
function updateReadout() {
  $("roPing").textContent = rtt == null ? "-" : rtt; $("roPing2").textContent = rtt == null ? "-" : rtt;
  $("roOnline").textContent = online.length + " / " + members.length;
  $("roVoice").textContent = !inVoice ? (voiceRoster.length ? voiceRoster.length + " in Squad" : "idle") :
    (screenStream ? "you're live · " + $("quality").value : "in call · " + (peers.size + 1));
  $("clipCount").textContent = clipsTotal.n + " · " + fmtSize(clipsTotal.bytes);
}

/* ================================================================ DIALOGS: invite, host tools, password */
function openDlg(title, bodyHTML, footHTML, wide) {
  $("dlgT").textContent = title;
  $("dlgBody").innerHTML = bodyHTML;
  $("dlgFt").innerHTML = footHTML || '<span></span><button class="btn" data-close="1">Done</button>';
  $("scrim").querySelector(".dlg").classList.toggle("wide", !!wide);
  $("scrim").classList.add("show");
}
function closeDlg() { $("scrim").classList.remove("show"); }
$("dlgX").addEventListener("click", closeDlg);
$("scrim").addEventListener("click", function (e) { if (e.target === this || e.target.closest("[data-close]")) closeDlg(); });
function copyText(text, btn) {
  function ok() { btn.textContent = "Copied"; btn.classList.add("done"); }
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(ok, function () { fallback(); });
  else fallback();
  function fallback() { var ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); } catch (_) {} ta.remove(); ok(); }
}

function newInvite() {
  return api("POST", "/api/admin/invite", { minutes: 24 * 60 }).then(function (j) {
    var exp = new Date(j.expires_at * 1000);
    openDlg("INVITE TO DISNUTS",
      "<p>Share this code with one person. It works once, then it's gone. They open this address, pick <b>Sign up</b>, and enter it with a name and password.</p>" +
      '<div class="code"><span class="v" id="code">' + esc(j.code) + '</span><button id="copyBtn">Copy</button></div>' +
      '<dl class="kv"><dt>address</dt><dd>' + esc(location.origin) + "/</dd><dt>uses</dt><dd>single-use</dd><dt>expires</dt><dd>" + esc(exp.toLocaleString()) + "</dd></dl>",
      '<button class="btn" id="newCode">New code</button><button class="btn" data-close="1">Done</button>');
    $("copyBtn").onclick = function () { copyText(j.code, this); };
    $("newCode").onclick = newInvite;
  }).catch(function (e) { toast(e.message); });
}
$("inviteBtn").addEventListener("click", newInvite);

function hostTools() {
  api("GET", "/api/admin/users").then(function (j) {
    var h = "<p>People on this server. Reset gives someone a temporary password; kick removes them and ends their logins.</p><div class=\"ulist\">";
    j.users.forEach(function (u) {
      h += '<div class="urow"><span class="n">' + esc(u.name) + '</span><span class="s">' + (u.is_admin ? "host · " : "") + (u.has_password ? "password set" : "no password yet") + "</span>" +
        '<button class="btn" data-reset="' + esc(u.name) + '">Reset pw</button>' +
        (u.name === ME.name ? "" : '<button class="btn danger" data-kick="' + esc(u.name) + '">Kick</button>') + "</div>";
    });
    h += '</div><div id="hostOut"></div>';
    openDlg("HOST TOOLS", h, '<button class="btn" id="hostInvite">New invite</button><button class="btn" data-close="1">Done</button>', true);
    $("hostInvite").onclick = newInvite;
  }).catch(function (e) { toast(e.message); });
}
$("hostBtn").addEventListener("click", hostTools);
$("dlgBody").addEventListener("click", function (e) {
  var b = e.target.closest("button"); if (!b) return;
  if (b.dataset.reset) {
    var n = b.dataset.reset;
    if (!confirm("Reset " + n + "'s password? Their logins end and they get a temporary password from you.")) return;
    api("POST", "/api/admin/reset", { name: n }).then(function (j) {
      $("hostOut").innerHTML = "<p style=\"margin-top:10px\">Temporary password for <b>" + esc(n) + "</b> (tell them; they must change it on login):</p><div class=\"secret\">" + esc(j.temp_password) + "</div>";
      if (n === ME.name) setTimeout(function () { location.replace("/"); }, 4000);
    }).catch(function (er) { toast(er.message); });
  } else if (b.dataset.kick) {
    var k = b.dataset.kick;
    if (!confirm("Kick " + k + "? Their account is removed; they'd need a new invite.")) return;
    api("POST", "/api/admin/kick", { name: k }).then(function () { toast(k + " was removed"); loadMembers(); hostTools(); }).catch(function (er) { toast(er.message); });
  }
});

function changePassword() {
  $("acctMenu").hidden = true;
  openDlg("CHANGE PASSWORD",
    '<form id="cpForm"><input name="name" autocomplete="username" hidden value="' + esc(ME.name) + '">' +
    '<label class="fld">Current password<input class="in" name="old" type="password" autocomplete="current-password" required></label>' +
    '<label class="fld">New password<input class="in" name="pw" type="password" autocomplete="new-password" minlength="8" required></label>' +
    '<label class="fld">New password again<input class="in" name="pw2" type="password" autocomplete="new-password" minlength="8" required></label>' +
    '<div class="gate-err" id="cpErr"></div><p style="font-size:12px">Your other devices get logged out.</p></form>',
    '<button class="btn" data-close="1">Cancel</button><button class="btn accent" id="cpSave">Save</button>');
  var f = $("cpForm");
  function save(e) {
    if (e) e.preventDefault();
    if (f.elements.pw.value !== f.elements.pw2.value) { $("cpErr").textContent = "the two passwords don't match"; return; }
    api("POST", "/api/password", { old_password: f.elements.old.value, password: f.elements.pw.value })
      .then(function () { closeDlg(); toast("Password changed"); })
      .catch(function (er) { $("cpErr").textContent = er.message; });
  }
  f.addEventListener("submit", save); $("cpSave").onclick = save;
  f.elements.old.focus();
}
$("acctBtn").addEventListener("click", function (e) { e.stopPropagation(); $("acctMenu").hidden = !$("acctMenu").hidden; });
document.addEventListener("click", function (e) { if (!e.target.closest(".acct")) $("acctMenu").hidden = true; });
$("pwChangeBtn").addEventListener("click", changePassword);
$("logoutBtn").addEventListener("click", logout);

/* ---- mobile nav + keys ---- */
function closeNav() { $("app").classList.remove("nav"); }
$("menuBtn").addEventListener("click", function () { $("app").classList.toggle("nav"); });
$("navScrim").addEventListener("click", closeNav);
document.addEventListener("keydown", function (e) {
  if (e.key === "Escape") { closeDlg(); closeNav(); $("acctMenu").hidden = true; }
  if (e.ctrlKey && e.shiftKey && (e.key === "M" || e.key === "m")) { e.preventDefault(); toggleMute(); }
  if (e.ctrlKey && e.shiftKey && (e.key === "D" || e.key === "d")) { e.preventDefault(); toggleDeaf(); }
});

/* ================================================================ THEME: Hot Lunch (the only one for now) */
var GLYPH = { ol: "#1b2430", pal: { W: "#ffffff", C: "#1b2430", B: "#2a78ad" }, px: [
  "CCCCC.....", "CWWWC.....", "CWWWC.....", "CCCCCCCCCC", "CWWWWWWWWC", ".CWBBBBWC.", "..CWWWWC..", "...CWWC...", "..CWWWWC..", "..CCCCCC.."] };
function pixelSVG(g) {
  var W = g.px[0].length, H = g.px.length, grid = [], x, y;
  for (y = 0; y < H + 2; y++) { grid.push([]); for (x = 0; x < W + 2; x++) grid[y].push((y > 0 && y <= H && x > 0 && x <= W) ? (g.px[y - 1][x - 1] || ".") : "."); }
  for (y = 0; y < H + 2; y++) for (x = 0; x < W + 2; x++) if (grid[y][x] === ".") {
    if ([[0, 1], [0, -1], [1, 0], [-1, 0]].some(function (d) { var r = grid[y + d[0]]; return r && r[x + d[1]] && r[x + d[1]] !== "." && r[x + d[1]] !== "@"; })) grid[y][x] = "@";
  }
  var pal = Object.assign({ "@": g.ol }, g.pal), rows = grid.map(function (r) { return r.join(""); });
  var h = rows.length, w = rows[0].length, n = Math.max(w, h), ox = (n - w) / 2, oy = (n - h) / 2, out = "";
  rows.forEach(function (row, yy) { for (var xx = 0; xx < row.length; xx++) { var c = row[xx]; if (c !== "." && pal[c]) out += '<rect x="' + (xx + ox) + '" y="' + (yy + oy) + '" width="1" height="1" fill="' + pal[c] + '"/>'; } });
  return '<svg viewBox="0 0 ' + n + " " + n + '" shape-rendering="crispEdges">' + out + "</svg>";
}
function applyTheme() {
  document.documentElement.setAttribute("data-theme", "hotlunch");
  $("glyph").innerHTML = pixelSVG(GLYPH);
}

/* ================================================================ STALL WALLS (Hot Lunch theme), shared through the server
   Marks are stored relative to the wall panel they were made on and clipped to empty wall areas
   (rail below the channels, side panel between shortcuts and readout, outer chat margins). */
var wall = (function () {
  var PX = 2, METAL = "#f3f0e7", EDGE = "#7f745e";
  var cv = $("wallCanvas"), ctx = cv.getContext("2d");
  var items = [], pending = [];
  var tool = "key", color = "#1b2430", width = 1, carving = false, draft = null, draftZone = null, downPt = null, moved = false, sig = "", ver = 0;
  function isToilet() { return document.documentElement.getAttribute("data-theme") === "hotlunch" && !$("app").hidden; }
  function zones() {
    var z = [], W = innerWidth, navOpen = $("app").classList.contains("nav");
    var rail = $("rail"), rr = rail.getBoundingClientRect();
    if (rr.width > 0 && rr.right > 4 && rr.left < W) {
      var chs = $("chs"), cr = chs.getBoundingClientRect(), last = chs.lastElementChild;
      var top = Math.max(cr.top, last ? last.getBoundingClientRect().bottom + 6 : cr.top);
      var dock = $("dock"), botEl = dock.hidden ? rail.querySelector(".me") : dock;
      var bot = botEl.getBoundingClientRect().top - 3;
      if (bot - top > 8) z.push({ id: "rail", ox: rr.left, oy: rr.top, x0: rr.left + 3, y0: top, x1: rr.right - 4, y1: bot });
    }
    var side = document.querySelector(".side"), sr = side.getBoundingClientRect();
    if (sr.width > 0) {
      var secs = side.querySelectorAll("section"), ls = secs[secs.length - 1].getBoundingClientRect(), ro = $("readout").getBoundingClientRect();
      if (ro.top - ls.bottom > 8) z.push({ id: "side", ox: sr.left, oy: sr.top, x0: sr.left + 2, y0: ls.bottom + 3, x1: sr.right - 2, y1: ro.top - 3 });
    }
    var m = $("msgs"), mr = m.getBoundingClientRect();
    if (mr.width > 0 && !navOpen) {
      var gut = W <= 760 ? 9 : 12, re = mr.left + m.clientWidth;
      z.push({ id: "chatL", ox: mr.left, oy: mr.top, x0: mr.left, y0: mr.top, x1: mr.left + gut, y1: mr.bottom });
      z.push({ id: "chatR", ox: re, oy: mr.top, x0: re - gut, y0: mr.top, x1: re, y1: mr.bottom });
    }
    return z;
  }
  function zoneAt(x, y) { var zs = zones(); for (var i = 0; i < zs.length; i++) { var z = zs[i]; if (x >= z.x0 && x < z.x1 && y >= z.y0 && y < z.y1) return z; } return null; }
  function bres(x0, y0, x1, y1, out) {
    var dx = Math.abs(x1 - x0), dy = -Math.abs(y1 - y0), sx = x0 < x1 ? 1 : -1, sy = y0 < y1 ? 1 : -1, err = dx + dy;
    for (var n = 0; n < 4000; n++) { out.push([x0, y0]); if (x0 === x1 && y0 === y1) break; var e2 = 2 * err; if (e2 >= dy) { err += dy; x0 += sx; } if (e2 <= dx) { err += dx; y0 += sy; } }
  }
  function drawItem(it, z) {
    var ox = z.ox / PX, oy = z.oy / PX;
    if (it.k === "line") {
      var pix = [];
      for (var i = 1; i < it.pts.length; i++) { var a = it.pts[i - 1], b = it.pts[i]; bres(Math.round(ox + a[0] / PX), Math.round(oy + a[1] / PX), Math.round(ox + b[0] / PX), Math.round(oy + b[1] / PX), pix); }
      if (it.t === "key") {
        ctx.fillStyle = EDGE; pix.forEach(function (q) { ctx.fillRect(q[0] + 1, q[1] + 1, it.w, it.w); });
        ctx.fillStyle = METAL; pix.forEach(function (q, j) { if ((j * 7 + it.s) % 9 !== 0) ctx.fillRect(q[0], q[1], it.w, it.w); });
      } else { ctx.fillStyle = it.c; pix.forEach(function (q) { ctx.fillRect(q[0], q[1], it.w, it.w); }); }
    } else if (it.k === "text") {
      ctx.save();
      ctx.translate(Math.round(ox + it.x / PX), Math.round(oy + it.y / PX)); ctx.rotate(it.r); ctx.textBaseline = "middle";
      if (it.t === "key") { ctx.font = "bold 8px Consolas, 'Courier New', monospace"; ctx.fillStyle = EDGE; ctx.fillText(it.txt, 1, 1); ctx.fillStyle = METAL; ctx.fillText(it.txt, 0, 0); }
      else { ctx.font = "8px 'Segoe Print', 'Ink Free', 'Comic Sans MS', cursive"; ctx.globalAlpha = .72; ctx.fillStyle = it.c; ctx.fillText(it.txt, 0, 0); }
      ctx.restore();
    }
  }
  function render(zs) {
    var w = Math.ceil(innerWidth / PX), h = Math.ceil(innerHeight / PX);
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
    ctx.clearRect(0, 0, w, h);
    var all = items.concat(pending, draft ? [draft] : []);
    zs.forEach(function (z) {
      var x0 = Math.floor(z.x0 / PX), y0 = Math.floor(z.y0 / PX), x1 = Math.floor(z.x1 / PX), y1 = Math.floor(z.y1 / PX);
      ctx.save(); ctx.beginPath(); ctx.rect(x0, y0, x1 - x0, y1 - y0); ctx.clip();
      all.forEach(function (it) { if (it.p === z.id) drawItem(it, z); });
      ctx.restore();
    });
  }
  function frame() {
    var on = isToilet();
    if (!on && carving) setCarving(false);
    var zs = on ? zones() : [];
    var s2 = (on ? 1 : 0) + "|" + innerWidth + "x" + innerHeight + "|" + ver + "|" + (draft ? draft.pts.length : 0) + "|" +
      zs.map(function (z) { return z.id + [z.ox, z.oy, z.x0, z.y0, z.x1, z.y1].map(Math.round).join(","); }).join(";");
    if (s2 !== sig) { sig = s2; render(zs); }
    requestAnimationFrame(frame);
  }
  function setCarving(on) {
    carving = on;
    document.documentElement.classList.toggle("carving", on);
    $("wallbar").hidden = !on; $("carveTg").classList.toggle("on", on);
    if (!on) { draft = null; downPt = null; ver++; }
  }
  function pt(e, z) { var j = tool === "key" ? 1.6 : 0.3; return [Math.round((e.clientX - z.ox + (Math.random() - .5) * j) * 10) / 10, Math.round((e.clientY - z.oy + (Math.random() - .5) * j) * 10) / 10]; }
  function passClick(x, y) {
    cv.style.pointerEvents = "none"; var el = document.elementFromPoint(x, y); cv.style.pointerEvents = "";
    if (!el) return; if (el.tagName === "INPUT" || el.tagName === "SELECT") el.focus(); else el.click();
  }
  function commit(mark) {
    pending.push(mark); ver++;
    api("POST", "/api/wall", { mark: mark }).then(function (j) { add(j.mark); })
      .catch(function (e) { toast("Wall: " + e.message); })
      .then(function () { pending.splice(pending.indexOf(mark), 1); ver++; });
  }
  function add(m) { if (!items.some(function (x) { return x.id === m.id; })) { items.push(m); items.sort(function (a, b) { return a.id - b.id; }); ver++; } }
  function openTag(x, y, z) {
    var carve = tool === "keytag", inp = document.createElement("input"), done = false;
    inp.className = "tag-in"; inp.maxLength = 20; inp.placeholder = carve ? "A+B" : "was here";
    inp.style.left = Math.min(x, innerWidth - 160) + "px"; inp.style.top = (y - 11) + "px";
    document.body.appendChild(inp); inp.focus(); setTimeout(function () { if (!done) inp.focus(); }, 0);
    function fin(ok) {
      if (done) return; done = true;
      var v = inp.value.trim(); inp.remove();
      if (ok && v) commit({ k: "text", t: carve ? "key" : "marker", p: z.id, x: x - z.ox, y: y - z.oy, r: Math.round((Math.random() - .5) * 24) / 100, c: color, txt: carve ? v.toUpperCase() : v });
    }
    inp.addEventListener("keydown", function (e) { e.stopPropagation(); if (e.key === "Enter") fin(true); else if (e.key === "Escape") fin(false); });
    inp.addEventListener("blur", function () { fin(true); });
  }
  cv.addEventListener("pointerdown", function (e) {
    if (!carving) return;
    e.preventDefault(); downPt = [e.clientX, e.clientY]; moved = false; draft = null;
    var z = zoneAt(e.clientX, e.clientY);
    if (z && (tool === "key" || tool === "marker")) {
      draftZone = z;
      draft = { k: "line", t: tool, p: z.id, w: width, c: color, s: Math.floor(Math.random() * 9), pts: [pt(e, z)] };
      try { cv.setPointerCapture(e.pointerId); } catch (_) {}
    }
  });
  cv.addEventListener("pointermove", function (e) {
    if (!carving || !downPt) return;
    if (Math.abs(e.clientX - downPt[0]) + Math.abs(e.clientY - downPt[1]) > 3) moved = true;
    if (draft && draft.pts.length < 1990) draft.pts.push(pt(e, draftZone));
  });
  cv.addEventListener("pointerup", function (e) {
    if (!carving || !downPt) return;
    downPt = null;
    if (draft) { if (draft.pts.length === 1) draft.pts.push(draft.pts[0].slice()); var d = draft; draft = null; commit(d); return; }
    var z = zoneAt(e.clientX, e.clientY);
    if (z && (tool === "keytag" || tool === "markertag")) { e.preventDefault(); openTag(e.clientX, e.clientY, z); return; }
    if (!z && !moved) passClick(e.clientX, e.clientY);
  });
  cv.addEventListener("pointercancel", function () { downPt = null; draft = null; ver++; });
  function undo() {
    for (var i = items.length - 1; i >= 0; i--) if (items[i].user_id === ME.id) {
      var id = items[i].id;
      api("DELETE", "/api/wall/" + id).catch(function (e) { toast(e.message); });
      return;
    }
    toast("Nothing of yours to undo");
  }
  $("carveTg").addEventListener("click", function () { setCarving(!carving); if (carving) toast("Carve mode: scratch the empty stall walls. Everyone sees it."); });
  $("wallbar").addEventListener("click", function (e) {
    var b = e.target.closest("button"); if (!b) return;
    var bar = $("wallbar");
    if (b.dataset.tool) { tool = b.dataset.tool; bar.querySelectorAll("[data-tool]").forEach(function (x) { x.classList.toggle("on", x === b); }); }
    else if (b.dataset.color) { color = b.dataset.color; bar.querySelectorAll("[data-color]").forEach(function (x) { x.classList.toggle("on", x === b); }); }
    else if (b.dataset.w) { width = +b.dataset.w; bar.querySelectorAll("[data-w]").forEach(function (x) { x.classList.toggle("on", x === b); }); }
    else if (b.id === "wUndo") undo();
    else if (b.id === "wRepaint") {
      if (!items.length) { toast("Walls are already clean"); return; }
      if (confirm("Paint over ALL carvings and marker, for everyone?")) api("POST", "/api/wall/clear").then(function () { toast("Fresh coat of putty paint"); }).catch(function (er) { toast(er.message); });
    }
    else if (b.id === "wDone") setCarving(false);
  });
  document.addEventListener("keydown", function (e) {
    if (!carving) return;
    if (e.key === "Escape") setCarving(false);
    if ((e.ctrlKey || e.metaKey) && (e.key === "z" || e.key === "Z") && document.activeElement.tagName !== "INPUT") { e.preventDefault(); undo(); }
  });
  requestAnimationFrame(frame);
  return {
    load: function (marks) { items = marks.slice(); ver++; },
    event: function (m) {
      if (m.op === "add") add(m.mark);
      else if (m.op === "delete") { items = items.filter(function (x) { return x.id !== m.id; }); ver++; }
      else if (m.op === "clear") { items = []; ver++; }
    },
    count: function () { return items.length; }
  };
})();
function loadWall() { api("GET", "/api/wall").then(function (j) { wall.load(j.marks); }).catch(function () {}); }
function wallEvent(m) { wall.event(m); }

/* test hook (read-only, used by the automated browser test) */
window.__disnuts = {
  get me() { return ME; }, get inVoice() { return inVoice; }, get peers() { return peers.size; },
  get connected() { return Array.from(peers.values()).filter(function (r) { return r.pc && r.pc.connectionState === "connected"; }).length; },
  wallCount: function () { return wall.count(); }, get online() { return online.slice(); },
  get voiceSocket() { return vws ? vws.readyState : -1; }, get hasMic() { return !!micStream; }
};

boot();
})();
