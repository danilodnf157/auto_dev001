/* autodev-feedback.js — botão de feedback (padrão AutoDev, inspirado no motor-217 do archi2).
   Aba fixa e SEMPRE visível na borda direita; abre um modal com caixa de texto; salva sozinho a cada pausa na digitação;
   leva junto o contexto do que a pessoa via (página, tela, estado do projeto, imagem). Sem login, sem dependências.
   O produto pode expor (opcional, mas recomendado):
     window.AUTODEV_STATE()       -> objeto JSON com o estado atual (ex.: a fase/cena/projeto aberto)
     window.AUTODEV_SCREENSHOT()  -> dataURL jpeg da vista (para WebGL: renderize e leia o canvas na mesma chamada)
   E pode chamar window.AutodevFeedback.novo() quando a pessoa começar OUTRO projeto (o próximo envio cria outro feedback). */
(function () {
  "use strict";
  if (window.AutodevFeedback) return;
  var ENDPOINT = "/api/feedback";
  var LS = "autodev_feedback_v1";
  var saved = {};
  try { saved = JSON.parse(localStorage.getItem(LS) || "{}"); } catch (e) { saved = {}; }
  var timer = null, enviando = false, sujo = false;

  function el(tag, css, html) { var e = document.createElement(tag); if (css) e.style.cssText = css; if (html) e.innerHTML = html; return e; }

  var aba = el("button",
    "position:fixed;right:0;top:50%;transform:translateY(-50%) rotate(-90deg);transform-origin:100% 100%;margin-right:0;z-index:2147483000;" +
    "padding:8px 14px;border:0;border-radius:8px 8px 0 0;background:#1d4ed8;color:#fff;font:600 13px system-ui,sans-serif;cursor:pointer;" +
    "box-shadow:0 2px 8px rgba(0,0,0,.35)", "Feedback");
  aba.id = "autodev-feedback-tab"; aba.type = "button"; aba.setAttribute("aria-label", "Enviar feedback");

  var fundo = el("div", "position:fixed;inset:0;z-index:2147483001;background:rgba(0,0,0,.55);display:none;align-items:center;justify-content:center;");
  var caixa = el("div", "width:min(520px,92vw);max-height:90vh;overflow:auto;background:#fff;color:#111;border-radius:12px;padding:18px;font:14px system-ui,sans-serif;box-shadow:0 10px 40px rgba(0,0,0,.5)");
  caixa.innerHTML =
    '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px"><strong style="font-size:16px">O que está errado?</strong>' +
    '<button type="button" data-fb="fechar" style="border:0;background:none;font-size:20px;cursor:pointer" aria-label="Fechar">×</button></div>' +
    '<textarea data-fb="texto" rows="5" maxlength="8000" placeholder="Descreva o problema ou a ideia." style="width:100%;box-sizing:border-box;padding:8px;border:1px solid #bbb;border-radius:8px;font:inherit"></textarea>' +
    '<textarea data-fb="esperado" rows="2" maxlength="2000" placeholder="O que você esperava que acontecesse? (opcional)" style="width:100%;box-sizing:border-box;margin-top:8px;padding:8px;border:1px solid #bbb;border-radius:8px;font:inherit"></textarea>' +
    '<label style="display:block;margin-top:8px;font-size:12px"><input type="checkbox" data-fb="imagem" checked> Anexar imagem da tela e o estado do projeto</label>' +
    '<p style="font-size:12px;color:#555;margin:8px 0">Salvo automaticamente enquanto você escreve. Um feedback novo só começa quando você criar outro projeto. Nada de nome, e-mail ou login é guardado.</p>' +
    '<div style="display:flex;justify-content:space-between;align-items:center"><span data-fb="status" style="font-size:12px;color:#555">Ainda nada enviado.</span>' +
    '<button type="button" data-fb="novo" style="border:1px solid #bbb;background:#f5f5f5;border-radius:8px;padding:5px 10px;cursor:pointer">Começar outro</button></div>';
  fundo.appendChild(caixa);

  function q(n) { return caixa.querySelector('[data-fb="' + n + '"]'); }
  function status(msg) { q("status").textContent = msg; }

  function contexto() {
    var ctx = { page: location.pathname + location.search, screen: { largura: innerWidth, altura: innerHeight, toque: "ontouchstart" in window } };
    if (!q("imagem").checked) return ctx;
    try { if (typeof window.AUTODEV_STATE === "function") ctx.state = window.AUTODEV_STATE(); } catch (e) { ctx.stateErro = String(e); }
    try {
      var shot = typeof window.AUTODEV_SCREENSHOT === "function" ? window.AUTODEV_SCREENSHOT() : null;
      if (!shot) { var c = document.querySelector("canvas"); if (c) shot = c.toDataURL("image/jpeg", 0.6); }
      if (shot && shot.length < 400000) ctx.screenshot = shot;
    } catch (e) { ctx.screenshotErro = String(e); }
    return ctx;
  }

  function enviar() {
    if (enviando) { sujo = true; return; }
    var texto = q("texto").value.trim();
    if (!texto) return;
    enviando = true; sujo = false; status("Salvando…");
    var corpo = contexto(); corpo.text = texto; corpo.expected = q("esperado").value.trim(); if (saved.id) corpo.id = saved.id;
    var h = { "Content-Type": "application/json" }; if (saved.key) h["X-Feedback-Key"] = saved.key;
    fetch(ENDPOINT, { method: "POST", headers: h, body: JSON.stringify(corpo) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (r) {
        if (!r.ok) throw new Error(r.j && r.j.erro || "falha");
        if (r.j.id) { saved.id = r.j.id; if (r.j.key) saved.key = r.j.key; localStorage.setItem(LS, JSON.stringify(saved)); }
        status("Salvo ✓ " + new Date().toLocaleTimeString());
      })
      .catch(function (e) { status("Não consegui salvar (" + e.message + "). Vou tentar de novo."); sujo = true; })
      .then(function () { enviando = false; if (sujo) agendar(); });
  }
  function agendar() { clearTimeout(timer); timer = setTimeout(enviar, 800); }

  function abrir() { fundo.style.display = "flex"; q("texto").focus(); }
  function fechar() { fundo.style.display = "none"; clearTimeout(timer); enviar(); }
  function novo() { saved = {}; try { localStorage.removeItem(LS); } catch (e) {} q("texto").value = ""; q("esperado").value = ""; status("Novo feedback: o próximo texto cria outro registro."); }

  aba.addEventListener("click", abrir);
  fundo.addEventListener("click", function (e) { if (e.target === fundo) fechar(); });
  caixa.addEventListener("click", function (e) {
    var a = e.target && e.target.getAttribute && e.target.getAttribute("data-fb");
    if (a === "fechar") fechar(); else if (a === "novo") novo();
  });
  caixa.addEventListener("input", agendar);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && fundo.style.display === "flex") { e.stopPropagation(); fechar(); } }, true);
  caixa.addEventListener("keydown", function (e) { e.stopPropagation(); });   // não deixa WASD/atalhos do produto roubarem a digitação
  caixa.addEventListener("keyup", function (e) { e.stopPropagation(); });

  function montar() { document.body.appendChild(aba); document.body.appendChild(fundo); }
  if (document.body) montar(); else document.addEventListener("DOMContentLoaded", montar);
  window.AutodevFeedback = { abrir: abrir, fechar: fechar, novo: novo, enviar: enviar };
})();
