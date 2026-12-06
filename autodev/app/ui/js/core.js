// O NÚCLEO da tela: estado global, helpers (`$`, `el`), ícones SVG e o sprite.
// Faz parte de UM programa só (scripts clássicos carregados em ordem por index.html): as funções e `let/const` do topo são compartilhadas.
"use strict";
{ const sh = new URLSearchParams(location.search).get("shot"); if (sh) document.write('<img src="/api/slow?s=' + encodeURIComponent(sh) + '" width="1" height="1" style="position:absolute">'); }
const $ = id => document.getElementById(id);
let P = localStorage.getItem("proj") || "", S = null, O = null, since = 0, seen = new Set(), cur = null, running = false, wasRunning = null, lostCount = 0, autoDone = false;
let skew = 0, allOpen = false, unread = 0, firstLoad = true, view = localStorage.getItem("view") || "proj", lastAction = null, acts = [];
function el(tag, cls, text){ const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
/* ---------- ícones SVG (sprite inline) ---------- */
const SVGNS = "http://www.w3.org/2000/svg";
function ic(name, cls){ const s = document.createElementNS(SVGNS, "svg"); s.setAttribute("class", "i" + (cls ? " " + cls : "")); s.setAttribute("aria-hidden", "true"); const u = document.createElementNS(SVGNS, "use"); u.setAttribute("href", "#i-" + name); s.appendChild(u); return s; }
function btn(label, icon, cls, fn){
  const b = el("button", "btn" + (cls ? " " + cls : "")); if (icon) b.appendChild(ic(icon)); if (label) b.appendChild(el("span", "", label));
  if (fn) b.onclick = async ev => { if (b.classList.contains("busy")) return; b.classList.add("busy"); try { await fn(ev); } finally { b.classList.remove("busy"); } };
  return b;
}
function label(icon, text, cls){ const s = el("span", cls || ""); s.appendChild(ic(icon, "sm")); s.appendChild(document.createTextNode(" " + text)); return s; }
const now = () => Date.now() / 1000 + skew;
function hhmmss(t){ return new Date(t * 1000).toLocaleTimeString("pt-BR"); }
function secs(s){ s = Math.max(0, Math.round(s)); return s >= 3600 ? Math.floor(s / 3600) + "h" + String(Math.floor(s % 3600 / 60)).padStart(2, "0") : s >= 60 ? Math.floor(s / 60) + "min " + (s % 60) + "s" : s + "s"; }
function toast(t, ok, icon){
  const kind = ok === "info" ? "info" : ok ? "ok" : "", box = $("toast"), e = el("div", "tst " + kind);
  const host = $("prefs").open ? $("prefs") : document.body; if (box.parentNode !== host) host.appendChild(box);   // aviso por cima da janela de ajustes
  e.append(ic(icon || (kind === "ok" ? "check-c" : kind === "info" ? "alert" : "x-c")), el("span", "", t), el("i"));
  box.appendChild(e); while (box.children.length > 4) box.firstChild.remove();
  setTimeout(() => { e.style.transition = "opacity .25s"; e.style.opacity = "0"; setTimeout(() => e.remove(), 260); }, 6000);
}
function ask(title, msg, okLabel, danger){
  return new Promise(res => {
    const d = $("dlg2"); $("askt").textContent = title; $("askm").textContent = msg; const y = $("askyes"); y.textContent = okLabel || "Confirmar"; y.className = "btn " + (danger ? "danger" : "primary");
    const done = v => { d.close(); res(v); }; y.onclick = () => done(true); $("askno").onclick = () => done(false); d.oncancel = () => res(false); d.showModal();
  });
}
async function api(path, body, memo){            // memo: guarda a última resposta; o servidor responde 304 se nada mudou
  try {
    const r = await fetch(path, body !== undefined ? {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(body)}
      : memo && memo.path === path && memo.tag ? {headers: {"if-none-match": memo.tag}} : {});
    lostCount = 0; $("lost").style.display = "none"; $("srvdot").className = ""; $("conn").classList.add("hide");
    if (memo && r.status === 304) return {...memo.data, now: now()};
    const data = await r.json();
    if (memo) Object.assign(memo, {path, data, tag: r.ok ? r.headers.get("etag") : null});
    return data;
  } catch (e) {
    lostCount++; if (lostCount >= 2) { $("lost").style.display = "block"; $("srvdot").className = "off"; }
    $("connmsg").textContent = "tentando de novo…"; return {erro: String(e), _offline: true};
  }
}
const report = o => fetch("/api/ui-error", {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(o)}).catch(() => {});
addEventListener("error", e => report({msg: e.message, src: e.filename, line: e.lineno}));
addEventListener("unhandledrejection", e => report({promise: String(e.reason)}));
window.AUTODEV_STATE = () => ({project: P, view, estado: S && {runner: S.runner, counts: S.counts, active: S.active, suite: S.suite},
  conversaUltimasLinhas: Array.from($("tlc").children).slice(-25).map(c => c.textContent.slice(0, 300))});
window.AUTODEV_SCREENSHOT = () => null;
function setFav(color){ $("fav").href = "data:image/svg+xml," + encodeURIComponent("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><rect width='64' height='64' rx='16' fill='#11151c'/><circle cx='32' cy='32' r='15' fill='none' stroke='#0a84ff' stroke-width='5' stroke-dasharray='7 5'/><circle cx='32' cy='32' r='6' fill='" + color + "'/></svg>"); }

/* markdown mínimo e seguro (só textContent) */
function inline(parent, text){
  text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).forEach(part => {
    if (!part) return;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) parent.appendChild(el("code", "", part.slice(1, -1)));
    else if (part.startsWith("**") && part.endsWith("**") && part.length > 4) parent.appendChild(el("b", "", part.slice(2, -2)));
    else parent.appendChild(document.createTextNode(part));
  });
}
function md(text){
  const box = el("div", "say"); box.appendChild(el("div", "lab", "O agente respondeu"));
  text.split(/```[a-z]*\n?/).forEach((chunk, i) => {
    if (i % 2) { box.appendChild(el("pre", "", chunk.replace(/\n$/, ""))); return; }
    chunk.split(/\n{2,}/).forEach(par => {
      par = par.trim(); if (!par) return;
      const lines = par.split("\n");
      if (lines.every(l => /^\s*[-*]\s+/.test(l))) { const ul = el("ul"); lines.forEach(l => { const li = el("li"); inline(li, l.replace(/^\s*[-*]\s+/, "")); ul.appendChild(li); }); box.appendChild(ul); }
      else { const p = el("p"); lines.forEach((l, k) => { if (k) p.appendChild(el("br")); inline(p, l); }); box.appendChild(p); }
    });
  });
  return box;
}
