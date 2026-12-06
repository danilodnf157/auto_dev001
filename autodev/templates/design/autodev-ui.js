/* autodev-ui.js — comportamento de interface do AutoDev (instalado por código em todo produto web; NÃO edite: é restaurado).
   Dá a qualquer produto, sem escrever nada: (1) conteúdo que aparece por ação do usuário entra suave; (2) botão que dispara requisição
   lenta fica "ocupado" (e não envia duas vezes) + barra fina de progresso no topo; (3) AutodevUI.toast / busy / transition.
   Respeita prefers-reduced-motion. Atualização automática (polling) NUNCA anima: só reage a ação do usuário nos últimos 900 ms. */
(function () {
  "use strict";
  if (window.AutodevUI) return;
  var doc = document, root = doc.documentElement;
  var reduce = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };
  var lastIntent = 0, lastBtn = null;
  var BTN = "button,[type=submit],[type=button],a,[role=button],[role=tab],summary";

  function onIntent(e) {
    lastIntent = Date.now();
    var t = e.target && e.target.closest ? e.target.closest(BTN) : null;
    if (t) lastBtn = t; else if (e.type === "submit" && e.submitter) lastBtn = e.submitter;
  }
  ["pointerdown", "keydown", "change", "submit"].forEach(function (n) { addEventListener(n, onIntent, true); });

  /* ---- (1) entrada suave ---- */
  var SKIP = /^(SCRIPT|STYLE|LINK|META|TEMPLATE|NOSCRIPT|CANVAS|DIALOG|OPTION|TR|TD|TH|TBODY|THEAD|LI|COL)$/;
  var seen = new WeakMap();
  function rendered(el) { return el.offsetParent !== null || (el.getClientRects && el.getClientRects().length > 0); }
  function enter(el) {
    if (el.classList.contains("ui-enter") || el.closest("[data-ui-static],.ui-toasts,.ui-progress")) return;
    el.classList.add("ui-enter");
    var done = function (ev) { if (ev.target !== el) return; el.classList.remove("ui-enter"); el.removeEventListener("animationend", done); };
    el.addEventListener("animationend", done);
    setTimeout(function () { el.classList.remove("ui-enter"); }, 600);
  }
  function prime() {
    var q = doc.querySelectorAll("[hidden],[role=tabpanel],[aria-hidden=true],section,article,main>div,.panel,.tab-pane,[class*=panel],[class*=view]");
    for (var i = 0; i < q.length && i < 300; i++) seen.set(q[i], rendered(q[i]));
  }
  var mo = new MutationObserver(function (list) {
    if (reduce.matches || Date.now() - lastIntent > 900) {
      for (var k = 0; k < list.length; k++) {                          // só aprende o estado (visível ou não) para animar a próxima abertura
        var mk = list[k];
        if (mk.type === "attributes") seen.set(mk.target, rendered(mk.target));
        else mk.addedNodes.forEach(function (a) { if (a.nodeType === 1) seen.set(a, rendered(a)); });
      }
      return;
    }
    var n = 0;
    list.forEach(function (m) {
      if (m.type === "childList") {
        m.addedNodes.forEach(function (el) {
          if (el.nodeType !== 1) return;
          if (!rendered(el)) { seen.set(el, false); return; }        // nasce escondido (aba/painel): anima quando for aberto
          if (!SKIP.test(el.tagName) && n < 12) { n++; enter(el); }
        });
      } else if (m.type === "attributes" && m.target.nodeType === 1) {
        var el = m.target, now = rendered(el), was = seen.get(el);
        seen.set(el, now);
        if (was === false && now && n < 12 && !SKIP.test(el.tagName)) { n++; enter(el); }
      }
    });
  });
  function start() {
    prime();
    mo.observe(root, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "class", "style", "aria-hidden"] });
  }
  if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", start); else start();

  /* ---- (2) espera: botão ocupado + barra de progresso ---- */
  var inflight = 0, barTimer = null, bar = null;
  function barOn() {
    inflight++;
    if (!barTimer && !bar) barTimer = setTimeout(function () {
      barTimer = null;
      if (inflight > 0 && !bar) { bar = doc.createElement("div"); bar.className = "ui-progress"; bar.setAttribute("role", "progressbar"); bar.setAttribute("aria-label", "Carregando"); (doc.body || root).appendChild(bar); }
    }, 250);
  }
  function barOff() {
    inflight = Math.max(0, inflight - 1);
    if (inflight === 0) { clearTimeout(barTimer); barTimer = null; if (bar) { bar.remove(); bar = null; } }
  }
  function busy(el, promise) {
    if (!el || !promise || !promise.then) return promise;
    var n = (el.__uiBusy || 0) + 1; el.__uiBusy = n;
    var t = setTimeout(function () { if (el.__uiBusy > 0) { el.classList.add("ui-busy"); el.setAttribute("aria-busy", "true"); } }, 140);
    var end = function () {
      el.__uiBusy = Math.max(0, (el.__uiBusy || 1) - 1);
      if (el.__uiBusy === 0) { clearTimeout(t); el.classList.remove("ui-busy"); el.removeAttribute("aria-busy"); }
    };
    promise.then(end, end);
    return promise;
  }
  addEventListener("click", function (e) {            // clique repetido durante a espera é ignorado (nada de enviar duas vezes)
    var b = e.target && e.target.closest ? e.target.closest(".ui-busy") : null;
    if (b) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  var realFetch = window.fetch;
  if (realFetch) window.fetch = function () {
    var p = realFetch.apply(this, arguments);
    var b = Date.now() - lastIntent < 500 && lastBtn && lastBtn.isConnected && !/^(A|SUMMARY)$/.test(lastBtn.tagName) ? lastBtn : null;
    barOn();
    p.then(barOff, barOff);
    if (b) busy(b, p);
    return p;
  };

  /* ---- (3) API ---- */
  function toast(msg, opt) {
    opt = opt || {};
    var box = doc.querySelector(".ui-toasts");
    if (!box) { box = doc.createElement("div"); box.className = "ui-toasts"; (doc.body || root).appendChild(box); }
    var el = doc.createElement("div");
    el.className = "ui-toast" + (opt.type ? " " + opt.type : "");
    el.setAttribute("role", opt.type === "err" ? "alert" : "status");
    el.textContent = String(msg);
    var close = function () { if (!el.parentNode) return; el.classList.add("leaving"); setTimeout(function () { el.remove(); }, 240); };
    el.addEventListener("click", close);
    box.appendChild(el);
    setTimeout(close, opt.ms || 4000);
    return el;
  }
  function transition(update) {
    if (!reduce.matches && doc.startViewTransition) { try { return doc.startViewTransition(update).finished; } catch (e) { /* cai no caminho simples */ } }
    update(); return Promise.resolve();
  }
  window.AutodevUI = { version: 1, toast: toast, busy: busy, transition: transition };
})();
