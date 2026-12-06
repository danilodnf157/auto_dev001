/* autodev-errors.js  ERROS VISIVEIS (regra imutavel do AutoDev). Nenhum erro some em silencio: o que quebra aparece
   num painel vermelho FIXO, com a mensagem real, para quem esta usando e para quem esta testando.
   Captura: window.onerror (inclui script/imagem que nao carregou), unhandledrejection, console.error, fetch e XHR com
   status >= 400 ou falha de rede. Acumula ate 5 (repetidos viram "n"), dispensavel, com "copiar".
   Envia tambem ao servidor de feedback (/api/feedback), se existir. O produto pode reportar erros tratados por ele:
     window.AutodevErrors.report("POST /api/generate  401: chave invalida") */
(function () {
  "use strict";
  if (window.AutodevErrors) return;
  var MAX = 5, MAX_ENVIOS = 10, itens = [], envios = 0, enviados = {}, painel = null, lista = null, titulo = null, reportando = false;
  var nativoFetch = window.fetch, nativoConsoleError = console.error;

  function el(tag, css, txt) { var e = document.createElement(tag); if (css) e.style.cssText = css; if (txt != null) e.textContent = txt; return e; }
  function curto(s, n) { s = String(s == null ? "" : s); return s.length > n ? s.slice(0, n) + "\u2026" : s; }
  function ehNosso(url) { return /\/api\/feedback(\/|$|\?)/.test(String(url || "")); }

  function montar() {
    if (painel || !document.body) return;
    painel = el("div", "position:fixed;left:12px;bottom:12px;z-index:2147483002;width:min(460px,calc(100vw - 24px));max-height:45vh;display:none;flex-direction:column;" +
      "background:#3b0d0d;color:#ffe4e4;border:1px solid #ef4444;border-radius:10px;box-shadow:0 8px 30px rgba(0,0,0,.55);font:13px/1.4 system-ui,sans-serif");
    painel.id = "autodev-errors-panel"; painel.setAttribute("role", "alert"); painel.setAttribute("data-autodev-errors", "");
    var topo = el("div", "display:flex;align-items:center;gap:8px;padding:8px 10px;border-bottom:1px solid #7f1d1d");
    titulo = el("strong", "flex:1;font-size:13px", "Erros");
    function botao(txt, acao, rotulo) {
      var b = el("button", "border:1px solid #ef4444;background:#7f1d1d;color:#fff;border-radius:6px;padding:2px 8px;cursor:pointer;font:inherit;font-size:12px", txt);
      b.type = "button"; b.setAttribute("aria-label", rotulo); b.addEventListener("click", acao); return b;
    }
    topo.appendChild(titulo);
    topo.appendChild(botao("copiar", copiar, "Copiar erros"));
    topo.appendChild(botao("limpar", limpar, "Limpar erros"));
    topo.appendChild(botao("\u00d7", fechar, "Dispensar painel"));
    lista = el("div", "overflow:auto;padding:6px 10px;display:flex;flex-direction:column;gap:6px");
    painel.appendChild(topo); painel.appendChild(lista);
    document.body.appendChild(painel);
  }

  function desenhar() {
    montar(); if (!painel) return;
    lista.textContent = "";
    itens.forEach(function (i) {
      var linha = el("div", "word-break:break-word;padding:4px 6px;background:#4c1212;border-radius:6px");
      linha.appendChild(el("span", "color:#fca5a5;font-size:11px", i.hora + (i.vezes > 1 ? "  \u00d7" + i.vezes : "") + "  "));
      linha.appendChild(document.createTextNode(i.msg));
      lista.appendChild(linha);
    });
    titulo.textContent = "\u26a0 " + itens.length + (itens.length === 1 ? " erro" : " erros") + " nesta p\u00e1gina";
    painel.style.display = itens.length ? "flex" : "none";
  }

  function copiar() {
    var t = itens.map(function (i) { return "[" + i.hora + "] " + i.msg; }).join("\n");
    try { navigator.clipboard.writeText(t); } catch (e) {
      var a = document.createElement("textarea"); a.value = t; document.body.appendChild(a); a.select();
      try { document.execCommand("copy"); } catch (e2) {} a.remove();
    }
  }
  function limpar() { itens = []; desenhar(); }
  function fechar() { if (painel) painel.style.display = "none"; }

  function enviar(msg, extra) {
    if (envios >= MAX_ENVIOS || enviados[msg] || !nativoFetch) return;
    enviados[msg] = 1; envios++;
    var corpo = { text: "[erro autom\u00e1tico] " + curto(msg, 7000), expected: "", page: location.pathname + location.search,
                  screen: { largura: innerWidth, altura: innerHeight }, state: { kind: "error", mensagem: curto(msg, 2000), detalhe: extra || null } };
    try { nativoFetch.call(window, "/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) }).catch(function () {}); } catch (e) {}
  }

  function report(msg, extra) {
    if (reportando) return;                       // nunca entra em la\u00e7o com o pr\u00f3prio painel
    reportando = true;
    try {
      msg = curto(msg, 600);
      var ultimo = itens.filter(function (i) { return i.msg === msg; })[0];
      if (ultimo) { ultimo.vezes++; ultimo.hora = new Date().toLocaleTimeString(); }
      else { itens.push({ msg: msg, vezes: 1, hora: new Date().toLocaleTimeString() }); while (itens.length > MAX) itens.shift(); }
      desenhar(); enviar(msg, extra);
    } finally { reportando = false; }
  }

  window.addEventListener("error", function (e) {
    var t = e.target;
    if (t && t !== window && (t.src || t.href)) { report("N\u00e3o carregou: " + (t.src || t.href)); return; }
    report("Erro de JavaScript: " + (e.message || "desconhecido") + (e.filename ? " (" + e.filename.split("/").pop() + ":" + e.lineno + ")" : ""), e.error && e.error.stack ? curto(e.error.stack, 1500) : null);
  }, true);
  window.addEventListener("unhandledrejection", function (e) {
    var r = e.reason; report("Promessa rejeitada: " + (r && r.message ? r.message : String(r)), r && r.stack ? curto(r.stack, 1500) : null);
  });
  console.error = function () {
    try { report("console.error: " + Array.prototype.map.call(arguments, function (a) { return a && a.message ? a.message : (typeof a === "object" ? JSON.stringify(a) : String(a)); }).join(" ")); } catch (e) {}
    return nativoConsoleError.apply(console, arguments);
  };

  function descrever(metodo, url, status, corpo) {
    var p; try { p = new URL(url, location.href).pathname; } catch (e) { p = url; }
    var detalhe = "", c = String(corpo || "").trim();
    try { var j = JSON.parse(c); detalhe = j.erro || j.error || j.message || ""; if (typeof detalhe === "object") detalhe = JSON.stringify(detalhe); }
    catch (e) { detalhe = c.charAt(0) === "<" ? "" : curto(c.replace(/\s+/g, " "), 160); }      // pagina HTML de erro do servidor e ruido: nao mostra
    return metodo + " " + p + " \u2192 " + status + (detalhe ? ": " + curto(detalhe, 240) : "");
  }

  if (nativoFetch) {
    window.fetch = function (input, init) {
      var url = typeof input === "string" ? input : (input && input.url) || "", metodo = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
      var p = nativoFetch.apply(this, arguments);
      if (ehNosso(url)) return p;
      return p.then(function (r) {
        if (r.status >= 400) { r.clone().text().then(function (t) { report(descrever(metodo, url, r.status, t)); }, function () { report(descrever(metodo, url, r.status, "")); }); }
        return r;
      }, function (e) {
        var path; try { path = new URL(url, location.href).pathname; } catch (x) { path = url; }
        report(metodo + " " + path + " \u2192 falha de rede: " + (e && e.message ? e.message : e)); throw e;
      });
    };
  }
  var XHR = window.XMLHttpRequest;
  if (XHR && XHR.prototype) {
    var abrir = XHR.prototype.open, mandar = XHR.prototype.send;
    XHR.prototype.open = function (m, u) { this.__ade = { m: String(m || "GET").toUpperCase(), u: u }; return abrir.apply(this, arguments); };
    XHR.prototype.send = function () {
      var x = this;
      x.addEventListener("loadend", function () {
        var i = x.__ade; if (!i || ehNosso(i.u)) return;
        if (x.status >= 400) report(descrever(i.m, i.u, x.status, typeof x.responseText === "string" ? x.responseText : ""));
        else if (x.status === 0 && !x.__abortado) report(i.m + " " + i.u + " \u2192 falha de rede");
      });
      x.addEventListener("abort", function () { x.__abortado = true; });
      return mandar.apply(this, arguments);
    };
  }

  if (document.body) montar(); else document.addEventListener("DOMContentLoaded", montar);
  window.AutodevErrors = { report: report, list: function () { return itens.slice(); }, clear: limpar };
})();
