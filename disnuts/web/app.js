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
// @login in a message shows as @Display name (stored by login so renames never break old mentions)
var MENTION = /(^|[^\w@\/.])@([A-Za-z0-9][A-Za-z0-9_.-]{0,23})/g;
function msgText(s) {
  var urls = [], t = linkify(String(s).replace(/\bhttps?:\/\/[^\s<]+/g, function (u) { urls.push(u); return "\u0001" + (urls.length - 1) + "\u0001"; }));
  t = t.replace(MENTION, function (all, pre, tok) {
    var tail = /[._-]+$/.exec(tok), login = tail ? tok.slice(0, tail.index) : tok, m = memberBy(login);
    if (!m && !(ME && nameKey(login) === nameKey(ME.name))) return all;
    var me = ME && nameKey(login) === nameKey(ME.name);
    return pre + '<span class="mn' + (me ? " me" : "") + '" data-card="' + esc(m ? m.name : ME.name) + '" role="button" tabindex="0" style="--nc:' + nameColor(login) + '">@' + esc(dn(login)) + "</span>" + (tail ? tail[0] : "");
  });
  return t.replace(/\u0001(\d+)\u0001/g, function (_, i) { return linkify(urls[+i]); });
}
function shownText(s) {   // the text with @login written as @Display name (copy, edit box, quotes)
  return String(s || "").replace(MENTION, function (all, pre, tok) {
    var tail = /[._-]+$/.exec(tok), login = tail ? tok.slice(0, tail.index) : tok;
    return memberBy(login) || (ME && nameKey(login) === nameKey(ME.name)) ? pre + "@" + dn(login) + (tail ? tail[0] : "") : all;
  });
}
function storedText(s) {   // before sending: @Display name -> @login (longest names first; only real members)
  var list = members.map(function (m) { return { login: m.name, show: dn(m.name) }; }).filter(function (x) { return x.show !== x.login; });
  list.sort(function (a, b) { return b.show.length - a.show.length; });
  list.forEach(function (x) {
    var re = new RegExp("(^|[^\\w@])@" + x.show.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![\\w])", "gi");
    s = s.replace(re, function (all, pre) { return pre + "@" + x.login; });
  });
  return s;
}
function linkify(s) { return esc(s).replace(/\bhttps?:\/\/[^\s<]+/g, function (u) { return '<a href="' + u + '" target="_blank" rel="noopener noreferrer">' + u + "</a>"; }); }

var toastT = null;
function toast(msg, warn) {
  var el = $("toast"); el.textContent = msg; el.classList.remove("show"); el.classList.toggle("warn", !!warn);
  void el.offsetWidth; el.classList.add("show");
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
  spkOff: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M2 6h3l4-3v10l-4-3H2z"/><path d="M11 6l4 4M15 6l-4 4"/></svg>',
  spk: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M2 6h3l4-3v10l-4-3H2z"/><path d="M11.5 5.5a3.5 3.5 0 0 1 0 5"/></svg>',
  mic: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="5.5" y="1.5" width="5" height="8"/><path d="M3 8a5 5 0 0 0 10 0M8 13v2"/></svg>',
  ovl: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="1.5" y="2.5" width="13" height="10"/><circle cx="4.5" cy="5.5" r="1.3"/><circle cx="4.5" cy="9" r="1.3"/></svg>',
  ovlOff: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="1.5" y="2.5" width="13" height="10"/><circle cx="4.5" cy="5.5" r="1.3"/><circle cx="4.5" cy="9" r="1.3"/><path d="M1 1l14 14"/></svg>',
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
var VOICE_MAX = 12, SHARE_MAX = 4;   // most people per voice channel / watching one stream (the server says; these are its defaults)
function chCap(c) { var n = c && c.user_limit | 0; return n > 0 && n < VOICE_MAX ? n : VOICE_MAX; }   // this voice channel's own limit
var DEFAULT_CHANNELS = ["general", "clips", "plans"];
var TOPICS = { general: "Hang out. Drop a clip anywhere to share it.", clips: "Uploads stay on the Disnuts server. Full quality, no compression.", plans: "Schedule + loadouts" };
var channelList = DEFAULT_CHANNELS.slice();
var cur = "general";
var CHS = [];                        // channel rows from the server: {id, name, kind, category_id, topic, position, created_by}
var CATS = [];                       // categories: {id, name, position, created_by}
var SERVER = { name: "Disnuts", icon: null, members_can_create_channels: true };
var canCreate = false;
var vroom = "squad";                 // the voice channel you're in (or will join)
var msgsBy = {};                     // channel -> [message]
var unread = {};
var sock = null, sockDelay = 1000, pingSent = 0, rtt = null;

function avClass(name) {
  var i = members.findIndex(function (m) { return m.name.toLowerCase() === String(name).toLowerCase(); });
  return (i < 0 ? name.length : i) % 2 ? "c" : "e";
}
function initial(name) { return esc(Array.from(dn(name) || "?")[0].toUpperCase()); }
var AV_COLORS = ["#b3362b", "#2a5fa8", "#3c8a4f", "#b98a2e", "#7a4fa0", "#2a8a8a", "#a85a2a", "#55606a"];
function memberBy(name) { var k = String(name || "").toLowerCase(); for (var i = 0; i < members.length; i++) if (members[i].name.toLowerCase() === k) return members[i]; return null; }
// The name everyone sees: the display name (Settings > Profile), else the login. Everything else (messages,
// voice, reactions, mentions) keeps the login, which never changes, so a rename shows everywhere at once.
function dn(login) {
  if (ME && nameKey(login) === nameKey(ME.name)) return ME.display_name || ME.name;
  var m = memberBy(login); return (m && m.display_name) || String(login || "");
}
function onRename(ev) {   // live: {name: login, display_name}
  var m = memberBy(ev.name); if (m) m.display_name = ev.display_name;
  var mine = ME && nameKey(ev.name) === nameKey(ME.name);
  if (mine) { ME.display_name = ev.display_name; showMyName(); }
  renderMembers(); renderRail(); rerenderMsgs(); renderTiles(); renderMeAv(); renderSetMe();
  if (mine && !$("setScrim").hidden && setSec === "profile") renderSettings();
  var pm = $("pmenu"), h = pm.querySelector(".pcard .pm-h");
  if (!pm.hidden && h && nameKey(h.dataset.login) === nameKey(ev.name)) { var r = pm.getBoundingClientRect(); openPeerMenu(ev.name, r.left, r.top); }
}
function showMyName() { $("acctName").textContent = dn(ME.name); $("meName").textContent = dn(ME.name); }
function avStyle(a, id) {   // inline style for an avatar spec (photo / portrait / colored initials); "" = the default tile
  if (!a) return "";
  if (a.kind === "photo" && a.url) return "background-image:url('" + a.url + "')";
  if (a.kind === "photo" && id) return "background-image:url('/api/avatars/" + (+id) + "?v=" + (+a.v || 0) + "')";
  if (a.kind === "preset" && /^[a-z0-9-]+$/.test(a.id || "")) return "background-image:url('/avatars/preset/" + a.id + "')";
  if (a.kind === "initials" && AV_COLORS[a.c]) return "background:" + AV_COLORS[a.c] + ";color:#fff";
  return "";
}
function hashName(n) { n = String(n || "").toLowerCase(); var h = 7; for (var i = 0; i < n.length; i++) h = (h * 31 + n.charCodeAt(i)) >>> 0; return h; }
// Someone who never picked a picture gets a steady portrait (same name = same face everywhere).
function defaultAv(name) { return PRESETS && PRESETS.length ? { kind: "preset", id: PRESETS[hashName(name) % PRESETS.length] } : null; }
// Every name keeps one colour (chat, lists, cards), online or not. No green: green means live voice only.
var NAME_COLORS = ["#ffb642", "#7ec9d6", "#ffd65a", "#f08a3c", "#ec8f8f", "#b9a3f0", "#e3c79a", "#d9a6d0"];
function nameColor(n) { return NAME_COLORS[hashName(n) % NAME_COLORS.length]; }
function avHTML(name, cls, attrs, spec) {   // spec: show this avatar instead of the member's own (previews, me)
  var m = memberBy(name), a = spec !== undefined ? spec : m && m.avatar;
  if (!a && spec === undefined) a = defaultAv(name);
  var id = (m && m.id) || (ME && ME.name === name ? ME.id : null);
  var st = avStyle(a, id), pic = !!(a && (a.kind === "photo" || a.kind === "preset") && st);
  return '<div class="av ' + (cls || "") + " " + avClass(name) + (pic ? " pic" : "") + '"' + (attrs || "") + (st ? ' style="' + st + '"' : "") + ">" + (pic ? "" : initial(name)) + "</div>";
}

/* ================================================================ LOGIN */
function showGate(mode, note) {
  $("app").hidden = true; $("gate").hidden = false;
  $("gateTabs").hidden = mode === "password";
  $("loginForm").hidden = mode !== "login";
  $("signupForm").hidden = mode !== "signup";
  if (mode === "signup" && !suPick) suPick = avPicker($("suAv"), function () { return $("signupForm").elements.name.value.trim(); });
  $("pwForm").hidden = mode !== "password";
  document.querySelectorAll("#gateTabs button").forEach(function (b) { b.classList.toggle("on", b.dataset.tab === mode); });
  if (mode === "password") {
    $("pwNote").textContent = note || "Pick a password so you can log in from any device.";
    $("pwForm").elements.name.value = ME ? ME.name : "";
  }
  var f = mode === "login" ? $("loginForm") : mode === "signup" ? $("signupForm") : $("pwForm");
  var first = f.querySelector("input:not([hidden])"); if (first) setTimeout(function () { first.focus(); }, 0);
}
$("signupForm").elements.name.addEventListener("input", function () { if (suPick) suPick.redraw(); });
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
var suPick = null;
$("signupForm").addEventListener("submit", function (e) {
  e.preventDefault();
  var f = this; $("signupErr").textContent = "";
  if (f.elements.password.value !== f.elements.password2.value) { $("signupErr").textContent = "The two passwords don't match."; return; }
  busy(f, true);
  var av = suPick ? suPick.value() : null;
  api("POST", "/api/signup", { code: f.elements.code.value.trim(), name: f.elements.name.value.trim(), password: f.elements.password.value,
    avatar: av && av.kind !== "photo" ? av : null })
    .then(function (j) {
      f.reset();
      if (!(av && av.kind === "photo" && av.blob)) return j.me;
      return uploadPhoto(av.blob).then(function (r) { j.me.avatar = r.avatar; return j.me; }, function () { return j.me; });
    })
    .then(function (me) { if (me) afterLogin(me); })
    .catch(function (err) { $("signupErr").textContent = err.message; })
    .then(function () { busy(f, false); });
});
function inviteSignup(code, name, from) {   // the Disnuts app's first start: straight to a friendly sign-up page
  showGate("signup");
  var f = $("signupForm");
  $("gateTabs").hidden = true; $("suCode").hidden = true;
  $("suWelcome").hidden = false;
  $("suWelcome").textContent = (from ? from + " invited you to Disnuts." : "Welcome to Disnuts!") + " Pick a username, a password and a picture.";
  $("suNote").textContent = "Usernames: letters, digits, _ . -";
  f.elements.code.value = code;
  f.elements.name.value = "";          // they choose their own (the invite's name is only the inviter's label)
  f.elements.name.placeholder = name || "";
  if (suPick) suPick.redraw();
  setTimeout(function () { f.elements.name.focus(); }, 0);
}

/* ---- avatar picker (sign-up, Settings > Account) ---- */
var PRESETS = null;
function loadPresets() {
  if (PRESETS) return Promise.resolve(PRESETS);
  return fetch("/avatars/presets.json", { credentials: "same-origin" }).then(function (r) { return r.json(); })
    .then(function (j) { PRESETS = j.presets || []; return PRESETS; }).catch(function () { PRESETS = []; return PRESETS; });
}
function resizePhoto(file) {   // 128x128 center crop as JPEG, well under the server's size cap
  return new Promise(function (ok, bad) {
    var url = URL.createObjectURL(file), img = new Image();
    img.onload = function () {
      var c = document.createElement("canvas"); c.width = c.height = 128;
      var sz = Math.min(img.naturalWidth, img.naturalHeight), x = (img.naturalWidth - sz) / 2, y = (img.naturalHeight - sz) / 2;
      c.getContext("2d").drawImage(img, x, y, sz, sz, 0, 0, 128, 128);
      URL.revokeObjectURL(url);
      (function tryQ(q) {
        c.toBlob(function (b) {
          if (!b) return bad(new Error("Disnuts couldn't read that picture."));
          if (b.size > 60000 && q > 0.4) return tryQ(q - 0.2);
          ok(b);
        }, "image/jpeg", q);
      })(0.85);
    };
    img.onerror = function () { URL.revokeObjectURL(url); bad(new Error("That isn't a picture Disnuts can use.")); };
    img.src = url;
  });
}
function uploadPhoto(blob) {
  return fetch("/api/me/avatar/photo", { method: "PUT", body: blob, credentials: "same-origin", headers: { "Content-Type": "image/jpeg" } })
    .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.error || "upload failed"); return j; }); });
}
function avPicker(el, nameOf, start) {
  var cur = start || { kind: "initials", c: Math.floor(Math.random() * AV_COLORS.length) }, picked = !!start;
  function draw() {
    var nm = nameOf() || "?";
    var h = '<div class="avp-prev">' + avHTML(nm, "xl", "", cur) + '</div><div class="avp-opts">';
    (PRESETS || []).forEach(function (p) {
      h += '<button type="button" class="avp-o pic' + (cur.kind === "preset" && cur.id === p ? " on" : "") + '" data-preset="' + esc(p) + '" title="' + esc(p.replace(/-/g, " ")) +
        "\" style=\"background-image:url('/avatars/preset/" + esc(p) + "')\"></button>";
    });
    AV_COLORS.forEach(function (c, i) {
      h += '<button type="button" class="avp-o' + (cur.kind === "initials" && cur.c === i ? " on" : "") + '" data-color="' + i + '" style="background:' + c + '">' + initial(nm) + "</button>";
    });
    h += '</div><div class="avp-btns"><button type="button" class="btn" data-avup="1">Upload photo</button><button type="button" class="btn" data-avrand="1">Random</button>' +
      '<input type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden></div><div class="gate-err avp-err"></div>';
    el.innerHTML = h;
  }
  el.onclick = function (e) {
    var b = e.target.closest("button"); if (!b) return;
    picked = true;
    if (b.dataset.preset) cur = { kind: "preset", id: b.dataset.preset };
    else if (b.dataset.color) cur = { kind: "initials", c: +b.dataset.color };
    else if (b.dataset.avrand) {
      var all = (PRESETS || []).map(function (p) { return { kind: "preset", id: p }; }).concat(AV_COLORS.map(function (_, i) { return { kind: "initials", c: i }; }));
      cur = all[Math.floor(Math.random() * all.length)];
    } else if (b.dataset.avup) { el.querySelector("input[type=file]").click(); return; }
    draw();
  };
  el.onchange = function (e) {
    var f = e.target.files && e.target.files[0]; if (!f) return;
    resizePhoto(f).then(function (blob) { cur = { kind: "photo", blob: blob, url: URL.createObjectURL(blob) }; draw(); })
      .catch(function (er) { el.querySelector(".avp-err").textContent = er.message; });
  };
  draw();
  // a new person starts on a random portrait (they can still pick a colour tile or upload a photo)
  loadPresets().then(function (ps) { if (!picked && ps.length) cur = { kind: "preset", id: ps[Math.floor(Math.random() * ps.length)] }; draw(); });
  return { value: function () { return cur; }, redraw: draw };
}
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

var viaAppLink = false;   // signed in by the Disnuts app's one-time link (#t=): this PC already has your login
function afterLogin(me) {
  ME = me;
  if (me.needs_password && !me.must_change && viaAppLink) {   // sign straight in; a password is optional (Settings > Account)
    startApp();
    setTimeout(function () { toast("Signed in. Want to log in from your phone too? Set a password in Settings > Account."); }, 1500);
    return;
  }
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
  var inv = location.hash.match(/[#&]i=([^&]+)/), invName = location.hash.match(/[#&]n=([^&]+)/), invFrom = location.hash.match(/[#&]f=([A-Za-z0-9_.-]{1,32})/);
  var lh = location.hash.match(/[#&]lh=([0-9]+\.[A-Za-z0-9_-]+)/);
  var sl = location.hash.match(/[#&]sl=([A-Za-z0-9_-]+)/);
  if (sl) slMergeIn(sl[1]);
  if (lh) { try { sessionStorage.setItem("disnuts-lh", lh[1]); } catch (_) {} }   // the Windows app's mic-reset helper
  if (k || t || inv || lh || sl) history.replaceState(null, "", location.pathname);   // never leave secrets in the address bar
  if (k) steps = steps.then(function () {
    return api("POST", "/api/session", undefined, { Authorization: "Bearer " + decodeURIComponent(k[1]) })
      .catch(function (e) { toast("That login link doesn't work any more (" + e.message + ")"); });
  });
  if (t) steps = steps.then(function () {
    return api("POST", "/api/session/code", { code: decodeURIComponent(t[1]) })
      .then(function (j) { viaAppLink = true; return j; })
      .catch(function (e) { toast("Login link: " + e.message); });
  });
  steps.then(function () { return api("GET", "/api/me"); })
    .then(afterLogin)
    .catch(function () {
      // An older browser login (the /hangout page keeps a token here): swap it for a real login once.
      var tok = null; try { tok = localStorage.getItem("disnuts-token"); } catch (_) {}
      if (!tok && inv) {   // the Disnuts app with an invite: a friendly sign-up page, everything filled in
        inviteSignup(decodeURIComponent(inv[1]), invName ? decodeURIComponent(invName[1]) : "", invFrom ? invFrom[1] : "");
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
  showMyName();
  renderMeAv();
  $("hostBtn").hidden = !ME.is_admin;
  $("inviteBtn").hidden = false;
  applyTheme();
  $("roHost").textContent = location.hostname;
  $("roAddr").textContent = location.host;
  $("roLink").textContent = location.protocol === "https:" ? "https · own cert" : "http (local)";
  if (started) return;
  started = true;
  loadPresets().then(function () { renderMembers(); renderRail(); renderMeAv(); rerenderMsgs(); });
  loadMembers();
  loadNotices();
  loadClipsSummary();
  loadChannels();
  renderServers();
  switchCh("general");
  loadSettings();
  connect();
  loadWall();
  var rj = 0; try { rj = +localStorage.getItem("disnuts-rejoin") || 0; localStorage.removeItem("disnuts-rejoin"); } catch (_) {}
  if (rj && Date.now() - rj < 180000) { dbg("rejoining voice after a restart"); setTimeout(joinVoice, 300); }
}

var PROFILES = {};
function profileOf(name) { return PROFILES[name] || { title: "", status: "" }; }
function loadProfiles() {
  return api("GET", "/api/profiles").then(function (j) { PROFILES = j.profiles || {}; renderMembers(); if (!$("setScrim").hidden && setSec === "profile") renderSettings(); }).catch(function () {});
}
function loadMembers() {
  loadProfiles();
  return api("GET", "/api/members").then(function (j) {
    members = j.members;
    var me = memberBy(ME && ME.name); if (me) { ME.avatar = me.avatar; ME.display_name = me.display_name; showMyName(); }
    renderMembers(); renderRail(); renderMeAv(); rerenderMsgs();
  }).catch(function () {});
}
function renderMeAv() { var el = $("meAv"); if (el && ME) el.outerHTML = avHTML(ME.name, "", ' id="meAv"', ME.avatar || defaultAv(ME.name)); }
/* ---- notices (your invite was used / approved, invite slots running low) ---- */
function showNotices(list) {
  if (!list || !list.length) return;
  list.forEach(function (n, i) { setTimeout(function () { toast(n.text); }, i * 2800); });
  api("POST", "/api/notices/seen", { upto: list[list.length - 1].id }).catch(function () {});
}
function loadNotices() { api("GET", "/api/notices").then(function (j) { showNotices(j.notices); }).catch(function () {}); }

/* ================================================================ LIVE SOCKET (auto-reconnects) */
var BOOT_WEB = (document.querySelector('meta[name="disnuts-web"]') || {}).content || "";
var sockTries = 0, sockTimer = null, lastSockMsg = 0, netBarT = null, wasDown = false, newVersion = null;
function connect() {
  clearTimeout(sockTimer);
  var ws = sock = new WebSocket(wsBase() + "/ws");
  ws.onopen = function () {
    lastSockMsg = Date.now();
    ws.send(JSON.stringify({ type: "watch" }));
    var again = sockTries > 0 || wasDown;
    sockTries = 0; sockDelay = 1000; setNetBar(false);
    $("roDot").style.background = ""; $("roHead").textContent = "PRIVATE · OWN SERVER";
    if (again) { dbg("chat reconnected"); if (wasDown) sfx("reconnected"); }
    wasDown = false;
    // catch up on anything missed while disconnected
    var list = msgsBy[cur];
    if (list) fetchMessages(cur, list.length ? list[list.length - 1].id : null);
    Object.keys(msgsBy).forEach(function (ch) { if (ch !== cur) delete msgsBy[ch]; });
    loadWall();
    if (again) loadChannels();
    sendPing();
  };
  ws.onmessage = function (ev) {
    lastSockMsg = Date.now();
    var m; try { m = JSON.parse(ev.data); } catch (_) { return; }
    if (m.type === "message") onMessage(m.message);
    else if (m.type === "deleted") onDeleted(m);
    else if (m.type === "edited") onEdited(m.message);
    else if (m.type === "presence") {
      online = m.online; renderMembers(); updateReadout();
      var known = {}; members.forEach(function (x) { known[x.name.toLowerCase()] = 1; });
      if (online.some(function (n) { return !known[n.toLowerCase()]; })) loadMembers();   // someone new signed up
    }
    else if (m.type === "voice") { voiceRoster = m.peers; if (m.max) VOICE_MAX = m.max; renderRail(); renderMembers(); updateReadout(); }
    else if (m.type === "wall") wallEvent(m);
    else if (m.type === "notice") showNotices([m.notice]);
    else if (m.type === "members") loadMembers();
    else if (m.type === "rename") onRename(m);
    else if (m.type === "channels") applyChannels(m);
    else if (m.type === "pong") { rtt = Math.round(performance.now() - m.t); updateReadout(); }
    else if (m.type === "hello" || m.type === "version") onServerVersion(m);
    else if (m.type === "error") { toast(m.error); if (m.logged_out) { leaveVoice(true); setTimeout(function () { location.replace("/"); }, 1200); } }
    if (window.DisnutsXP) window.DisnutsXP.onSocket(m);   // kit/xp.js: reactions + EBT-REWARDS
  };
  ws.onclose = function () { if (sock === ws) sockLost(); };
}
function sockLost() {
  var ws = sock; sock = null;
  if (ws) { ws.onclose = null; try { ws.close(); } catch (_) {} }
  if (!wasDown) { wasDown = true; dbg("chat connection lost"); }
  $("roDot").style.background = "var(--warn)"; $("roHead").textContent = "RECONNECTING…";
  clearTimeout(netBarT); netBarT = setTimeout(function () { if (!sock || sock.readyState !== 1) { setNetBar(true); if (sockTries <= 1) sfx("disconnected"); } }, 1500);
  var delay = Math.min(15000, 1000 * Math.pow(2, sockTries++)) * (0.75 + Math.random() * 0.5);
  nextTryAt = Date.now() + delay;
  api("GET", "/api/me").then(function () {
    sockTimer = setTimeout(connect, delay);
  }).catch(function (e) {
    if (e.status === 401) { toast("You were logged out"); leaveVoice(true); setTimeout(function () { location.replace("/"); }, 1200); }
    else { $("netBarT").textContent = "Can't reach the Disnuts server. Retrying…"; sockTimer = setTimeout(connect, delay); netState(); }
  });
}
var lostAt = 0, downTick = null;
function setNetBar(on) {
  clearTimeout(netBarT); $("netBar").hidden = !on;
  if (!on) { lostAt = 0; clearInterval(downTick); downTick = null; $("netBar").classList.remove("down"); $("netBarT").textContent = "Reconnecting to the server…"; }
  else if (!lostAt) lostAt = Date.now();
  netState();
}
// Reconnecting (amber) for the first ~15 s or 3 tries, then Server down (red) with the time to the next try.
function netState() {
  var bar = $("netBar"), on = !bar.hidden, down = on && (sockTries > 3 || (lostAt && Date.now() - lostAt > 15000));
  bar.classList.toggle("down", !!down);
  if (down) {
    var left = Math.max(0, Math.ceil((nextTryAt - Date.now()) / 1000));
    $("netBarT").textContent = "Server down. Trying again in " + left + " s.";
    if (!downTick) downTick = setInterval(netState, 1000);
  }
  var inp = $("input"); inp.disabled = on; $("sendBtn").disabled = on;
  inp.placeholder = on ? (down ? "The server is down. Messages can't be sent until it's back." : "Reconnecting… messages can't be sent right now.") : "Message #" + cur;
}
var nextTryAt = 0;
$("netTry").addEventListener("click", function () { clearTimeout(sockTimer); sockTries = Math.min(sockTries, 1); $("netBarT").textContent = "Reconnecting to the server…"; $("netBar").classList.remove("down"); connect(); });
function sendPing() { if (sock && sock.readyState === 1) sock.send(JSON.stringify({ type: "ping", t: performance.now() })); }
var chatTick = Date.now();
setInterval(function () {
  // A hidden or minimised window gets its timers slowed to about once a minute, so the last
  // answer always looks old. Only call the link dead when this tick ran on time; a truly dead
  // link is still closed by the server's own heartbeat.
  var now = Date.now(), onTime = now - chatTick < 10000; chatTick = now;
  if (onTime && sock && sock.readyState === 1 && now - lastSockMsg > 16000) { dbg("chat: no answer for 16 s"); sockLost(); return; }   // dead link that never closed
  sendPing();
}, 5000);
window.addEventListener("online", function () { if (!sock && started) { clearTimeout(sockTimer); connect(); } if (inVoice && voiceState === "reconnecting") { clearTimeout(vRetryTimer); openVoiceSocket(); } });
function onServerVersion(m) {
  if (m.version && String(m.version) !== serverVersion) { serverVersion = String(m.version); shellReport(); updCheck(); }
  if (!m.web || !BOOT_WEB || BOOT_WEB.indexOf("__") === 0 || m.web === BOOT_WEB || m.web === newVersion) return;
  newVersion = m.web; dbg("new web version on the server: " + m.web);
  $("verBar").hidden = false;
}
$("verReload").addEventListener("click", function () { markRejoin(); location.reload(); });

/* The Windows app window (WebView2, disnuts.exe) exposes window.pywebview.api: it shows mute and
   updates in its tray menu and keeps the "Start with Windows" setting. In a browser none of this exists. */
var serverVersion = null, shellApi = null, shellSent = "";
function shellReport() {
  if (!shellApi) return;
  var s = JSON.stringify({ inVoice: inVoice, muted: inVoice && (!micOn || deaf), server: serverVersion || "" });
  updSync();
  if (s === shellSent) return;   // only real changes cross over to the window
  shellSent = s;
  try { shellApi.report(JSON.parse(s)).catch(function () {}); } catch (_) {}
}
function shellUp() {
  var a = window.pywebview && window.pywebview.api;
  if (shellApi || !a || !a.report) return;
  shellApi = a; shellReport(); ovUp(); syncOvBtn(); updCheck();
  if (!$("setScrim").hidden && setSec === "display") renderSettings();
}
window.addEventListener("pywebviewready", shellUp);
setTimeout(shellUp, 0);
window.DisnutsShell = { toggleMute: function () { if (inVoice) toggleMute(); },   // the tray's Mute/Unmute
                        updateChanged: function () { updCheck(); } };              // "Update ready" from the window

/* App updates come from this server (appupdate.py). Apps from 1.0.5 on download and check the
   installer themselves (selfupdate.py) and say so in info().update; the bar's Update runs it, and
   Windows asks first. Older apps can't update themselves: the bar downloads the installer instead.
   Never offered in a browser, and hidden during a voice call (installing closes Disnuts). */
var upd = null, updLater = false, updGot = false;
function verNewer(a, b) {
  var x = String(a || "").split("."), y = String(b || "").split(".");
  if (!/^\d+(\.\d+)+$/.test(String(a)) || !/^\d+(\.\d+)+$/.test(String(b))) return false;
  for (var i = 0; i < Math.max(x.length, y.length); i++) {
    var p = +(x[i] || 0), q = +(y[i] || 0);
    if (p !== q) return p > q;
  }
  return false;
}
function updCheck() {
  if (!shellApi || !shellApi.info) return;
  var own = !!shellApi.install_update;
  Promise.resolve(shellApi.info()).then(function (i) {
    if (!i) return;
    if (own) { upd = i.update ? { kind: "app", text: "Disnuts is ready to update (" + String(i.update).replace(/^Update to /, "") + ")." } : null; updSync(); return; }
    return fetch("/api/app/update", { cache: "no-store" }).then(function (r) { return r.ok ? r.json() : null; }).then(function (u) {
      upd = u && verNewer(u.version, i.version) ? { kind: "download", url: u.url, text: "Disnuts " + u.version + " is ready to install." } : null;
      updSync();
    });
  }).catch(function () {});
}
function updSync() {
  var bar = $("updBar");
  if (!bar) return;
  bar.hidden = !upd || updLater || inVoice;
  if (!bar.hidden && !updGot) $("updT").textContent = upd.text;
}
$("updLater").addEventListener("click", function () { updLater = true; updSync(); });
$("updGo").addEventListener("click", function () {
  if (!upd || inVoice) return;
  if (upd.kind === "app") {
    $("updT").textContent = "Click Yes when Windows asks. Disnuts closes, updates and opens again by itself.";
    updGot = true;
    Promise.resolve(shellApi.install_update()).catch(function () {});
    return;
  }
  var a = document.createElement("a");
  a.href = upd.url; a.download = "DisnutsSetup.exe";
  document.body.appendChild(a); a.click(); a.remove();
  updGot = true;
  $("updT").textContent = "Downloading… When it's done, open DisnutsSetup.exe from the download list (top right) and click Yes. Disnuts reopens by itself.";
  $("updGo").hidden = true;
});
setInterval(updCheck, 6 * 3600 * 1000);
$("verLater").addEventListener("click", function () { $("verBar").hidden = true; });

/* ================================================================ CHANNELS + CHAT */
function chByName(n) { for (var i = 0; i < CHS.length; i++) if (CHS[i].name === n) return CHS[i]; return null; }
function chById(id) { for (var i = 0; i < CHS.length; i++) if (CHS[i].id === id) return CHS[i]; return null; }
function catById(id) { for (var i = 0; i < CATS.length; i++) if (CATS[i].id === id) return CATS[i]; return null; }
function vname(n) { n = String(n || ""); return n.charAt(0).toUpperCase() + n.slice(1); }
function canManage(row) { return !!(ME && row && (ME.is_admin || (row.created_by != null && row.created_by === ME.id))); }
function voiceRooms() { return CHS.filter(function (c) { return c.kind === "voice"; }).map(function (c) { return c.name; }); }
function peerRoom(p) { return p.room || "squad"; }
// someone's own mute or deafen, for everyone to see. Deafened also mutes, so it shows only the headphones;
// mic off without muting (pages from 1.0.4 on say which) means they have no working mic
function flagTip(u) { return u.deaf ? "Deafened" : u.mic ? "" : u.muted === false ? "No mic" : "Muted"; }
function selfFlag(u) {
  var t = flagTip(u);
  return t ? (u.deaf ? I.headOff : I.micOff).replace(">", ' role="img" aria-label="' + t + '"><title>' + t + "</title>") : "";
}
function vuHTML(u) {
  var flags = selfFlag({ mic: u.mic, muted: u.muted, deaf: u.deaf || (u.name === ME.name && deaf) });
  if (u.sharing) flags += '<span class="live">LIVE</span>';
  if (S.mutes[nameKey(u.name)] && u.name !== ME.name) flags += '<span class="lm" title="Muted by you">M</span>';
  var row = '<div class="vu" data-vu="' + esc(u.name) + '"' + (u.name === ME.name ? "" : ' title="' + esc(dn(u.name)) + ': card"') + ">" + avHTML(u.name, "", ' data-talkname="' + esc(u.name) + '"') + '<span class="vu-n">' + esc(dn(u.name)) + "</span>" + '<span class="flags">' + flags + "</span></div>";
  if (u.name === ME.name) return row;
  // their volume and mute-for-me right under the name (same settings as their card; only changes what you hear)
  var k = nameKey(u.name), v = volOf(u.name), mm = !!S.mutes[k];
  return row + '<div class="vu-ctl' + (mm ? " mm" : "") + '"><input type="range" min="0" max="1" step="0.05" value="' + v + '" data-vuv="' + esc(k) + '" aria-label="Volume for ' + esc(dn(u.name)) + ' (only for you)" title="Volume for ' + esc(u.name) + ' (only for you)">' +
    '<span class="vu-pc">' + Math.round(v * 100) + '%</span><button type="button" class="vu-m' + (mm ? " on" : "") + '" data-vum="' + esc(k) + '" aria-pressed="' + mm + '" title="' + (mm ? "Unmute " : "Mute ") + esc(dn(u.name)) + ' for you">' + (mm ? I.spkOff : I.spk) + "</button></div>";
}
function chMore(c) { return canManage(c) ? '<button class="chm" data-chm="' + c.id + '" aria-label="Options for ' + esc(c.name) + '" title="Edit or delete">&#8943;</button>' : ""; }
function chRow(c) {
  if (c.kind === "text") {
    return '<div class="chw" data-cid="' + c.id + '"><button class="ch' + (cur === c.name ? " on" : "") + '" data-ch="' + esc(c.name) + '"' + (c.topic ? ' title="' + esc(c.topic) + '"' : "") +
      '><span class="ico">#</span><span class="nm">' + esc(c.name) + "</span>" + (unread[c.name] && cur !== c.name ? '<span class="unread"></span>' : "") + "</button>" + chMore(c) + "</div>";
  }
  var cap = chCap(c), here = voiceRoster.filter(function (p) { return peerRoom(p) === c.name; }), full = here.length >= cap;
  return '<div class="chw" data-cid="' + c.id + '"><button class="ch' + (inVoice && vroom === c.name ? " on" : "") + '" data-voice="' + esc(c.name) + '"><span class="ico">' + I.spk +
    '</span><span class="nm">' + esc(vname(c.name)) + '</span><span class="ct' + (full ? " full" : "") + '"' + (full ? ' title="Full"' : "") + ">" + here.length + "/" + cap + "</span></button>" + chMore(c) + "</div>" +
    (here.length ? '<div class="vusers">' + here.map(vuHTML).join("") + "</div>" : "");
}
function grpHead(label, kind, cat) {
  var add = canCreate ? '<button class="gadd" data-new="' + kind + '"' + (cat ? ' data-cat="' + cat + '"' : "") + ' aria-label="Create ' + kind + ' channel" title="Create ' + kind + ' channel">+</button>' : "";
  return '<div class="grp"><span class="lbl">' + label + "</span>" + add + "</div>";
}
var railHold = false, railLater = false;   // don't redraw the list under a volume slider you're dragging
function renderRail() {
  if (railHold) { railLater = true; return; }
  railLater = false;
  var h = "", loose = CHS.filter(function (c) { return !c.category_id; });
  h += grpHead("Text", "text");
  loose.filter(function (c) { return c.kind === "text"; }).forEach(function (c) { h += chRow(c); });
  h += grpHead("Voice", "voice");
  loose.filter(function (c) { return c.kind === "voice"; }).forEach(function (c) { h += chRow(c); });
  CATS.forEach(function (cat) {
    h += '<div class="grp cat" data-catid="' + cat.id + '"><span class="lbl">' + esc(cat.name) + '</span><span class="gbtns">' +
      (canCreate ? '<button class="gadd" data-new="text" data-cat="' + cat.id + '" aria-label="Create channel in ' + esc(cat.name) + '" title="Create channel">+</button>' : "") +
      (canManage(cat) ? '<button class="gadd" data-catm="' + cat.id + '" aria-label="Options for ' + esc(cat.name) + '" title="Rename, move or delete">&#8943;</button>' : "") + "</span></div>";
    CHS.filter(function (c) { return c.category_id === cat.id; }).forEach(function (c) { h += chRow(c); });
  });
  if (canCreate) h += '<button class="ch add" data-new="text" id="newChBtn"><span class="ico">+</span><span class="nm">Create channel</span></button>' +
    '<button class="ch add" data-newcat="1"><span class="ico">+</span><span class="nm">Create category</span></button>';
  // someone in a voice room this app doesn't know yet: still show them
  var known = voiceRooms(), stray = CHS.length ? voiceRoster.filter(function (p) { return known.indexOf(peerRoom(p)) < 0; }) : voiceRoster;
  if (stray.length) h += '<div class="vusers">' + stray.map(vuHTML).join("") + "</div>";
  $("chs").innerHTML = h;
  $("memberCount").textContent = members.length + " member" + (members.length === 1 ? "" : "s");
  $("srvName").textContent = SERVER.name;
  $("srvBtn").hidden = !(ME && ME.is_admin);
  document.documentElement.classList.toggle("in-voice", voiceRoster.length > 0);
}
$("chs").addEventListener("pointerdown", function (e) { if (e.target.dataset && e.target.dataset.vuv !== undefined) railHold = true; });
window.addEventListener("pointerup", function () { if (railHold) { railHold = false; if (railLater) renderRail(); } });
$("chs").addEventListener("input", function (e) {
  var k = e.target.dataset.vuv; if (k === undefined) return;
  S.volumes[k] = +e.target.value; e.target.nextElementSibling.textContent = Math.round(e.target.value * 100) + "%";
  saveSettings(); applyAllPeerAudio();
});
$("chs").addEventListener("click", function (e) {
  var mb = e.target.closest("[data-vum]");
  if (mb) { var mk = mb.dataset.vum; if (S.mutes[mk]) delete S.mutes[mk]; else S.mutes[mk] = true; saveSettings(); applyAllPeerAudio(); renderTiles(); renderRail(); return; }
  if (e.target.closest(".vu-ctl")) return;
  var vu = e.target.closest("[data-vu]");
  if (vu) { var r = vu.getBoundingClientRect(); openPeerMenu(vu.dataset.vu, r.right + 4, r.top); return; }
  var b = e.target.closest("button"); if (!b) return;
  var br = b.getBoundingClientRect();
  if (b.dataset.new) channelDlg(null, b.dataset.new, b.dataset.cat ? +b.dataset.cat : null);
  else if (b.dataset.chm) chMenu(chById(+b.dataset.chm), br.right + 4, br.top);
  else if (b.dataset.catm) catMenu(catById(+b.dataset.catm), br.right + 4, br.top);
  else if (b.dataset.newcat) categoryDlg(null);
  else if (b.dataset.ch) { switchCh(b.dataset.ch); closeNav(); }
  else if (b.dataset.voice) { goVoice(b.dataset.voice); closeNav(); }
});
$("chs").addEventListener("contextmenu", function (e) {
  if (e.target.closest("[data-vu]")) return;
  var w = e.target.closest("[data-cid]"), g = e.target.closest("[data-catid]");
  if (w) { var c = chById(+w.dataset.cid); if (canManage(c)) { e.preventDefault(); chMenu(c, e.clientX, e.clientY); } }
  else if (g) { var cat = catById(+g.dataset.catid); if (canManage(cat)) { e.preventDefault(); catMenu(cat, e.clientX, e.clientY); } }
});
function goVoice(room) {
  if (inVoice && vroom === room) return;
  var here = voiceRoster.filter(function (p) { return peerRoom(p) === room; }).length, cap = chCap(CHS.find(function (c) { return c.name === room; }));
  if (here >= cap) { toast(vname(room) + " is full (" + here + "/" + cap + "). Try again when someone leaves."); return; }
  if (inVoice) leaveVoice(true);
  vroom = room; joinVoice();
}

/* ---- channel list from the server (live: every change arrives as a "channels" event) ---- */
function loadChannels() { return api("GET", "/api/channels").then(applyChannels).catch(function () {}); }
function applyChannels(j) {
  CHS = j.channels || []; CATS = j.categories || [];
  if (j.server) applyServer(j.server);
  canCreate = j.can_create !== undefined ? !!j.can_create : !!(ME && (ME.is_admin || SERVER.members_can_create_channels));
  channelList = CHS.filter(function (c) { return c.kind === "text"; }).map(function (c) { return c.name; });
  var rn = j.renamed;
  if (rn && rn.from !== rn.to) {
    if (msgsBy[rn.from]) { msgsBy[rn.to] = msgsBy[rn.from].map(function (m) { m.channel = rn.to; return m; }); delete msgsBy[rn.from]; }
    if (unread[rn.from]) { unread[rn.to] = true; delete unread[rn.from]; }
    if (inVoice && vroom === rn.from) vroom = rn.to;
    if (cur === rn.from) { switchCh(rn.to); updateVoiceLabels(); return; }
  }
  if (j.removed) {
    delete msgsBy[j.removed]; delete unread[j.removed];
    if (inVoice && vroom === j.removed) leaveVoice(true);
  }
  if (!chByName(cur) && channelList.length) {
    if (j.removed === cur) toast("#" + cur + " was deleted");
    switchCh(channelList.indexOf("general") >= 0 ? "general" : channelList[0]);
    return;
  }
  if (voiceRooms().indexOf(vroom) < 0 && !inVoice) vroom = voiceRooms()[0] || "squad";
  setChHeader(); renderRail(); updateVoiceLabels();
}
function setChHeader() {
  var c = chByName(cur);
  $("chName").textContent = "# " + cur;
  $("chTopic").textContent = c ? c.topic : (TOPICS[cur] || "");
  $("input").placeholder = "Message #" + cur;
}
function siblings(c) { return CHS.filter(function (x) { return x.kind === c.kind && (x.category_id || null) === (c.category_id || null); }); }
function moveCh(c, d) {
  var sib = siblings(c), i = sib.indexOf(c);
  if (i + d < 0 || i + d >= sib.length) return;
  api("PATCH", "/api/channels/" + c.id, { position: i + d }).catch(function (er) { toast(er.message); });
}
function moveCat(cat, d) {
  var i = CATS.indexOf(cat);
  if (i + d < 0 || i + d >= CATS.length) return;
  api("PATCH", "/api/categories/" + cat.id, { position: i + d }).catch(function (er) { toast(er.message); });
}
function menuAt(html, x, y) {
  var m = $("pmenu");
  m.innerHTML = html; m.hidden = false; m.classList.remove("pcard");
  m.style.left = Math.min(x, innerWidth - 230) + "px"; m.style.top = Math.min(y, innerHeight - 200) + "px";
  var f = m.querySelector("button"); if (f) f.focus();
}
function chMenu(c, x, y) {
  if (!c) return;
  var sib = siblings(c), i = sib.indexOf(c);
  menuAt('<div class="pm-h">' + (c.kind === "text" ? "#" + esc(c.name) : esc(vname(c.name))) + "</div>" +
    '<button class="pm-b" data-cm="edit" data-id="' + c.id + '">Edit channel</button>' +
    (i > 0 ? '<button class="pm-b" data-cm="up" data-id="' + c.id + '">Move up</button>' : "") +
    (i < sib.length - 1 ? '<button class="pm-b" data-cm="down" data-id="' + c.id + '">Move down</button>' : "") +
    (c.name === "general" ? "" : '<button class="pm-b danger" data-cm="del" data-id="' + c.id + '">Delete channel</button>'), x, y);
}
function catMenu(cat, x, y) {
  if (!cat) return;
  var i = CATS.indexOf(cat);
  menuAt('<div class="pm-h">' + esc(cat.name) + "</div>" +
    '<button class="pm-b" data-km="edit" data-id="' + cat.id + '">Rename category</button>' +
    (i > 0 ? '<button class="pm-b" data-km="up" data-id="' + cat.id + '">Move up</button>' : "") +
    (i < CATS.length - 1 ? '<button class="pm-b" data-km="down" data-id="' + cat.id + '">Move down</button>' : "") +
    '<button class="pm-b danger" data-km="del" data-id="' + cat.id + '">Delete category</button>', x, y);
}
$("pmenu").addEventListener("click", function (e) {
  var b = e.target.closest("[data-cm],[data-km]"); if (!b) return;
  $("pmenu").hidden = true;
  if (b.dataset.cm) {
    var c = chById(+b.dataset.id); if (!c) return;
    if (b.dataset.cm === "edit") channelDlg(c);
    else if (b.dataset.cm === "up") moveCh(c, -1);
    else if (b.dataset.cm === "down") moveCh(c, 1);
    else if (b.dataset.cm === "del") deleteChannel(c);
  } else {
    var cat = catById(+b.dataset.id); if (!cat) return;
    if (b.dataset.km === "edit") categoryDlg(cat);
    else if (b.dataset.km === "up") moveCat(cat, -1);
    else if (b.dataset.km === "down") moveCat(cat, 1);
    else if (b.dataset.km === "del") deleteCategory(cat);
  }
});
function enterSubmits(f, go) {   // Enter in any field saves (forms here have their buttons in the dialog footer)
  f.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") && e.target.type !== "radio") go(e);
  });
}
function catOptions(sel) {
  return '<option value="">No category</option>' + CATS.map(function (k) { return '<option value="' + k.id + '"' + (sel === k.id ? " selected" : "") + ">" + esc(k.name) + "</option>"; }).join("");
}
function limitOptions(sel) {
  var o = '<option value="0">No limit (up to ' + VOICE_MAX + ")</option>";
  for (var n = 1; n < VOICE_MAX; n++) o += '<option value="' + n + '"' + (sel === n ? " selected" : "") + ">" + n + (n === 1 ? " person" : " people") + "</option>";
  return o;
}
function channelDlg(c, kind, catId) {
  if (!c && !canCreate) { toast("Only the host can make channels on this server"); return; }
  kind = c ? c.kind : (kind || "text");
  openDlg(c ? "EDIT CHANNEL" : "CREATE CHANNEL",
    '<form id="chForm">' +
    (c ? "" : '<div class="kindpick" role="radiogroup" aria-label="Channel type">' +
      '<label><input type="radio" name="kind" value="text"' + (kind === "text" ? " checked" : "") + '><span><b># Text</b>Messages, clips and links</span></label>' +
      '<label><input type="radio" name="kind" value="voice"' + (kind === "voice" ? " checked" : "") + '><span><b>Voice</b>Talk and share your screen</span></label></div>') +
    '<label class="fld">Name<input class="in" name="name" maxlength="32" autocomplete="off" autocapitalize="off" spellcheck="false" required value="' + esc(c ? c.name : "") + '" placeholder="new-channel"></label>' +
    '<label class="fld" id="chTopicF"' + (kind === "voice" ? " hidden" : "") + '>Topic<input class="in" name="topic" maxlength="200" autocomplete="off" value="' + esc(c ? c.topic : "") + '"></label>' +
    '<label class="fld">Category<select class="in" name="cat">' + catOptions(c ? c.category_id : catId) + "</select></label>" +
    (c && c.kind === "voice" ? '<label class="fld">User limit<select class="in" name="limit">' + limitOptions(c.user_limit | 0) + "</select></label>" : "") +
    '<p class="snote">Names: a-z, 0-9, - and _ (spaces become -).</p><div class="gate-err" id="chErr"></div></form>',
    (c && canManage(c) && c.name !== "general" ? '<button class="btn danger" id="chDel">Delete</button>' : "") +
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn accent" id="chGo">' + (c ? "Save" : "Create") + "</button>");
  var f = $("chForm");
  f.addEventListener("change", function (e) { if (e.target.name === "kind") $("chTopicF").hidden = e.target.value === "voice"; });
  function go(e) {
    if (e) e.preventDefault();
    var name = f.elements.name.value.trim().replace(/^#/, "").toLowerCase().replace(/\s+/g, "-");
    var cat = f.elements.cat.value ? +f.elements.cat.value : null;
    var body = { name: name, category_id: cat };
    if (!c || c.kind === "text") body.topic = f.elements.topic.value;
    if (c && c.kind === "voice") body.user_limit = +f.elements.limit.value;
    if (!c) body.kind = (f.querySelector("input[name=kind]:checked") || {}).value || "text";
    $("chGo").disabled = true; $("chErr").textContent = "";
    api(c ? "PATCH" : "POST", c ? "/api/channels/" + c.id : "/api/channels", body).then(function (j) {
      closeDlg();
      return loadChannels().then(function () {
        if (!c && j.channel.kind === "text") switchCh(j.channel.name);
        if (!c) toast((j.channel.kind === "text" ? "#" + j.channel.name : vname(j.channel.name)) + " is ready");
      });
    }).catch(function (er) { if (!$("chErr")) return; $("chErr").textContent = er.message; $("chGo").disabled = false; });
  }
  f.addEventListener("submit", go); $("chGo").onclick = go; enterSubmits(f, go);
  if ($("chDel")) $("chDel").onclick = function () { deleteChannel(c); };
  f.elements.name.focus();
}
function deleteChannel(c) {
  var label = c.kind === "text" ? "#" + c.name : vname(c.name);
  openDlg("DELETE CHANNEL",
    "<p>Delete <b>" + esc(label) + "</b>" + (c.kind === "text" ? " and every message in it? Clips posted there are deleted too." : "? Anyone talking in it is disconnected.") +
    " This can't be undone.</p>",
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn danger" id="chDelGo">Delete</button>');
  $("chDelGo").onclick = function () {
    closeDlg();
    api("DELETE", "/api/channels/" + c.id).then(function () { toast(label + " deleted"); loadChannels(); }).catch(function (er) { toast("Not deleted: " + er.message); });
  };
  $("chDelGo").focus();
}
function categoryDlg(cat) {
  if (!cat && !canCreate) { toast("Only the host can make categories on this server"); return; }
  openDlg(cat ? "RENAME CATEGORY" : "CREATE CATEGORY",
    '<form id="catForm"><label class="fld">Category name<input class="in" name="name" maxlength="32" autocomplete="off" required value="' + esc(cat ? cat.name : "") + '"></label>' +
    '<div class="gate-err" id="catErr"></div></form>',
    (cat ? '<button class="btn danger" id="catDel">Delete</button>' : "") +
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn accent" id="catGo">' + (cat ? "Save" : "Create") + "</button>");
  var f = $("catForm");
  function go(e) {
    if (e) e.preventDefault();
    $("catGo").disabled = true;
    api(cat ? "PATCH" : "POST", cat ? "/api/categories/" + cat.id : "/api/categories", { name: f.elements.name.value })
      .then(function () { closeDlg(); loadChannels(); })
      .catch(function (er) { if (!$("catErr")) return; $("catErr").textContent = er.message; $("catGo").disabled = false; });
  }
  f.addEventListener("submit", go); $("catGo").onclick = go; enterSubmits(f, go);
  if ($("catDel")) $("catDel").onclick = function () { deleteCategory(cat); };
  f.elements.name.focus();
}
function deleteCategory(cat) {
  openDlg("DELETE CATEGORY", "<p>Delete the category <b>" + esc(cat.name) + "</b>? Its channels and messages stay; they move out of the category.</p>",
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn danger" id="catDelGo">Delete</button>');
  $("catDelGo").onclick = function () { closeDlg(); api("DELETE", "/api/categories/" + cat.id).then(loadChannels).catch(function (er) { toast(er.message); }); };
  $("catDelGo").focus();
}

/* ---- this server: name + icon (the host edits them) ---- */
var iconURL = null;
function applyServer(sv) {
  var old = SERVER.icon;
  SERVER = sv;
  $("srvName").textContent = sv.name;
  document.title = sv.name === "Disnuts" ? "Disnuts" : sv.name + " · Disnuts";
  if (sv.icon !== old || iconURL === null) {
    if (!sv.icon) { iconURL = ""; slRemember(); renderServers(); return; }
    fetch("/api/server/icon?v=" + sv.icon, { credentials: "same-origin" }).then(function (r) { if (!r.ok) throw new Error(); return r.blob(); })
      .then(function (b) { return new Promise(function (ok) { var fr = new FileReader(); fr.onload = function () { ok(fr.result); }; fr.readAsDataURL(b); }); })
      .then(function (u) { iconURL = u; slRemember(); renderServers(); })
      .catch(function () { iconURL = ""; slRemember(); renderServers(); });
  } else { slRemember(); renderServers(); }
}
function serverDlg() {
  if (!(ME && ME.is_admin)) return;
  openDlg("SERVER SETTINGS",
    '<form id="svForm"><div class="svicon-row"><div class="svicon big" id="svPrev">' + srvIconInner(iconURL, SERVER.name) + "</div>" +
    '<div><button type="button" class="btn" id="svUp">Upload icon</button> <button type="button" class="btn" id="svRm"' + (SERVER.icon ? "" : " hidden") + '>Remove</button>' +
    '<p class="snote">PNG, JPEG or WebP. It is made square and small before upload.</p></div><input type="file" id="svFile" accept="image/png,image/jpeg,image/webp" hidden></div>' +
    '<label class="fld">Server name<input class="in" name="name" maxlength="40" autocomplete="off" required value="' + esc(SERVER.name) + '"></label>' +
    '<label class="tgl"><input type="checkbox" name="mcc"' + (SERVER.members_can_create_channels ? " checked" : "") + "> Members can create channels and categories</label>" +
    '<div class="gate-err" id="svErr"></div></form>',
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn accent" id="svGo">Save</button>');
  var f = $("svForm");
  $("svUp").onclick = function () { $("svFile").click(); };
  $("svFile").onchange = function () {
    var file = this.files[0]; if (!file) return;
    resizePhoto(file).then(function (blob) {
      return fetch("/api/server/icon", { method: "PUT", credentials: "same-origin", body: blob }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.error || "upload failed"); return j; });
      });
    }).then(function (j) { iconURL = null; applyServer(j.server); $("svRm").hidden = false; $("svPrev").innerHTML = srvIconInner(URL.createObjectURL(file), SERVER.name); })
      .catch(function (er) { $("svErr").textContent = er.message; });
  };
  $("svRm").onclick = function () { api("DELETE", "/api/server/icon").then(function (j) { applyServer(j.server); $("svRm").hidden = true; $("svPrev").innerHTML = srvIconInner("", SERVER.name); }).catch(function (er) { $("svErr").textContent = er.message; }); };
  function go(e) {
    if (e) e.preventDefault();
    api("PUT", "/api/server", { name: f.elements.name.value, members_can_create_channels: f.elements.mcc.checked })
      .then(function (j) { applyServer(j.server); closeDlg(); loadChannels(); toast("Server saved"); })
      .catch(function (er) { $("svErr").textContent = er.message; });
  }
  f.addEventListener("submit", go); $("svGo").onclick = go; enterSubmits(f, go);
  f.elements.name.focus();
}
$("srvBtn").addEventListener("click", serverDlg);

/* ---- server list (left strip): servers you've joined, kept in this browser only. Each Disnuts
   address is its own site, so the list travels along in the #fragment when you switch. ---- */
var SL_KEY = "disnuts-servers";
var URL_OK = /^https?:\/\/[^\s"'<>\/]+$/;
function slLoad() {
  try { var l = JSON.parse(localStorage.getItem(SL_KEY) || "[]"); return Array.isArray(l) ? l.filter(function (x) { return x && URL_OK.test(x.url || ""); }) : []; } catch (_) { return []; }
}
function slSave(l) { try { localStorage.setItem(SL_KEY, JSON.stringify(l.slice(0, 30))); } catch (_) {} }
function slUpsert(l, e) {
  for (var i = 0; i < l.length; i++) if (l[i].url === e.url) { l[i] = { url: e.url, name: e.name || l[i].name, icon: e.icon !== undefined ? e.icon : l[i].icon }; return l; }
  l.push({ url: e.url, name: e.name || e.url.replace(/^https?:\/\//, ""), icon: e.icon || "" });
  return l;
}
function slRemember() { slSave(slUpsert(slLoad(), { url: location.origin, name: SERVER.name, icon: iconURL || "" })); }
function b64u(s) { return btoa(unescape(encodeURIComponent(s))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); }
function unb64u(s) { s = s.replace(/-/g, "+").replace(/_/g, "/"); while (s.length % 4) s += "="; return decodeURIComponent(escape(atob(s))); }
function slMergeIn(enc) {
  try {
    var got = JSON.parse(unb64u(enc)), l = slLoad();
    if (Array.isArray(got)) got.forEach(function (e) {
      if (e && typeof e.url === "string" && URL_OK.test(e.url) && e.url !== location.origin)
        slUpsert(l, { url: e.url, name: String(e.name || "").slice(0, 40), icon: /^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+\/=]+$/.test(e.icon || "") ? e.icon : "" });
    });
    slSave(l);
  } catch (_) {}
}
function slGo(url, extra) {
  var l = slLoad(), pack = b64u(JSON.stringify(l));
  if (pack.length > 200000) pack = b64u(JSON.stringify(l.map(function (e) { return { url: e.url, name: e.name }; })));
  if (inVoice) leaveVoice(true);
  location.href = url.replace(/\/+$/, "") + "/#sl=" + pack + (extra || "");
}
function srvIconInner(icon, name) {
  return icon ? '<img src="' + esc(icon) + '" alt="" loading="lazy" decoding="async">' : "<span>" + esc(String(name || "?").replace(/[^A-Za-z0-9]/g, "").slice(0, 2).toUpperCase() || "?") + "</span>";
}
function renderServers() {
  var l = slLoad(), here = location.origin, h = "";
  if (!l.some(function (e) { return e.url === here; })) l.unshift({ url: here, name: SERVER.name, icon: iconURL || "" });
  l.forEach(function (e) {
    var on = e.url === here;
    h += '<button class="svicon' + (on ? " on" : "") + '" data-sv="' + esc(e.url) + '" title="' + esc(on ? SERVER.name : e.name) + '" aria-label="' + esc(on ? SERVER.name : e.name) + (on ? ", this server" : "") + '"' + (on ? ' aria-current="true"' : "") + ">" + srvIconInner(on ? iconURL : e.icon, on ? SERVER.name : e.name) + "</button>";
  });
  h += '<button class="svicon add" id="svAdd" title="Add a server" aria-label="Add a server"><span>+</span></button>';
  $("srvs").innerHTML = h;
}
$("srvs").addEventListener("click", function (e) {
  var b = e.target.closest("button"); if (!b) return;
  if (b.id === "svAdd") { addServerDlg(); return; }
  if (b.dataset.sv && b.dataset.sv !== location.origin) slGo(b.dataset.sv);
});
$("srvs").addEventListener("contextmenu", function (e) {
  var b = e.target.closest("[data-sv]"); if (!b || b.dataset.sv === location.origin) return;
  e.preventDefault();
  menuAt('<div class="pm-h">' + esc(b.title) + '</div><button class="pm-b" data-svgo="' + esc(b.dataset.sv) + '">Open</button><button class="pm-b danger" data-svrm="' + esc(b.dataset.sv) + '">Remove from list</button>', e.clientX, e.clientY);
});
$("pmenu").addEventListener("click", function (e) {
  var b = e.target.closest("[data-svgo],[data-svrm]"); if (!b) return;
  $("pmenu").hidden = true;
  if (b.dataset.svgo) slGo(b.dataset.svgo);
  else { slSave(slLoad().filter(function (x) { return x.url !== b.dataset.svrm; })); renderServers(); }
});
function addServerDlg() {
  openDlg("ADD A SERVER",
    '<div class="addsrv"><button class="btn big" id="asJoin">Join a server</button><button class="btn big" id="asHost">Host your own</button></div>' +
    '<p class="snote">Join with an invite from a friend who hosts one. Hosting runs Disnuts on your own PC for your friends.</p>');
  $("asJoin").onclick = joinServerDlg; $("asHost").onclick = hostOwnDlg; $("asJoin").focus();
}
function crc32(b) {
  var c, crc = -1;
  for (var i = 0; i < b.length; i++) { c = (crc ^ b[i]) & 255; for (var k = 0; k < 8; k++) c = c & 1 ? (c >>> 1) ^ 0xEDB88320 : c >>> 1; crc = (crc >>> 8) ^ c; }
  return (crc ^ -1) >>> 0;
}
function decodeInvite(code) {   // a DN2 or DN1 invite (from `disnuts invite NAME` or an invite link) -> {s: server URL, f: who sent it}
  var v = code.charAt(2), b = code.slice(4).replace(/-/g, "+").replace(/_/g, "/"); while (b.length % 4) b += "=";
  var bytes;
  try { bytes = Uint8Array.from(atob(b), function (ch) { return ch.charCodeAt(0); }); } catch (e) { return Promise.reject(e); }
  if (v === "2") {   // packed bytes + CRC-32 (see invitecode.py for the layout)
    try {
      var n = bytes.length - 4, i = 0;
      if (n < 1 || crc32(bytes.subarray(0, n)) !== ((bytes[n] << 24 | bytes[n + 1] << 16 | bytes[n + 2] << 8 | bytes[n + 3]) >>> 0)) throw new Error("crc");
      var take = function (k) { if (i + k > n) throw new Error("short"); i += k; return bytes.subarray(i - k, i); };
      var str = function () { return String.fromCharCode.apply(null, take(take(1)[0])); };
      var flags = take(1)[0]; take(96);
      var ip = take(4), pre = take(1)[0], net = (((ip[0] << 24) | (ip[1] << 16) | (ip[2] << 8) | ip[3]) >>> 0) & (pre ? (0xFFFFFFFF << (32 - pre)) >>> 0 : 0);
      var first = pre >= 31 ? net : net + 1;
      if (take(1)[0] === 4) take(4); else str();
      take(2);
      for (var c = take(1)[0]; c > 0; c--) { take(1); str(); }
      str();
      var out = { s: "https://" + [first >>> 24, first >>> 16 & 255, first >>> 8 & 255, first & 255].join(".") + ":7787" };
      if (flags & 1) out.f = str();
      if (flags & 2) take(4);
      if (flags & 4) out.s = str();
      return Promise.resolve(out);
    } catch (e) { return Promise.reject(e); }
  }
  if (!window.DecompressionStream) return Promise.reject(new Error("old browser"));
  return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate"))).text().then(JSON.parse);
}
function joinServerDlg() {
  openDlg("JOIN A SERVER",
    '<form id="jsForm"><label class="fld">Invite link or code<textarea class="in" name="inv" rows="3" autocomplete="off" spellcheck="false" required></textarea></label>' +
    '<label class="fld" id="jsAddrF" hidden>Server address<input class="in" name="addr" autocomplete="off" spellcheck="false" placeholder="https://10.0.0.1:8765"></label>' +
    '<div class="gate-err" id="jsErr"></div><div id="jsOut"></div></form>',
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn accent" id="jsGo">Join</button>');
  var f = $("jsForm");
  f.elements.inv.addEventListener("input", function () { $("jsAddrF").hidden = !/^\s*[A-Z0-9]{4}(-?[A-Z0-9]{4}){1,3}\s*$/i.test(this.value); });
  function go(e) {
    if (e) e.preventDefault();
    var t = f.elements.inv.value.replace(/\s+/g, ""), dn = t.match(/DN[12]-[A-Za-z0-9_-]+/i);
    $("jsErr").textContent = "";
    if (dn) {   // a private-network invite: the address is inside; the network key is for the Disnuts app
      decodeInvite(dn[0]).then(function (c) {
        var url = String(c.s || "").replace(/\/+$/, "");
        if (!URL_OK.test(url)) throw new Error();
        slSave(slUpsert(slLoad(), { url: url, name: "Invite from " + String(c.f || "a friend").slice(0, 24) }));
        renderServers();
        $("jsOut").innerHTML = "<p>Added to your server list. This invite also holds your private-network key for that server, which the Disnuts app sets up: close Disnuts, run <code>disnuts use-code</code> and paste the invite. Disnuts keeps one private-network connection at a time.</p>";
        $("jsGo").hidden = true;
      }).catch(function () { $("jsErr").textContent = "That invite is incomplete or damaged. Copy the whole thing again."; });
      return;
    }
    var u = t.match(/^(https?:\/\/[^\/#?\s]+)(?:\/[^#]*)?(?:#(.*))?$/i);
    if (u) {
      var code = (u[2] || "").match(/(?:^|&)i=([^&]+)/);
      slSave(slUpsert(slLoad(), { url: u[1] })); slGo(u[1], code ? "&i=" + code[1] : "");
      return;
    }
    var addr = (f.elements.addr.value || "").trim().replace(/\/+$/, "");
    if (!URL_OK.test(addr)) { $("jsAddrF").hidden = false; $("jsErr").textContent = "Add the server's address (ask the friend who invited you)."; return; }
    slSave(slUpsert(slLoad(), { url: addr })); slGo(addr, "&i=" + encodeURIComponent(t.toUpperCase()));
  }
  f.addEventListener("submit", go); $("jsGo").onclick = go; enterSubmits(f, go);
  f.elements.inv.focus();
}
function hostOwnDlg() {
  openDlg("HOST YOUR OWN",
    '<ol class="steps"><li>Download Disnuts and run it on the PC that will host (one that\'s usually on).</li>' +
    "<li>Forward one port on your router (UDP 51820) to that PC.</li>" +
    "<li>Run <code>disnuts invite NAME</code> for each friend and text them the code it prints, privately: it's their key.</li></ol>" +
    '<p class="snote">Full setup steps: <a href="https://github.com/EDAWG69/disnuts#readme" target="_blank" rel="noopener noreferrer">the Disnuts README</a>.</p>',
    '<a class="btn" href="https://github.com/EDAWG69/disnuts/releases/latest" target="_blank" rel="noopener noreferrer">Download Disnuts</a><span class="grow"></span><button class="btn" data-close="1">Done</button>', true);
}

function switchCh(k) {
  cur = k; unread[k] = false;
  setChHeader();
  renderRail();
  if (msgsBy[k]) renderMsgs(); else { $("msgs").innerHTML = '<div class="sys">loading…</div>'; fetchMessages(k, null); }
}

var olderLoading = false, noOlder = {};
function trimHistory(ch) {   // keep the newest S.perf.history messages of a channel in memory
  var l = msgsBy[ch], cap = Math.max(50, S.perf.history | 0); if (!l || l.length <= cap + 50) return;
  var el = $("msgs");
  if (ch === cur && el.scrollHeight - el.scrollTop - el.clientHeight > 120) return;   // reading older messages: trim later
  msgsBy[ch] = Lean.capHistory(l, cap); delete noOlder[ch];
  if (ch === cur) renderMsgs();
}
function loadOlder() {
  var l = msgsBy[cur]; if (olderLoading || !l || !l.length || noOlder[cur]) return;
  olderLoading = true; var ch = cur, el = $("msgs");
  api("GET", "/api/messages?channel=" + encodeURIComponent(ch) + "&limit=100&before=" + l[0].id).then(function (j) {
    if (j.messages.length < 100) noOlder[ch] = true;
    var list = msgsBy[ch]; if (!list || !j.messages.length) return;
    var have = {}; list.forEach(function (m) { have[m.id] = 1; });
    msgsBy[ch] = j.messages.filter(function (m) { return !have[m.id]; }).concat(list);
    if (ch !== cur) return;
    var fromBottom = el.scrollHeight - el.scrollTop;
    renderMsgs(true); el.scrollTop = el.scrollHeight - fromBottom; msgsStick = false; msgsTop = el.scrollTop;
  }).catch(function () {}).then(function () { olderLoading = false; });
}
$("msgs").addEventListener("scroll", function () { if (this.scrollTop < 80) loadOlder(); }, { passive: true });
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
  if (CHS.length && !chByName(m.channel)) loadChannels();   // made by someone else just now
  var list = msgsBy[m.channel];
  if (list) {
    if (list.some(function (x) { return x.id === m.id; })) return;
    list.push(m);
  }
  if (list && m.channel !== cur) trimHistory(m.channel);
  if (m.kind === "clip") loadClipsSummary();
  if (pendingSent && mine(m) && m.channel === pendingSent.channel && m.text === pendingSent.text) pendingSent = null;
  if (ME && m.user !== ME.name) {
    var away = document.hidden || !document.hasFocus() || m.channel !== cur;
    var mention = new RegExp("@" + ME.name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\b", "i").test(m.text || "");
    if (away) sfx(mention ? "mention" : "message");
  }
  if (m.channel === cur) {
    if (list) { appendMsg(m); trimHistory(cur); } else fetchMessages(cur, null);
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
  else if (IMG_EXT.test(c.name)) media = '<img alt="" loading="lazy" decoding="async" style="display:block;max-width:100%;max-height:300px" src="' + src + '?inline=1">';
  else if (AUDIO_EXT.test(c.name)) media = '<audio controls preload="none" style="width:100%" src="' + src + '?inline=1"></audio>';
  return '<div class="clip" data-clip="' + esc(c.id) + '">' + media +
    '<div class="meta"><span class="fn" title="' + esc(c.name) + '">' + esc(c.name) + '</span><span class="sz">' + esc(c.size) + "</span>" +
    '<a href="' + src + '" download="' + esc(c.name) + '">Save</a></div></div>';
}

function msgHTML(m, prev) {
  if (m.deleted) return '<div class="msg gone" data-id="' + m.id + '"><div></div><div class="txt">message deleted</div></div>';
  var cont = prev && !prev.deleted && !m.reply_to && prev.user === m.user && m.created_at - prev.created_at < 300 && fmtDay(prev.created_at) === fmtDay(m.created_at);
  var body = m.kind === "clip" ? clipHTML(clipInfo(m)) : '<div class="txt">' + msgText(m.text) + (m.edited_at ? ' <span class="ed" title="' + esc(new Date(m.edited_at * 1000).toLocaleString()) + '">(edited)</span>' : "") + "</div>";
  var day = !prev || fmtDay(prev.created_at) !== fmtDay(m.created_at) ? '<div class="day"><span class="lbl">' + esc(fmtDay(m.created_at)) + "</span></div>" : "";
  return day + '<div class="msg' + (cont ? " cont" : "") + '" data-id="' + m.id + '">' + avHTML(m.user) + "<div>" +
    (m.reply_to ? replyQuote(m) : "") +
    (cont ? "" : '<div class="who"><b style="--nc:' + nameColor(m.user) + '" data-login="' + esc(m.user) + '">' + esc(dn(m.user)) + "</b><time>" + fmtTime(m.created_at) + "</time></div>") + body + "</div>" + msgActions(m) + "</div>";
}
function rerenderMsgs() {   // re-draw without jumping (edits, deletes)
  var el = $("msgs"), near = el.scrollHeight - el.scrollTop - el.clientHeight < 120, top = el.scrollTop;
  renderMsgs();
  if (!near) { el.scrollTop = top; msgsStick = false; msgsTop = top; }
}
function renderMsgs(keepScroll) {
  var list = msgsBy[cur] || [], h = noOlder[cur] || list.length < 200 ? '<div class="sys">Start of <b>#' + esc(cur) + "</b> · private server</div>" : '<div class="sys">Scroll up for older messages</div>';
  list.forEach(function (m, i) { h += msgHTML(m, list[i - 1]); });
  var keep = Array.prototype.slice.call($("msgs").querySelectorAll(".upl-wrap"));
  $("msgs").innerHTML = h;
  keep.forEach(function (u) { if (u.dataset.ch === cur) $("msgs").appendChild(u); });
  $("chCount").textContent = list.length + " msgs";
  if (!keepScroll) scrollEnd(true);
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
// The chat sticks to the bottom until you scroll up to read older messages. Pictures, clips and layout that
// settle after a message is drawn (startup, the HUD look moving things, a resized window) keep it at the
// bottom instead of leaving the newest messages out of view.
var msgsStick = true, msgsTop = 0;
function scrollEnd() { var el = $("msgs"); el.scrollTop = el.scrollHeight; msgsStick = true; msgsTop = el.scrollTop; }
function keepAtEnd() { if (msgsStick) scrollEnd(); }
$("msgs").addEventListener("scroll", function () {
  var el = this, near = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  if (near) msgsStick = true; else if (el.scrollTop < msgsTop) msgsStick = false;   // only scrolling up lets go
  msgsTop = el.scrollTop;
}, { passive: true });
$("msgs").addEventListener("load", function (e) { if (e.target.tagName === "IMG") keepAtEnd(); }, true);
$("msgs").addEventListener("loadedmetadata", keepAtEnd, true);   // clip videos get their height late
if (window.ResizeObserver) new ResizeObserver(keepAtEnd).observe($("msgs"));

function send() {
  var v = storedText($("input").value.trim()); if (!v) return;
  var body = { channel: cur, text: v };
  pendingSent = { channel: cur, text: v, t: Date.now() };
  if (replyTo && replyTo.channel === cur) body.reply_to = replyTo.id;
  if (sock && sock.readyState === 1) {
    body.type = "say"; sock.send(JSON.stringify(body));
    $("input").value = ""; clearReply();
  } else {
    api("POST", "/api/messages", body).then(function () { $("input").value = ""; clearReply(); })
      .catch(function (e) { toast("Not sent: " + e.message); });
  }
}
$("input").addEventListener("keydown", function (e) {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  else if (e.key === "ArrowUp" && !$("input").value && !e.shiftKey && !e.ctrlKey && !e.altKey) {   // edit my last message
    var l = msgsBy[cur] || [];
    if (pendingSent && pendingSent.channel === cur && Date.now() - pendingSent.t < 5000) { e.preventDefault(); return; }   // my newest message isn't back yet: don't open an older one
    for (var i = l.length - 1; i >= 0; i--) if (canEdit(l[i])) { e.preventDefault(); startEdit(l[i]); return; }
  }
  else if (e.key === "Escape" && replyTo) { e.stopPropagation(); clearReply(); }
});

/* ---- @mention picker: type @ and pick someone by the name everyone sees; the message keeps their
   login (storedText), so a later rename never breaks it. No timers: it only runs while you type. */
var mnAt = -1, mnSel = 0, mnList = [];
function mnClose() { $("mnPick").hidden = true; mnAt = -1; mnList = []; $("input").removeAttribute("aria-activedescendant"); }
function mnUpdate() {
  var el = $("input"), c = el.selectionStart, before = el.value.slice(0, c), i = before.lastIndexOf("@");
  if (!ME || i < 0 || (i > 0 && /[\w@]/.test(before.charAt(i - 1)))) return mnClose();
  var q = before.slice(i + 1), k = q.toLowerCase();
  if (q.length > 32 || /^\s|\s\s/.test(q)) return mnClose();
  var hit = function (s) { s = String(s).toLowerCase(); return s.indexOf(k) === 0 || s.indexOf(" " + k) > 0; };
  var on = {}; online.forEach(function (n) { on[nameKey(n)] = 1; });
  mnList = members.filter(function (m) { return nameKey(m.name) !== nameKey(ME.name) && (hit(dn(m.name)) || hit(m.name)); })
    .sort(function (a, b) { return (on[nameKey(b.name)] || 0) - (on[nameKey(a.name)] || 0) || dn(a.name).localeCompare(dn(b.name)); }).slice(0, 6);
  if (!mnList.length) return mnClose();
  mnAt = i; mnSel = Math.min(mnSel, mnList.length - 1);
  mnDraw();
}
function mnDraw() {
  var h = '<div class="mp-h">Mention</div>';
  mnList.forEach(function (m, j) {
    var d = dn(m.name);
    h += '<div class="mp-r' + (j === mnSel ? " on" : "") + '" id="mnOpt' + j + '" role="option" aria-selected="' + (j === mnSel) + '" data-mn="' + j + '">' + avHTML(m.name) +
      '<span class="mp-n" style="--nc:' + nameColor(m.name) + '">' + esc(d) + "</span>" + (d !== m.name ? '<span class="mp-l">@' + esc(m.name) + "</span>" : "") + "</div>";
  });
  var p = $("mnPick"); p.innerHTML = h; p.hidden = false;
  $("input").setAttribute("aria-activedescendant", "mnOpt" + mnSel);
}
function mnPickIt(j) {
  var m = mnList[j]; if (!m || mnAt < 0) return;
  var el = $("input"), c = el.selectionStart, ins = "@" + dn(m.name) + " ";
  el.value = el.value.slice(0, mnAt) + ins + el.value.slice(c).replace(/^ /, "");
  var pos = mnAt + ins.length; el.setSelectionRange(pos, pos); mnClose(); el.focus();
}
$("input").addEventListener("input", function () { mnSel = 0; mnUpdate(); });
$("input").addEventListener("blur", function () { mnClose(); });
$("input").addEventListener("click", mnUpdate);
document.querySelector(".composer").addEventListener("keydown", function (e) {   // capture: before the send / edit-last keys
  if (e.target.id !== "input" || $("mnPick").hidden) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { mnSel = (mnSel + (e.key === "ArrowDown" ? 1 : mnList.length - 1)) % mnList.length; mnDraw(); }
  else if (e.key === "Enter" || e.key === "Tab") mnPickIt(mnSel);
  else if (e.key === "Escape") mnClose();
  else return;
  e.preventDefault(); e.stopPropagation();
}, true);
$("mnPick").addEventListener("pointerdown", function (e) {
  var r = e.target.closest("[data-mn]"); e.preventDefault(); if (r) mnPickIt(+r.dataset.mn);
});
// a mention in a message opens that person's card
$("msgs").addEventListener("click", function (e) {
  var t = e.target.closest(".mn[data-card]"); if (!t) return;
  var b = t.getBoundingClientRect(); openPeerMenu(t.dataset.card, b.left, b.bottom + 4);
});
$("msgs").addEventListener("keydown", function (e) { if ((e.key === "Enter" || e.key === " ") && e.target.classList && e.target.classList.contains("mn")) { e.preventDefault(); e.target.click(); } });

/* ================================================================ MESSAGE ACTIONS: reply, edit, delete, copy
   Delete really deletes on the server (row + clip file) and every window drops it live.
   Edits replace the text; no old versions are kept. */
var replyTo = null, editing = null, hoverMsg = null, pendingSent = null;
function mine(m) { return m && ME && nameKey(m.user) === nameKey(ME.name); }
function canEdit(m) { return m && !m.deleted && m.kind === "text" && mine(m); }
function canDelete(m) { return m && !m.deleted && (mine(m) || (ME && ME.is_admin)); }
function msgById(id, ch) { var l = msgsBy[ch || cur] || []; for (var i = 0; i < l.length; i++) if (l[i].id === id) return l[i]; return null; }
function excerpt(m, n) { var t = m.kind === "clip" ? "clip: " + clipInfo(m).name : shownText(m.text); return t.length > (n || 80) ? t.slice(0, n || 80) + "…" : t; }
function replyQuote(m) {
  var o = msgById(m.reply_to, m.channel);
  return '<div class="rq"' + (o ? ' data-jump="' + o.id + '"' : "") + "><span>&#8618;</span>" +
    (o && !o.deleted ? "<b>" + esc(dn(o.user)) + "</b> " + esc(excerpt(o, 90)) : "<i>original message deleted</i>") + "</div>";
}
function msgActions(m) {
  var b = '<button data-ma="reply" title="Reply">Reply</button>';
  if (canEdit(m)) b += '<button data-ma="edit" title="Edit (Up arrow in an empty box edits your last one)">Edit</button>';
  b += '<button data-ma="copy" title="Copy text">Copy</button>';
  if (canDelete(m)) b += '<button data-ma="del" class="danger" title="Delete (hold Shift to skip the question)">Delete</button>';
  return '<div class="mact">' + b + "</div>";
}
function msgAction(act, m, shift, btn) {
  if (!m) return;
  if (act === "reply") startReply(m);
  else if (act === "edit") startEdit(m);
  else if (act === "copy") { copyText(m.kind === "clip" ? clipInfo(m).name : shownText(m.text), btn || document.createElement("button")); toast("Copied"); }
  else if (act === "del") deleteMsg(m, shift);
}
$("msgs").addEventListener("click", function (e) {
  var b = e.target.closest("[data-ma]");
  if (b) { var row = b.closest(".msg"); msgAction(b.dataset.ma, msgById(+row.dataset.id), e.shiftKey, b); return; }
  var j = e.target.closest("[data-jump]");
  if (j) { var t = $("msgs").querySelector('.msg[data-id="' + j.dataset.jump + '"]'); if (t) { t.scrollIntoView({ block: "center" }); t.classList.add("flash"); setTimeout(function () { t.classList.remove("flash"); }, 1200); } }
});
$("msgs").addEventListener("contextmenu", function (e) {
  var row = e.target.closest(".msg[data-id]"), m = row && msgById(+row.dataset.id);
  if (!m || m.deleted || e.target.closest("a, video, audio, textarea") || String(getSelection())) return;   // keep the browser menu for links, media, selected text
  e.preventDefault();
  var pm = $("pmenu"); pm.classList.remove("pcard");
  pm.innerHTML = '<div class="pm-h">' + esc(dn(m.user)) + " · " + esc(fmtTime(m.created_at)) + "</div>" +
    '<button class="pm-b" data-ma="reply">Reply</button>' + (canEdit(m) ? '<button class="pm-b" data-ma="edit">Edit</button>' : "") +
    '<button class="pm-b" data-ma="copy">Copy text</button>' + (canDelete(m) ? '<button class="pm-b danger" data-ma="del">Delete' + (mine(m) ? "" : " (host)") + "</button>" : "") +
    '<div class="pm-n">Shift+click Delete to skip the question.</div>';
  pm.dataset.msg = m.id; pm.hidden = false;
  pm.style.left = Math.min(e.clientX, innerWidth - 230) + "px"; pm.style.top = Math.min(e.clientY, innerHeight - 180) + "px";
});
$("pmenu").addEventListener("click", function (e) {
  var b = e.target.closest("[data-ma]"); if (!b) return;
  $("pmenu").hidden = true; msgAction(b.dataset.ma, msgById(+$("pmenu").dataset.msg), e.shiftKey, b);
});
$("msgs").addEventListener("mouseover", function (e) { var r = e.target.closest(".msg[data-id]"); hoverMsg = r ? +r.dataset.id : null; });
$("msgs").addEventListener("mouseleave", function () { hoverMsg = null; });
document.addEventListener("keydown", function (e) {   // Delete over a message: ask; Shift+Delete: no question (not while typing)
  if (e.key !== "Delete" || hoverMsg === null || capturing || isTyping(e) || $("scrim").classList.contains("show") || !$("setScrim").hidden) return;
  var m = msgById(hoverMsg); if (canDelete(m)) { e.preventDefault(); deleteMsg(m, e.shiftKey); }
});

function deleteMsg(m, noAsk) {
  if (!canDelete(m)) return;
  function go() { api("DELETE", "/api/messages/" + m.id).catch(function (er) { toast("Not deleted: " + er.message); }); }
  if (noAsk) { go(); return; }
  var clip = m.kind === "clip";
  openDlg(clip ? "DELETE CLIP" : "DELETE MESSAGE",
    "<p>Delete " + (mine(m) ? "your " + (clip ? "clip" : "message") : (clip ? "this clip" : "this message") + " by <b>" + esc(dn(m.user)) + "</b>") +
    "? It's removed from the server for everyone" + (clip ? ", and the file is deleted" : "") + ". This can't be undone.</p>" +
    '<blockquote class="dq">' + esc(excerpt(m, 200)) + "</blockquote>" +
    '<p class="snote">Tip: hold Shift when you click Delete to skip this question.</p>',
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn danger" id="delGo">Delete</button>');
  $("delGo").onclick = function () { closeDlg(); go(); };
  $("delGo").focus();
}
function startReply(m) {
  replyTo = m; cancelEdit();
  $("replyBar").hidden = false;
  $("replyT").innerHTML = "Replying to <b>" + esc(dn(m.user)) + "</b> <span>" + esc(excerpt(m, 70)) + "</span>";
  $("input").focus();
}
function clearReply() { replyTo = null; $("replyBar").hidden = true; }
$("replyX").addEventListener("click", function () { clearReply(); $("input").focus(); });

function startEdit(m) {
  if (!canEdit(m)) return;
  cancelEdit();
  var row = $("msgs").querySelector('.msg[data-id="' + m.id + '"]'), txt = row && row.querySelector(".txt");
  if (!txt) return;
  editing = m.id;
  var box = document.createElement("div"); box.className = "medit";
  box.innerHTML = '<textarea class="in" maxlength="4000" rows="2"></textarea><div class="snote">Enter to save · Esc to cancel · empty to delete</div>';
  txt.replaceWith(box);
  var ta = box.querySelector("textarea"); ta.value = shownText(m.text); ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
  ta.style.height = Math.min(200, ta.scrollHeight + 2) + "px";
  if (row.getBoundingClientRect().bottom > $("msgs").getBoundingClientRect().bottom) row.scrollIntoView({ block: "end" });
  ta.addEventListener("input", function () { ta.style.height = "auto"; ta.style.height = Math.min(200, ta.scrollHeight + 2) + "px"; });
  ta.addEventListener("keydown", function (e) {
    e.stopPropagation();
    if (e.key === "Escape") { e.preventDefault(); cancelEdit(); $("input").focus(); }
    else if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      var v = storedText(ta.value.trim());
      if (v === m.text) { cancelEdit(); $("input").focus(); return; }
      if (!v) { cancelEdit(); deleteMsg(m, false); return; }
      ta.disabled = true;
      api("PATCH", "/api/messages/" + m.id, { text: v }).then(function (j) { editing = null; onEdited(j.message); $("input").focus(); })
        .catch(function (er) { ta.disabled = false; toast("Not saved: " + er.message); });
    }
  });
}
function cancelEdit() { if (editing === null) return; editing = null; rerenderMsgs(); }

function onEdited(m) {
  var l = msgsBy[m.channel]; if (!l) return;
  for (var i = 0; i < l.length; i++) if (l[i].id === m.id) { l[i] = m; break; }
  if (m.channel !== cur) return;
  if (editing !== null && editing !== m.id) {   // someone else's edit while I'm editing: patch just that row
    var t = $("msgs").querySelector('.msg[data-id="' + m.id + '"] .txt');
    if (t) t.innerHTML = msgText(m.text) + ' <span class="ed">(edited)</span>';
    return;
  }
  if (editing === m.id) editing = null;
  rerenderMsgs();
}
function onDeleted(ev) {
  var l = msgsBy[ev.channel], gone = {}, clip = false;
  ev.ids.forEach(function (id) { gone[id] = 1; });
  if (replyTo && gone[replyTo.id]) clearReply();
  if (editing !== null && gone[editing]) editing = null;
  if (l) {
    msgsBy[ev.channel] = ev.placeholder
      ? l.map(function (m) { if (!gone[m.id]) return m; clip = clip || m.kind === "clip"; return { id: m.id, channel: m.channel, user: m.user, created_at: m.created_at, deleted: true }; })
      : l.filter(function (m) { if (gone[m.id]) { clip = clip || m.kind === "clip"; return false; } return true; });
  }
  if (clip || !l) loadClipsSummary();
  if (ev.channel === cur && l) {
    if (editing !== null) { var keep = editing; editing = null; rerenderMsgs(); var em = msgById(keep); if (em) startEdit(em); }
    else rerenderMsgs();
  }
}
$("sendBtn").addEventListener("click", send);

/* ================================================================ CLIPS: upload with progress */
var clipsTotal = { n: 0, bytes: 0 };
var clipLimits = {};
function loadClipsSummary() {
  api("GET", "/api/clips?limit=1000").then(function (j) {
    clipsTotal.n = j.clips.length; clipsTotal.bytes = j.clips.reduce(function (a, c) { return a + c.size; }, 0);
    if (j.limits) clipLimits = j.limits;
    updateReadout();
  }).catch(function () {});
}
var uploadSeq = 0;
function upload(file) {
  if (clipLimits.max_clip_bytes && file.size > clipLimits.max_clip_bytes) {
    toast(file.name + " is " + (file.size / 1073741824).toFixed(1) + " GB. This server takes clips up to " +
      Math.round(clipLimits.max_clip_bytes / 1073741824) + " GB each.");
    return;
  }
  var ch = cur, id = "up" + (++uploadSeq);
  var card = document.createElement("div");
  card.className = "msg"; card.innerHTML = avHTML(ME.name) + '<div><div class="who"><b>' + esc(dn(ME.name)) + "</b><time>uploading</time></div>" +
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

/* ================================================================ DEBUG LOG (local only: kept in this window's memory, never sent) */
var LOG = [];
function dbg(msg) {
  var d = new Date(), t = ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2) + ":" + ("0" + d.getSeconds()).slice(-2);
  LOG.push(t + "  " + msg); if (LOG.length > 500) LOG.shift();
  var el = $("dbgLog"); if (el) { el.textContent = LOG.join("\n"); el.scrollTop = el.scrollHeight; }
}

/* ================================================================ SETTINGS
   One object per user. Saved on the server (so it follows you to other devices) and in localStorage
   (so it still works offline / before the server answers). */
var ACTIONS = [   // [id, label, default combo]. Every app shortcut lives here and can be remapped.
  ["ptt", "Push to talk (hold)", "Backquote"],
  ["mute", "Toggle mute", "Ctrl+Shift+KeyM"],
  ["deafen", "Toggle deafen", "Ctrl+Shift+KeyD"],
  ["share", "Start / stop screen share", "Ctrl+Shift+KeyS"],
  ["joinVoice", "Join voice", "Alt+KeyV"],
  ["leave", "Leave voice", "Alt+KeyL"],
  ["fullscreen", "Fullscreen the stream", "Ctrl+Shift+KeyF"],
  ["stats", "Show / hide connection stats", ""],
  ["settings", "Open / close settings", "Ctrl+Comma"],
  ["focusInput", "Focus the message box", "Ctrl+KeyK"],
  ["upload", "Upload a clip", "Ctrl+Shift+KeyU"],
  ["chPrev", "Previous channel", "Alt+ArrowUp"],
  ["chNext", "Next channel", "Alt+ArrowDown"],
  ["unreadNext", "Next unread channel", "Alt+Shift+ArrowDown"],
  ["markRead", "Mark all channels read", "Shift+Escape"]
  // "carve" (Leave your mark) comes back with the stall walls after 1.0
];
for (var ci = 1; ci <= 9; ci++) ACTIONS.push(["ch" + ci, "Jump to channel " + ci, "Alt+Digit" + ci]);
var SFX_EVENTS = [
  ["join", "You join voice", true], ["leave", "You leave voice", true], ["peerJoin", "Someone joins", true], ["peerLeave", "Someone leaves", true],
  ["mute", "Mute", true], ["unmute", "Unmute", true], ["deafen", "Deafen", true], ["undeafen", "Undeafen", true],
  ["message", "New message (window in the back, or another channel)", true], ["mention", "@mention", true],
  ["shareStart", "You start sharing", true], ["shareStop", "You stop sharing", true], ["streamStart", "Someone starts streaming", true],
  ["disconnected", "Disconnected", true], ["reconnected", "Reconnected", true],
  ["pttPress", "Push-to-talk press", false], ["pttRelease", "Push-to-talk release", false]
];
/* LEAN:BEGIN  Pure rules for staying light while people game (no DOM; tests/test_lean.py runs this block in node).
   Disnuts runs next to games, so: nothing heavy starts by itself, the background does almost nothing,
   and streams are only decoded at full quality while someone is actually looking at them. */
var Lean = (function () {
  var BG_MIN_MS = 1000;
  // A window counts as "in the background" when it's minimised/hidden OR just unfocused (the game has focus).
  // Only focus and visibility are used: Disnuts never looks at other processes to guess that a game runs.
  function isBackground(hidden, focused) { return !!hidden || !focused; }
  // What a watcher asks a sharer to send it: "full", "preview" (small, 5 fps), "pause" (keep my spot, send no video
  // for now; the stream's sound keeps playing) or "off" (not watching: no video at all, the spot goes to someone else).
  // crowded = more people could watch than a stream has spots: then only an explicit Watch asks for video.
  function screenWant(o) {
    if (!o.selected) return "off";
    if (o.crowded && !o.open) return "off";
    if (o.background && !o.pinned) return "pause";
    return o.open ? "full" : "preview";
  }
  // Encoder settings a sharer uses for one watcher. q = { h, fps, bitrate } of the share.
  function encodingFor(want, q) {
    if (want === "off" || want === "pause") return { active: false };
    if (want === "preview") return { active: true, maxFramerate: 5, scaleResolutionDownBy: Math.max(1, Math.round((q.h || 1080) / 270)), maxBitrate: 250000 };
    return { active: true, maxFramerate: q.fps, scaleResolutionDownBy: 1, maxBitrate: q.bitrate };
  }
  // Timers that keep running in the background wake at most once a second.
  function timerMs(ms, background) { return background ? Math.max(BG_MIN_MS, ms) : ms; }
  // Keep only the newest `max` messages of a channel in memory; older pages load again on scroll.
  function capHistory(list, max) { return list.length > max ? list.slice(list.length - max) : list; }
  // Settings saved by older versions: move values that were still at the old defaults to the lean ones.
  function migrate(s) {
    if (!s || (s.v || 1) >= 2) return s;
    if (s.adv) {
      if (s.adv.opusBitrate === 64) s.adv.opusBitrate = 48;   // plenty for mono voice
      if (s.adv.dtx === false) s.adv.dtx = true;              // send (almost) nothing during silence
    }
    s.v = 2;
    return s;
  }
  // Order video codecs so the one the GPU encodes (H.264, packetization-mode 1) comes first, when there is one.
  function preferH264(codecs) {
    function score(c) {
      var m = (c.mimeType || "").toLowerCase();
      if (m !== "video/h264") return 0;
      return /packetization-mode=1/.test(c.sdpFmtpLine || "") ? 2 : 1;
    }
    return codecs.map(function (c, i) { return { c: c, i: i, s: score(c) }; })
      .sort(function (a, b) { return b.s - a.s || a.i - b.i; }).map(function (x) { return x.c; });
  }
  return { isBackground: isBackground, screenWant: screenWant, encodingFor: encodingFor, timerMs: timerMs,
           capHistory: capHistory, migrate: migrate, preferH264: preferH264, BG_MIN_MS: BG_MIN_MS };
})();
/* LEAN:END */

var DEFAULTS = {
  v: 2,
  inputDevice: "", outputDevice: "",
  inputMode: "vad", vadLevel: 0.04, pttRelease: 200,
  echoCancellation: true, noiseSuppression: true, autoGainControl: true,
  master: 1, outVolume: 1, volumes: {}, mutes: {},
  sounds: { pack: "recorded", volume: 0.5, events: {}, rec: 1 },
  keybinds: {},
  adv: { opusBitrate: 48, stereo: false, fec: true, dtx: true, ptime: 20, vadHold: 350, vadRelease: 180,
         shareRes: "1080", shareFps: 30, shareBitrate: 8000, codec: "auto", contentHint: "motion",
         iceFilter: "all", statsOverlay: false },
  // Performance: open streams at full quality only on a click; pause them when Disnuts is in the background.
  perf: { autoOpen: false, keepPlaying: false, history: 300 },
  // In-game overlay (Windows app): talking portraits in a corner over your game
  overlay: { on: true, corner: "tl", show: "all" }
};
ACTIONS.forEach(function (a) { DEFAULTS.keybinds[a[0]] = a[2]; });
SFX_EVENTS.forEach(function (e) { DEFAULTS.sounds.events[e[0]] = e[2]; });
var MAPS = { volumes: 1, mutes: 1 };   // free-form maps (keyed by lowercase name)

function clone(o) { return JSON.parse(JSON.stringify(o)); }
function mergeSettings(def, got) {   // keep known keys with the right type; anything else falls back to the default
  var out = {};
  got = got && typeof got === "object" && !Array.isArray(got) ? got : {};
  Object.keys(def).forEach(function (k) {
    var d = def[k], g = got[k];
    if (MAPS[k]) {
      out[k] = {};
      if (g && typeof g === "object" && !Array.isArray(g)) Object.keys(g).forEach(function (n) { if (typeof g[n] === (k === "mutes" ? "boolean" : "number")) out[k][n.toLowerCase()] = g[n]; });
    } else if (d && typeof d === "object") out[k] = mergeSettings(d, g);
    else out[k] = (g !== undefined && typeof g === typeof d) ? g : d;
  });
  return out;
}
var S = clone(DEFAULTS);
(function () {   // the old GATE slider's value carries over
  var old = null; try { old = localStorage.getItem("disnuts-gate"); } catch (_) {}
  if (old !== null && !isNaN(parseFloat(old))) S.vadLevel = parseFloat(old);
})();
function getS(path) { return path.split(".").reduce(function (o, k) { return o == null ? undefined : o[k]; }, S); }
function defS(path) { return path.split(".").reduce(function (o, k) { return o == null ? undefined : o[k]; }, DEFAULTS); }
function setS(path, val) {
  var keys = path.split("."), last = keys.pop(), o = S;
  keys.forEach(function (k) { o = o[k]; });
  o[last] = val; saveSettings(); onSettingChanged(path);
}
function settingsKey() { return "disnuts-settings:" + (ME ? ME.id : "anon"); }
var saveT = null, settingsSynced = false;
function saveSettings() {
  try { localStorage.setItem(settingsKey(), JSON.stringify(S)); } catch (_) {}
  clearTimeout(saveT); settingsSynced = false;
  saveT = setTimeout(function () {
    var mine = saveT;
    api("PUT", "/api/settings", { settings: S }).then(function () { if (mine === saveT) settingsSynced = true; })
      .catch(function (e) { settingsSynced = false; dbg("settings not saved on the server (kept locally): " + e.message); });
  }, 600);
}
function loadSettings() {
  var local = null; try { local = JSON.parse(localStorage.getItem(settingsKey()) || "null"); } catch (_) {}
  if (local) S = mergeSettings(DEFAULTS, SfxRules.migrate(Lean.migrate(local)));
  applySettings();
  return api("GET", "/api/settings").then(function (j) {
    if (j.settings) { var old = (j.settings.v || 1) < 2 || !(j.settings.sounds && j.settings.sounds.rec); S = mergeSettings(DEFAULTS, SfxRules.migrate(Lean.migrate(j.settings))); if (old) saveSettings(); try { localStorage.setItem(settingsKey(), JSON.stringify(S)); } catch (_) {} settingsSynced = true; }
    else saveSettings();   // first time on this server: upload what we have
    applySettings();
  }).catch(function (e) { dbg("settings: using the local copy (" + e.message + ")"); });
}
function applySettings() {
  renderShortcuts(); syncSharePick(); applyAllPeerAudio(); applySfxSink(); syncOvBtn();
  $("modeLbl").textContent = S.inputMode === "ptt" ? "PUSH TO TALK · " + comboLabel(S.keybinds.ptt) : "VOICE ACTIVITY";
  if ($("setScrim") && !$("setScrim").hidden) renderSettings();
}
function onSettingChanged(path) {
  if (path.indexOf("overlay.") === 0) { ovSend(); syncOvBtn(); }
  if (path === "inputDevice" || path === "echoCancellation" || path === "noiseSuppression" || path === "autoGainControl" || path === "adv.stereo") {
    if (path === "inputDevice" || path === "adv.stereo") { if (inVoice && micState === "ok") acquireMic(); }
    else if (rawMic) {
      var c = {}; c[path] = S[path];
      rawMic.getAudioTracks().forEach(function (t) { t.applyConstraints(c).catch(function () { acquireMic(); }); });
    }
    if (micTest) { stopMicTest(); startMicTest(); }
  }
  if (path === "outputDevice" || path === "outVolume" || path === "master" || path.indexOf("volumes") === 0 || path.indexOf("mutes") === 0) { applyAllPeerAudio(); applySfxSink(); if (micTest) micTest.el.volume = Math.min(1, S.outVolume); }
  if (path.indexOf("adv.share") === 0 || path === "adv.contentHint") syncSharePick();
  if (path === "adv.opusBitrate") peers.forEach(tuneSenders);
  if (path === "adv.statsOverlay" || path === "perf.autoOpen" || path === "perf.keepPlaying") renderTiles();
  if (path === "perf.history") trimHistory(cur);
  if (path === "inputMode" || path.indexOf("keybinds") === 0 || path === "vadLevel") {
    try { localStorage.setItem("disnuts-gate", S.vadLevel); } catch (_) {}
    applySettings();
  }
}

/* ---------------------------------------------------------------- keybinds: combos, mouse buttons, conflicts */
var MOD_CODES = { ControlLeft: "Ctrl", ControlRight: "Ctrl", ShiftLeft: "Shift", ShiftRight: "Shift", AltLeft: "Alt", AltRight: "Alt", MetaLeft: "Meta", MetaRight: "Meta" };
var KEY_NAMES = { Backquote: "`", Minus: "-", Equal: "=", BracketLeft: "[", BracketRight: "]", Backslash: "\\", Semicolon: ";", Quote: "'", Comma: ",",
  Period: ".", Slash: "/", Space: "Space", ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right", Escape: "Esc",
  ControlLeft: "Left Ctrl", ControlRight: "Right Ctrl", ShiftLeft: "Left Shift", ShiftRight: "Right Shift", AltLeft: "Left Alt", AltRight: "Right Alt",
  MetaLeft: "Win", MetaRight: "Right Win", CapsLock: "Caps Lock", Mouse3: "Middle mouse", Mouse4: "Mouse 4 (back)", Mouse5: "Mouse 5 (forward)" };
var RESERVED = { "Ctrl+KeyW": 1, "Ctrl+KeyT": 1, "Ctrl+KeyN": 1, "Ctrl+Shift+KeyN": 1, "Ctrl+Shift+KeyT": 1, "Ctrl+Shift+KeyW": 1, "Ctrl+Tab": 1,
  "Ctrl+Shift+Tab": 1, "Ctrl+Shift+KeyI": 1, "Ctrl+Shift+KeyJ": 1, "Ctrl+Shift+KeyC": 1, "F12": 1, "F11": 1, "Alt+F4": 1, "Escape": 1 };
function keyName(code) {
  if (KEY_NAMES[code]) return KEY_NAMES[code];
  var m = /^(Key|Digit)(.)$/.exec(code); if (m) return m[2];
  m = /^Numpad(.*)$/.exec(code); if (m) return "Num " + m[1];
  return code;
}
function comboLabel(c) { if (!c) return "Not set"; var p = c.split("+"), k = p.pop(); return p.concat([keyName(k)]).join(" + "); }
function mods(e) { var p = []; if (e.ctrlKey) p.push("Ctrl"); if (e.altKey) p.push("Alt"); if (e.shiftKey) p.push("Shift"); if (e.metaKey) p.push("Meta"); return p; }
function comboOf(e, key) { return mods(e).concat([key]).join("+"); }
function mouseKey(e) { return e.button === 1 ? "Mouse3" : e.button === 3 ? "Mouse4" : e.button === 4 ? "Mouse5" : null; }
function bindParts(c) { var p = (c || "").split("+"); return { key: p.pop(), mods: p }; }
function actionFor(combo) {
  for (var i = 0; i < ACTIONS.length; i++) if (ACTIONS[i][0] !== "ptt" && S.keybinds[ACTIONS[i][0]] === combo) return ACTIONS[i][0];
  return null;
}
function pttMatches(e, key) {   // PTT: the key itself, with the bind's modifiers held (extra modifiers are fine while talking)
  var b = bindParts(S.keybinds.ptt); if (!b.key || b.key !== key) return false;
  return b.mods.every(function (m) { return (m === "Ctrl" && e.ctrlKey) || (m === "Alt" && e.altKey) || (m === "Shift" && e.shiftKey) || (m === "Meta" && e.metaKey); });
}
function conflicts() {
  var by = {}, out = {};
  ACTIONS.forEach(function (a) { var c = S.keybinds[a[0]]; if (c) (by[c] = by[c] || []).push(a[0]); });
  Object.keys(by).forEach(function (c) { if (by[c].length > 1) by[c].forEach(function (id) { out[id] = by[c].filter(function (x) { return x !== id; }); }); });
  return out;
}
function actionLabel(id) { var a = ACTIONS.filter(function (x) { return x[0] === id; })[0]; return a ? a[1] : id; }
function isTyping(e) { var t = e.target; return t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable); }

var capturing = null, capMod = null;   // keybind being recorded in Settings
function finishCapture(combo) {
  var id = capturing; capturing = null; capMod = null;
  if (combo && RESERVED[combo]) { toast("The browser keeps " + comboLabel(combo) + " for itself. Pick another."); renderSettings(); return; }
  if (combo) setS("keybinds." + id, combo); else renderSettings();
}
document.addEventListener("keydown", function (e) {
  if (!capturing) return;
  e.preventDefault(); e.stopPropagation();
  if (e.code === "Escape" && !e.ctrlKey && !e.altKey && !e.shiftKey) { finishCapture(null); return; }
  if (MOD_CODES[e.code]) { capMod = e.code; return; }
  capMod = null; finishCapture(comboOf(e, e.code));
}, true);
document.addEventListener("keyup", function (e) {
  if (!capturing) return;
  e.preventDefault(); e.stopPropagation();
  if (capMod && e.code === capMod) finishCapture(capMod);   // a modifier on its own (e.g. Left Alt for push to talk)
}, true);

function runAction(id) {
  if (id === "mute") toggleMute();
  else if (id === "deafen") toggleDeaf();
  else if (id === "share") { if (inVoice) share(); }
  else if (id === "joinVoice") joinVoice();
  else if (id === "leave") leaveVoice(false);
  else if (id === "fullscreen") { if (watchingId) fullscreen(); }
  else if (id === "stats") setS("adv.statsOverlay", !S.adv.statsOverlay);
  else if (id === "settings") { if ($("setScrim").hidden) openSettings(); else closeSettings(); }
  else if (id === "focusInput") { closeSettings(); $("input").focus(); }
  else if (id === "upload") $("fileIn").click();
  else if (id === "chPrev" || id === "chNext") { var i = channelList.indexOf(cur) + (id === "chNext" ? 1 : -1); switchCh(channelList[(i + channelList.length) % channelList.length]); }
  else if (id === "unreadNext") {
    var start = channelList.indexOf(cur);
    for (var k = 1; k <= channelList.length; k++) { var c = channelList[(start + k) % channelList.length]; if (unread[c]) { switchCh(c); return; } }
    toast("No unread channels");
  }
  else if (id === "markRead") { Object.keys(unread).forEach(function (k) { unread[k] = false; }); renderRail(); toast("All channels marked read"); }
  else if (id === "carve") { if (WALL_UI) $("carveTg").click(); }
  else if (/^ch\d$/.test(id)) { var n = +id.slice(2) - 1; if (channelList[n]) switchCh(channelList[n]); }
}
document.addEventListener("keydown", function (e) {
  if (capturing || $("app").hidden) return;
  if (S.inputMode === "ptt" && pttMatches(e, e.code)) { if (!isTyping(e)) e.preventDefault(); if (!e.repeat) pttDown(); return; }
  if (e.repeat || MOD_CODES[e.code]) return;
  var id = actionFor(comboOf(e, e.code));
  if (!id) return;
  if (isTyping(e) && !(e.ctrlKey || e.altKey || e.metaKey)) return;   // plain keys type text in boxes
  e.preventDefault(); runAction(id);
});
document.addEventListener("keyup", function (e) {
  if (capturing) return;
  var b = bindParts(S.keybinds.ptt);
  if (b.key && e.code === b.key) pttUp();
});
window.addEventListener("mousedown", function (e) {
  var k = mouseKey(e); if (!k) return;
  if (capturing) { e.preventDefault(); finishCapture(comboOf(e, k)); return; }
  if (S.inputMode === "ptt" && pttMatches(e, k)) { e.preventDefault(); pttDown(); return; }
  var id = actionFor(comboOf(e, k)); if (id) { e.preventDefault(); runAction(id); }
}, true);
window.addEventListener("mouseup", function (e) {
  var k = mouseKey(e); if (!k) return;
  var b = bindParts(S.keybinds.ptt), bound = b.key === k || actionFor(comboOf(e, k));
  if (bound) e.preventDefault();   // side buttons would otherwise go "back" in the window
  if (b.key === k) pttUp();
}, true);
window.addEventListener("auxclick", function (e) { if (mouseKey(e)) e.preventDefault(); }, true);
window.addEventListener("blur", function () { if (pttActive) pttUp(); });

var pttActive = false, pttTimer = null;
function pttDown() { clearTimeout(pttTimer); if (!pttActive) { pttActive = true; if (inVoice) sfx("pttPress"); } }
function pttUp() {
  if (!pttActive) return;
  clearTimeout(pttTimer);
  pttTimer = setTimeout(function () { pttActive = false; if (inVoice) sfx("pttRelease"); }, S.pttRelease);
}

function renderShortcuts() {
  var rows = [["mute", "mute"], ["deafen", "deafen"], ["share", "share"], ["settings", "settings"]];
  if (S.inputMode === "ptt") rows.unshift(["ptt", "talk"]);
  var h = "";
  rows.forEach(function (r) { if (S.keybinds[r[0]]) h += "<dt>" + r[1] + "</dt><dd>" + esc(comboLabel(S.keybinds[r[0]])) + "</dd>"; });
  h += "<dt>fullscreen</dt><dd>double-click</dd>";
  $("shortcutsKv").innerHTML = h;
}

/* ================================================================ SOUNDS
   Default pack "recorded": short CC0 recordings (switches, relays, radio squelch) in kit/sfx/*.webm, about
   60 KB in all. Nothing loads at startup: the first sound fetches and decodes the pack once, then the decoded
   buffers are reused. The classic packs ("clean", "hotlunch") are synthesized in code; they also stand in
   for any recorded file that can't be fetched or decoded. Credits: kit/sfx/CREDITS.md. */
/* SFX:BEGIN  Pure rules for the sound packs (no DOM; tests/test_sfx.py runs this block in node). */
var SfxRules = (function () {
  var RECORDED = "recorded", FALLBACK = "clean", VER = 1;
  var CLASSIC = { clean: 1, hotlunch: 1 };
  // What plays for one event: "file" (a recording), "synth" (a classic pack, or the stand-in), or "" (nothing).
  // o = { pack, known, on, force, failed }
  function route(o) {
    if (!o.known || o.pack === "off") return "";
    if (!o.force && !o.on) return "";
    if (o.pack === RECORDED) return o.failed ? "synth" : "file";
    return CLASSIC[o.pack] ? "synth" : "";
  }
  function synthPack(pack) { return CLASSIC[pack] ? pack : FALLBACK; }
  function gain(volume, master) { return Math.max(0, Math.min(1, (+volume || 0) * (+master || 0))); }
  function url(ev) { return "/kit/sfx/" + ev + ".webm?v=" + VER; }
  // Settings saved before the recorded pack existed: the old default ("clean") moves to it, once.
  // A pack picked after that (classic included) stays picked.
  function migrate(s) {
    if (s && s.sounds && typeof s.sounds === "object" && !s.sounds.rec) {
      if (s.sounds.pack === "clean" || s.sounds.pack === undefined) s.sounds.pack = RECORDED;
      s.sounds.rec = 1;
    }
    return s;
  }
  return { route: route, synthPack: synthPack, gain: gain, url: url, migrate: migrate, RECORDED: RECORDED };
})();
/* SFX:END */
var sfxCtx = null, noiseBuf = null;
var sfxBufs = {}, sfxProm = {}, sfxFailed = {}, sfxPlayed = [], SFX_KNOWN = {};
SFX_EVENTS.forEach(function (e) { SFX_KNOWN[e[0]] = true; });
function sfxContext() {
  if (!sfxCtx) { sfxCtx = new AudioContext(); applySfxSink(); }
  if (sfxCtx.state === "suspended") sfxCtx.resume().catch(function () {});
  return sfxCtx;
}
function applySfxSink() {
  if (sfxCtx && sfxCtx.setSinkId) sfxCtx.setSinkId(S.outputDevice || "").catch(function () {});
}
function envelope(g, t, a, d, peak) {
  g.gain.setValueAtTime(0.0001, t);
  g.gain.exponentialRampToValueAtTime(peak, t + a);
  g.gain.exponentialRampToValueAtTime(0.0001, t + a + d);
}
function synthTone(ctx, out, t, f, dur, o) {
  o = o || {};
  var osc = ctx.createOscillator(), g = ctx.createGain(), a = o.a || 0.006;
  osc.type = o.type || "sine";
  osc.frequency.setValueAtTime(f, t);
  if (o.to) osc.frequency.exponentialRampToValueAtTime(o.to, t + (o.glide || dur));
  if (o.vib) {
    var lfo = ctx.createOscillator(), lg = ctx.createGain();
    lfo.frequency.value = o.vib; lg.gain.value = o.depth || f * 0.03; lfo.connect(lg); lg.connect(osc.frequency);
    lfo.start(t); lfo.stop(t + a + dur + 0.05);
  }
  envelope(g, t, a, dur, o.gain || 0.25);
  osc.connect(g); g.connect(out); osc.start(t); osc.stop(t + a + dur + 0.05);
}
function synthNoise(ctx, out, t, dur, o) {
  o = o || {};
  if (!noiseBuf || noiseBuf.sampleRate !== ctx.sampleRate) {
    noiseBuf = ctx.createBuffer(1, Math.floor(ctx.sampleRate * 0.5), ctx.sampleRate);
    var d = noiseBuf.getChannelData(0); for (var i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
  }
  var src = ctx.createBufferSource(), f = ctx.createBiquadFilter(), g = ctx.createGain(), a = o.a || 0.002;
  src.buffer = noiseBuf;
  f.type = o.filter || "bandpass"; f.frequency.setValueAtTime(o.f || 2000, t);
  if (o.fTo) f.frequency.exponentialRampToValueAtTime(o.fTo, t + a + dur);
  f.Q.value = o.q || 1;
  envelope(g, t, a, dur, o.gain || 0.25);
  src.connect(f); f.connect(g); g.connect(out); src.start(t); src.stop(t + a + dur + 0.05);
}
var PACKS = {
  clean: {   // soft chimes: two notes up = on / in, two notes down = off / out
    join: function (p) { p.t(0, 523.25, 0.08); p.t(0.08, 783.99, 0.13); },
    leave: function (p) { p.t(0, 783.99, 0.08); p.t(0.08, 523.25, 0.13); },
    peerJoin: function (p) { p.t(0, 659.25, 0.07, { type: "triangle", gain: 0.2 }); p.t(0.07, 880, 0.11, { type: "triangle", gain: 0.2 }); },
    peerLeave: function (p) { p.t(0, 880, 0.07, { type: "triangle", gain: 0.2 }); p.t(0.07, 659.25, 0.11, { type: "triangle", gain: 0.2 }); },
    mute: function (p) { p.t(0, 698.46, 0.05, { gain: 0.18 }); p.t(0.06, 466.16, 0.09, { gain: 0.18 }); },
    unmute: function (p) { p.t(0, 466.16, 0.05, { gain: 0.18 }); p.t(0.06, 698.46, 0.09, { gain: 0.18 }); },
    deafen: function (p) { p.t(0, 587.33, 0.05, { gain: 0.18 }); p.t(0.06, 440, 0.05, { gain: 0.18 }); p.t(0.12, 293.66, 0.1, { gain: 0.18 }); },
    undeafen: function (p) { p.t(0, 293.66, 0.05, { gain: 0.18 }); p.t(0.06, 440, 0.05, { gain: 0.18 }); p.t(0.12, 587.33, 0.1, { gain: 0.18 }); },
    message: function (p) { p.t(0, 1046.5, 0.12, { gain: 0.14 }); p.t(0, 1568, 0.07, { gain: 0.04 }); },
    mention: function (p) { p.t(0, 880, 0.06, { gain: 0.2 }); p.t(0.08, 1174.66, 0.13, { gain: 0.2 }); },
    shareStart: function (p) { [523.25, 659.25, 783.99].forEach(function (f, i) { p.t(i * 0.06, f, 0.09, { type: "triangle", gain: 0.18 }); }); },
    shareStop: function (p) { [783.99, 659.25, 523.25].forEach(function (f, i) { p.t(i * 0.06, f, 0.09, { type: "triangle", gain: 0.18 }); }); },
    streamStart: function (p) { p.t(0, 659.25, 0.07, { type: "triangle", gain: 0.2 }); p.t(0.08, 987.77, 0.13, { type: "triangle", gain: 0.2 }); },
    disconnected: function (p) { p.t(0, 392, 0.09, { type: "triangle", gain: 0.22 }); p.t(0.1, 311.13, 0.14, { type: "triangle", gain: 0.22 }); },
    reconnected: function (p) { p.t(0, 392, 0.07, { type: "triangle", gain: 0.22 }); p.t(0.08, 587.33, 0.13, { type: "triangle", gain: 0.22 }); },
    pttPress: function (p) { p.t(0, 1318.5, 0.03, { gain: 0.08 }); },
    pttRelease: function (p) { p.t(0, 987.77, 0.03, { gain: 0.07 }); }
  },
  hotlunch: {   // on theme, still soft: stall latch, squeaky hinge, drip, hand dryer
    join: function (p) { latch(p, 0, false); latch(p, 0.08, true); },
    leave: function (p) { latch(p, 0, true); latch(p, 0.08, false); },
    peerJoin: function (p) { p.t(0, 820, 0.18, { type: "triangle", to: 1250, vib: 26, depth: 28, gain: 0.07, a: 0.03 }); latch(p, 0.17, false); },
    peerLeave: function (p) { p.t(0, 1250, 0.18, { type: "triangle", to: 820, vib: 26, depth: 28, gain: 0.07, a: 0.03 }); latch(p, 0.17, false); },
    mute: function (p) { p.n(0, 0.012, { f: 1800, q: 3, gain: 0.28 }); p.t(0, 300, 0.05, { to: 190, gain: 0.14 }); },
    unmute: function (p) { p.n(0, 0.012, { f: 3000, q: 3, gain: 0.28 }); p.t(0, 190, 0.05, { to: 300, gain: 0.14 }); },
    deafen: function (p) { p.n(0, 0.11, { filter: "bandpass", f: 1400, fTo: 700, q: 0.8, gain: 0.1, a: 0.02 }); latch(p, 0.12, false); },
    undeafen: function (p) { p.n(0, 0.11, { filter: "bandpass", f: 700, fTo: 1400, q: 0.8, gain: 0.1, a: 0.02 }); latch(p, 0.12, true); },
    message: function (p) { drip(p, 0, 1); },
    mention: function (p) { drip(p, 0, 1); drip(p, 0.11, 1.3); },
    shareStart: function (p) { p.n(0, 0.2, { filter: "lowpass", f: 300, fTo: 1400, q: 0.7, gain: 0.16, a: 0.04 }); },
    shareStop: function (p) { p.n(0, 0.2, { filter: "lowpass", f: 1400, fTo: 260, q: 0.7, gain: 0.16, a: 0.03 }); },
    streamStart: function (p) { p.n(0, 0.14, { filter: "lowpass", f: 400, fTo: 1300, q: 0.7, gain: 0.13, a: 0.03 }); drip(p, 0.13, 1.2); },
    disconnected: function (p) { p.n(0, 0.2, { filter: "lowpass", f: 700, fTo: 160, gain: 0.16, a: 0.02 }); p.t(0, 180, 0.18, { type: "triangle", to: 95, gain: 0.1 }); },
    reconnected: function (p) { latch(p, 0, true); drip(p, 0.07, 1.1); },
    pttPress: function (p) { p.n(0, 0.008, { f: 4200, q: 2, gain: 0.14 }); },
    pttRelease: function (p) { p.n(0, 0.008, { f: 3000, q: 2, gain: 0.12 }); }
  }
};
function latch(p, dt, high) { p.n(dt, 0.016, { f: high ? 3800 : 2400, q: 2.2, gain: 0.3 }); p.t(dt, high ? 190 : 130, 0.05, { to: high ? 140 : 85, gain: 0.2 }); }
function drip(p, dt, k) { p.t(dt, 650 * k, 0.09, { to: 1500 * k, glide: 0.045, gain: 0.16, a: 0.004 }); }
function sfxOut(ctx) {
  var out = ctx.createGain();
  out.gain.value = SfxRules.gain(S.sounds.volume, S.master); out.connect(ctx.destination);
  return out;
}
function sfxNote(ev, how) { sfxPlayed.push(ev + ":" + how); if (sfxPlayed.length > 40) sfxPlayed.shift(); }
function sfxSynth(ctx, ev, name) {
  var pack = PACKS[name]; if (!pack || !pack[ev]) return;
  var out = sfxOut(ctx), t0 = ctx.currentTime + 0.01;
  pack[ev]({ t: function (dt, f, d, o) { synthTone(ctx, out, t0 + dt, f, d, o); }, n: function (dt, d, o) { synthNoise(ctx, out, t0 + dt, d, o); } });
  setTimeout(function () { out.disconnect(); }, 1500);
  sfxNote(ev, "synth:" + name);
}
function sfxPlayBuf(ctx, ev) {
  var out = sfxOut(ctx), src = ctx.createBufferSource();
  src.buffer = sfxBufs[ev]; src.connect(out);
  src.onended = function () { src.disconnect(); out.disconnect(); };
  src.start(ctx.currentTime + 0.005);
  sfxNote(ev, "file");
}
function sfxLoadPack(ctx) {   // once: fetch + decode every recording (small), keep the buffers
  if (sfxProm.join) return;
  SFX_EVENTS.forEach(function (e) {
    var ev = e[0];
    sfxProm[ev] = fetch(SfxRules.url(ev)).then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.arrayBuffer(); })
      .then(function (b) { return ctx.decodeAudioData(b); })
      .then(function (buf) { sfxBufs[ev] = buf; },
            function (er) { sfxFailed[ev] = true; dbg("sound " + ev + ": recording unavailable, playing the classic one (" + ((er && er.message) || er) + ")"); });
  });
}
function sfx(ev, force) {
  var s = S.sounds;
  var how = SfxRules.route({ pack: s.pack, known: !!SFX_KNOWN[ev], on: !!s.events[ev], force: !!force, failed: !!sfxFailed[ev] });
  if (!how) return;
  try {
    var ctx = sfxContext();
    if (how === "synth") return sfxSynth(ctx, ev, SfxRules.synthPack(s.pack));
    if (sfxBufs[ev]) return sfxPlayBuf(ctx, ev);
    sfxLoadPack(ctx);
    var asked = Date.now();
    sfxProm[ev].then(function () {
      if (Date.now() - asked > 1000) return;   // too late to still mean something
      if (sfxBufs[ev]) sfxPlayBuf(ctx, ev); else sfxSynth(ctx, ev, SfxRules.synthPack(s.pack));
    });
  } catch (e) { dbg("sound failed: " + e.message); }
}
window.__disnutsSfx = { play: function (ev) { sfx(ev); }, played: sfxPlayed, failed: sfxFailed, loaded: function () { return Object.keys(sfxBufs).length; },
                        gain: function () { return SfxRules.gain(S.sounds.volume, S.master); } };

/* ================================================================ BACKGROUND MODE
   Disnuts runs next to games. While the game has focus (or Disnuts is minimised) the app keeps only
   voice and notifications going: no CSS/JS animation, no sub-second UI timers, no layout work, and
   streams are paused unless pinned. Only focus and visibility decide this, never other processes.
   RULE (crash safety): nothing heavy ever starts on load, focus or restore. Coming back to the window only
   redraws what changed. Any future 3D scene / WebGL / big canvas must start from an explicit click, stop
   in the background, and handle "webglcontextlost". tests/test_lean.py fails if app.js gets WebGL or a
   self-starting animation loop. */
var bgNow = Lean.isBackground(document.hidden, document.hasFocus());
document.documentElement.classList.toggle("bg", bgNow);
var fgTimers = [];   // UI-only timers: they simply stop in the background
function fgEvery(ms, fn) { var t = { fn: fn, ms: ms, id: 0 }; fgTimers.push(t); if (!bgNow) t.id = setInterval(fn, ms); return t; }
function onBackgroundChange() {
  var bg = Lean.isBackground(document.hidden, document.hasFocus());
  if (bg === bgNow) return;
  bgNow = bg;
  document.documentElement.classList.toggle("bg", bg);
  fgTimers.forEach(function (t) { clearInterval(t.id); t.id = 0; if (!bg) t.id = setInterval(t.fn, t.ms); });
  dbg(bg ? "in the background: animations, UI timers and unpinned streams paused" : "back in front");
  onBgVoice(bg);
  if (!bg) wall.kick();
}
document.addEventListener("visibilitychange", onBackgroundChange);
window.addEventListener("focus", onBackgroundChange);
window.addEventListener("blur", onBackgroundChange);

/* ================================================================ VOICE + SCREEN SHARE
   WebRTC mesh straight between browsers over the private network, signaling via /hangout/ws.
   What we send is always the same track: the output of a small Web Audio graph
   (mic -> gate -> destination). A mic that arrives late, a device switch or push-to-talk only
   change the graph, never the call, so a late permission grant is used instead of thrown away. */
var QUALITY = {   // the share step and Settings > Screen share pick one of these; the pick is remembered in S.adv
  "720p30":  { res: "720",  fps: 30, bitrate: 4000, name: "720p 30", note: "Lighter on the connection" },
  "1080p30": { res: "1080", fps: 30, bitrate: 8000, name: "1080p 30", note: "Sharp, for most things" },
  "1080p60": { res: "1080", fps: 60, bitrate: 12000, name: "1080p 60", note: "Smooth motion, more bandwidth" },
  // Game share: 1080p30, "motion" hint (keeps the frame rate, drops sharpness first), a lower ceiling the
  // connection adapts under, encoded on the graphics card (H.264) when it can.
  "game":    { res: "1080", fps: 30, bitrate: 6000, hint: "motion", name: "Game share", note: "Keeps the frame rate, uses the graphics card" }
};
var RES = { "720": [1280, 720], "1080": [1920, 1080], "1440": [2560, 1440], "native": null };
var inVoice = false, vws = null, vsession = null, myId = null, voiceState = "idle";
var audioCtx = null, sendDest = null, sendStream = null, gateGain = null, micAn = null, micSrc = null, rawMic = null;
var micState = "idle", micErr = "", micReq = 0, micAskT = null, micAttachedAt = 0, gateEverOpened = false, quietPeak = 0, quietHint = false;
var micOn = true, deaf = false, screenStream = null, gateTimer = null, gateOpen = false, lastLoud = 0, lastLevel = 0;
var peers = new Map(), watchingId = null, voiceStart = 0, clockTimer = null;
var vRetry = 0, vRetryTimer = null, vLastMsg = 0;
var screenVideo = document.createElement("video");
screenVideo.autoplay = true; screenVideo.playsInline = true; screenVideo.muted = true;
// Streams: shown small (5 fps preview) until opened; opened = full quality; pinned = keeps playing in the background.
var streamOpen = {}, streamPinned = {}, streamClosed = {}, videoRetry = 0, videoRetryT = null, hwH264 = null;
// A decoder or GPU hiccup must never take the app down: keep a still of the last frame, retry quietly.
screenVideo.addEventListener("error", function () {
  dbg("stream video error: " + (screenVideo.error ? screenVideo.error.message || screenVideo.error.code : "?") + "; retrying");
  keepStill(); screenVideo.srcObject = null;
  clearTimeout(videoRetryT);
  videoRetryT = setTimeout(function () { renderTiles(); }, Math.min(15000, 1000 * Math.pow(2, videoRetry++)));
});
screenVideo.addEventListener("playing", function () { videoRetry = 0; var t = $("screenTile"); if (t) t.classList.remove("still"); });
function keepStill() {   // one small frame (320 px wide) as the tile's background while video is paused or retrying
  var t = $("screenTile"); if (!t || !screenVideo.videoWidth) return;
  try {
    var c = document.createElement("canvas"); c.width = 320; c.height = Math.round(320 * screenVideo.videoHeight / screenVideo.videoWidth);
    c.getContext("2d").drawImage(screenVideo, 0, 0, c.width, c.height);
    t.style.backgroundImage = "url(" + c.toDataURL("image/jpeg", 0.6) + ")"; t.classList.add("still");
    lastStill = t.style.backgroundImage;
  } catch (_) {}
}
var lastStill = "";
if (navigator.mediaCapabilities && navigator.mediaCapabilities.encodingInfo) {   // does the graphics card encode H.264 here?
  navigator.mediaCapabilities.encodingInfo({ type: "webrtc", video: { contentType: "video/H264", width: 1920, height: 1080, framerate: 30, bitrate: 6000000 } })
    .then(function (r) { hwH264 = !!(r.supported && r.powerEfficient); }, function () { hwH264 = false; });
}
function onBgVoice(bg) {
  peers.forEach(function (rec) { rec.analysers.forEach(function (a) { try { if (bg) a.src.disconnect(); else a.src.connect(a.an); } catch (_) {} }); });
  if (bg && !streamKeepsPlaying()) keepStill();
  if (inVoice) renderTiles();
}
function streamKeepsPlaying() { return S.perf.keepPlaying || !!streamPinned[watchingId]; }

var vbuf = new Uint8Array(512);
function level(an) { an.getByteTimeDomainData(vbuf); var s = 0; for (var i = 0; i < vbuf.length; i++) { var x = (vbuf[i] - 128) / 128; s += x * x; } return Math.sqrt(s / vbuf.length); }
function wsBase() { return (location.protocol === "https:" ? "wss:" : "ws:") + "//" + location.host; }
function stopTracks(st) { if (st) st.getTracks().forEach(function (t) { t.stop(); }); }
function nameKey(n) { return String(n || "").toLowerCase(); }

function buildSendGraph() {
  if (sendDest) return;
  sendDest = audioCtx.createMediaStreamDestination();
  gateGain = audioCtx.createGain(); gateGain.gain.value = 0; gateGain.connect(sendDest);
  micAn = audioCtx.createAnalyser(); micAn.fftSize = 512;
  sendStream = sendDest.stream;
}
function startGate() { if (!gateTimer) gateTimer = setInterval(gateTick, 20); }
function stopGate() { clearInterval(gateTimer); gateTimer = null; lastLevel = 0; }
function gateTick() {   // all local: nothing measured is sent or saved
  // Muted, deafened or no mic: no audio analysis at all. Push to talk in the background (the key only
  // works in this window): nothing to measure either, the gate just stays shut.
  var now = performance.now(), live = inVoice && micSrc && micOn && !deaf, want = false;
  var lvl = live && (S.inputMode === "vad" || !bgNow) ? level(micAn) : 0;
  lastLevel = lvl;
  if (ov.feed && now >= ov.next) ovPump(now);
  if (live) {
    if (S.inputMode === "ptt") want = pttActive;
    else { if (lvl > S.vadLevel) lastLoud = now; want = S.vadLevel <= 0 || now - lastLoud < S.adv.vadHold; }
  }
  if (want !== gateOpen) {
    gateOpen = want;
    gateGain.gain.setTargetAtTime(want ? 1 : 0, audioCtx.currentTime, want ? 0.005 : Math.max(0.005, S.adv.vadRelease / 3000));
  }
  if (want) gateEverOpened = true;
  // A quiet mic under the sensitivity line looks like "my mic doesn't work". Say so instead.
  var q = false;
  if (inVoice && micSrc && S.inputMode === "vad" && micOn && !deaf && !gateEverOpened) {
    if (lvl > quietPeak) quietPeak = lvl;
    q = now - micAttachedAt > 12000 && quietPeak > 0.004 && quietPeak < S.vadLevel;
  }
  if (q !== quietHint) { quietHint = q; renderMicWarn(); }
}

function joinVoice() {
  if (inVoice) return;
  var rooms = voiceRooms();
  if (rooms.length && rooms.indexOf(vroom) < 0) vroom = rooms[0];
  if (CHS.length && !rooms.length) { toast("This server has no voice channels yet"); return; }
  if (!window.isSecureContext || !navigator.mediaDevices) { toast("Voice needs HTTPS: open Disnuts at its https:// address"); return; }
  inVoice = true; micOn = true; vRetry = 0;
  audioCtx = audioCtx || new AudioContext();
  audioCtx.resume().catch(function () {});
  buildSendGraph(); startGate();
  $("dock").hidden = false; $("stage").classList.add("show");
  setVoiceState("connecting");
  renderRail(); renderTiles(); syncCtrls();
  acquireMic();
  openVoiceSocket();
  setTimeout(checkAudioUnlocked, 1200);
}
function openVoiceSocket() {
  clearTimeout(vRetryTimer);
  if (!inVoice) return;
  api("POST", "/api/hangout/session").then(function (j) {
    if (!inVoice) return;
    vsession = j.session;
    var ws = vws = new WebSocket(wsBase() + "/hangout/ws?s=" + encodeURIComponent(vsession) + "&room=" + encodeURIComponent(vroom));
    ws.onopen = function () { vLastMsg = Date.now(); };
    ws.onmessage = function (ev) { if (ws !== vws) return; vLastMsg = Date.now(); var m; try { m = JSON.parse(ev.data); } catch (_) { return; } onVoice(m); };
    ws.onclose = function () { if (ws !== vws) return; vws = null; if (inVoice) voiceLost("voice connection closed"); };
  }).catch(function (e) {
    if (!inVoice) return;
    if (e.status === 401) { leaveVoice(true); return; }
    voiceLost(e.message);
  });
}
function voiceLost(why) {   // keep the mic and the call UI; drop peers; try again with backoff
  dbg("voice: " + why);
  var was = voiceState;
  Array.from(peers.keys()).forEach(dropPeer); myId = null;
  setVoiceState("reconnecting");
  if (was === "connected") sfx("disconnected");
  var d = Math.min(15000, 1000 * Math.pow(2, vRetry++)) * (0.75 + Math.random() * 0.5);
  vRetryTimer = setTimeout(openVoiceSocket, d);
  renderTiles(); updateReadout();
}
var voiceTick = Date.now();
setInterval(function () {   // voice heartbeat: a silent network drop doesn't always close the socket
  var now = Date.now(), onTime = now - voiceTick < 16000; voiceTick = now;   // same slowed-timer guard as chat
  if (!vws || vws.readyState !== 1) return;
  if (onTime && now - vLastMsg > 25000) { var s = vws; vws = null; try { s.close(); } catch (_) {} voiceLost("no answer from the server"); return; }
  vsend({ type: "ping" });
}, 8000);

function leaveVoice(quiet) {
  if (!inVoice) return;
  inVoice = false;
  clearTimeout(vRetryTimer); clearTimeout(micAskT);
  var s = vws; vws = null; if (s && s.readyState <= 1) s.close();
  stopShare(true); closeShareStep();
  Array.from(peers.keys()).forEach(dropPeer);
  stopMic(); micReq++; stopGate();
  ovSend(); ov.seen.clear();
  if (gateGain) { gateGain.gain.value = 0; gateOpen = false; }
  clearInterval(clockTimer); clockTimer = null; voiceStart = 0;
  myId = null; watchingId = null; pttActive = false; quietHint = false; streamOpen = {}; streamPinned = {}; streamClosed = {};
  screenVideo.srcObject = null;
  micState = "idle"; setVoiceState("idle");
  $("dock").hidden = true; $("stage").classList.remove("show"); $("vTimer").textContent = "00:00";
  renderRail(); syncCtrls(); updateReadout(); renderMicWarn();
  if (!quiet) { toast("Left " + vname(vroom)); sfx("leave"); }
}
function updateVoiceLabels() { var t = document.querySelector("#stage .bar .t"); if (t) t.textContent = vname(vroom); }
function setVoiceState(st) {
  voiceState = st;
  $("dockT").textContent = st === "connected" ? "Voice connected" : st === "reconnecting" ? "Reconnecting voice…" : "Connecting…";
  $("dock").classList.toggle("recon", st === "reconnecting");
  $("meState").textContent = st === "idle" ? "online" : st === "connected" ? "in " + vname(vroom) : st === "reconnecting" ? "reconnecting" : "joining " + vname(vroom);
  updateVoiceLabels();
}

/* ---------------------------------------------------------------- microphone */
function micConstraints(withDevice) {
  var a = { echoCancellation: S.echoCancellation, noiseSuppression: S.noiseSuppression, autoGainControl: S.autoGainControl };
  if (S.adv.stereo) a.channelCount = 2;
  if (withDevice && S.inputDevice) a.deviceId = { exact: S.inputDevice };
  return { audio: a, video: false };
}
function getMic() {
  return navigator.mediaDevices.getUserMedia(micConstraints(true)).catch(function (e) {
    if (S.inputDevice && (e.name === "OverconstrainedError" || e.name === "NotFoundError")) {
      dbg("the chosen mic is missing; using the default one");
      return navigator.mediaDevices.getUserMedia(micConstraints(false));
    }
    throw e;
  });
}
function permState() {
  if (!navigator.permissions || !navigator.permissions.query) return Promise.resolve("unknown");
  return navigator.permissions.query({ name: "microphone" }).then(function (r) { return r.state; }, function () { return "unknown"; });
}
function acquireMic() {
  if (!inVoice) return;
  var my = ++micReq, t0 = Date.now();
  setMic("asking");
  getMic().then(function (raw) {
    if (my !== micReq || !inVoice) { stopTracks(raw); return; }   // a newer request, or we left: never "discard" a live call's mic
    attachMic(raw); setMic("ok");
    var t = raw.getAudioTracks()[0]; dbg("mic ok: " + (t ? t.label : "?"));
    refreshDevices();
  }).catch(function (e) {
    if (my !== micReq || !inVoice) return;
    var ms = Date.now() - t0;
    dbg("mic failed: " + e.name + " " + e.message + " (" + ms + " ms)");
    if (e.name === "NotAllowedError" || e.name === "SecurityError") {
      permState().then(function (st) {
        if (my !== micReq) return;
        // "denied", or refused instantly without a prompt (blocked or "dismissed too often") = blocked
        setMic(st === "denied" || (ms < 400 && st !== "prompt") ? "blocked" : "dismissed", e.message);
      });
    } else if (e.name === "NotFoundError" || e.name === "OverconstrainedError") setMic("nodevice");
    else if (e.name === "NotReadableError" || e.name === "AbortError") setMic("busy", e.message);
    else setMic("error", e.name + ": " + e.message);
  });
}
function attachMic(raw) {
  stopMic();
  rawMic = raw;
  micSrc = audioCtx.createMediaStreamSource(raw);
  micSrc.connect(micAn); micSrc.connect(gateGain);
  micAttachedAt = performance.now(); gateEverOpened = false; quietPeak = 0;
  syncMicEnabled();
  raw.getAudioTracks().forEach(function (t) {
    t.addEventListener("ended", function () {
      if (rawMic !== raw || !inVoice) return;
      dbg("mic track ended (unplugged or turned off)");
      stopMic(); setMic("nodevice", "Your microphone was unplugged or switched off.");
    });
  });
}
function syncMicEnabled() {   // muted or deafened: the mic track is switched off, so nothing is processed or sent
  if (rawMic) rawMic.getAudioTracks().forEach(function (t) { t.enabled = micOn && !deaf; });
}
function stopMic() {
  if (micSrc) { try { micSrc.disconnect(); } catch (_) {} }
  stopTracks(rawMic); rawMic = micSrc = null;
}
function setMic(st, detail) {
  micState = st; micErr = detail || "";
  clearTimeout(micAskT);
  if (st === "asking") { micAskStarted = performance.now(); micAskT = setTimeout(renderMicWarn, 1500); }   // only nag if the prompt is still open after a moment
  sendState(); syncCtrls(); renderMicWarn(); renderTiles();
}
var MIC_TEXT = {
  asking: "Waiting for the microphone. Click Allow if the browser asks.",
  blocked: "NO MIC: Disnuts is blocked from your microphone.",
  dismissed: "NO MIC: the microphone prompt was closed.",
  nodevice: "NO MIC: no microphone found.",
  busy: "NO MIC: the microphone is busy or failed to start.",
  error: "NO MIC: the microphone failed."
};
var MIC_BTN = { asking: "Help", blocked: "Fix", dismissed: "Ask again", nodevice: "Retry", busy: "Retry", error: "Retry" };
function renderMicWarn() {
  var st = inVoice ? micState : "idle", w = $("micWarn");
  var show = inVoice && (MIC_TEXT[st] && (st !== "asking" || micStillAsking()) || (st === "ok" && quietHint));
  w.hidden = !show; $("micPill").hidden = !(inVoice && st !== "ok" && st !== "asking");
  if (!show) return;
  w.className = "micwarn" + (st === "ok" ? " soft" : st === "asking" ? " soft" : "");
  $("micWarnT").textContent = st === "ok" ? "Your mic is quieter than the voice sensitivity, so nobody hears you." : MIC_TEXT[st] + (micErr && st === "nodevice" ? " " + micErr : "");
  $("micWarnBtn").textContent = st === "ok" ? "Lower it" : MIC_BTN[st];
}
function micStillAsking() { return micState === "asking" && performance.now() - (micAskStarted || 0) > 1400; }
var micAskStarted = 0;
function micFix() {
  if (micState === "ok" && quietHint) { setS("vadLevel", Math.max(0.002, Math.round(quietPeak * 0.6 * 1000) / 1000)); quietHint = false; renderMicWarn(); toast("Voice sensitivity lowered"); return; }
  if (micState === "blocked" || micState === "asking") openMicHelp();
  else acquireMic();
}
$("micWarnBtn").addEventListener("click", micFix);
$("micPickBtn").addEventListener("click", function () { openSettings("voice"); });
$("micPill").addEventListener("click", openMicHelp);
if (navigator.permissions && navigator.permissions.query) {
  navigator.permissions.query({ name: "microphone" }).then(function (p) {
    p.onchange = function () {
      dbg("mic permission is now " + p.state);
      if (p.state === "granted" && inVoice && micState !== "ok") acquireMic();
      if (p.state === "denied" && inVoice && micState !== "ok") setMic("blocked");
    };
  }).catch(function () {});
}
if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) {
  navigator.mediaDevices.addEventListener("devicechange", function () {
    dbg("audio devices changed");
    refreshDevices();
    if (inVoice && (micState === "nodevice" || micState === "busy")) acquireMic();
  });
}

/* the exe's helper (127.0.0.1, random port + key) can restart the window with the mic permission reset */
function helperRef() { try { return sessionStorage.getItem("disnuts-lh") || localStorage.getItem("disnuts-lh"); } catch (_) { return null; } }
function resetMicPermission() {
  var ref = helperRef(), m = ref && /^(\d+)\.(.+)$/.exec(ref);
  if (!m) return;
  markRejoin();
  location.replace("http://127.0.0.1:" + m[1] + "/reset-mic?k=" + encodeURIComponent(m[2]));
}
function markRejoin() { if (inVoice) { try { localStorage.setItem("disnuts-rejoin", String(Date.now())); } catch (_) {} } }
function openMicHelp() {
  var st = micState, helper = !!helperRef(), h = "";
  if (st === "blocked") {
    h += "<p>The browser has <b>blocked</b> Disnuts from your microphone (the prompt was blocked, or closed too many times).</p>";
    if (helper) h += "<p style=\"margin-top:8px\">Click <b>Reset mic permission</b>: the Disnuts window closes and opens again, asks for the mic once more, and puts you back in voice. Click <b>Allow</b> this time.</p>";
    else h += "<ol class=\"steps\"><li>In a normal browser tab: click the icon left of the address, set <b>Microphone</b> to <b>Allow</b>, then reload.</li>" +
      "<li>In the Disnuts app window (no address bar): close it, delete the folder <code>%LOCALAPPDATA%\\Disnuts\\browser</code>, and open Disnuts again. Newer Disnuts apps have a one-click reset here.</li></ol>";
  } else if (st === "asking") {
    h += "<p>The browser is asking whether Disnuts may use your microphone. Look for the prompt near the top of the window and click <b>Allow</b>. You're already in voice and can hear everyone; your mic joins the moment you allow it.</p>";
    if (helper) h += "<p style=\"margin-top:8px\">No prompt anywhere? <b>Reset mic permission</b> reopens the window and asks again.</p>";
  } else {
    h += "<p>" + esc(MIC_TEXT[st] || "Microphone problem.") + "</p><ol class=\"steps\"><li>Check the mic is plugged in and picked in <b>Settings &gt; Voice &amp; Audio</b>.</li>" +
      "<li>Windows: Settings &gt; Privacy &amp; security &gt; Microphone: turn on <b>Microphone access</b> and <b>Let desktop apps access your microphone</b>.</li>" +
      "<li>Close other apps that may hold the mic, then click <b>Try again</b>.</li></ol>";
  }
  openDlg("MICROPHONE", h, '<button class="btn" id="micSet">Settings</button><span class="grow"></span>' +
    (helper && st !== "nodevice" && st !== "busy" ? '<button class="btn accent" id="micReset">Reset mic permission</button>' : "") +
    '<button class="btn" id="micRetry">Try again</button>');
  $("micRetry").onclick = function () { closeDlg(); if (!inVoice) joinVoice(); else acquireMic(); };
  $("micSet").onclick = function () { closeDlg(); openSettings("voice"); };
  if ($("micReset")) $("micReset").onclick = resetMicPermission;
}

/* audio playback can be held back by the browser until a click (e.g. after an automatic rejoin) */
function checkAudioUnlocked() { $("soundBar").hidden = !(inVoice && audioCtx && audioCtx.state === "suspended"); }
function unlockAudio() {
  if (audioCtx) audioCtx.resume().catch(function () {});
  if (sfxCtx) sfxCtx.resume().catch(function () {});
  peers.forEach(function (rec) { rec.audioEls.forEach(function (el) { el.play().catch(function () {}); }); });
  setTimeout(checkAudioUnlocked, 300);
}
$("soundOn").addEventListener("click", unlockAudio);
document.addEventListener("pointerdown", function () { if (!$("soundBar").hidden) unlockAudio(); }, true);

/* ---------------------------------------------------------------- signaling + peers */
function vsend(o) { if (vws && vws.readyState === 1) vws.send(JSON.stringify(o)); }
var sentViewers = 0;
function sendState() {
  sentViewers = screenStream ? viewerCount() : 0;
  vsend({ type: "state", mic: micOn && !deaf && micState === "ok", deaf: deaf, muted: !micOn || deaf, sharing: !!screenStream, screen_stream: screenStream ? screenStream.id : null, viewers: sentViewers });
}

function onVoice(msg) {
  if (msg.type === "welcome") {
    var again = voiceState === "reconnecting";
    myId = msg.id; vRetry = 0;
    if (msg.voice_max) VOICE_MAX = msg.voice_max;
    if (msg.share_max) SHARE_MAX = msg.share_max;
    setVoiceState("connected");
    if (!voiceStart) voiceStart = Date.now();
    if (!clockTimer) clockTimer = setInterval(function () { if (bgNow) return; $("vTimer").textContent = ("0" + fmtDur((Date.now() - voiceStart) / 1000)).slice(-5); }, 1000);
    sfx(again ? "reconnected" : "join");
    dbg("voice " + (again ? "reconnected" : "connected") + ", " + msg.peers.length + " here");
    sendState();
    msg.peers.forEach(function (p) { startPeer(getPeer(p.id, p)); });   // newcomer calls everyone already here
    renderTiles(); updateReadout();
  } else if (msg.type === "peer-joined") { getPeer(msg.peer.id, msg.peer); sfx("peerJoin"); dbg(msg.peer.name + " joined voice"); renderTiles(); }
  else if (msg.type === "peer-left") { if (peers.has(msg.id)) { sfx("peerLeave"); dbg(peers.get(msg.id).info.name + " left voice"); } dropPeer(msg.id); renderTiles(); }
  else if (msg.type === "state") {
    var rec = getPeer(msg.peer.id), was = !!rec.info.sharing;   // read before the new state is merged in
    Object.assign(rec.info, msg.peer);
    if (!was && rec.info.sharing) { sfx("streamStart"); delete streamClosed[rec.id]; delete streamOpen[rec.id]; }
    if (!rec.info.sharing) rec.shareFull = false;
    if (!rec.info.sharing && watchingId === rec.id) watchingId = null;
    renderTiles();
  } else if (msg.type === "signal") {
    var r = getPeer(msg.from); if (!r.pc) startPeer(r); onSignal(r, msg.data);
  } else if (msg.type === "error") {
    toast(msg.error); dbg("voice error: " + msg.error);
    if (/full|gone|deleted/.test(msg.error)) leaveVoice(true);
  }
}

function getPeer(id, info) {
  var rec = peers.get(id);
  if (!rec) {
    rec = { id: id, info: info || { id: id, name: "?" }, pc: null, polite: myId < id, makingOffer: false, ignoreOffer: false,
            streams: new Map(), audioEls: new Map(), analysers: new Map(), screenSenders: [], stats: null, prevStats: null,
            screenSlot: false, wantAt: 0, toldFull: false, shareFull: false };
    peers.set(id, rec);
  } else if (info) Object.assign(rec.info, info);
  return rec;
}
function rtcConfig() { return { iceServers: [], bundlePolicy: "max-bundle" }; }   // no STUN/TURN: no third parties
function candidateAllowed(c) {
  if (S.adv.iceFilter !== "vpn" || !c || !c.candidate) return true;
  var host = location.hostname, addr = c.address || (c.candidate.split(" ")[4] || "");
  if (!/^\d+\.\d+\.\d+\.\d+$/.test(host) || !/^\d+\.\d+\.\d+\.\d+$/.test(addr)) return true;   // names / mDNS / IPv6: keep
  return host.split(".").slice(0, 3).join(".") === addr.split(".").slice(0, 3).join(".");
}
function startPeer(rec) {
  var pc = rec.pc = new RTCPeerConnection(rtcConfig());
  pc.onicecandidate = function (e) {
    if (e.candidate && !candidateAllowed(e.candidate)) { dbg("skipped a non-VPN address for " + rec.info.name); return; }
    vsend({ type: "signal", to: rec.id, data: { candidate: e.candidate } });
  };
  pc.onnegotiationneeded = function () {
    rec.makingOffer = true;
    pc.setLocalDescription().then(function () { vsend({ type: "signal", to: rec.id, data: { description: pc.localDescription } }); })
      .catch(function (e) { dbg("offer failed: " + e.message); }).then(function () { rec.makingOffer = false; });
  };
  pc.ontrack = function (e) { onTrack(rec, e); };
  pc.onconnectionstatechange = function () {
    dbg(rec.info.name + ": " + pc.connectionState);
    if (pc.connectionState === "connected") tuneSenders(rec);
    if (pc.connectionState === "failed") { toast("Can't reach " + dn(rec.info.name) + " directly. Is the VPN on for both of you?"); pc.restartIce(); }
    renderTiles();
  };
  pc.addTrack(sendStream.getAudioTracks()[0], sendStream);   // always there, even before (or without) a mic
  // no screen here: a share only goes to people who ask for it (screenWant), at most SHARE_MAX at once
}
function mungeOpus(sdp) {   // advanced audio options; applied to the remote description, which configures *our* encoder
  var a = S.adv, m = /a=rtpmap:(\d+) opus\/48000/i.exec(sdp);
  if (!m) return sdp;
  var pt = m[1], re = new RegExp("a=fmtp:" + pt + " ([^\\r\\n]*)"), fm = re.exec(sdp), params = {}, order = [];
  if (fm) fm[1].split(";").forEach(function (kv) { var p = kv.trim().split("="); if (p[0]) { if (!(p[0] in params)) order.push(p[0]); params[p[0]] = p[1]; } });
  function put(k, v) { if (!(k in params)) order.push(k); params[k] = v; }
  put("maxaveragebitrate", String(a.opusBitrate * 1000));
  put("stereo", a.stereo ? "1" : "0"); put("sprop-stereo", a.stereo ? "1" : "0");
  put("useinbandfec", a.fec ? "1" : "0"); put("usedtx", a.dtx ? "1" : "0");
  var line = "a=fmtp:" + pt + " " + order.map(function (k) { return k + "=" + params[k]; }).join(";");
  sdp = fm ? sdp.replace(re, line) : sdp.replace(new RegExp("(a=rtpmap:" + pt + " opus/48000[^\\r\\n]*)", "i"), "$1\r\n" + line);
  sdp = sdp.replace(/a=ptime:\d+\r?\n/g, "");
  if (a.ptime !== 20) sdp = sdp.replace(line, line + "\r\na=ptime:" + a.ptime);
  return sdp;
}
function tuneSenders(rec) {
  if (!rec.pc) return;
  rec.pc.getSenders().forEach(function (s) {
    if (!s.track || s.track.kind !== "audio" || rec.screenSenders.some(function (t) { return t.sender === s; })) return;
    try {
      var p = s.getParameters(); if (!p.encodings || !p.encodings.length) p.encodings = [{}];
      p.encodings[0].maxBitrate = S.adv.opusBitrate * 1000;
      s.setParameters(p).catch(function () {});
    } catch (_) {}
  });
}
function onSignal(rec, d) {
  var pc = rec.pc;
  if (d.description) {
    var collision = d.description.type === "offer" && (rec.makingOffer || pc.signalingState !== "stable");
    rec.ignoreOffer = !rec.polite && collision;
    if (rec.ignoreOffer) return;
    var desc = { type: d.description.type, sdp: d.description.sdp ? mungeOpus(d.description.sdp) : d.description.sdp };
    pc.setRemoteDescription(desc).then(function () {
      if (d.description.type === "offer") return pc.setLocalDescription().then(function () { vsend({ type: "signal", to: rec.id, data: { description: pc.localDescription } }); });
    }).catch(function (e) { dbg("signal failed: " + e.message); });
  } else if (d.candidate !== undefined) {
    pc.addIceCandidate(d.candidate).catch(function (e) { if (!rec.ignoreOffer) dbg("candidate failed: " + e.message); });
  } else if (d.screenWant === "full" || d.screenWant === "preview" || d.screenWant === "pause" || d.screenWant === "off") {
    onScreenWant(rec, d.screenWant);
  } else if (d.screenFull === true || d.screenFull === false) {   // from a sharer: in line for a spot, or got one
    rec.shareFull = d.screenFull; renderTiles();
  }
}
function volOf(name) { var v = S.volumes[nameKey(name)]; return typeof v === "number" ? v : 1; }
function applyPeerAudio(rec) {
  var vol = Math.max(0, Math.min(1, S.master * S.outVolume * volOf(rec.info.name))), off = deaf || !!S.mutes[nameKey(rec.info.name)];
  rec.audioEls.forEach(function (el) {
    el.volume = vol; el.muted = off;
    if (el.setSinkId && (el.sinkId || "") !== (S.outputDevice || "")) el.setSinkId(S.outputDevice || "").catch(function (e) { dbg("output device: " + e.message); });
  });
}
function applyAllPeerAudio() { peers.forEach(applyPeerAudio); }
function onTrack(rec, e) {
  var stream = e.streams[0] || new MediaStream([e.track]);
  rec.streams.set(stream.id, stream);
  if (e.track.kind === "audio") {
    var el = rec.audioEls.get(e.track.id);
    if (!el) { el = document.createElement("audio"); el.autoplay = true; $("audios").appendChild(el); rec.audioEls.set(e.track.id, el); }
    el.srcObject = new MediaStream([e.track]);
    applyPeerAudio(rec);
    el.play().catch(function () { checkAudioUnlocked(); });
    if (audioCtx) {
      var src = audioCtx.createMediaStreamSource(new MediaStream([e.track]));
      var an = audioCtx.createAnalyser(); an.fftSize = 512;
      if (!bgNow) src.connect(an);   // speaking rings only; unhooked in the background
      rec.analysers.set(e.track.id, { an: an, src: src, streamId: stream.id, track: e.track });
    }
    e.track.addEventListener("ended", function () {
      el.srcObject = null; el.remove(); rec.audioEls.delete(e.track.id);
      var a = rec.analysers.get(e.track.id); if (a) { try { a.src.disconnect(); } catch (_) {} }
      rec.analysers.delete(e.track.id);
    });
  }
  e.track.addEventListener("ended", function () { dropDeadStream(rec, stream); });
  stream.onremovetrack = function () { dropDeadStream(rec, stream); renderTiles(); };
  e.track.onunmute = renderTiles;
  renderTiles();
}
function dropDeadStream(rec, stream) {   // a closed stream is let go, not kept in memory
  if (!stream.getTracks().some(function (t) { return t.readyState === "live"; })) rec.streams.delete(stream.id);
}
function dropPeer(id) {
  var rec = peers.get(id); if (!rec) return;
  if (rec.pc) rec.pc.close();
  rec.audioEls.forEach(function (el) { el.srcObject = null; el.remove(); });
  rec.analysers.forEach(function (a) { try { a.src.disconnect(); } catch (_) {} });
  rec.streams.clear(); rec.analysers.clear(); rec.audioEls.clear();
  peers.delete(id);
  if (watchingId === id) watchingId = null;
  if (rec.screenSlot) fillSlots();   // they were watching my share: their spot goes to the next in line
}

/* ---------------------------------------------------------------- screen share */
function shareQuality() {
  var a = S.adv, r = RES[a.shareRes];
  return { w: r ? r[0] : null, h: r ? r[1] : null, fps: a.shareFps, bitrate: a.shareBitrate * 1000 };
}
function qualityLabel() { var a = S.adv; return (a.shareRes === "native" ? "native" : a.shareRes + "p") + " " + a.shareFps; }
function qualityPreset() {   // which preset the saved settings match, or "custom" (tuned by hand in Settings)
  var a = S.adv, match = "custom";
  Object.keys(QUALITY).forEach(function (k) { var q = QUALITY[k]; if (match === "custom" && q.res === a.shareRes && q.fps === a.shareFps && q.bitrate === a.shareBitrate && (!q.hint || q.hint === a.contentHint)) match = k; });
  return match;
}
function pickQuality(k) {   // remember a preset: it is the default for the next share too
  var q = QUALITY[k]; if (!q) return;
  S.adv.shareRes = q.res; S.adv.shareFps = q.fps; S.adv.shareBitrate = q.bitrate;
  if (q.hint) S.adv.contentHint = q.hint;
  saveSettings(); onSettingChanged("adv.shareRes");
}
function shareTag() {   // the short label on your own tiles while you share
  if (screenStream && screenStream.tag) return screenStream.tag;
  var k = qualityPreset(); return k === "game" ? "GAME " + qualityLabel() : qualityLabel();
}
function syncSharePick() {   // the saved quality changed: refresh what shows it (Settings > Screen share, an open share step)
  var k = qualityPreset();
  document.querySelectorAll("[data-sqp]").forEach(function (b) { b.classList.toggle("on", b.dataset.sqp === k); b.setAttribute("aria-checked", b.dataset.sqp === k); });
  var c = $("sqpCustom"); if (c) c.hidden = k !== "custom";
}
/* the share step: a small pop-up at the Share button. The last pick is already selected, so Share is one more click (or Enter). */
var sqAnchor = null;
function sqRows() {
  var k = qualityPreset(), h = "";
  Object.keys(QUALITY).forEach(function (id) {
    var q = QUALITY[id];
    h += '<button class="sq-r' + (id === k ? " on" : "") + '" role="radio" aria-checked="' + (id === k) + '" data-sqp="' + id + '"><span class="sq-n">' + esc(q.name) + '</span><span class="sq-d">' + esc(q.note) + "</span></button>";
  });
  return h + '<div class="sq-c" id="sqpCustom"' + (k === "custom" ? "" : " hidden") + '>Custom from Settings: ' + esc(qualityLabel()) + "</div>";
}
function openShareStep(anchor) {
  var p = $("sqPop");
  p.innerHTML = '<div class="sq-h">Share screen</div><div class="sq-l" role="radiogroup" aria-label="Quality">' + sqRows() + "</div>" +
    '<div class="sq-f"><button class="sq-set" data-sqset title="Settings > Screen share">Settings</button><button class="btn accent sq-go" id="sqGo">Share</button></div>';
  p.hidden = false; sqAnchor = anchor;
  placeShareStep();
  $("sqGo").focus();
}
function placeShareStep() {
  var p = $("sqPop"); if (p.hidden) return;
  var a = sqAnchor && sqAnchor.getBoundingClientRect(), w = p.offsetWidth, h = p.offsetHeight;
  if (!a || !a.width) { p.style.left = Math.max(8, (innerWidth - w) / 2) + "px"; p.style.top = Math.max(8, (innerHeight - h) / 2) + "px"; p.className = "sqpop"; return; }
  var below = a.top - h - 10 < 8, cx = a.left + a.width / 2;
  var left = Math.max(8, Math.min(innerWidth - w - 8, cx - w / 2));
  p.className = "sqpop " + (below ? "down" : "up");
  p.style.left = left + "px"; p.style.top = (below ? a.bottom + 10 : a.top - h - 10) + "px";
  p.style.setProperty("--cx", Math.round(Math.max(12, Math.min(w - 12, cx - left))) + "px");
}
function closeShareStep() { $("sqPop").hidden = true; sqAnchor = null; }
$("sqPop").addEventListener("click", function (e) {
  var r = e.target.closest("[data-sqp]");
  if (r) { pickQuality(r.dataset.sqp); $("sqGo").focus(); return; }
  if (e.target.closest("[data-sqset]")) { closeShareStep(); openSettings("share"); return; }
  if (e.target.closest("#sqGo")) { closeShareStep(); startShare(); }
});
$("sqPop").addEventListener("keydown", function (e) {
  if (e.key === "Escape") { e.stopPropagation(); closeShareStep(); return; }
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  var ks = Object.keys(QUALITY), i = ks.indexOf(qualityPreset()), n = e.key === "ArrowDown" ? i + 1 : i - 1;
  if (i < 0) n = 0;
  e.preventDefault(); pickQuality(ks[(n + ks.length) % ks.length]);
});
document.addEventListener("pointerdown", function (e) {
  if ($("sqPop").hidden || e.target.closest("#sqPop") || (sqAnchor && sqAnchor.contains(e.target))) return;
  closeShareStep();
}, true);
window.addEventListener("resize", placeShareStep);
function share(anchor) {   // the Share buttons open the step; the keybind starts straight away with the remembered pick
  if (screenStream) { stopShare(); return; }
  if (!$("sqPop").hidden) { closeShareStep(); return; }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) { toast("This browser can't share its screen (phones can watch, not share)"); return; }
  if (anchor) openShareStep(anchor); else startShare();
}
function startShare() {
  if (screenStream || !inVoice) return;
  var q = shareQuality(), video = { frameRate: { ideal: q.fps, max: q.fps } };
  if (q.w) { video.width = { ideal: q.w, max: q.w }; video.height = { ideal: q.h, max: q.h }; }
  navigator.mediaDevices.getDisplayMedia({
    video: video,
    audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, restrictOwnAudio: true, suppressLocalAudioPlayback: false },
    systemAudio: "include", surfaceSwitching: "include",
    restrictOwnAudio: true   // don't send the call's own voices back out with the shared sound (echo)
  }).then(function (st) {
    if (!inVoice) { stopTracks(st); return; }
    screenStream = st; screenStream.quality = q; screenStream.tag = shareTag();
    var v = st.getVideoTracks()[0];
    if (v) { v.contentHint = S.adv.contentHint; v.addEventListener("ended", function () { stopShare(); }); }
    if (!st.getAudioTracks().length) toast("Sharing without sound. Turn on system audio in the share dialog for game sound.");
    peers.forEach(function (rec) { rec.screenWant = null; rec.screenSlot = false; rec.toldFull = false; });   // watchers ask again
    watchingId = "me";
    sfx("shareStart"); dbg("sharing " + qualityLabel());
    sendState(); syncCtrls(); renderTiles();
  }).catch(function (e) { if (e.name !== "NotAllowedError") toast("Screen share failed: " + e.message); });
}
function addScreenTo(rec) {
  var q = screenStream.quality;
  screenStream.getTracks().forEach(function (t) {
    var enc = t.kind === "video" ? [{ maxBitrate: q.bitrate, maxFramerate: q.fps }] : [{ maxBitrate: 128000 }];
    var tr = rec.pc.addTransceiver(t, { direction: "sendonly", streams: [screenStream], sendEncodings: enc });
    if (t.kind === "video") {
      if (tr.setCodecPreferences && window.RTCRtpSender && RTCRtpSender.getCapabilities) {
        try {
          var all = RTCRtpSender.getCapabilities("video").codecs;
          if (S.adv.codec === "auto") { if (hwH264) tr.setCodecPreferences(Lean.preferH264(all)); }   // Auto: the GPU's encoder when there is one
          else {
            var want = "video/" + S.adv.codec.toLowerCase();
            var first = all.filter(function (c) { return c.mimeType.toLowerCase() === want; });
            if (first.length) tr.setCodecPreferences(first.concat(all.filter(function (c) { return c.mimeType.toLowerCase() !== want; })));
          }
        } catch (e) { dbg("codec preference: " + e.message); }
      }
      try {
        var p = tr.sender.getParameters(); p.degradationPreference = S.adv.contentHint === "motion" ? "maintain-framerate" : "maintain-resolution";
        if (p.encodings && p.encodings[0]) { p.encodings[0].maxBitrate = q.bitrate; p.encodings[0].maxFramerate = q.fps; }
        tr.sender.setParameters(p).catch(function () {});
      } catch (_) {}
    }
    rec.screenSenders.push(tr);
  });
  if (rec.screenWant) applyScreenWant(rec);
}
/* Spots on a share: the sharer encodes one copy per viewer, so only SHARE_MAX people get the video at once.
   People ask (screenWant); the first SHARE_MAX get it, the rest wait in line and get it when a spot frees up.
   Everyone else gets no video for it at all (no encode here, nothing to decode there): voice only. */
function viewerCount() { var n = 0; peers.forEach(function (r) { if (r.screenSlot) n++; }); return n; }
function onScreenWant(rec, w) {
  var was = rec.screenWant; rec.screenWant = w;
  if (w !== "off" && (!was || was === "off")) rec.wantAt = Date.now();
  if (!screenStream) return;
  if (w === "off") { rec.toldFull = false; if (rec.screenSlot) { revokeSlot(rec); fillSlots(); } return; }
  if (rec.screenSlot) applyScreenWant(rec); else fillSlots();
}
function grantSlot(rec) {
  rec.screenSlot = true;
  if (!rec.screenSenders.length) { addScreenTo(rec); return; }
  rec.screenSenders.forEach(function (tr) {   // a spot given back: the same senders start again (no new m-lines)
    var kind = tr.receiver.track.kind, t = screenStream.getTracks().filter(function (x) { return x.kind === kind; })[0];
    try { tr.direction = "sendonly"; tr.sender.replaceTrack(t || null).catch(function () {}); } catch (_) {}
  });
  applyScreenWant(rec);
}
function revokeSlot(rec) {   // stop sending to them: the encoder for this copy stops and their side loses the video track
  rec.screenSlot = false;
  rec.screenSenders.forEach(function (tr) { try { tr.sender.replaceTrack(null).catch(function () {}); tr.direction = "inactive"; } catch (_) {} });
}
function fillSlots() {   // hand free spots to whoever has waited longest; tell the rest they're in line
  if (!screenStream) return;
  var waiting = [];
  peers.forEach(function (r) { if (!r.screenSlot && r.pc && r.screenWant && r.screenWant !== "off") waiting.push(r); });
  waiting.sort(function (a, b) { return a.wantAt - b.wantAt; });
  var free = SHARE_MAX - viewerCount();
  waiting.forEach(function (r) {
    if (free > 0) { free--; grantSlot(r); if (r.toldFull) { r.toldFull = false; vsend({ type: "signal", to: r.id, data: { screenFull: false } }); } }
    else if (!r.toldFull) { r.toldFull = true; vsend({ type: "signal", to: r.id, data: { screenFull: true } }); }
  });
  if (viewerCount() !== sentViewers) { sendState(); renderTiles(); }
}
function applyScreenWant(rec) {   // a watcher said what it needs: full, a 5 fps preview, or nothing (encoder idles)
  if (!screenStream || !rec.screenWant) return;
  var enc = Lean.encodingFor(rec.screenWant, screenStream.quality);
  rec.screenSenders.forEach(function (tr) {
    var tk = tr.sender.track; if (!tk) return;
    try {
      var p = tr.sender.getParameters(); if (!p.encodings || !p.encodings[0]) return;
      if (tk.kind === "video") Object.keys(enc).forEach(function (k) { p.encodings[0][k] = enc[k]; });
      else p.encodings[0].active = rec.screenWant !== "off";   // stream sound keeps going while a watcher is in the background
      tr.sender.setParameters(p).catch(function (e) { dbg("stream quality for " + rec.info.name + ": " + e.message); });
    } catch (_) {}
  });
}
function syncWants() {   // watcher side: tell each sharer what we need from them right now
  peers.forEach(function (rec) {
    if (!rec.info.sharing) { rec.sentWant = null; return; }
    var crowded = peers.size > SHARE_MAX;   // more could watch than there are spots: only an explicit Watch asks for video
    var w = Lean.screenWant({ selected: watchingId === rec.id, open: !!streamOpen[rec.id] || (S.perf.autoOpen && !crowded), crowded: crowded,
                              pinned: !!streamPinned[rec.id] || S.perf.keepPlaying, background: bgNow });
    if (w !== rec.sentWant && vws && vws.readyState === 1) { rec.sentWant = w; if (w === "off") rec.shareFull = false; vsend({ type: "signal", to: rec.id, data: { screenWant: w } }); }
  });
}
function stopShare(quiet) {
  if (!screenStream) return;
  stopTracks(screenStream);
  peers.forEach(function (rec) { rec.screenSenders.forEach(function (tr) { try { rec.pc.removeTrack(tr.sender); } catch (_) {} }); rec.screenSenders = []; });
  screenStream = null;   // the senders are gone, so the encoder stops now
  peers.forEach(function (rec) { rec.screenWant = null; rec.screenSlot = false; rec.toldFull = false; });
  if (watchingId === "me") watchingId = null;
  if (!quiet) { sendState(); sfx("shareStop"); }
  syncCtrls(); renderTiles();
}
function screenOf(rec) {
  if (!rec.info.sharing) return null;
  var s = rec.info.screen_stream && rec.streams.get(rec.info.screen_stream);
  var found = s || Array.from(rec.streams.values()).find(function (st) { return st.getVideoTracks().length; });
  return found && found.getVideoTracks().some(function (t) { return t.readyState === "live"; }) ? found : null;
}
function fullscreen() {   // the whole viewer goes fullscreen, so zoom and fit / fill still work there
  var v = $("tiles");   // the tiles box stays put while its contents redraw, so fullscreen survives a redraw
  if (document.fullscreenElement) document.exitFullscreen();
  else if (v.requestFullscreen) v.requestFullscreen(); else if (screenVideo.webkitEnterFullscreen) screenVideo.webkitEnterFullscreen();
}
/* stream viewer size: drag its bottom edge, zoom (buttons or Ctrl + wheel, drag to look around), fit / fill. Kept on this PC. */
var VIEW = { h: 0, fill: false, z: 1, x: 0, y: 0 };
try { var vw0 = JSON.parse(localStorage.getItem("disnuts-viewer") || "{}"); VIEW.h = +vw0.h || 0; VIEW.fill = !!vw0.fill; } catch (_) {}
function saveView() { try { localStorage.setItem("disnuts-viewer", JSON.stringify({ h: VIEW.h, fill: VIEW.fill })); } catch (_) {} }
function viewBtns() {
  return '<span class="vbtns"><button class="watch" data-vz="-1" title="Zoom out" aria-label="Zoom out">&minus;</button><span class="vz" id="vzPc">' + Math.round(VIEW.z * 100) + '%</span>' +
    '<button class="watch" data-vz="1" title="Zoom in (Ctrl + wheel)" aria-label="Zoom in">+</button>' +
    '<button class="watch" data-vfill="1" title="' + (VIEW.fill ? "Show the whole picture" : "Fill the viewer (crops the edges)") + '">' + (VIEW.fill ? "FIT" : "FILL") + "</button>" +
    '<button class="watch" data-vfull="1" title="Fullscreen (double-click)">' + (document.fullscreenElement ? "EXIT FULL" : "FULLSCREEN") + "</button></span>";
}
function applyView() {
  var t = $("screenTile"); if (!t) return;
  if (VIEW.h && !document.fullscreenElement) { var hh = Math.max(160, Math.min(VIEW.h, innerHeight - 160)); t.style.height = hh + "px"; t.classList.add("sized"); }
  t.classList.toggle("fill", VIEW.fill); t.classList.toggle("zoomed", VIEW.z > 1);
  var lim = (VIEW.z - 1) / (2 * VIEW.z) * 100;   // keep the picture covering the viewer while you look around
  VIEW.x = Math.max(-lim, Math.min(lim, VIEW.x)); VIEW.y = Math.max(-lim, Math.min(lim, VIEW.y));
  screenVideo.style.transform = VIEW.z > 1 ? "scale(" + VIEW.z + ") translate(" + VIEW.x.toFixed(2) + "%," + VIEW.y.toFixed(2) + "%)" : "";
  var pc = $("vzPc"); if (pc) pc.textContent = Math.round(VIEW.z * 100) + "%";
}
function zoomView(d) { VIEW.z = Math.max(1, Math.min(4, Math.round((VIEW.z + d * 0.25) * 100) / 100)); if (VIEW.z === 1) { VIEW.x = 0; VIEW.y = 0; } applyView(); }
document.addEventListener("fullscreenchange", function () {
  var b = document.querySelector("[data-vfull]"); if (b) b.textContent = document.fullscreenElement ? "EXIT FULL" : "FULLSCREEN";
  if ($("screenTile")) { $("screenTile").style.height = ""; applyView(); }
});

function renderTiles() {
  if (!inVoice) return;
  if (watchingId && watchingId !== "me" && !(peers.get(watchingId) && peers.get(watchingId).info.sharing)) watchingId = null;
  if (!watchingId) peers.forEach(function (rec) { if (!watchingId && !streamClosed[rec.id] && rec.info.sharing) watchingId = rec.id; });
  var stream = null, who = "", note = "", crowded = peers.size > SHARE_MAX;
  var peerStream = watchingId && watchingId !== "me", opened = peerStream && (streamOpen[watchingId] || (S.perf.autoOpen && !crowded));
  if (watchingId === "me" && screenStream) { stream = screenStream; who = "You're sharing · " + viewerCount() + "/" + SHARE_MAX + " watching"; }
  else if (watchingId && peers.get(watchingId)) {
    var r = peers.get(watchingId), nv = r.info.viewers || 0; stream = screenOf(r);
    who = dn(r.info.name) + (stream || (crowded && !opened) || r.shareFull ? " is sharing" : " (waiting for video)");
    if (!stream && opened && r.shareFull) note = '<b>Stream full (' + SHARE_MAX + ' watching)</b>You\'ll start watching when a spot frees up.';
    else if (!stream && crowded && !opened) note = nv >= SHARE_MAX ? '<b>Stream full (' + nv + ' watching)</b>Click Watch stream to get the next free spot.' : "<b>" + nv + " of " + SHARE_MAX + " watching</b>";
  }
  var h = "", myMic = micOn && !deaf && micState === "ok";
  var paused = bgNow && !streamKeepsPlaying();
  if (watchingId) h += '<div class="tile screen' + (paused ? " still" : "") + '" id="screenTile" title="Double-click for fullscreen"><span class="cap"><span class="live">LIVE</span>' + esc(who) + (watchingId === "me" && screenStream ? '<span class="qtag">' + esc(shareTag()) + "</span>" : "") +
    (peerStream && !opened && !crowded ? " · preview" : "") + "</span>" + (note ? '<span class="sfull">' + note + "</span>" : "") +
    '<span class="sbtns">' + (peerStream && !opened ? '<button class="watch" data-open="' + esc(watchingId) + '">WATCH STREAM</button>' : "") +
    (peerStream ? '<button class="watch' + (streamPinned[watchingId] ? " on" : "") + '" data-pin="' + esc(watchingId) + '" title="Keep the picture playing while Disnuts is in the background (the sound always keeps playing)">' + (streamPinned[watchingId] ? "PINNED" : "PIN") + "</button>" : "") +
    '<button class="watch" data-closestream="' + esc(watchingId) + '" title="Stop watching">CLOSE</button></span>' + viewBtns() +
    '<span class="sgrip" id="screenGrip" title="Drag to resize" aria-hidden="true"></span></div>';
  var rows = [{ id: "me", name: ME.name, mic: myMic, deaf: deaf, muted: !micOn || deaf, sharing: !!screenStream, self: true }];
  peers.forEach(function (rec) { rows.push({ id: rec.id, name: rec.info.name, mic: rec.info.mic, deaf: rec.info.deaf, muted: rec.info.muted, sharing: rec.info.sharing, rec: rec, st: rec.pc ? rec.pc.connectionState : "new" }); });
  rows.forEach(function (u) {
    var flags = selfFlag(u);
    var st = u.st && u.st !== "connected" ? " · " + u.st : "";
    if (u.self && micState !== "ok" && micState !== "idle") st = " · no mic";
    if (u.self && voiceState === "reconnecting") st = " · reconnecting";
    var lm = u.rec && S.mutes[nameKey(u.name)];
    h += '<div class="tile" data-tile="' + esc(u.id) + '">' + avHTML(u.name, "big", ' data-talk="' + esc(u.id) + '"') +
      '<span class="cap' + (u.mic ? "" : " muted") + '">' + esc(dn(u.name)) + (u.self ? " (you)" : "") + esc(st) + (lm ? " · muted by you" : "") + flags + "</span>" +
      (u.self && u.sharing ? '<span class="qtag own" title="Your share quality">' + esc(shareTag()) + "</span>" : "") +
      (u.sharing && watchingId !== u.id ? '<button class="watch" data-watch="' + esc(u.id) + '"' + (u.rec && (u.rec.info.viewers || 0) >= SHARE_MAX ? ' title="Stream full (' + SHARE_MAX + ' watching)"' : "") + ">" + (u.self ? "PREVIEW" : "WATCH") + "</button>" : "") +
      (S.adv.statsOverlay && u.rec ? '<span class="stats" data-stats="' + esc(u.id) + '">' + esc(statsText(u.rec)) + "</span>" : "") +
      (u.rec ? '<input class="vol" type="range" min="0" max="1" step="0.05" value="' + volOf(u.name) + '" data-vol="' + esc(u.id) + '" title="Volume for ' + esc(dn(u.name)) + ' (only for you)">' : "") + "</div>";
  });
  var t = $("tiles"); t.className = "tiles" + (watchingId ? " sharing" : ""); t.innerHTML = h;
  if (watchingId && !paused) {
    if (lastStill) $("screenTile").style.backgroundImage = lastStill;
    $("screenTile").insertBefore(screenVideo, $("screenTile").firstChild);
    if (screenVideo.srcObject !== stream) screenVideo.srcObject = stream;
    if (stream) screenVideo.play().catch(function () {});
  } else {   // nothing to show, or paused in the background: let go of the stream so nothing decodes or composites
    if (watchingId && lastStill) $("screenTile").style.backgroundImage = lastStill;
    screenVideo.srcObject = null;
  }
  if (!watchingId) {
    lastStill = ""; VIEW.z = 1; VIEW.x = VIEW.y = 0; screenVideo.style.transform = "";
    // the stream went away (closed, or the sharer stopped) while fullscreen: leave fullscreen, or the window
    // would stay a black box over the whole app until a reload
    if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(function () {});
  }
  applyView();
  syncWants();
  updateReadout();
}
$("tiles").addEventListener("click", function (e) {
  var b = e.target.closest("[data-watch]");
  if (b) { watchingId = b.dataset.watch; delete streamClosed[watchingId]; if (watchingId !== "me") streamOpen[watchingId] = true; lastStill = ""; renderTiles(); return; }
  b = e.target.closest("[data-open]"); if (b) { streamOpen[b.dataset.open] = true; renderTiles(); return; }
  b = e.target.closest("[data-vz]"); if (b) { zoomView(+b.dataset.vz); return; }
  b = e.target.closest("[data-vfill]"); if (b) { VIEW.fill = !VIEW.fill; saveView(); renderTiles(); return; }
  b = e.target.closest("[data-vfull]"); if (b) { fullscreen(); return; }
  b = e.target.closest("[data-pin]"); if (b) { var id = b.dataset.pin; if (streamPinned[id]) delete streamPinned[id]; else streamPinned[id] = true; renderTiles(); return; }
  b = e.target.closest("[data-closestream]");
  if (b) { var c = b.dataset.closestream; if (c !== "me") streamClosed[c] = true; delete streamOpen[c]; delete streamPinned[c]; watchingId = null; lastStill = ""; renderTiles(); }
});
$("tiles").addEventListener("dblclick", function (e) { if (e.target.closest("#screenTile") && !e.target.closest("button")) fullscreen(); });
$("tiles").addEventListener("wheel", function (e) {
  if (!e.ctrlKey || !e.target.closest("#screenTile")) return;
  e.preventDefault(); zoomView(e.deltaY < 0 ? 1 : -1);
}, { passive: false });
// drag the bottom edge to resize the viewer; drag the picture to look around while zoomed in
$("tiles").addEventListener("pointerdown", function (e) {
  var t = e.target.closest("#screenTile"); if (!t || e.button !== 0 || e.target.closest("button")) return;
  var grip = e.target.id === "screenGrip"; if (!grip && VIEW.z <= 1) return;
  e.preventDefault();
  var y0 = e.clientY, x0 = e.clientX, h0 = t.getBoundingClientRect().height, w = t.clientWidth, hh = t.clientHeight, px = VIEW.x, py = VIEW.y;
  function mv(ev) {
    if (grip) { VIEW.h = Math.round(h0 + ev.clientY - y0); applyView(); }
    else { VIEW.x = px + (ev.clientX - x0) / w * 100 / VIEW.z; VIEW.y = py + (ev.clientY - y0) / hh * 100 / VIEW.z; applyView(); }
  }
  function up() { removeEventListener("pointermove", mv); removeEventListener("pointerup", up); if (grip) saveView(); }
  addEventListener("pointermove", mv); addEventListener("pointerup", up);
});
$("tiles").addEventListener("input", function (e) {
  var id = e.target.dataset.vol, rec = id && peers.get(id); if (!rec) return;
  S.volumes[nameKey(rec.info.name)] = +e.target.value; saveSettings(); applyPeerAudio(rec);
});
$("tiles").addEventListener("contextmenu", function (e) {
  var t = e.target.closest("[data-tile]"), rec = t && peers.get(t.dataset.tile); if (!rec) return;
  e.preventDefault(); openPeerMenu(rec.info.name, e.clientX, e.clientY);
});

/* connection stats (getStats, local only) */
function statsText(rec) {
  var s = rec.stats; if (!s) return "stats…";
  return "ping " + (s.rtt == null ? "-" : s.rtt + " ms") + " · jitter " + (s.jitter == null ? "-" : s.jitter + " ms") +
    " · loss " + (s.loss == null ? "-" : s.loss + "%") + " · in " + s.kin + " / out " + s.kout + " kbps";
}
fgEvery(2000, function () {
  if (!inVoice || !S.adv.statsOverlay) return;
  peers.forEach(function (rec) {
    if (!rec.pc) return;
    rec.pc.getStats().then(function (rep) {
      var s = { rtt: null, jitter: null, loss: null, bin: 0, bout: 0, lost: 0, recv: 0, t: performance.now() };
      rep.forEach(function (r) {
        if (r.type === "candidate-pair" && r.nominated && r.state === "succeeded" && r.currentRoundTripTime != null) s.rtt = Math.round(r.currentRoundTripTime * 1000);
        if (r.type === "inbound-rtp") { s.bin += r.bytesReceived || 0; s.lost += r.packetsLost || 0; s.recv += r.packetsReceived || 0; if (r.kind === "audio" && r.jitter != null) s.jitter = Math.round(r.jitter * 1000); }
        if (r.type === "outbound-rtp") s.bout += r.bytesSent || 0;
      });
      var p = rec.prevStats, dt = p ? (s.t - p.t) / 1000 : 0;
      s.kin = p && dt > 0 ? Math.round((s.bin - p.bin) * 8 / dt / 1000) : 0;
      s.kout = p && dt > 0 ? Math.round((s.bout - p.bout) * 8 / dt / 1000) : 0;
      var dl = p ? s.lost - p.lost : 0, dr = p ? s.recv - p.recv : 0;
      s.loss = p && dl + dr > 0 ? Math.round(Math.max(0, dl) / (dl + dr) * 1000) / 10 : 0;
      rec.prevStats = s; rec.stats = s;
      var el = document.querySelector('[data-stats="' + rec.id + '"]'); if (el) el.textContent = statsText(rec);
    }).catch(function () {});
  });
});

/* per-person volume + local mute: right-click a tile, or click a name in the voice list */
function peerStatus(name) {
  var k = nameKey(name), v = voiceRoster.filter(function (p) { return nameKey(p.name) === k; })[0];
  var on = online.some(function (n) { return nameKey(n) === k; });
  return v ? "In " + vname(peerRoom(v)) + (v.sharing ? " · live" : "") + (flagTip(v) ? " · " + flagTip(v).toLowerCase() : "") : on ? "Online · not in voice" : "Offline";
}
function openPeerMenu(name, x, y) {
  if (!name || !ME) return;
  var k = nameKey(name), m = $("pmenu"), you = k === nameKey(ME.name), mem = memberBy(name);
  var h = '<div class="pc-top">' + avHTML(name, "xl") + '<div><div class="pm-h" style="--nc:' + nameColor(name) + '" data-login="' + esc(mem ? mem.name : name) + '">' + esc(dn(name)) + "</div>" +
    (dn(name) !== (mem ? mem.name : name) ? '<div class="pc-l">@' + esc(mem ? mem.name : name) + "</div>" : "") +
    (profileOf(name).title ? '<div class="pc-t">' + esc(profileOf(name).title) + "</div>" : "") +
    '<div class="pc-s">' + esc(peerStatus(name)) + (mem && mem.is_admin ? ' <span class="tag">HOST</span>' : "") + "</div>" +
    (profileOf(name).status ? '<div class="pc-st">' + esc(profileOf(name).status) + "</div>" : "") + "</div></div>";
  if (you) h += '<div class="pm-n">This is you.</div><button class="btn pc-b" data-pcact="profile">Edit profile</button>';
  else h += '<label class="pm-r">Their volume <input type="range" min="0" max="1" step="0.05" value="' + volOf(name) + '" data-pmv="' + esc(k) + '"><span>' + Math.round(volOf(name) * 100) + '%</span></label>' +
    '<label class="pm-r pm-chk"><span>Mute for me</span><span class="tg"><input type="checkbox" data-pmm="' + esc(k) + '"' + (S.mutes[k] ? " checked" : "") + "><span></span></span></label>" +
    '<div class="pm-n">Only changes what you hear. ' + esc(dn(name)) + " isn't told.</div>";
  m.innerHTML = h; m.classList.add("pcard");
  m.hidden = false;
  m.style.left = Math.max(4, Math.min(x, innerWidth - 260)) + "px"; m.style.top = Math.max(4, Math.min(y, innerHeight - 230)) + "px";
}
$("pmenu").addEventListener("input", function (e) {
  var k = e.target.dataset.pmv; if (k === undefined) return;
  S.volumes[k] = +e.target.value; e.target.nextElementSibling.textContent = Math.round(e.target.value * 100) + "%";
  saveSettings(); applyAllPeerAudio();
});
$("pmenu").addEventListener("change", function (e) {
  var k = e.target.dataset.pmm; if (k === undefined) return;
  if (e.target.checked) S.mutes[k] = true; else delete S.mutes[k];
  saveSettings(); applyAllPeerAudio(); renderTiles(); renderRail();
});
$("pmenu").addEventListener("click", function (e) {
  var b = e.target.closest("[data-pcact]"); if (!b) return;
  if (b.dataset.pcact === "profile") { $("pmenu").hidden = true; openSettings("profile"); }
});
document.addEventListener("pointerdown", function (e) { if (!$("pmenu").hidden && !e.target.closest("#pmenu") && !e.target.closest("[data-vu]") && !e.target.closest("[data-card]")) $("pmenu").hidden = true; });

function toggleMute() {
  if (!inVoice) return;
  if (micState !== "ok") { if (micState === "blocked") openMicHelp(); else acquireMic(); return; }   // no stream: ask again
  if (deaf) { deaf = false; micOn = true; sfx("undeafen"); }
  else { micOn = !micOn; sfx(micOn ? "unmute" : "mute"); }
  applyAudio();
}
function toggleDeaf() {
  if (!inVoice) return;
  deaf = !deaf; sfx(deaf ? "deafen" : "undeafen"); applyAudio();
}
function applyAudio() {
  syncMicEnabled(); applyAllPeerAudio();
  sendState(); syncCtrls(); renderTiles(); renderRail();
}
function syncCtrls() {
  shellReport();
  var noMic = inVoice && micState !== "ok", muted = !micOn || deaf || noMic;
  $("muteBtn").classList.toggle("on", muted); $("deafBtn").classList.toggle("on", deaf); $("shareBtn").classList.toggle("on", !!screenStream);
  $("muteBtn").classList.toggle("nomic", noMic);
  $("muteBtn").querySelector(".ic").innerHTML = muted ? I.micOff : I.mic;
  $("deafBtn").querySelector(".ic").innerHTML = deaf ? I.headOff : I.head;
  $("muteBtn").lastElementChild.textContent = noMic ? "No mic" : muted ? "Unmute" : "Mute";
  $("muteBtn").title = noMic ? "No microphone: click to ask again" : muted ? "Unmute" : "Mute";
  $("deafBtn").lastElementChild.textContent = deaf ? "Undeafen" : "Deafen";
  $("shareBtn").lastElementChild.textContent = screenStream ? "Stop" : "Share";
  $("dockSub").textContent = vname(vroom) + " · " + (screenStream ? "streaming " + shareTag() : S.inputMode === "ptt" ? "push to talk" : "voice");
  document.querySelectorAll("#sctrls .sc").forEach(function (b) {
    var src = $(b.dataset.proxy);
    b.innerHTML = src.querySelector(".ic").innerHTML;
    b.className = "sc" + (b.dataset.proxy === "shareBtn" ? " share" : "") + (src.classList.contains("on") ? " on" : "");
    b.title = src.lastElementChild.textContent;
  });
}
$("muteBtn").addEventListener("click", toggleMute);
$("deafBtn").addEventListener("click", toggleDeaf);
$("shareBtn").addEventListener("click", function () { share(this); });
$("leaveBtn").addEventListener("click", function () { leaveVoice(false); });
// Overlay on/off right on the main screen (Windows app only: a browser has no overlay). Same setting as
// Settings > Display > In-game overlay.
function syncOvBtn() {
  var b = $("ovBtn"); if (!b) return;
  b.hidden = !(shellApi && shellApi.overlay);
  var on = !!S.overlay.on;
  b.classList.toggle("ovoff", !on);
  b.querySelector(".ic").innerHTML = on ? I.ovl : I.ovlOff;
  b.lastElementChild.textContent = on ? "Overlay" : "Overlay off";
  b.title = on ? "In-game overlay is on: click to turn it off" : "In-game overlay is off: click to turn it on";
  b.setAttribute("aria-pressed", on ? "true" : "false");
}
$("ovBtn").addEventListener("click", function () {
  setS("overlay.on", !S.overlay.on);
  toast(S.overlay.on ? "Overlay on" : "Overlay off");
  if (!$("setScrim").hidden && setSec === "display") renderSettings();
});
$("sctrls").addEventListener("click", function (e) {
  var b = e.target.closest("[data-proxy]"); if (!b) return;
  if (b.dataset.proxy === "shareBtn") share(b); else $(b.dataset.proxy).click();
});
window.addEventListener("beforeunload", function () { if (vws) { var s = vws; vws = null; s.close(); } });

/* speaking rings (all local; nothing is recorded or sent). Foreground only: nobody sees them in the background. */
fgEvery(120, function () {
  if (!inVoice) return;
  var talk = {}, byName = {};
  talk.me = gateOpen;
  byName[ME.name] = talk.me;
  peers.forEach(function (rec) {
    var s = false;
    rec.analysers.forEach(function (a) { if (a.track.readyState === "live" && a.streamId !== rec.info.screen_stream && level(a.an) > 0.02) s = true; });
    talk[rec.id] = s && !deaf && !S.mutes[nameKey(rec.info.name)]; byName[rec.info.name] = talk[rec.id];
  });
  document.querySelectorAll("[data-talk]").forEach(function (el) { el.classList.toggle("talk", !!talk[el.dataset.talk]); });
  document.querySelectorAll("[data-talkname]").forEach(function (el) { el.classList.toggle("talk", !!byName[el.dataset.talkname]); });
});

/* ================================================================ IN-GAME OVERLAY
   The Windows app draws talking portraits over your game (disnuts/overlay.py). This page only tells it
   who's in voice and how loud each one is, and draws the pictures it has no ready-made set for (uploaded
   photos, initials). Levels come from WebRTC's own per-packet audio level (getSynchronizationSources),
   read on the voice gate's clock: every 40 ms while someone talks, every 200 ms otherwise, and only in
   voice in the Windows app. Only changes cross over. Nothing here is recorded or sent anywhere else. */
var ov = { feed: false, next: 0, sent: "", busy: false, inflight: false, again: false, presets: null,
           seen: new Map(), src: {}, drawn: {} };
var OV_SIZES = [[30, 36], [40, 48]];
function ovUp() {
  if (!shellApi || !shellApi.overlay || ov.presets) return;
  shellApi.overlay_presets().then(function (l) { ov.presets = Array.isArray(l) ? l : []; ov.feed = true; ovSend(); },
    function () { ov.presets = []; ov.feed = true; });
}
function ovLvl(lin) { return lin > 0 ? Math.max(0, Math.min(1, (20 * Math.log10(lin) + 60) / 50)) : 0; }   // -60..-10 dBFS
function ovPeerLvl(rec, now) {
  if (!rec.pc) return 0;
  var best = 0, scr = rec.info.screen_stream && rec.streams.get(rec.info.screen_stream);
  rec.pc.getReceivers().forEach(function (r) {
    var t = r.track;
    if (!t || t.kind !== "audio" || t.readyState !== "live" || (scr && scr.getTrackById(t.id)) || !r.getSynchronizationSources) return;
    r.getSynchronizationSources().forEach(function (x) {
      // no new packets (DTX sends nothing in silence) = silent, whatever the last packet said
      var k = t.id + ":" + x.source, s = ov.seen.get(k);
      if (!s || s.ts !== x.timestamp) { s = { ts: x.timestamp, at: now }; ov.seen.set(k, s); }
      if (now - s.at < 300) best = Math.max(best, ovLvl(x.audioLevel));
    });
  });
  return best;
}
function ovPicKey(name, isMe) {
  var m = memberBy(name), a = (isMe ? ME.avatar : null) || (m && m.avatar) || defaultAv(name);
  var id = (m && m.id) || (isMe ? ME.id : null), k, src;
  var preset = a && a.kind === "preset" && /^[a-z0-9-]+$/.test(a.id || "") ? a.id : "";
  if (preset && ov.presets.indexOf(preset) >= 0) return "preset:" + preset;
  if (a && a.kind === "photo" && id) { k = "pic:photo:" + (+id) + ":" + (+a.v || 0); src = { url: "/api/avatars/" + (+id) + "?v=" + (+a.v || 0) }; }
  else if (preset) { k = "pic:preset:" + preset; src = { url: "/avatars/preset/" + preset }; }
  else {
    var c = a && a.kind === "initials" && AV_COLORS[a.c] ? a.c : -1, ch = Array.from(dn(name) || "?")[0].toUpperCase();
    k = "pic:ini:" + c + ":" + ch; src = { letter: ch, bg: c >= 0 ? AV_COLORS[c] : "#3a2a10", fg: c >= 0 ? "#fff" : "#ffd391" };
  }
  ov.src[k] = src;
  return k;
}
function ovState() {
  var on = !!S.overlay.on, st = { on: on, corner: S.overlay.corner, show: S.overlay.show, inVoice: inVoice && on && !!ME, people: [], me: null };
  ov.busy = false;
  if (!st.inVoice) return st;
  var now = performance.now();
  peers.forEach(function (rec) {
    var mm = !!S.mutes[nameKey(rec.info.name)], l = mm || deaf ? 0 : ovPeerLvl(rec, now);
    if (l >= 0.25) ov.busy = true;
    st.people.push({ k: "p" + rec.id, pk: ovPicKey(rec.info.name, false), lvl: Math.round(l * 100) / 100, muted: mm, mark: rec.info.deaf ? "d" : rec.info.mic ? "" : "m" });
  });
  var me = gateOpen && micOn && !deaf ? Math.max(ovLvl(lastLevel), 0.31) : 0;
  if (me) ov.busy = true;
  st.me = { k: "me", pk: ovPicKey(ME.name, true), lvl: Math.round(me * 100) / 100, mark: deaf ? "d" : micOn && micState === "ok" ? "" : "m" };
  return st;
}
function ovSend() {
  if (!ov.feed) return;
  var st = ovState(), s = JSON.stringify(st);
  if (s === ov.sent) return;
  if (ov.inflight) { ov.again = true; return; }   // one call at a time; the newest state goes next
  ov.sent = s; ov.inflight = true;
  shellApi.overlay(st).then(function (want) {
    ov.inflight = false;
    (Array.isArray(want) ? want : []).forEach(ovDraw);
    if (ov.again) { ov.again = false; ovSend(); }
  }, function () { ov.inflight = false; ov.sent = ""; });
}
function ovPump(now) { ovSend(); ov.next = now + (ov.busy ? 40 : 200); }
function ovDraw(key) {   // once per picture: both tile sizes, with the tilted and bobbed variants
  var src = ov.src[key];
  if (!src || ov.drawn[key]) return;
  ov.drawn[key] = 1;
  function done(img) {
    try {
      var d = { kind: img ? "photo" : "initials", sizes: OV_SIZES.map(function (z) { return ovStrip(z[0], z[1], img, src); }) };
      shellApi.overlay_pic(key, d).catch(function () {});
    } catch (_) {}
  }
  if (!src.url) { done(null); return; }
  var im = new Image();
  im.onload = function () { done(im); };
  im.onerror = function () { src.letter = "?"; src.bg = "#3a2a10"; src.fg = "#ffd391"; done(null); };
  im.src = src.url;
}
function ovStrip(w, h, img, src) {
  var tilts = img ? [-1, 0, 1] : [0], dys = [0, 1], n = tilts.length * dys.length;
  var c = document.createElement("canvas"); c.width = w * n; c.height = h;
  var g = c.getContext("2d"), i = 0;
  g.imageSmoothingEnabled = true; g.imageSmoothingQuality = "high";
  tilts.forEach(function (t) { dys.forEach(function (dy) { ovPaint(g, i++ * w, w, h, img, src, t, dy); }); });
  return { w: w, h: h, tilts: tilts, dys: dys, rgba: ovB64(g.getImageData(0, 0, w * n, h).data) };
}
function ovPaint(g, ox, w, h, img, src, tilt, dy) {
  g.save();
  g.beginPath(); g.rect(ox, 0, w, h); g.clip();
  g.fillStyle = img ? "#2a1d0b" : src.bg; g.fillRect(ox, 0, w, h);
  if (img) {
    var k = Math.max(w / img.naturalWidth, h / img.naturalHeight), dw = img.naturalWidth * k, dh = img.naturalHeight * k;
    var x = ox + (w - dw) / 2, y = (h - dh) * 0.18;   // cover, framed like the app's tiles (center 18%)
    g.drawImage(img, x, y, dw, dh);                   // underlay: no empty corners when the head turns
    if (tilt || dy) {   // the head turns about the chin and bobs down; the tile frame never moves
      var cx = ox + w / 2, cy = h * 0.85, z = tilt ? 1.03 : 1;
      g.translate(cx, cy + dy); g.rotate(tilt * Math.PI / 180); g.scale(z, z); g.translate(-cx, -cy);
      g.drawImage(img, x, y, dw, dh);
    }
  } else {
    g.fillStyle = src.fg; g.textAlign = "center"; g.textBaseline = "middle";
    g.font = "700 " + Math.round(h * 0.44) + "px Consolas, ui-monospace, monospace";
    g.fillText(src.letter, ox + w / 2, h / 2 + 1 + dy);
  }
  g.restore();
}
function ovB64(px) { var s = "", u = new Uint8Array(px.buffer); for (var i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); }

/* ================================================================ SETTINGS WINDOW */
var setSec = "voice", devices = { input: [], output: [], labels: false }, micTest = null, meterRaf = 0;
var HELP = {   // short plain-English help lines
  "adv.opusBitrate": "How much data your voice uses. 32-64 is clear speech (48 is the default); higher is for music.",
  "adv.stereo": "Send your mic in stereo. Only useful for stereo mics or music; uses more data. Applies next time you join voice.",
  "adv.fec": "Forward error correction: hides lost packets on a bad connection, at a little extra data. Leave on.",
  "adv.dtx": "Send (almost) nothing during silence. Saves data and CPU on both ends. Applies next time you join voice.",
  "adv.ptime": "How much audio goes in each packet. Smaller = a little less delay, more overhead. 20 ms is standard. Where supported.",
  "adv.vadHold": "Voice activity: how long your mic stays open after you stop talking, so word endings aren't cut.",
  "adv.vadRelease": "Voice activity: how quickly your mic fades out once the hold time is over.",
  "adv.shareRes": "Biggest picture size you send when sharing your screen.",
  "adv.shareFps": "Most frames per second you send when sharing. 60 for games, 30 for most things, 5-15 for documents.",
  "adv.shareBitrate": "Upper limit for screen share data. Higher = sharper fast motion, if everyone's connection can take it.",
  "adv.codec": "Video codec to prefer for screen share. Auto uses your graphics card's H.264 encoder when there is one. AV1/VP9 look better per bit but cost more CPU.",
  "adv.contentHint": "Motion keeps the frame rate smooth (games, video). Detail/Text keep things sharp (code, documents).",
  "adv.iceFilter": "Which of your addresses to offer to others. 'VPN only' skips addresses outside the server's network (e.g. your home LAN).",
  "adv.statsOverlay": "Show ping, jitter, packet loss and data rate on each person's tile while in voice."
};
function openSettings(sec) {
  if (sec) setSec = sec;
  $("setScrim").hidden = false; $("acctMenu").hidden = true;
  $("setVer").textContent = "web " + BOOT_WEB.slice(0, 8);
  refreshDevices().then(function () { if (!$("setScrim").hidden && setSec === "voice") renderSettings(); });   // only Voice lists devices (a redraw elsewhere would wipe what you are typing)
  renderSettings();
  if (!meterRaf) meterRaf = requestAnimationFrame(meterTick);
}
function closeSettings() {
  if ($("setScrim").hidden) return;
  $("setScrim").hidden = true; capturing = null; stopMicTest(); stopUsage();
  cancelAnimationFrame(meterRaf); meterRaf = 0;
}
$("gearBtn").addEventListener("click", function () { openSettings(); });
$("meGear").addEventListener("click", function () { openSettings(); });
$("acctSettingsBtn").addEventListener("click", function () { openSettings(); });
$("setX").addEventListener("click", closeSettings);
$("setScrim").addEventListener("mousedown", function (e) { if (e.target === this) closeSettings(); });
$("setNav").addEventListener("click", function (e) {
  var b = e.target.closest("[data-sec]"); if (!b) return;
  setSec = b.dataset.sec; capturing = null; renderSettings();
});
document.addEventListener("keydown", function (e) {
  if (e.key !== "Escape" || capturing || $("setScrim").hidden) return;
  e.stopPropagation();
  if ($("scrim").classList.contains("show")) closeDlg(); else closeSettings();   // a dialog on top of Settings closes first
}, true);

function refreshDevices() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return Promise.resolve();
  return navigator.mediaDevices.enumerateDevices().then(function (list) {
    devices.input = list.filter(function (d) { return d.kind === "audioinput"; });
    devices.output = list.filter(function (d) { return d.kind === "audiooutput"; });
    devices.labels = list.some(function (d) { return !!d.label; });
  }).catch(function () {});
}

/* small builders */
function sRow(label, control, help, reset) {
  return '<div class="srow"><div class="sl"><div class="st">' + label + "</div>" + (help ? '<div class="sh">' + help + "</div>" : "") + "</div>" +
    '<div class="sctl">' + control + (reset ? '<button class="rst" data-reset="' + reset + '" title="Reset to default">&#8634;</button>' : "") + "</div></div>";
}
function cChk(path) { return '<label class="tg"><input type="checkbox" data-s="' + path + '"' + (getS(path) ? " checked" : "") + "><span></span></label>"; }
var FMT = {
  vadLevel: function (v) { return Math.round(v / 0.15 * 100) + "%"; },
  pttRelease: function (v) { return v + " ms"; }, outVolume: function (v) { return Math.round(v * 100) + "%"; }, master: function (v) { return Math.round(v * 100) + "%"; },
  "sounds.volume": function (v) { return Math.round(v * 100) + "%"; }, "adv.opusBitrate": function (v) { return v + " kbps"; },
  "adv.vadHold": function (v) { return v + " ms"; }, "adv.vadRelease": function (v) { return v + " ms"; },
  "adv.shareBitrate": function (v) { return (v / 1000).toFixed(1) + " Mbps"; }
};
function cRng(path, min, max, step) {
  var v = getS(path), f = FMT[path] || String;
  return '<input type="range" data-s="' + path + '" min="' + min + '" max="' + max + '" step="' + step + '" value="' + v + '"><span class="rv" data-rv="' + path + '">' + esc(f(v)) + "</span>";
}
function cSel(path, opts) {
  var v = String(getS(path));
  return '<select data-s="' + path + '">' + opts.map(function (o) { return '<option value="' + esc(o[0]) + '"' + (String(o[0]) === v ? " selected" : "") + ">" + esc(o[1]) + "</option>"; }).join("") + "</select>";
}
function cBind(id) {
  var c = S.keybinds[id], rec = capturing === id;
  return '<button class="kbd' + (rec ? " rec" : "") + (c ? "" : " unset") + '" data-bind="' + id + '">' + esc(rec ? "Press keys… (Esc cancels)" : comboLabel(c)) + "</button>";
}

var accPick = null;
function saveMyAvatar() {
  var av = accPick && accPick.value(); if (!av) return;
  var p = av.kind === "photo" ? (av.blob ? uploadPhoto(av.blob) : Promise.resolve({ avatar: av })) : api("PUT", "/api/me/avatar", { avatar: av });
  p.then(function (j) { ME.avatar = j.avatar; toast("Picture saved"); loadMembers(); }).catch(function (er) { toast(er.message); });
}
function renderSetMe() {
  var b = $("setMe"); if (!b || !ME) return;
  b.classList.toggle("on", setSec === "profile");
  var av = avHTML(ME.name, "", "", ME.avatar || defaultAv(ME.name));
  if (b.dataset.av !== av + dn(ME.name)) { b.innerHTML = av + '<span><span class="sm-n">' + esc(dn(ME.name)) + '</span><span class="sm-s">Profile</span></span>'; b.dataset.av = av + dn(ME.name); }
}
function renderSettings() {
  document.querySelectorAll("#setNav [data-sec]").forEach(function (b) { b.classList.toggle("on", b.dataset.sec === setSec); });
  $("setNav").querySelector("[data-sec=host]").hidden = !(ME && ME.is_admin);
  if (setSec === "host" && !(ME && ME.is_admin)) setSec = "voice";
  var h = { profile: secProfile, voice: secVoice, share: secShare, sounds: secSounds, keys: secKeys, account: secAccount, privacy: secPrivacy, display: secDisplay, perf: secPerf, advanced: secAdvanced, host: secHost }[setSec]();
  var body = $("setBody"), top = body.scrollTop;
  body.innerHTML = h; body.scrollTop = top;
  if (setSec === "account") loadSessions();
  if (setSec === "profile") accPick = avPicker($("accAv"), function () { return ME.name; }, ME.avatar || null);
  renderSetMe();
  if (setSec === "host") loadPeople();
  if (setSec === "privacy" && ME.is_admin) api("GET", "/api/server-settings").then(function (j) { var t = $("phTog"); if (t) t.checked = j.settings.deleted_placeholder; }).catch(function () {});
  if (setSec === "advanced") { var el = $("dbgLog"); if (el) { el.textContent = LOG.join("\n"); el.scrollTop = el.scrollHeight; } }
  if (setSec === "perf") startUsage(); else stopUsage();
  if (setSec === "display" && shellApi) shellApi.info().then(function (j) { var t = $("autoTog"); if (t) t.checked = !!j.autostart; }).catch(function () {});
}

/* Settings > Display. The look is kept on this PC (it decides how the window is built, before anything loads). */
function secDisplay() {
  var classic = lookIsClassic();
  var h = "<h2>Display</h2>";
  h += sRow("Look", '<div class="seg" id="lookSeg"><button data-look="hud"' + (classic ? "" : ' class="on"') + '>Disnuts HUD</button><button data-look="classic"' + (classic ? ' class="on"' : "") + ">Classic look</button></div>",
    "Classic look is the earlier Hot Lunch design. Switching reloads the window; voice rejoins by itself.");
  if (shellApi && shellApi.overlay) {
    h += "<h3>In-game overlay</h3>" + sRow("Show talking portraits over games", cChk("overlay.on"),
      "Small portraits of the people in your voice channel, in a corner of your screen. Each lights up while that person talks. " +
      "It shows over borderless and windowed games, but not exclusive fullscreen games (Windows doesn't allow it there). Hidden while Disnuts is in front.", "overlay.on");
    h += sRow("Corner", cSel("overlay.corner", [["tl", "Top left"], ["tr", "Top right"], ["bl", "Bottom left"], ["br", "Bottom right"]]), "", "overlay.corner");
    h += sRow("Who shows", cSel("overlay.show", [["all", "Everyone in voice"], ["talk", "Only people talking"]]),
      "Only people talking: a portrait goes away 2 seconds after that person stops.", "overlay.show");
  }
  if (shellApi) h += "<h3>Windows app</h3>" + sRow("Start with Windows", '<label class="tg"><input type="checkbox" id="autoTog"><span></span></label>',
    "Opens Disnuts in the tray when you sign in to Windows. " + (shellApi.close_quits   // 1.0.3 and older: \u00d7 hides to the tray
      ? "Closing the window with \u00d7 quits Disnuts." : "Close it with \u00d7 and it stays in the tray; Quit is in the tray menu."));
  return h;
}
$("setBody").addEventListener("click", function (e) {
  var b = e.target.closest("[data-look]"); if (!b) return;
  if ((b.dataset.look === "classic") === lookIsClassic()) return;
  try { if (b.dataset.look === "classic") localStorage.setItem("disnuts-look", "classic"); else localStorage.removeItem("disnuts-look"); } catch (_) {}
  if (inVoice) markRejoin();
  location.reload();
});

/* Settings > Performance. The usage line is measured here, in this window, and never leaves this PC. */
function secPerf() {
  var h = "<h2>Performance</h2>";
  h += '<p class="snote" id="perfUse">Disnuts is using: measuring…</p>';
  h += sRow("Open streams at full quality right away", cChk("perf.autoOpen"), "Off: a stream shows as a small, slow preview until you click Watch stream. Saves your graphics card for your game.", "perf.autoOpen");
  h += sRow("Keep streams playing in the background", cChk("perf.keepPlaying"), "Off: the stream picture pauses while your game has focus or Disnuts is minimised (voice and the stream's sound keep going). Pin a single stream instead with its PIN button.", "perf.keepPlaying");
  h += sRow("Messages kept in memory", cSel("perf.history", [[150, "150 per channel"], [300, "300 per channel"], [600, "600 per channel"]]), "Older messages load again when you scroll up.", "perf.history");
  h += '<p class="snote">Screen share encoding: ' + (hwH264 ? "graphics card (H.264)" : hwH264 === false ? "processor (no hardware H.264 encoder found)" : "checking…") +
    ". While Disnuts is in the background it stops animations and screen updates and keeps only voice and notifications.</p>";
  return h;
}
var usage = null;
function startUsage() {   // main-thread busy time from idle callbacks, plus the page's memory
  if (usage) return;
  var u = usage = { idle: 0, t0: performance.now(), timer: 0, rid: 0 };
  function idle(dl) { if (usage !== u) return; u.idle += dl.timeRemaining(); u.rid = requestIdleCallback(idle); }
  if (window.requestIdleCallback) u.rid = requestIdleCallback(idle);
  u.timer = setInterval(function () {
    var el = $("perfUse"); if (!el || setSec !== "perf" || $("setScrim").hidden) { stopUsage(); return; }
    var dt = performance.now() - u.t0, core = window.requestIdleCallback ? Math.max(0, Math.min(100, 100 * (1 - u.idle / dt))) : null;
    var mem = performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null;
    var n = navigator.hardwareConcurrency || 1;
    el.textContent = "Disnuts is using: " + (core === null ? "?" : (core / n).toFixed(1) + "% CPU (" + Math.round(core) + "% of one core)") +
      (mem === null ? "" : ", " + mem + " MB") + " in this window.";
    u.idle = 0; u.t0 = performance.now();
  }, 2000);
}
function stopUsage() { if (!usage) return; clearInterval(usage.timer); if (window.cancelIdleCallback) cancelIdleCallback(usage.rid); usage = null; }

function secVoice() {
  var ins = [["", "Default microphone"]].concat(devices.input.filter(function (d) { return d.deviceId !== "default" && d.deviceId !== "communications"; })
    .map(function (d, i) { return [d.deviceId, d.label || "Microphone " + (i + 1)]; }));
  var outs = [["", "Default speakers / headset"]].concat(devices.output.filter(function (d) { return d.deviceId !== "default" && d.deviceId !== "communications"; })
    .map(function (d, i) { return [d.deviceId, d.label || "Output " + (i + 1)]; }));
  var canSink = "setSinkId" in HTMLMediaElement.prototype;
  var h = "<h2>Voice &amp; Audio</h2>";
  h += '<div class="volblock" id="volBlock"><h3>Volume</h3>';
  h += sRow("Master", cRng("master", 0, 1, 0.05), "Everything Disnuts plays.", "master");
  h += sRow("Voice (your friends)", cRng("outVolume", 0, 1, 0.05), "Everyone's voice, all together. Each person's own volume is under their name in the voice list and on their card.", "outVolume");
  h += sRow("Effects (join, leave, mute sounds)", cRng("sounds.volume", 0, 1, 0.05), "Pick which sounds play in Sounds.", "sounds.volume");
  h += "</div>";
  if (!devices.labels) h += '<p class="snote">Device names show up once Disnuts may use your mic. <button class="btn" id="askMicBtn">Allow mic</button></p>';
  h += sRow("Input device", cSel("inputDevice", ins), "The microphone Disnuts listens to.", "inputDevice");
  h += sRow("Output device", canSink ? cSel("outputDevice", outs) : '<span class="snote">This browser plays through the system default.</span>', "Where voices and sounds play.", canSink ? "outputDevice" : "");
  h += '<div class="srow col"><div class="sl"><div class="st">Mic level</div><div class="sh">' +
    (S.inputMode === "vad" ? "Drag the line: your mic only sends while the bar is past it. Green = sending." : "Hold your push-to-talk key to send.") + "</div></div>" +
    '<div class="meter' + (S.inputMode === "vad" ? " vad" : "") + '" id="meter"><i id="meterBar"></i>' +
    (S.inputMode === "vad" ? '<input type="range" id="vadRange" data-s="vadLevel" min="0" max="0.15" step="0.0025" value="' + S.vadLevel + '" title="Voice sensitivity">' : "") + "</div>" +
    '<div class="meter-row"><button class="btn' + (micTest ? " accent" : "") + '" id="micTestBtn">' + (micTest ? "Stop mic test" : "Mic test (hear yourself)") + '</button><span class="snote" id="meterNote">' +
    (micTest ? "Talk: you should hear yourself. Use headphones." : inVoice && micState === "ok" ? "Showing your voice mic." : "Start the mic test or join voice to see your level.") + "</span></div></div>";
  h += sRow("Input mode", '<div class="seg"><button data-mode="vad"' + (S.inputMode === "vad" ? ' class="on"' : "") + '>Voice activity</button><button data-mode="ptt"' + (S.inputMode === "ptt" ? ' class="on"' : "") + ">Push to talk</button></div>",
    S.inputMode === "vad" ? "Your mic opens by itself when you talk." : "Your mic only sends while you hold the key (in this window).");
  if (S.inputMode === "vad") h += sRow("Voice sensitivity", cRng("vadLevel", 0, 0.15, 0.0025), "Lower = picks up quieter voices (and more room noise). If nobody hears you, lower it.", "vadLevel");
  else {
    h += sRow("Push-to-talk key", cBind("ptt") + '<button class="rst" data-resetbind="ptt" title="Reset to default">&#8634;</button>', "Keyboard key, key combo, or a mouse side button (Mouse 4/5).");
    h += sRow("Release delay", cRng("pttRelease", 0, 1000, 20), "Keeps the mic open a moment after you let go, so your last word isn't cut.", "pttRelease");
  }
  h += sRow("Echo cancellation", cChk("echoCancellation"), "Stops others hearing themselves through your speakers. Turn off only with headphones and a good mic.", "echoCancellation");
  h += sRow("Noise suppression", cChk("noiseSuppression"), "Filters fans, keyboards and hum.", "noiseSuppression");
  h += sRow("Automatic gain", cChk("autoGainControl"), "Evens out your volume. Turn off if your level pumps up and down.", "autoGainControl");
  var others = members.filter(function (m) { return nameKey(m.name) !== nameKey(ME.name); });
  h += '<h3>People</h3><p class="snote">Only changes what you hear. Also: under their name in the voice list, on their card, or right-click their tile.</p><div class="plist">';
  others.forEach(function (m) {
    var k = nameKey(m.name);
    h += '<div class="prow"><span class="n">' + esc(dn(m.name)) + '</span><input type="range" min="0" max="1" step="0.05" value="' + volOf(m.name) + '" data-pv="' + esc(k) + '"><span class="rv">' + Math.round(volOf(m.name) * 100) + "%</span>" +
      '<label class="pm"><input type="checkbox" data-pm="' + esc(k) + '"' + (S.mutes[k] ? " checked" : "") + "> mute</label></div>";
  });
  if (!others.length) h += '<div class="snote">Nobody else here yet.</div>';
  return h + "</div>";
}

function secSounds() {
  var h = "<h2>Sounds</h2>";
  h += sRow("Sound pack", cSel("sounds.pack", [["recorded", "Recorded (switches, relays, radio)"], ["clean", "Classic sounds: Clean (soft chimes)"], ["hotlunch", "Classic sounds: Hot Lunch (latch, hinge, drip)"], ["off", "Off"]]),
    "Recorded plays real switch, relay and radio recordings. Classic sounds are the earlier set, made in code.", "sounds.pack");
  h += sRow("Effects volume", cRng("sounds.volume", 0, 1, 0.05), "Also in Voice & Audio, under Volume.", "sounds.volume");
  h += '<h3>Events</h3><div class="evlist">';
  SFX_EVENTS.forEach(function (ev) {
    h += '<div class="evrow"><label class="tg"><input type="checkbox" data-s="sounds.events.' + ev[0] + '"' + (S.sounds.events[ev[0]] ? " checked" : "") + '><span></span></label><span class="n">' + esc(ev[1]) + "</span>" +
      '<button class="btn play" data-preview="' + ev[0] + '"' + (S.sounds.pack === "off" ? " disabled" : "") + ' title="Play">&#9654;</button></div>';
  });
  return h + "</div>";
}

function secKeys() {
  var cf = conflicts();
  var h = '<h2>Keybinds</h2><p class="snote">Click a shortcut, then press the keys (Ctrl / Alt / Shift + key), a single modifier, or a mouse side button. ' +
    "Shortcuts work while the Disnuts window has focus. Global (in-game) hotkeys need the Windows app and aren't in this version.</p>";
  h += '<div class="klist">';
  ACTIONS.forEach(function (a) {
    var id = a[0];
    h += '<div class="krow' + (cf[id] ? " clash" : "") + '"><span class="n">' + esc(a[1]) + (id === "ptt" && S.inputMode !== "ptt" ? ' <span class="snote">(input mode is voice activity)</span>' : "") + "</span>" + cBind(id) +
      '<button class="rst" data-unbind="' + id + '" title="Unbind">&#10005;</button><button class="rst" data-resetbind="' + id + '" title="Reset to default">&#8634;</button>' +
      (cf[id] ? '<div class="warn">Also used by: ' + esc(cf[id].map(actionLabel).join(", ")) + ". Only the first one in this list runs.</div>" : "") + "</div>";
  });
  h += '</div><div class="srow"><div class="sl"><div class="sh">Fixed keys: Enter sends, Esc closes windows and menus, Ctrl+Z undoes a carving.</div></div><div class="sctl"><button class="btn" id="resetKeys">Reset all keybinds</button></div></div>';
  return h;
}

function secProfile() {
  var pr = profileOf(ME.name);
  var h = "<h2>Profile</h2>";
  h += '<div class="prof-top">' + avHTML(ME.name, "xl", ' id="profAv"', ME.avatar || defaultAv(ME.name)) + '<div><div class="prof-n" style="--nc:' + nameColor(ME.name) + '">' + esc(dn(ME.name)) + "</div>" +
    (ME.display_name ? '<div class="pc-l">@' + esc(ME.name) + "</div>" : "") +
    '<div class="snote">' + (pr.title ? esc(pr.title) : "No title yet") + (ME.is_admin ? " · host" : "") + "</div>" + (pr.status ? '<div class="prof-st">' + esc(pr.status) + "</div>" : "") + "</div></div>";
  h += '<form id="profForm" class="sform">' +
    '<label>Display name<input class="in" name="display_name" maxlength="32" autocomplete="off" spellcheck="false" placeholder="' + esc(ME.name) + '" value="' + esc(ME.display_name || "") + '"></label>' +
    '<div class="snote">What everyone sees, on old messages too. Change it any time; you still log in as <b class="mono">' + esc(ME.name) + '</b>. Empty shows that.</div>' +
    '<label>Title<input class="in" name="title" maxlength="24" autocomplete="off" spellcheck="false" placeholder="the medic, the driver, the one with snacks" value="' + esc(pr.title) + '"></label>' +
    '<label>Status<input class="in" name="status" maxlength="60" autocomplete="off" placeholder="what are you up to?" value="' + esc(pr.status) + '"></label>' +
    '<div class="gate-err" id="profErr"></div><div><button class="btn accent" type="submit">Save profile</button> <span class="snote">Everyone sees these on your card and in People.</span></div></form>';
  h += '<h3>Picture</h3><div class="avpick" id="accAv"></div><div class="meter-row"><button class="btn accent" id="accAvSave">Save picture</button><span class="snote">Everyone sees it next to your name.</span></div>';
  return h;
}
function secAccount() {
  var h = "<h2>Account</h2>";
  h += sRow("Name", '<b class="mono">' + esc(ME.name) + "</b>" + (ME.is_admin ? ' <span class="snote">host</span>' : ""), "Your login name. It never changes. Your display name, picture, title and status are in Profile.");
  var nopw = ME.needs_password && !ME.must_change;   // signed in by the app's link, no password yet
  h += '<h3>' + (nopw ? "Set a password" : "Change password") + '</h3>' + (nopw ? '<p class="snote">So you can log in from your phone or another PC with your name and a password.</p>' : "") +
    '<form id="spwForm" class="sform"><input name="name" autocomplete="username" hidden value="' + esc(ME.name) + '">' +
    (nopw ? "" : '<label>Current password<input class="in" name="old" type="password" autocomplete="current-password" required></label>') +
    '<label>New password<input class="in" name="pw" type="password" autocomplete="new-password" minlength="8" required></label>' +
    '<label>New password again<input class="in" name="pw2" type="password" autocomplete="new-password" minlength="8" required></label>' +
    '<div class="gate-err" id="spwErr"></div><div><button class="btn accent" type="submit">Save password</button> <span class="snote">Your other devices get logged out.</span></div></form>';
  h += '<h3>Where you\'re logged in</h3><p class="snote">Disnuts keeps no device names or IPs, only when each login started.</p><div class="ulist" id="sessList"><div class="urow"><span class="s">loading…</span></div></div>';
  h += '<div class="srow"><div class="sl"><div class="sh">Log out everywhere also stops old login links and the command-line key; log in again with your password.</div></div>' +
    '<div class="sctl"><button class="btn" id="sLogout">Log out</button><button class="btn danger" id="sLogoutAll">Log out of all devices</button></div></div>';
  return h;
}
function secPrivacy() {
  var h = "<h2>Privacy</h2><p class=\"snote\">Deleting removes messages and clip files from the server for good (not hidden: gone). " +
    "Edits keep no old versions. Right-click a message, or hover it, to reply, edit, copy or delete it.</p>";
  h += "<h3>Your messages</h3>" + sRow("Delete all my messages and clips", "Every message and clip you've posted, in every channel. Others' replies stay.",
    '<button class="btn danger" id="delAll">Delete all…</button>');
  if (ME.is_admin) {
    h += "<h3>Server (host)</h3>" +
      sRow("Show \u201cmessage deleted\u201d", "Leave a small marker where a message was deleted, until the page reloads. Off: it just disappears.",
        '<label class="tg"><input type="checkbox" id="phTog"><span></span></label>') +
      sRow("Clear a channel", "Delete every message and clip in one channel, for everyone.",
        '<select class="in" id="purgeCh">' + channelList.map(function (c) { return '<option value="' + esc(c) + '"' + (c === cur ? " selected" : "") + ">#" + esc(c) + "</option>"; }).join("") +
        '</select><button class="btn danger" id="purgeChGo">Clear…</button>') +
      sRow("Delete old messages", "Delete messages and clips older than this many days, in all channels.",
        '<input class="in num" id="purgeDays" type="number" min="1" max="3650" value="30"><button class="btn danger" id="purgeOldGo">Delete…</button>');
  }
  return h;
}
function typedConfirm(title, html, word, label, run) {
  openDlg(title, html + '<label class="fld" style="margin-top:10px">Type ' + esc(word) + ' to confirm<input class="in" id="tcIn" autocomplete="off" spellcheck="false"></label><div class="gate-err" id="tcErr"></div>',
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn danger" id="tcGo" disabled>' + label + "</button>");
  $("tcIn").addEventListener("input", function () { $("tcGo").disabled = this.value.trim() !== word; });
  $("tcIn").addEventListener("keydown", function (e) { if (e.key === "Enter" && !$("tcGo").disabled) $("tcGo").click(); });
  $("tcGo").onclick = function () {
    this.disabled = true;
    run().then(function (j) { closeDlg(); toast("Deleted " + j.deleted + " message" + (j.deleted === 1 ? "" : "s")); })
      .catch(function (er) { $("tcErr").textContent = er.message; $("tcGo").disabled = false; });
  };
  $("tcIn").focus();
}
function secHost() {
  return '<h2>People</h2><p class="snote">Everyone on your server, and who invited them.</p>' +
    '<div class="meter-row"><button class="btn accent" id="hInvite">Invite a friend</button><span class="snote" id="hWhere"></span></div>' +
    '<div id="slotBox"></div><div id="reqBox"></div><div class="ulist" id="peopleList"><div class="urow"><span class="s">loading…</span></div></div>' +
    "<h3>Invites</h3>" +
    sRow("Members can invite friends", "Off: only you can invite people.", '<label class="tg"><input type="checkbox" id="ivMembers"><span></span></label>') +
    sRow("Ask me first", "Members' invites wait for your OK (one click, up here).", '<label class="tg"><input type="checkbox" id="ivApproval"><span></span></label>') +
    sRow("Invites per member", "Open and used invites each member can have (you have no limit).", '<input class="in num" id="ivMax" type="number" min="0" max="100">') +
    sRow("Invite links work for", "Hours. After that the link stops working.", '<input class="in num" id="ivHours" type="number" min="1" max="720">');
}
var peopleCache = {};
function loadPeople() {
  api("GET", "/api/host/invites").then(function (j) {
    var el = $("reqBox"); if (!el) return;
    var reqs = j.invites.filter(function (i) { return i.status === "requested"; });
    el.innerHTML = reqs.length ? '<h3>Waiting for your OK</h3><div class="ulist">' + reqs.map(function (i) {
      return '<div class="urow"><span class="n">' + esc(i.name) + '</span><span class="s">invited by ' + esc(i.inviter) + "</span>" +
        '<button class="btn accent" data-approve="' + i.id + '">Approve</button><button class="btn" data-deny="' + i.id + '">No</button></div>';
    }).join("") + "</div>" : "";
  }).catch(function () {});
  loadPeopleList();
}
function loadPeopleList() {
  api("GET", "/api/host/people").then(function (j) {
    var el = $("peopleList"); if (!el) return;
    $("hWhere").textContent = j.from_host_pc ? "" : "You're not on the host PC: adding invite slots and removing people only work there.";
    var st = j.settings || {};
    if ($("ivMembers")) { $("ivMembers").checked = !!st.members_can_invite; $("ivApproval").checked = !!st.invite_approval; $("ivMax").value = st.max_invites; $("ivHours").value = st.invite_hours; }
    var sl = j.slots;
    $("slotBox").innerHTML = !sl ? "" : '<div class="srow' + (sl.low ? " warn" : "") + '"><div class="sl"><div class="st">Invite slots: ' + sl.free + ' free</div><div class="sh">' +
      (sl.low ? "Running low. " : "") + "Each invite uses two. " + sl.member + " in use by people, " + sl.invite + " in open invites" +
      (sl.unapplied ? ", " + sl.unapplied + " not switched on yet" : "") + '.</div></div><div class="sctl">' +
      '<button class="btn accent" id="slotAdd"' + (j.from_host_pc ? "" : " disabled") + ">Add 5 invite slots</button>" +
      (sl.pending_cleanup ? '<button class="btn" id="slotClean"' + (j.from_host_pc ? "" : " disabled") + ' title="Removed people are already blocked; this drops their old access for good (Windows asks once for admin)">Clean up (' + sl.pending_cleanup + ")</button>" : "") +
      "</div></div>";
    peopleCache = {};
    el.innerHTML = j.people.map(function (p) {
      peopleCache[p.name.toLowerCase()] = p;
      var t = [p.is_admin ? "host" : "", p.account ? (p.has_password ? "" : "no password yet") : "invited, not signed up",
        p.invited_by ? "invited by " + p.invited_by : "", p.invited ? "invited " + p.invited : ""].filter(Boolean).join(" · ");
      return '<div class="urow">' + avHTML(p.name) + '<span class="n">' + esc(p.display_name || p.name) + (p.display_name ? ' <small class="lg">@' + esc(p.name) + "</small>" : "") + '</span><span class="s">' + esc(t) + "</span>" +
        (p.is_admin ? "" : (p.device && !p.invited_by && !p.account ? '<button class="btn" data-newcode="' + esc(p.name) + '"' + (j.from_host_pc ? "" : " disabled") + ">New link</button>" : "") +
        '<button class="btn danger" data-remove="' + esc(p.name) + '" data-acc="' + (p.account ? 1 : 0) + '"' + (j.from_host_pc ? "" : " disabled") + ">Remove</button>") + "</div>";
    }).join("") || '<div class="urow"><span class="s">Nobody yet.</span></div>';
  }).catch(function (e) { var el = $("peopleList"); if (el) el.innerHTML = '<div class="urow"><span class="s">' + esc(e.message) + "</span></div>"; });
}
function hostSlotAction(path, body, btn) {
  btn.disabled = true; var t = btn.textContent; btn.textContent = "Working… (check for a Windows prompt)";
  api("POST", path, body).then(function (j) {
    toast(j.applied ? "Done" : "Not switched on yet: the Windows admin prompt was declined");
    loadPeopleList();
  }).catch(function (er) { toast(er.message); btn.disabled = false; btn.textContent = t; });
}
function removePerson(name, hasAccount) {
  var p = peopleCache[name.toLowerCase()] || {};
  openDlg("REMOVE " + name.toUpperCase(),
    "<p>Remove <b>" + esc(dn(name)) + "</b>" + (dn(name) !== name ? " (@" + esc(name) + ")" : "") + (hasAccount ? " and delete their Disnuts account" : "") + "? They're blocked right away, and invite links they sent stop working.</p>" +
    (p.invited ? '<label class="pm-r" style="margin-top:10px;font:12px var(--mono)"><input type="checkbox" id="rmAlso"> also remove the ' + p.invited + " " + (p.invited === 1 ? "person" : "people") + " they invited</label>" : "") +
    (hasAccount ? '<label class="pm-r" style="margin-top:10px;font:12px var(--mono)"><input type="checkbox" id="rmKeep"> keep their account (only block their connection)</label>' : ""),
    '<span class="grow"></span><button class="btn" data-close="1">Cancel</button><button class="btn danger" id="rmGo">Remove</button>');
  $("rmGo").onclick = function () {
    var keep = $("rmKeep") && $("rmKeep").checked;
    this.disabled = true;
    api("POST", "/api/host/remove", { name: name, account: !keep, also_invited: !!($("rmAlso") && $("rmAlso").checked) }).then(function (j) {
      closeDlg(); toast(name + " was removed" + (j.also_removed && j.also_removed.length ? ", and " + j.also_removed.join(", ") : ""));
      loadMembers(); if (setSec === "host") loadPeople();
    }).catch(function (er) { closeDlg(); toast(er.message); });
  };
}
function loadSessions() {
  api("GET", "/api/sessions").then(function (j) {
    var el = $("sessList"); if (!el) return;
    el.innerHTML = j.sessions.map(function (s) {
      var when = s.created_at ? new Date(s.created_at * 1000).toLocaleString() : "before this update";
      return '<div class="urow"><span class="n">' + (s.current ? "This window" : "Another login") + '</span><span class="s">since ' + esc(when) + "</span>" +
        '<button class="btn danger" data-endsess="' + esc(s.id) + '"' + (s.current ? ' data-current="1"' : "") + ">" + (s.current ? "Log out" : "End") + "</button></div>";
    }).join("") || '<div class="urow"><span class="s">No browser logins (you\'re using a login link or the CLI key).</span></div>';
  }).catch(function (e) { var el = $("sessList"); if (el) el.innerHTML = '<div class="urow"><span class="s">' + esc(e.message) + "</span></div>"; });
}

/* Settings > Screen share: the default quality (the same pick the share step remembers), then fine tuning */
function secShare() {
  var codecs = [["auto", "Auto"]];
  try {
    var seen = {};
    RTCRtpSender.getCapabilities("video").codecs.forEach(function (c) {
      var n = c.mimeType.split("/")[1]; if (/^(VP8|VP9|H264|AV1)$/i.test(n) && !seen[n.toUpperCase()]) { seen[n.toUpperCase()] = 1; codecs.push([n, n]); }
    });
  } catch (_) {}
  function r(label, path, control) { return sRow(label, control, HELP[path], path); }
  var k = qualityPreset(), h = "<h2>Screen share</h2>";
  h += sRow("Default quality", '<div class="seg" role="radiogroup" aria-label="Default quality">' + Object.keys(QUALITY).map(function (id) {
    return '<button data-sqp="' + id + '" role="radio" aria-checked="' + (id === k) + '"' + (id === k ? ' class="on"' : "") + ">" + esc(QUALITY[id].name) + "</button>";
  }).join("") + "</div>",
    "Picked when you press Share. Choosing another one in the share step changes this too." + '<span class="sq-c" id="sqpCustom"' + (k === "custom" ? "" : " hidden") + "> Now: custom, from the settings below.</span>");
  h += "<h3>Fine tuning</h3>";
  h += r("Max resolution", "adv.shareRes", cSel("adv.shareRes", [["720", "720p"], ["1080", "1080p"], ["1440", "1440p"], ["native", "Native (no limit)"]]));
  h += r("Max frame rate", "adv.shareFps", cSel("adv.shareFps", [[5, "5 fps"], [15, "15 fps"], [30, "30 fps"], [60, "60 fps"]]));
  h += r("Bitrate cap", "adv.shareBitrate", cRng("adv.shareBitrate", 1000, 20000, 500));
  h += r("Preferred codec", "adv.codec", cSel("adv.codec", codecs));
  h += r("Content type", "adv.contentHint", cSel("adv.contentHint", [["motion", "Motion (games, video)"], ["detail", "Detail (documents)"], ["text", "Text (code)"]]));
  return h;
}
$("setBody").addEventListener("click", function (e) {
  var b = e.target.closest("[data-sqp]"); if (!b) return;
  pickQuality(b.dataset.sqp); renderSettings();
});
function secAdvanced() {
  function r(label, path, control) { return sRow(label, control, HELP[path], path); }
  var h = '<h2>Advanced</h2><p class="snote">Deep settings. Every one has a reset button; the defaults are good for a group on a VPN.</p>';
  h += "<h3>Audio</h3>";
  h += r("Opus bitrate", "adv.opusBitrate", cRng("adv.opusBitrate", 16, 128, 8));
  h += r("Stereo", "adv.stereo", cChk("adv.stereo"));
  h += r("Error correction (FEC)", "adv.fec", cChk("adv.fec"));
  h += r("Silence suppression (DTX)", "adv.dtx", cChk("adv.dtx"));
  h += r("Packet size", "adv.ptime", cSel("adv.ptime", [[10, "10 ms"], [20, "20 ms"], [40, "40 ms"], [60, "60 ms"]]));
  h += r("Voice hold time", "adv.vadHold", cRng("adv.vadHold", 100, 1500, 50));
  h += r("Voice release", "adv.vadRelease", cRng("adv.vadRelease", 20, 600, 20));
  h += '<p class="snote">"Lower other apps\' volume while someone talks" isn\'t possible from a browser window.</p>';
  h += "<h3>Network</h3>";
  h += r("Addresses to offer", "adv.iceFilter", cSel("adv.iceFilter", [["all", "All (default)"], ["vpn", "VPN only (server's network)"]]));
  h += r("Connection stats overlay", "adv.statsOverlay", cChk("adv.statsOverlay"));
  h += "<h3>Debug</h3><p class=\"snote\">A log of what Disnuts did in this window. Kept only in memory here, never sent anywhere.</p>" +
    '<pre class="dbglog" id="dbgLog"></pre><div class="meter-row"><button class="btn" id="copyDiag">Copy diagnostics</button><button class="btn" id="clearLog">Clear log</button></div>';
  h += '<h3>Settings file</h3><div class="meter-row"><button class="btn" id="exportSet">Export settings</button><button class="btn" id="importSet">Import settings</button>' +
    '<span class="grow"></span><button class="btn danger" id="resetAll">Reset all settings</button></div>';
  return h;
}

/* settings events */
function coerce(path, el) {
  var d = defS(path);
  if (typeof d === "boolean") return el.checked;
  if (typeof d === "number") return +el.value;
  return el.value;
}
$("setBody").addEventListener("input", function (e) {
  var el = e.target;
  if (el.dataset.s) {
    var path = el.dataset.s, v = coerce(path, el);
    var rv = document.querySelector('[data-rv="' + path + '"]'); if (rv) rv.textContent = (FMT[path] || String)(v);
    if (el.type === "range") { var keys = path.split("."), last = keys.pop(), o = S; keys.forEach(function (k) { o = o[k]; }); o[last] = v; saveSettings(); onSettingChanged(path); }
  } else if (el.dataset.pv !== undefined) {
    S.volumes[el.dataset.pv] = +el.value; el.nextElementSibling.textContent = Math.round(el.value * 100) + "%"; saveSettings(); applyAllPeerAudio();
  }
});
$("setBody").addEventListener("change", function (e) {
  var el = e.target;
  var iv = { ivMembers: ["members_can_invite", function () { return el.checked; }], ivApproval: ["invite_approval", function () { return el.checked; }],
    ivMax: ["max_invites", function () { return Math.round(+el.value); }], ivHours: ["invite_hours", function () { return Math.round(+el.value); }] }[el.id];
  if (iv) { var o = {}; o[iv[0]] = iv[1](); api("PUT", "/api/server-settings", o).then(function () { toast("Saved"); }).catch(function (er) { toast(er.message); loadPeopleList(); }); return; }
  if (el.id === "autoTog" && shellApi) {
    shellApi.set_autostart(el.checked).then(function (on) { el.checked = !!on; toast(on ? "Disnuts will start with Windows" : "Disnuts won't start with Windows"); })
      .catch(function () { el.checked = !el.checked; toast("Couldn't change that setting"); });
    return;
  }
  if (el.id === "phTog") { api("PUT", "/api/server-settings", { deleted_placeholder: el.checked }).catch(function (er) { toast(er.message); el.checked = !el.checked; }); return; }
  if (el.dataset.s && el.type !== "range") {
    setS(el.dataset.s, coerce(el.dataset.s, el));
    if (el.dataset.s === "sounds.pack") renderSettings();
  } else if (el.dataset.pm !== undefined) {
    if (el.checked) S.mutes[el.dataset.pm] = true; else delete S.mutes[el.dataset.pm];
    saveSettings(); applyAllPeerAudio(); renderTiles();
  }
});
$("setBody").addEventListener("click", function (e) {
  var b = e.target.closest("button"); if (!b) return;
  var d = b.dataset;
  if (d.reset) { setS(d.reset, clone(defS(d.reset))); renderSettings(); }
  else if (d.mode) { setS("inputMode", d.mode); renderSettings(); syncCtrls(); }
  else if (d.bind) { capturing = capturing === d.bind ? null : d.bind; capMod = null; renderSettings(); }
  else if (d.unbind) { setS("keybinds." + d.unbind, ""); renderSettings(); }
  else if (d.resetbind) { setS("keybinds." + d.resetbind, defS("keybinds." + d.resetbind)); renderSettings(); }
  else if (d.preview) sfx(d.preview, true);
  else if (d.endsess) {
    if (d.current && !confirm("Log out of this window?")) return;
    api("DELETE", "/api/sessions/" + encodeURIComponent(d.endsess)).then(function (j) { if (j.was_current) location.replace("/"); else loadSessions(); }).catch(function (er) { toast(er.message); });
  }
  else if (b.id === "hInvite") inviteFriend("");
  else if (b.id === "delAll") typedConfirm("DELETE ALL MY MESSAGES", "<p>This deletes <b>every message and clip you've ever posted</b> on this server, in every channel, for everyone. It can't be undone.</p>",
    "DELETE", "Delete everything", function () { return api("POST", "/api/me/delete-all", { confirm: "DELETE" }); });
  else if (b.id === "purgeChGo") { var pc = $("purgeCh").value;
    typedConfirm("CLEAR #" + pc.toUpperCase(), "<p>Delete every message and clip in <b>#" + esc(pc) + "</b>, for everyone? It can't be undone.</p>", pc, "Clear channel",
      function () { return api("POST", "/api/host/purge", { channel: pc }); }); }
  else if (b.id === "purgeOldGo") { var dd = Math.max(1, +$("purgeDays").value || 0);
    typedConfirm("DELETE OLD MESSAGES", "<p>Delete every message and clip older than <b>" + dd + " day" + (dd === 1 ? "" : "s") + "</b>, in all channels, for everyone?</p>", "DELETE", "Delete",
      function () { return api("POST", "/api/host/purge", { older_than_days: dd }); }); }
  else if (d.newcode) hostNewLink(d.newcode);
  else if (d.approve || d.deny) api("POST", "/api/host/invites/" + (d.approve || d.deny) + (d.approve ? "/approve" : "/deny")).then(function () { toast(d.approve ? "Approved: they'll get their link" : "Turned down"); loadPeople(); }).catch(function (er) { toast(er.message); });
  else if (b.id === "slotAdd") hostSlotAction("/api/host/slots", { count: 5 }, b);
  else if (b.id === "slotClean") hostSlotAction("/api/host/cleanup", {}, b);
  else if (b.id === "accAvSave") saveMyAvatar();
  else if (d.remove) removePerson(d.remove, d.acc === "1");
  else if (b.id === "resetKeys") { if (confirm("Reset every keybind to its default?")) { S.keybinds = clone(DEFAULTS.keybinds); saveSettings(); applySettings(); renderSettings(); } }
  else if (b.id === "micTestBtn") { if (micTest) stopMicTest(); else startMicTest(); }
  else if (b.id === "askMicBtn") navigator.mediaDevices.getUserMedia({ audio: true }).then(function (st) { stopTracks(st); return refreshDevices(); }).then(renderSettings).catch(function (er) { toast("Mic: " + er.name); });
  else if (b.id === "sLogout") logout();
  else if (b.id === "sLogoutAll") {
    if (!confirm("Log out of every device, including this one? Old login links and the command-line key stop working too.")) return;
    leaveVoice(true);
    api("POST", "/api/logout-all").then(function () { location.replace("/"); }).catch(function (er) { toast(er.message); });
  }
  else if (b.id === "copyDiag") copyText(diagnostics(), b);
  else if (b.id === "clearLog") { LOG = []; $("dbgLog").textContent = ""; }
  else if (b.id === "exportSet") exportSettings();
  else if (b.id === "importSet") $("importIn").click();
  else if (b.id === "resetAll") {
    if (!confirm("Reset ALL your Disnuts settings (devices, keybinds, sounds, volumes, advanced) to the defaults?")) return;
    S = clone(DEFAULTS); saveSettings(); applySettings(); onSettingChanged("inputDevice"); renderSettings(); toast("Settings reset");
  }
});
$("setBody").addEventListener("submit", function (e) {
  if (e.target.id === "profForm") {
    e.preventDefault();
    var pf = e.target; $("profErr").textContent = "";
    api("PUT", "/api/me/profile", { display_name: pf.elements.display_name.value, title: pf.elements.title.value, status: pf.elements.status.value })
      .then(function (j) {
        var renamed = (j.profile.display_name || "") !== (ME.display_name || "");
        PROFILES[ME.name] = { title: j.profile.title, status: j.profile.status };
        if (renamed) onRename({ name: ME.name, display_name: j.profile.display_name || "" });
        toast("Profile saved"); renderMembers(); if (setSec === "profile") renderSettings(); })
      .catch(function (er) { $("profErr").textContent = er.message; });
    return;
  }
  if (e.target.id !== "spwForm") return;
  e.preventDefault();
  var f = e.target; $("spwErr").textContent = "";
  if (f.elements.pw.value !== f.elements.pw2.value) { $("spwErr").textContent = "the two passwords don't match"; return; }
  api("POST", "/api/password", { old_password: f.elements.old ? f.elements.old.value : undefined, password: f.elements.pw.value })
    .then(function (j) { f.reset(); toast("Password saved"); if (j && j.me) { ME.needs_password = j.me.needs_password; ME.must_change = j.me.must_change; } renderSettings(); })
    .catch(function (er) { $("spwErr").textContent = er.message; });
});

function exportSettings() {
  var blob = new Blob([JSON.stringify({ app: "disnuts", kind: "settings", v: 1, settings: S }, null, 2)], { type: "application/json" });
  var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "disnuts-settings.json";
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
}
$("importIn").addEventListener("change", function () {
  var f = this.files[0]; this.value = ""; if (!f) return;
  f.text().then(function (txt) {
    var j = JSON.parse(txt), got = j && j.settings ? j.settings : j;
    if (!got || typeof got !== "object") throw new Error("not a settings file");
    S = mergeSettings(DEFAULTS, got); saveSettings(); applySettings(); onSettingChanged("inputDevice"); renderSettings(); toast("Settings imported");
  }).catch(function (e) { toast("Import failed: " + e.message); });
});
function diagnostics() {
  var d = {
    app: "disnuts", web: BOOT_WEB, when: new Date().toISOString(), browser: navigator.userAgent, secure: window.isSecureContext,
    chat: sock ? sock.readyState : -1, voice: { state: voiceState, mic: micState, micErr: micErr, muted: !micOn, deaf: deaf, ptt: S.inputMode === "ptt", gate: gateOpen,
      audioCtx: audioCtx ? audioCtx.state : null, peers: Array.from(peers.values()).map(function (r) { return { state: r.pc ? r.pc.connectionState : "new", ice: r.pc ? r.pc.iceConnectionState : "", stats: r.stats }; }) },
    devices: { inputs: devices.input.length, outputs: devices.output.length }, helper: !!helperRef(),
    settings: S, log: LOG.slice(-200)
  };
  return JSON.stringify(d, null, 2);
}

/* mic test: your own processed mic, straight to your output (local loopback, nothing is sent) */
function startMicTest() {
  if (!navigator.mediaDevices) return;
  getMic().then(function (raw) {
    if ($("setScrim").hidden) { stopTracks(raw); return; }
    audioCtx = audioCtx || new AudioContext(); audioCtx.resume().catch(function () {});
    var src = audioCtx.createMediaStreamSource(raw), an = audioCtx.createAnalyser(); an.fftSize = 512; src.connect(an);
    var dest = audioCtx.createMediaStreamDestination(); src.connect(dest);
    var el = new Audio(); el.srcObject = dest.stream; el.volume = Math.min(1, S.outVolume);
    if (el.setSinkId && S.outputDevice) el.setSinkId(S.outputDevice).catch(function () {});
    el.play().catch(function () {});
    micTest = { raw: raw, src: src, an: an, el: el };
    refreshDevices().then(function () { if (setSec === "voice") renderSettings(); });
  }).catch(function (e) { toast("Mic test: " + e.name + (e.name === "NotAllowedError" ? " (permission blocked)" : "")); });
}
function stopMicTest() {
  if (!micTest) return;
  stopTracks(micTest.raw); try { micTest.src.disconnect(); } catch (_) {}
  micTest.el.pause(); micTest.el.srcObject = null; micTest = null;
  if (!$("setScrim").hidden && setSec === "voice") renderSettings();
}
function meterTick() {
  meterRaf = requestAnimationFrame(meterTick);
  var bar = $("meterBar"); if (!bar || bgNow) return;   // nobody looks at the meter while a game has focus
  var lvl = micTest ? level(micTest.an) : (inVoice && micSrc ? lastLevel : 0);
  bar.style.width = Math.min(100, lvl / 0.15 * 100) + "%";
  var sending = micTest ? (S.inputMode === "vad" ? lvl > S.vadLevel : pttActive) : gateOpen;
  bar.className = sending ? "on" : "";
}

/* ================================================================ MEMBERS + READOUT */
function renderMembers() {
  var inV = {}; voiceRoster.forEach(function (p) { inV[p.name.toLowerCase()] = p; });
  var on = {}; online.forEach(function (n) { on[n.toLowerCase()] = 1; });
  var h = "", groups = [[], []];
  members.forEach(function (m) { groups[on[m.name.toLowerCase()] || inV[m.name.toLowerCase()] ? 0 : 1].push(m); });
  groups.forEach(function (g, gi) {
    if (!g.length) return;
    h += '<div class="mgrp lbl">' + (gi ? "Offline" : "Online") + " — " + g.length + "</div>";
    g.forEach(function (m) {
      var k = m.name.toLowerCase(), v = inV[k];
      var st = v ? "in " + vname(peerRoom(v)) + (v.sharing ? " · sharing" : "") : on[k] ? "online" : "offline";
      if (m.is_admin) st += " · host";
      if (profileOf(m.name).status) st += " · " + profileOf(m.name).status;
      h += '<div class="mem' + (gi ? " off" : "") + (v ? " invoice" : "") + '" data-card="' + esc(m.name) + '" tabindex="0" role="button" title="' + esc(dn(m.name)) + ': volume, mute for me">' +
        avHTML(m.name, "", ' data-talkname="' + esc(m.name) + '"') + '<div><div class="n" style="--nc:' + nameColor(m.name) + '">' + esc(dn(m.name)) +
        (m.name === ME.name ? " (you)" : "") + '</div><div class="s">' + esc(st) + "</div></div>" + (v && flagTip(v) ? '<span class="mflag" title="' + flagTip(v) + '">' + (v.deaf ? I.headOff : I.micOff) + "</span>" : "") + "</div>";
    });
  });
  $("memList").innerHTML = h;
  $("memLbl").textContent = "Members — " + members.length;
}
$("memList").addEventListener("click", function (e) {
  var r = e.target.closest("[data-card]"); if (!r) return;
  var b = r.getBoundingClientRect(); openPeerMenu(r.dataset.card, b.left - 252, b.top);
});
$("memList").addEventListener("keydown", function (e) { if ((e.key === "Enter" || e.key === " ") && e.target.dataset.card) { e.preventDefault(); e.target.click(); } });
function updateReadout() {
  $("roPing").textContent = rtt == null ? "-" : rtt; $("roPing2").textContent = rtt == null ? "-" : rtt;
  $("roOnline").textContent = online.length + " / " + members.length;
  $("roVoice").textContent = !inVoice ? (voiceRoster.length ? voiceRoster.length + " in voice" : "idle") :
    (screenStream ? "you're live · " + shareTag() : "in call · " + (peers.size + 1));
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
  function ok() {
    var was = btn.dataset.label || (btn.dataset.label = btn.textContent);
    btn.textContent = "Copied"; btn.classList.add("done");
    var st = btn.parentNode && btn.parentNode.querySelector(".cb-st"); if (st) st.textContent = "Copied to the clipboard";
    clearTimeout(btn._copyT);
    btn._copyT = setTimeout(function () { btn.textContent = was; btn.classList.remove("done"); if (st) st.textContent = ""; }, 1600);
  }
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(ok, function () { fallback(); });
  else fallback();
  function fallback() { var ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); } catch (_) {} ta.remove(); ok(); }
}

/* an invite in a monospace box that wraps cleanly (easy to select by hand), with a small Copy button beside it */
function copyBox(text, id, label) {
  return '<div class="copybox"><div class="cb-v">' + esc(text) + '</div><button type="button" class="btn cb-b" id="' + id + '" aria-label="' + esc(label) + '">Copy</button>' +
    '<span class="cb-st" role="status" aria-live="polite"></span></div>';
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
$("inviteBtn").addEventListener("click", function () { inviteFriend(""); });

/* invite a friend: a one-click link that works once. Members too, if the host allows it. */
var IV_STATUS = { active: "link not used yet", claimed: "opening Disnuts…", used: "joined", expired: "expired", revoked: "cancelled",
  requested: "waiting for the host", denied: "not approved", pending: "…" };
function inviteFriend(name) {
  api("GET", "/api/invites").then(function (st) {
    var list = st.invites.map(function (i) {
      return '<div class="urow"><span class="n">' + esc(i.name) + '</span><span class="s">' + esc(IV_STATUS[i.status] || i.status) + "</span>" +
        (i.status === "active" ? '<button class="btn" data-ivlink="' + i.id + '">Copy link</button>' : "") +
        (/^(active|requested)$/.test(i.status) ? '<button class="btn" data-ivcancel="' + i.id + '">Cancel</button>' : "") + "</div>";
    }).join("");
    var lim = st.limit === null ? "" : st.used + " of " + st.limit + " invites used. ";
    openDlg("INVITE A FRIEND",
      (st.can_invite ? '<form id="invForm"><label class="fld">Their name<input class="in" name="name" maxlength="24" autocapitalize="off" spellcheck="false" required value="' + esc(name) + '"></label>' +
        '<div class="gate-err" id="invErr"></div><p style="font-size:12px">' + lim + "You get a link to send them. It works once" + (st.approval ? ", after the host says OK" : "") + ", for " + st.hours + " hours.</p></form>"
        : '<p class="gate-err">' + esc(st.reason) + "</p>") +
      (list ? '<h3 style="margin:14px 0 6px;font-size:12px">Your invites</h3><div class="ulist" id="invList">' + list + "</div>" : ""),
      '<span class="grow"></span><button class="btn" data-close="1">Close</button>' + (st.can_invite ? '<button class="btn accent" id="invGo">Make link</button>' : ""));
    var f = $("invForm");
    function go(e) {
      if (e) e.preventDefault();
      var n = f.elements.name.value.trim(); if (!n) return;
      $("invGo").disabled = true; $("invErr").textContent = "";
      api("POST", "/api/invites", { name: n }).then(function (j) {
        if (j.link) showInviteLink(j.invite.name, j.link, j.invite.expires_at);
        else { closeDlg(); toast("Sent to the host. You'll get a notice when it's OK'd."); }
      }).catch(function (er) { if (!$("invErr")) return; $("invErr").textContent = er.message; $("invGo").disabled = false; });
    }
    if (f) { f.addEventListener("submit", go); $("invGo").onclick = go; f.elements.name.focus(); }
    var l = $("invList");
    if (l) l.onclick = function (e) {
      var b = e.target.closest("button"); if (!b) return;
      if (b.dataset.ivlink) api("GET", "/api/invites/" + b.dataset.ivlink + "/link").then(function (j) { copyText(j.link, b); }).catch(function (er) { toast(er.message); });
      else if (b.dataset.ivcancel && confirm("Cancel this invite? The link stops working.")) api("POST", "/api/invites/" + b.dataset.ivcancel + "/cancel").then(function () { inviteFriend(""); }).catch(function (er) { toast(er.message); });
    };
  }).catch(function (e) { toast(e.message); });
}
function showInviteLink(name, link, expires) {
  openDlg("INVITE FOR " + name.toUpperCase(),
    "<p>Send this link to <b>" + esc(name) + "</b> privately (a direct message, not a group chat). It works once" +
    (expires ? ", until " + esc(new Date(expires * 1000).toLocaleString()) : "") + ". They click it, download Disnuts and open it: that's all.</p>" +
    copyBox(link, "invCopy", "Copy the invite link"),
    '<span></span><button class="btn" data-close="1">Done</button>', true);
  $("invCopy").onclick = function () { copyText(link, this); };
  $("invCopy").focus();
}
/* host: a fresh link for someone added the old way (`disnuts invite NAME`) */
function hostNewLink(name) {
  api("POST", "/api/host/invite", { name: name }).then(function (j) { showInviteLink(j.name, j.link, j.expires_at); }).catch(function (er) { toast(er.message); });
}

function hostTools() {
  api("GET", "/api/admin/users").then(function (j) {
    var h = "<p>People on this server. Reset gives someone a temporary password; kick removes them and ends their logins.</p><div class=\"ulist\">";
    j.users.forEach(function (u) {
      h += '<div class="urow"><span class="n">' + esc(dn(u.name)) + (dn(u.name) !== u.name ? ' <small class="lg">@' + esc(u.name) + "</small>" : "") + '</span><span class="s">' + (u.is_admin ? "host · " : "") + (u.has_password ? "password set" : "no password yet") + "</span>" +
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
$("acctBtn").addEventListener("click", function (e) {
  e.stopPropagation();
  if (document.documentElement.classList.contains("hud-built")) { openSettings("profile"); return; }   // HUD: your chip opens your Profile
  $("acctMenu").hidden = !$("acctMenu").hidden;
});
document.querySelector("#rail .me").addEventListener("click", function (e) {
  if (e.target.closest("#meAv") && document.documentElement.classList.contains("hud-built")) openSettings("profile");
});
document.addEventListener("click", function (e) { if (!e.target.closest(".acct")) $("acctMenu").hidden = true; });
$("pwChangeBtn").addEventListener("click", changePassword);
$("logoutBtn").addEventListener("click", logout);

/* ---- mobile nav + keys ---- */
function closeNav() { $("app").classList.remove("nav"); closePeople(); }
/* People (the right column) slides in from the right when the window is too narrow to keep it open */
function closePeople() { $("app").classList.remove("people"); $("peopleBtn").setAttribute("aria-expanded", "false"); }
$("menuBtn").addEventListener("click", function () { closePeople(); $("app").classList.toggle("nav"); });
$("peopleBtn").addEventListener("click", function () {
  $("app").classList.remove("nav");
  this.setAttribute("aria-expanded", String($("app").classList.toggle("people")));
});
$("navScrim").addEventListener("click", closeNav);
document.addEventListener("keydown", function (e) {
  if (e.key === "Escape" && !capturing && !e.shiftKey) { closeDlg(); closeNav(); $("acctMenu").hidden = true; $("pmenu").hidden = true; closeShareStep(); }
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
function lookIsClassic() { try { return localStorage.getItem("disnuts-look") === "classic"; } catch (_) { return false; } }
function applyTheme() {
  document.documentElement.setAttribute("data-theme", lookIsClassic() ? "hotlunch" : "hud");
  $("glyph").innerHTML = pixelSVG(GLYPH);
}

/* Leave your mark is hidden in 1.0 (button, pop-up, keybind): the server keeps the walls for a later version. */
var WALL_UI = false;
if (!WALL_UI) { $("carveTg").hidden = true; $("wallbar").hidden = true; $("wallCanvas").hidden = true; }
/* ================================================================ STALL WALLS (Hot Lunch theme), shared through the server
   Marks are stored relative to the wall panel they were made on and clipped to empty wall areas
   (rail below the channels, side panel between shortcuts and readout, outer chat margins). */
var wall = (function () {
  var PX = 2, METAL = "#f3f0e7", EDGE = "#7f745e";
  var cv = $("wallCanvas"), ctx = cv.getContext("2d"), raf = 0;
  var items = [], pending = [];
  // Drawn on demand (something changed, or a 1 s foreground check for moved panels), never every frame,
  // and never in the background. A lost canvas (GPU process restart) is simply drawn again.
  function kick() { if (!raf && !bgNow) raf = requestAnimationFrame(frame); }
  cv.addEventListener("contextlost", function () { sig = ""; });
  cv.addEventListener("contextrestored", function () { sig = ""; kick(); });
  window.addEventListener("resize", kick);
  if (window.ResizeObserver) { var ro = new ResizeObserver(kick); ["app", "rail", "chs", "msgs", "dock", "readout"].forEach(function (id) { if ($(id)) ro.observe($(id)); }); }
  fgEvery(1000, kick);
  var tool = "key", color = "#1b2430", width = 1, carving = false, draft = null, draftZone = null, downPt = null, moved = false, sig = "", ver = 0;
  function isToilet() { var t = document.documentElement.getAttribute("data-theme"); return (t === "hotlunch" || t === "hud") && !$("app").hidden; }
  function hud() { return document.documentElement.getAttribute("data-theme") === "hud"; }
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
      var secs = Array.prototype.filter.call(side.querySelectorAll("section"), function (x) { return x.offsetParent; });
      var ls = (secs.length ? secs[secs.length - 1] : side).getBoundingClientRect();
      var ro = ($("readout").offsetParent ? $("readout") : $("carveTg")).getBoundingClientRect();
      if (!secs.length) ls = { bottom: sr.top };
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
  function inkFor(c) { return hud() && c === "#1b2430" ? "#ffd391" : c; }   // navy Sharpie on the dark HUD panels reads as bone
  function drawItem(it, z) {
    var ox = z.ox / PX, oy = z.oy / PX;
    if (it.k === "line") {
      var pix = [];
      for (var i = 1; i < it.pts.length; i++) { var a = it.pts[i - 1], b = it.pts[i]; bres(Math.round(ox + a[0] / PX), Math.round(oy + a[1] / PX), Math.round(ox + b[0] / PX), Math.round(oy + b[1] / PX), pix); }
      if (it.t === "key") {
        ctx.fillStyle = EDGE; pix.forEach(function (q) { ctx.fillRect(q[0] + 1, q[1] + 1, it.w, it.w); });
        ctx.fillStyle = METAL; pix.forEach(function (q, j) { if ((j * 7 + it.s) % 9 !== 0) ctx.fillRect(q[0], q[1], it.w, it.w); });
      } else { ctx.fillStyle = inkFor(it.c); pix.forEach(function (q) { ctx.fillRect(q[0], q[1], it.w, it.w); }); }
    } else if (it.k === "text") {
      ctx.save();
      ctx.translate(Math.round(ox + it.x / PX), Math.round(oy + it.y / PX)); ctx.rotate(it.r); ctx.textBaseline = "middle";
      if (it.t === "key") { ctx.font = "bold 8px Consolas, 'Courier New', monospace"; ctx.fillStyle = EDGE; ctx.fillText(it.txt, 1, 1); ctx.fillStyle = METAL; ctx.fillText(it.txt, 0, 0); }
      else { ctx.font = "8px 'Segoe Print', 'Ink Free', 'Comic Sans MS', cursive"; ctx.globalAlpha = .72; ctx.fillStyle = inkFor(it.c); ctx.fillText(it.txt, 0, 0); }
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
    raf = 0;
    var on = isToilet();
    if (!on && carving) setCarving(false);
    var zs = on ? zones() : [];
    var s2 = (on ? 1 : 0) + "|" + innerWidth + "x" + innerHeight + "|" + ver + "|" + (draft ? draft.pts.length : 0) + "|" +
      zs.map(function (z) { return z.id + [z.ox, z.oy, z.x0, z.y0, z.x1, z.y1].map(Math.round).join(","); }).join(";");
    if (s2 !== sig) { sig = s2; render(zs); }
    if (draft) kick();   // only while a stroke is being drawn
  }
  function setCarving(on) {
    carving = on;
    document.documentElement.classList.toggle("carving", on);
    $("wallbar").hidden = !on; $("carveTg").classList.toggle("on", on);
    if (!on) { draft = null; downPt = null; ver++; }
    kick();
  }
  function pt(e, z) { var j = tool === "key" ? 1.6 : 0.3; return [Math.round((e.clientX - z.ox + (Math.random() - .5) * j) * 10) / 10, Math.round((e.clientY - z.oy + (Math.random() - .5) * j) * 10) / 10]; }
  function passClick(x, y) {
    cv.style.pointerEvents = "none"; var el = document.elementFromPoint(x, y); cv.style.pointerEvents = "";
    if (!el) return; if (el.tagName === "INPUT" || el.tagName === "SELECT") el.focus(); else el.click();
  }
  function commit(mark) {
    pending.push(mark); ver++; kick();
    api("POST", "/api/wall", { mark: mark }).then(function (j) { add(j.mark); })
      .catch(function (e) { toast("Wall: " + e.message); })
      .then(function () { pending.splice(pending.indexOf(mark), 1); ver++; kick(); });
  }
  function add(m) { if (!items.some(function (x) { return x.id === m.id; })) { items.push(m); items.sort(function (a, b) { return a.id - b.id; }); ver++; kick(); } }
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
      kick();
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
  cv.addEventListener("pointercancel", function () { downPt = null; draft = null; ver++; kick(); });
  function undo() {
    for (var i = items.length - 1; i >= 0; i--) if (items[i].user_id === ME.id) {
      var id = items[i].id;
      api("DELETE", "/api/wall/" + id).catch(function (e) { toast(e.message); });
      return;
    }
    toast("Nothing of yours to undo");
  }
  $("carveTg").addEventListener("click", function () { setCarving(!carving); if (carving) toast("Leave your mark: draw on the empty stall walls. Everyone sees it."); });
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
  kick();
  return {
    kick: kick,
    load: function (marks) { items = marks.slice(); ver++; kick(); },
    event: function (m) {
      if (m.op === "add") add(m.mark);
      else if (m.op === "delete") { items = items.filter(function (x) { return x.id !== m.id; }); ver++; }
      else if (m.op === "clear") { items = []; ver++; }
      kick();
    },
    count: function () { return items.length; }
  };
})();
function loadWall() { if (WALL_UI) api("GET", "/api/wall").then(function (j) { wall.load(j.marks); }).catch(function () {}); }
function wallEvent(m) { if (WALL_UI) wall.event(m); }

/* test hook (read-only, used by the automated browser test) */
window.__disnuts = {
  get me() { return ME; }, get inVoice() { return inVoice; }, get peers() { return peers.size; },
  get connected() { return Array.from(peers.values()).filter(function (r) { return r.pc && r.pc.connectionState === "connected"; }).length; },
  wallCount: function () { return wall.count(); }, get online() { return online.slice(); },
  get voiceSocket() { return vws ? vws.readyState : -1; }, get hasMic() { return micState === "ok"; },
  get micState() { return micState; }, get voiceState() { return voiceState; }, get gateOpen() { return gateOpen; },
  get chatSocket() { return sock ? sock.readyState : -1; }, get settings() { return JSON.parse(JSON.stringify(S)); },
  get settingsSynced() { return settingsSynced; }, get newVersion() { return newVersion; },
  get sinks() { var o = []; peers.forEach(function (r) { r.audioEls.forEach(function (el) { o.push(el.sinkId || ""); }); }); return o; },
  get volumes() { var o = []; peers.forEach(function (r) { r.audioEls.forEach(function (el) { o.push(el.volume); }); }); return o; },
  // read by kit/hud.js (the HUD look's mic meter and voice card)
  get viewers() { return screenStream ? viewerCount() : 0; },
  get sharing() { return screenStream ? { fps: screenStream.quality.fps, w: screenStream.quality.w, bitrate: screenStream.quality.bitrate, tag: screenStream.tag } : null; },
  get micOn() { return micOn; }, get deaf() { return deaf; }, get micLevel() { return lastLevel; }, get background() { return bgNow; },
  fgEvery: fgEvery, dn: function (n) { return dn(n); }
};

boot();
})();
