/* Disnuts UI kit behaviours. Plain JS, no frameworks, no network.
   Load it in <head> (not deferred) so saved theme settings apply before first paint:
     link kit/kit.css, then a plain script tag for kit/kit.js
   Public API: window.DisnutsKit = {settings, set, toast, confirm, panel, drawer, voice, openMenu, closeMenus, avatar, init}
   Markup hooks (all optional, bound on DOMContentLoaded and by DisnutsKit.init(root)):
     [data-k-tabs]            tab strip; each .k-tab has aria-controls="panelId"
     .k-seg                   segmented radio group; data-k-setting="depth" binds a setting
     .k-switch                role=switch toggle; data-k-setting="crt" binds a setting
     [data-k-theme="cayman"]  theme card / button
     .k-range                 keeps the filled track (--k-fill) and an <output for=id> in step
     [data-k-open="id"]       opens <dialog id> (modal) or shows a [hidden] panel
     [data-k-close]           closes its dialog / .k-win / .k-float
     [data-k-drawer="id"]     opens/closes drawer #id (a .k-drawer inside a .k-layout)
     .k-layout                gets is-lt-1200 / is-lt-1000 / is-lt-640 classes from its own width
     .k-dock                  side panel; below 1280px wide it becomes an overlay sheet (Esc / backdrop closes)
     [data-k-tab="tabId"]     on a menu item: selects that tab (the folded "more" menu)
     [data-k-menu="id"]       button that drops down menu #id
     [data-k-context="id"]    right-click (or Shift+F10 / Menu key) opens menu #id at the pointer
     [data-k-press]           toggles aria-pressed on click (mic, deafen, ...)
     .k-ticker                scroll speed is set from the text length (pauses on hover)
     [data-k-toast="text"]    shows a toast on click
*/
(function () {
  "use strict";
  var KEY = "disnuts.kit.v1";
  var DEFAULTS = { theme: "hotlunch", depth: "1", crt: "off", graffiti: "on", text: "m", motion: "on" };
  var ALLOWED = {
    theme: ["hotlunch", "cayman", "bahamas", "yacht", "rum", "laundromat"],
    depth: ["0", "1", "2"], crt: ["on", "off"], graffiti: ["on", "off"], text: ["s", "m", "l"], motion: ["on", "off"]
  };
  var root = document.documentElement;

  /* ---------- theme engine ---------- */
  function load() {
    var s = {}, k;
    for (k in DEFAULTS) s[k] = DEFAULTS[k];
    try {
      var saved = JSON.parse(localStorage.getItem(KEY) || "{}");
      for (k in saved) if (ALLOWED[k] && ALLOWED[k].indexOf(String(saved[k])) >= 0) s[k] = String(saved[k]);
    } catch (e) { /* private mode or file:// without storage: use defaults */ }
    return s;
  }
  var settings = load();

  function apply() {
    for (var k in settings) root.setAttribute("data-" + k, settings[k]);
  }
  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(settings)); } catch (e) { /* ignore */ }
  }
  function set(name, value) {
    value = String(value);
    if (!ALLOWED[name] || ALLOWED[name].indexOf(value) < 0) return;
    settings[name] = value;
    apply(); save(); syncControls(document);
    root.dispatchEvent(new CustomEvent("k:settings", { detail: { name: name, value: value, settings: settings } }));
  }
  apply(); // before first paint

  /* reflect settings into bound controls */
  function syncControls(scope) {
    each(scope, "[data-k-theme]", function (el) {
      var on = el.getAttribute("data-k-theme") === settings.theme;
      el.setAttribute(el.getAttribute("role") === "radio" ? "aria-checked" : "aria-pressed", String(on));
    });
    each(scope, ".k-seg[data-k-setting]", function (seg) {
      var v = settings[seg.getAttribute("data-k-setting")];
      each(seg, "[role=radio]", function (b) { setRadio(b, b.value === v || b.getAttribute("data-value") === v); });
    });
    each(scope, ".k-switch[data-k-setting]", function (sw) {
      sw.setAttribute("aria-checked", String(settings[sw.getAttribute("data-k-setting")] === "on"));
    });
  }

  /* ---------- helpers ---------- */
  function each(scope, sel, fn) { Array.prototype.forEach.call((scope || document).querySelectorAll(sel), fn); }
  function $(id) { return document.getElementById(id); }
  function setRadio(b, on) { b.setAttribute("aria-checked", String(on)); b.tabIndex = on ? 0 : -1; }
  function valueOf(b) { return b.getAttribute("data-value") || b.value || b.textContent.trim(); }
  function fire(el, name, detail) { el.dispatchEvent(new CustomEvent(name, { bubbles: true, detail: detail })); }

  /* ---------- overlays: dock-as-sheet and drawers share one backdrop ---------- */
  var NARROW = "(max-width: 1279.98px)"; // keep in step with the .k-dock media query in kit.css
  var scrim = null, overlayReturn = null;
  function isOverlay(el) {
    if (!el || el.hidden) return false;
    if (el.classList.contains("k-dock")) return matchMedia(NARROW).matches;
    return el.classList.contains("k-drawer") && el.classList.contains("is-open") && getComputedStyle(el).position === "fixed";
  }
  function openOverlays() {
    return Array.prototype.filter.call(document.querySelectorAll(".k-dock,.k-drawer.is-open"), isOverlay);
  }
  function updateScrim() {
    if (!scrim) {
      scrim = document.createElement("div"); scrim.className = "k-scrim"; scrim.hidden = true;
      scrim.addEventListener("click", function () { closeOverlays(true); });
      document.body.appendChild(scrim);
    }
    // drawers that are no longer drawers (window got wider) just close quietly
    each(document, ".k-drawer.is-open", function (d) { if (getComputedStyle(d).position !== "fixed") setDrawer(d, false); });
    scrim.hidden = openOverlays().length === 0;
  }
  function closeOverlays(restore) {
    openOverlays().forEach(function (el) { if (el.classList.contains("k-drawer")) setDrawer(el, false); else togglePanel(el, false); });
    if (restore && overlayReturn && document.contains(overlayReturn)) overlayReturn.focus();
    overlayReturn = null;
  }
  function focusIn(el) { var f = el.querySelector('[aria-checked="true"],[aria-current="true"],button:not([disabled]),input,select'); if (f) f.focus({ preventScroll: true }); }

  /* ---------- panels: show/hide a [hidden] panel and keep its opener buttons in step ---------- */
  function togglePanel(el, show) {
    if (typeof el === "string") el = $(el);
    if (!el) return;
    el.hidden = show === undefined ? !el.hidden : !show;
    if (el.id) each(document, '[data-k-open="' + el.id + '"]', function (b) { b.setAttribute("aria-expanded", String(!el.hidden)); });
    if (!el.hidden) { if (isOverlay(el)) overlayReturn = document.activeElement; focusIn(el); }
    updateScrim();
    fire(el, el.hidden ? "k:closed" : "k:opened", {});
  }
  /* drawers: <aside class="k-win k-drawer k-drawer--left" id=...> opened by [data-k-drawer="id"] */
  function setDrawer(el, open) {
    if (typeof el === "string") el = $(el);
    if (!el) return;
    open = open === undefined ? !el.classList.contains("is-open") : open;
    el.classList.toggle("is-open", open);
    if (el.id) each(document, '[data-k-drawer="' + el.id + '"]', function (b) { b.setAttribute("aria-expanded", String(open)); });
    if (open) { overlayReturn = document.activeElement; focusIn(el); }
    if (scrim || open) updateScrim();
  }

  /* ---------- responsive layouts: classes from the element's own width ---------- */
  var BPS = [1200, 1000, 640];
  var ro = window.ResizeObserver ? new ResizeObserver(function (entries) {
    entries.forEach(function (en) { sizeClasses(en.target, en.contentRect.width); });
    updateScrim();
  }) : null;
  function sizeClasses(el, w) {
    BPS.forEach(function (bp) { el.classList.toggle("is-lt-" + bp, w < bp); });
  }

  /* ---------- tabs ---------- */
  function selectTab(tab, focus) {
    var strip = tab.closest("[data-k-tabs]");
    each(strip, ".k-tab", function (t) {
      var on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      var p = t.getAttribute("aria-controls");
      if (p && $(p)) $(p).hidden = !on;
    });
    if (focus) tab.focus();
    fire(strip, "k:tab", { tab: tab, id: tab.getAttribute("aria-controls") });
  }

  /* ---------- menus ---------- */
  var openMenuEl = null, menuReturn = null;
  function closeMenus(restore) {
    if (!openMenuEl) return;
    openMenuEl.hidden = true;
    if (menuReturn) { menuReturn.setAttribute("aria-expanded", "false"); if (restore) menuReturn.focus(); }
    openMenuEl = null; menuReturn = null;
  }
  function openMenu(menu, x, y, opener) {
    if (typeof menu === "string") menu = $(menu);
    if (!menu) return;
    closeMenus();
    menu.hidden = false;
    var w = menu.offsetWidth, h = menu.offsetHeight;
    menu.style.left = Math.max(4, Math.min(x, innerWidth - w - 4)) + "px";
    menu.style.top = Math.max(4, Math.min(y, innerHeight - h - 4)) + "px";
    openMenuEl = menu; menuReturn = opener || null;
    if (opener) opener.setAttribute("aria-expanded", "true");
    var first = menu.querySelector(".k-menu-item");
    if (first) first.focus();
  }
  function menuKeys(e) {
    if (!openMenuEl) return;
    var items = Array.prototype.slice.call(openMenuEl.querySelectorAll(".k-menu-item"));
    var i = items.indexOf(document.activeElement);
    if (e.key === "Escape") { e.preventDefault(); closeMenus(true); }
    else if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    else if (e.key === "Home") { e.preventDefault(); items[0].focus(); }
    else if (e.key === "End") { e.preventDefault(); items[items.length - 1].focus(); }
    else if (e.key === "Tab") closeMenus();
  }

  /* ---------- toasts ---------- */
  function toast(text, opts) {
    opts = opts || {};
    var box = document.querySelector(".k-toasts");
    if (!box) { box = document.createElement("div"); box.className = "k-toasts"; box.setAttribute("aria-live", "polite"); document.body.appendChild(box); }
    var t = document.createElement("div");
    t.className = "k-toast" + (opts.kind ? " k-toast--" + opts.kind : "");
    t.setAttribute("role", opts.kind === "err" ? "alert" : "status");
    var b = document.createElement("b"); b.textContent = opts.title || (opts.kind === "err" ? "ERROR" : opts.kind === "warn" ? "HEADS UP" : "OK");
    var s = document.createElement("span"); s.textContent = text;
    var x = document.createElement("button"); x.className = "k-x"; x.type = "button"; x.setAttribute("aria-label", "Dismiss"); x.textContent = "✕";
    t.append(b, s, x);
    box.appendChild(t);
    function gone() { t.classList.add("is-out"); setTimeout(function () { t.remove(); }, 220); }
    x.onclick = gone;
    setTimeout(gone, opts.ms || 3500);
    return t;
  }

  /* ---------- confirm dialog (Promise<boolean>) ---------- */
  function confirmDialog(opts) {
    opts = opts || {};
    return new Promise(function (resolve) {
      var d = document.createElement("dialog");
      d.className = "k-modal";
      d.innerHTML = '<div class="k-win-hd"><h2 class="k-win-title"></h2><button class="k-x" type="button" value="no" aria-label="Close">✕</button></div>' +
        '<div class="k-win-bd"><p style="margin:0"></p></div><div class="k-modal-actions">' +
        '<button class="k-btn" type="button" value="no"></button><button class="k-btn" type="button" value="yes"></button></div>';
      d.querySelector(".k-win-title").textContent = opts.title || "Are you sure?";
      d.querySelector("p").textContent = opts.text || "";
      var no = d.querySelector('.k-modal-actions [value=no]'), yes = d.querySelector('.k-modal-actions [value=yes]');
      no.textContent = opts.cancel || "Cancel";
      yes.textContent = opts.ok || "OK";
      yes.classList.add(opts.danger ? "k-btn--danger" : "k-btn--primary");
      var result = false;
      d.addEventListener("click", function (e) {
        var b = e.target.closest("button[value]");
        if (b) { result = b.value === "yes"; d.close(); }
      });
      d.addEventListener("close", function () { d.remove(); resolve(result); });
      document.body.appendChild(d);
      d.showModal();
      (opts.danger ? no : yes).focus(); // safe default on destructive prompts
    });
  }

  /* ---------- avatars: rendered portraits (kit/avatars/*.jpg, 192x240) ----------
     Characters: Quaternius (CC0). Every avatar is free to pick: no tiers, no coins.
     A value is a preset id ("wizard"), an image URL, or a data: URL from an upload. */
  var AV_LIST = [
    ["chef-female", "The Cayman Chef"], ["worker-male", "Cash-Only Contractor"], ["casual-male", "1099 Kid"],
    ["casual2-female", "Undeclared Tips"], ["doctor-female-old", "Write-Off Doctor"], ["suit-male", "Shell Company CEO"],
    ["cowboy-male", "Ranch Loophole"], ["old-classy-female", "Swiss Account Grandma"], ["zombie-male", "Deceased Dependent"],
    ["ninja-male", "Audit Dodger"], ["pirate-male", "Offshore Pirate"], ["knight-golden-male", "Gold Bar Hoarder"],
    ["pug", "Dog Claimed as Dependent"], ["witch", "Creative Accountant"], ["wizard", "Wizard of Write-Offs"], ["cow", "Business Expense Cow"]
  ];
  var PRESETS = {};
  AV_LIST.forEach(function (a) { PRESETS[a[0]] = a[1]; });
  /* where the portraits live: next to kit.js, unless the page says otherwise */
  var avBase = (function () {
    var s = document.currentScript && document.currentScript.src;
    return s ? s.replace(/[^\/]*$/, "") + "avatars/" : "avatars/";
  })();
  function avatarURL(id) {
    var inline = window.DisnutsKitAvatarData; // optional {id: dataURL} map for single-file previews
    return (inline && inline[id]) || avBase + id + ".jpg";
  }
  function isImageValue(v) { return typeof v === "string" && /^(data:image\/(png|jpe?g|gif|webp);|https?:\/\/|\/|\.\.?\/|blob:)/i.test(v); }
  /* tiny fallback when an image fails to load: initials on a theme-coloured tile */
  function fallbackSVG(label) {
    var t = String(label || "?").replace(/[^A-Za-z0-9 ]/g, "").split(" ").filter(Boolean).slice(0, 2).map(function (w) { return w[0]; }).join("").toUpperCase() || "?";
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 100" aria-hidden="true"><rect width="80" height="100" style="fill:var(--k-bg2,#222)"/>' +
      '<text x="40" y="60" text-anchor="middle" font-family="Impact,sans-serif" font-size="30" style="fill:var(--k-acc,#9be22d)">' + t + "</text></svg>";
  }
  function renderAvatar(el, value) {
    if (!el) return;
    var src = isImageValue(value) ? value : PRESETS[value] ? avatarURL(value) : null;
    var label = PRESETS[value] || "";
    if (!src) { el.innerHTML = fallbackSVG(label || value); return; }
    var img = document.createElement("img");
    img.alt = ""; img.decoding = "async"; img.draggable = false;
    img.onerror = function () { img.onerror = null; el.innerHTML = fallbackSVG(label); };
    img.src = src;
    var keep = el.querySelectorAll(".k-dot"); // status dots survive a re-render
    el.replaceChildren(img);
    Array.prototype.forEach.call(keep, function (d) { el.appendChild(d); });
  }
  function randomAvatar(not) {
    var ids = Object.keys(PRESETS).filter(function (id) { return id !== not; });
    return ids[Math.floor(Math.random() * ids.length)];
  }
  /* read a picked File into a small portrait data: URL (stays on this machine) */
  function imageToAvatar(file, w, h) {
    w = w || 192; h = h || 240;
    return new Promise(function (resolve, reject) {
      if (!file || !/^image\/(png|jpeg|gif|webp)$/.test(file.type)) return reject(new Error("Pick a PNG, JPEG, GIF or WebP image"));
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        var c = document.createElement("canvas"); c.width = w; c.height = h;
        var s = Math.max(w / img.width, h / img.height), dw = img.width * s, dh = img.height * s;
        c.getContext("2d").drawImage(img, (w - dw) / 2, (h - dh) / 2, dw, dh);
        URL.revokeObjectURL(url);
        resolve(c.toDataURL("image/jpeg", .85));
      };
      img.onerror = function () { URL.revokeObjectURL(url); reject(new Error("Could not read that image")); };
      img.src = url;
    });
  }

  /* ---------- ticker ---------- */
  function setupTicker(t) {
    var track = t.querySelector(".k-ticker-track");
    if (!track || track.dataset.kDone) return;
    track.dataset.kDone = "1";
    var len = track.textContent.length;
    var secs = Math.max(15, Math.round(len / 5));
    track.style.setProperty("--k-tick-time", secs + "s");
    track.style.setProperty("--k-tick-delay", -Math.round(secs * .45) + "s"); // start with text already on screen
  }

  /* ---------- range ---------- */
  function syncRange(r) {
    var min = +r.min || 0, max = r.max === "" ? 100 : +r.max;
    r.style.setProperty("--k-fill", ((r.value - min) / (max - min) * 100) + "%");
    if (r.id) each(document, 'output[for~="' + r.id + '"]', function (o) { o.textContent = r.value + (r.dataset.kUnit || ""); });
  }

  /* ---------- binding ---------- */
  function init(scope) {
    scope = scope || document;
    each(scope, "[data-k-tabs]", function (strip) {
      strip.setAttribute("role", "tablist");
      var tabs = strip.querySelectorAll(".k-tab");
      each(strip, ".k-tab", function (t) {
        t.setAttribute("role", "tab");
        if (!t.hasAttribute("aria-selected")) t.setAttribute("aria-selected", "false");
        t.tabIndex = t.getAttribute("aria-selected") === "true" ? 0 : -1;
      });
      if (!strip.querySelector('[aria-selected="true"]') && tabs[0]) selectTab(tabs[0]);
    });
    each(scope, ".k-seg", function (seg) {
      seg.setAttribute("role", "radiogroup");
      var any = false;
      each(seg, "button", function (b) { b.type = "button"; b.setAttribute("role", "radio"); if (b.getAttribute("aria-checked") === "true") any = true; });
      each(seg, "button", function (b, i) { setRadio(b, b.getAttribute("aria-checked") === "true" || (!any && i === 0)); });
    });
    each(scope, ".k-switch", function (sw) { sw.setAttribute("role", "switch"); if (!sw.hasAttribute("aria-checked")) sw.setAttribute("aria-checked", "false"); if (sw.tagName === "BUTTON") sw.type = "button"; });
    each(scope, ".k-ticker", setupTicker);
    each(scope, ".k-range", syncRange);
    each(scope, "[data-k-avatar]", function (el) { renderAvatar(el, el.getAttribute("data-k-avatar")); });
    each(scope, ".k-layout", function (l) { sizeClasses(l, l.getBoundingClientRect().width); if (ro) ro.observe(l); });
    each(scope, "[data-k-drawer]", function (b) { b.setAttribute("aria-expanded", "false"); b.setAttribute("aria-controls", b.getAttribute("data-k-drawer")); });
    each(scope, ".k-menu", function (m) { m.setAttribute("role", "menu"); each(m, ".k-menu-item", function (i) { i.setAttribute("role", "menuitem"); i.tabIndex = -1; }); });
    each(scope, "[data-k-menu]", function (b) { b.setAttribute("aria-haspopup", "menu"); b.setAttribute("aria-expanded", "false"); });
    syncControls(scope);
  }

  document.addEventListener("click", function (e) {
    var t = e.target;
    var tab = t.closest("[data-k-tabs] .k-tab");
    if (tab) selectTab(tab);

    var radio = t.closest(".k-seg > button");
    if (radio) {
      var seg = radio.parentNode;
      each(seg, "button", function (b) { setRadio(b, b === radio); });
      var key = seg.getAttribute("data-k-setting");
      if (key) set(key, valueOf(radio));
      fire(seg, "k:change", { value: valueOf(radio) });
    }

    var sw = t.closest(".k-switch");
    if (sw) {
      var on = sw.getAttribute("aria-checked") !== "true";
      sw.setAttribute("aria-checked", String(on));
      var sk = sw.getAttribute("data-k-setting");
      if (sk) set(sk, on ? "on" : "off");
      fire(sw, "k:change", { value: on });
    }

    var th = t.closest("[data-k-theme]");
    if (th) set("theme", th.getAttribute("data-k-theme"));

    var pr = t.closest("[data-k-press]");
    if (pr) { pr.setAttribute("aria-pressed", String(pr.getAttribute("aria-pressed") !== "true")); fire(pr, "k:change", { value: pr.getAttribute("aria-pressed") === "true" }); }

    var dr = t.closest("[data-k-drawer]");
    if (dr) setDrawer(dr.getAttribute("data-k-drawer"));
    var dx = t.closest(".k-drawer-x");
    if (dx) setDrawer(dx.closest(".k-drawer"), false);

    var op = t.closest("[data-k-open]");
    if (op) {
      var target = $(op.getAttribute("data-k-open"));
      if (target && target.tagName === "DIALOG") target.showModal();
      else if (target) togglePanel(target);
    }

    var cl = t.closest("[data-k-close]");
    if (cl) {
      var dlg = cl.closest("dialog");
      if (dlg) dlg.close(cl.value || "");
      else { var w = cl.closest(".k-dock,.k-float,.k-win"); if (w) togglePanel(w, false); }
    }

    var mb = t.closest("[data-k-menu]");
    if (mb) {
      var m = $(mb.getAttribute("data-k-menu"));
      if (m && openMenuEl === m) closeMenus();
      else { var r = mb.getBoundingClientRect(); openMenu(m, r.right - (m ? m.offsetWidth || 176 : 176), r.bottom + 4, mb); }
      return;
    }
    if (openMenuEl) {
      var item = t.closest(".k-menu-item");
      if (item && openMenuEl.contains(item) && item.hasAttribute("data-k-tab")) { var tb = $(item.getAttribute("data-k-tab")); closeMenus(); if (tb) selectTab(tb, true); return; }
      if (item && openMenuEl.contains(item)) { fire(openMenuEl, "k:menu", { item: item, value: item.getAttribute("data-value") || item.textContent.trim() }); closeMenus(true); }
      else if (!openMenuEl.contains(t)) closeMenus();
    }

    var ts = t.closest("[data-k-toast]");
    if (ts) toast(ts.getAttribute("data-k-toast"), { kind: ts.getAttribute("data-k-toast-kind") || "" });
  });

  document.addEventListener("contextmenu", function (e) {
    var host = e.target.closest("[data-k-context]");
    if (!host) return;
    e.preventDefault();
    var menu = $(host.getAttribute("data-k-context"));
    if (menu) menu.kitTarget = host;
    openMenu(menu, e.clientX, e.clientY, null);
  });

  document.addEventListener("keydown", function (e) {
    if (openMenuEl) { menuKeys(e); return; }
    if (e.key === "Escape" && openOverlays().length && !document.querySelector("dialog[open]")) { e.preventDefault(); closeOverlays(true); return; }
    var t = e.target;
    // keyboard context menu
    if ((e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey)) && t.closest && t.closest("[data-k-context]")) {
      e.preventDefault();
      var host = t.closest("[data-k-context]"), r = host.getBoundingClientRect(), menu = $(host.getAttribute("data-k-context"));
      if (menu) menu.kitTarget = host;
      openMenu(menu, r.left + 20, r.top + 20, host);
      return;
    }
    // arrow keys inside tab strips and segmented groups
    var group = t.closest && (t.closest("[data-k-tabs]") || t.closest(".k-seg"));
    if (!group) return;
    var isTabs = group.hasAttribute("data-k-tabs");
    var items = Array.prototype.slice.call(group.querySelectorAll(isTabs ? ".k-tab" : "button"));
    var i = items.indexOf(t);
    if (i < 0) return;
    var n = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (e.key === "Home") n = -i; if (e.key === "End") n = items.length - 1 - i;
    if (n === undefined) return;
    e.preventDefault();
    var next = items[(i + n + items.length) % items.length];
    if (isTabs) selectTab(next, true); else { next.focus(); next.click(); }
  });

  document.addEventListener("input", function (e) { if (e.target.classList && e.target.classList.contains("k-range")) syncRange(e.target); });
  addEventListener("resize", function () { closeMenus(); updateScrim(); });
  addEventListener("scroll", function () { closeMenus(); }, true);

  window.DisnutsKit = {
    settings: settings, set: set, toast: toast, confirm: confirmDialog, panel: togglePanel, drawer: setDrawer,
    voice: function (on) { root.setAttribute("data-voice", on ? "on" : "off"); }, // drives the Hot Lunch stall latch
    openMenu: openMenu, closeMenus: closeMenus, init: init,
    avatar: { render: renderAvatar, random: randomAvatar, fromFile: imageToAvatar, url: avatarURL, presets: PRESETS, list: AV_LIST }
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { init(document); });
  else init(document);
})();
