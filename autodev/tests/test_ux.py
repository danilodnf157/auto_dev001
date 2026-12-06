"""UX de verdade, medida por COMPORTAMENTO num navegador real: o que acontece depois de cada clique (resposta, animação, espera),
estados de hover/foco, formulários, navegação, estabilidade do layout — mais o comportamento da base viva `autodev-ui.js`.
Motivo: medir pixel não diz se o produto é fluido, claro e fácil de usar."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from autodev.quality import probe, uxaudit

DESIGN = Path(__file__).resolve().parents[1] / "templates" / "design"
CSS, JS = DESIGN / "autodev-ui.css", DESIGN / "autodev-ui.js"

# ---- página RÍGIDA: tudo que faz um produto parecer morto ----
RIGIDO = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>App</title>
<style>*{transition:none!important}button,a.b,input{outline:none!important}button{background:#fff;border:1px solid #888;padding:10px 16px;color:#111}
.panel{display:none}.panel.on{display:block}a.b{display:inline-block;padding:10px;color:#124}</style></head><body>
<nav><a class="b" href="/">Início</a> <a class="b" href="/b.html">Clientes</a> <a class="b" href="/c.html">Relatórios</a></nav>
<div id="topo"></div><div style="height:380px;background:#e8e8e8;margin:8px">conteúdo principal grande que será empurrado</div>
<button id="t1" onclick="show(1)">Painel</button><button id="t2" onclick="show(2)">Dados</button>
<div id="p1" class="panel on"><h1>Painel</h1><p>Resumo</p></div><div id="p2" class="panel"><h1>Dados</h1><p>Tabela</p></div>
<button id="salvar" onclick="fetch('/api/salvar',{method:'POST',body:'{}'}).then(r=>r.json()).then(()=>{document.getElementById('res').textContent='ok'})">Salvar</button><span id="res"></span>
<form onsubmit="event.preventDefault();fetch('/api/cadastro',{method:'POST',body:'{}'})"><label for="e">E-mail</label><input id="e" type="text"><label for="s">Senha</label><input id="s" type="text">
<button type="submit">Cadastrar</button></form>
<script>function show(n){document.getElementById('p1').className='panel'+(n==1?' on':'');document.getElementById('p2').className='panel'+(n==2?' on':'')}
setTimeout(()=>{const d=document.createElement('div');d.style.height='300px';d.textContent='banner tardio';document.getElementById('topo').appendChild(d)},500)</script>
</body></html>"""

# ---- página FLUIDA: base viva + boas práticas ----
FLUIDO = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>App fluido</title>
<link rel="stylesheet" href="/autodev-ui.css"><style>:root{--ui-accent:#0b7a5b}.panel[hidden]{display:none}</style></head><body>
<nav class="ui-tabs ui-container"><a class="ui-tab" aria-current="page" href="/">Início</a><a class="ui-tab" href="/b.html">Clientes</a><a class="ui-tab" href="/c.html">Relatórios</a></nav>
<main class="ui-container ui-stack">
<div class="ui-tabs" role="tablist"><button class="ui-tab" role="tab" aria-selected="true" id="t1" onclick="show(1)">Painel</button><button class="ui-tab" role="tab" aria-selected="false" id="t2" onclick="show(2)">Dados</button></div>
<section id="p1" class="panel"><h1>Painel</h1><p>Resumo</p></section><section id="p2" class="panel" hidden><h1>Dados</h1><p>Tabela</p></section>
<div class="ui-row"><button class="ui-btn primary" id="salvar" onclick="fetch('/api/salvar',{method:'POST',body:'{}'}).then(r=>r.json()).then(()=>{document.getElementById('res').textContent='Salvo'})">Salvar</button><span id="res" class="ui-muted"></span></div>
<form class="ui-stack" onsubmit="event.preventDefault();if(!this.checkValidity())return;fetch('/api/cadastro',{method:'POST',body:'{}'})">
<div class="ui-field"><label for="e">E-mail</label><input id="e" type="email" required></div><div class="ui-field"><label for="s">Senha</label><input id="s" type="password" required></div>
<button class="ui-btn" type="submit">Cadastrar</button></form></main>
<script src="/autodev-ui.js"></script>
<script>function show(n){for(const i of [1,2]){const p=document.getElementById('p'+i);p.hidden=i!==n;document.getElementById('t'+i).setAttribute('aria-selected',String(i===n))}}</script>
</body></html>"""

SIMPLE = '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>t</title><link rel="stylesheet" href="/autodev-ui.css"></head><body><main id="app" class="ui-container"><button id="b" class="ui-btn">Adicionar</button><div id="lista"></div></main><script src="/autodev-ui.js"></script></body></html>'

HITS = {"salvar": 0, "cadastro": 0}


class H(BaseHTTPRequestHandler):
    pages = {}

    def log_message(self, *a, **k):
        pass

    def _send(self, body, ctype):
        b = body.encode() if isinstance(body, str) else body
        try:
            self.send_response(200); self.send_header("content-type", ctype); self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):
            pass                                                # o navegador fechou antes da resposta lenta: normal

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/autodev-ui.css":
            return self._send(CSS.read_text(), "text/css")
        if p == "/autodev-ui.js":
            return self._send(JS.read_text(), "text/javascript")
        if p == "/api/lento":
            time.sleep(0.9); return self._send("{}", "application/json")
        if p in self.pages:
            return self._send(self.pages[p], "text/html; charset=utf-8")
        self.send_response(404); self.end_headers()

    def do_POST(self):
        n = self.path.strip("/").split("/")[-1]
        HITS[n] = HITS.get(n, 0) + 1
        time.sleep(0.9 if n == "lento" else 0)
        self._send("{}", "application/json")


def serve(pages):
    h = type("HH", (H,), {"pages": pages})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), h); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def kinds(a):
    return {x["kind"] for x in a}


SKIP = probe.available()


@unittest.skipIf(SKIP, "precisa de Playwright")
class Auditoria(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.browser = uxaudit.launch(cls.pw)
        pg = {"/": RIGIDO, "/b.html": RIGIDO.replace("<title>App</title>", "<title>App</title>"), "/c.html": RIGIDO,
              "/fluido.html": FLUIDO, "/b2.html": FLUIDO.replace("App fluido", "Clientes"), "/c2.html": FLUIDO.replace("App fluido", "Relatórios")}
        cls.srv, cls.base = serve(pg)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.srv.shutdown()

    def test_pagina_rigida_tem_os_defeitos_de_experiencia_medidos(self):
        a = uxaudit.audit(self.browser, self.base, ["/"])
        ks = kinds(a)
        for k in ("sem_transicao", "sem_foco_visivel", "troca_abrupta", "sem_indicador_de_espera", "layout_salta", "tipo_de_campo", "nav_sem_posicao"):
            self.assertIn(k, ks, f"{k} não apareceu; achados: {sorted(ks)}")
        por = {x["kind"]: x for x in a}
        self.assertEqual(por["sem_indicador_de_espera"]["severity"], "grave")
        self.assertIn("Salvar", por["sem_indicador_de_espera"]["msg"])            # diz QUAL ação ficou muda
        self.assertIn("Painel", por["troca_abrupta"]["msg"] + por["troca_abrupta"]["msg"])
        self.assertTrue(all(x["page"] == "/" for x in a))

    def test_nunca_grava_nada_no_produto_de_verdade(self):
        before = dict(HITS)
        uxaudit.audit(self.browser, self.base, ["/"])
        self.assertEqual(HITS, before)                                            # POST é interceptado: auditoria não suja o banco do dono

    def test_pagina_fluida_com_a_base_viva_nao_tem_achado_nenhum(self):
        a = uxaudit.audit(self.browser, self.base, ["/fluido.html"])
        self.assertEqual(a, [], json.dumps(a, ensure_ascii=False))

    def test_render_orienta_o_conserto_em_linguagem_de_design(self):
        txt = uxaudit.render(uxaudit.audit(self.browser, self.base, ["/"]))
        self.assertIn("EXPERIÊNCIA DE USO", txt); self.assertIn("sem_indicador_de_espera", txt); self.assertEqual(uxaudit.render([]), "")

    def test_filmstrip_gera_quadros_da_transicao_depois_do_clique(self):
        out = Path(tempfile.mkdtemp())
        fr = uxaudit.filmstrip(self.browser, self.base, "/fluido.html", out)
        self.assertGreaterEqual(len(fr), 3)
        self.assertTrue(all(f.exists() and f.stat().st_size > 500 for f in fr))
        self.assertRegex(fr[0].name, r"\d+ms")                                    # o nome diz em que instante do clique foi tirado


@unittest.skipIf(SKIP, "precisa de Playwright")
class BaseViva(unittest.TestCase):
    """autodev-ui.js: o que o produto ganha SEM escrever uma linha."""
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start(); cls.browser = uxaudit.launch(cls.pw)
        cls.srv, cls.base = serve({"/": SIMPLE})

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.srv.shutdown()

    def page(self, **ctx):
        c = self.browser.new_context(**ctx); self.addCleanup(c.close)
        p = c.new_page(); p.goto(self.base + "/"); return p

    def test_conteudo_que_aparece_depois_de_uma_acao_entra_animado(self):
        p = self.page()
        p.evaluate("() => {document.getElementById('b').onclick=()=>{const d=document.createElement('p');d.id='novo';d.textContent='item';document.getElementById('lista').appendChild(d)}}")
        p.click("#b"); p.wait_for_timeout(30)
        self.assertTrue(p.evaluate("document.getElementById('novo').classList.contains('ui-enter')"))
        self.assertGreaterEqual(p.evaluate("document.getElementById('novo').getAnimations().length"), 1)
        p.wait_for_timeout(450)
        self.assertFalse(p.evaluate("document.getElementById('novo').classList.contains('ui-enter')"))   # limpa depois de animar

    def test_atualizacao_sozinha_sem_acao_do_usuario_nao_pisca(self):
        p = self.page(); p.wait_for_timeout(1200)                                  # passou da janela de intenção
        p.evaluate("const d=document.createElement('p');d.id='poll';document.getElementById('lista').appendChild(d)"); p.wait_for_timeout(50)
        self.assertFalse(p.evaluate("document.getElementById('poll').classList.contains('ui-enter')"))

    def test_painel_que_aparece_por_hidden_ou_classe_tambem_anima(self):
        p = self.page()
        p.evaluate("const s=document.createElement('section');s.id='sec';s.hidden=true;s.textContent='x';document.getElementById('app').appendChild(s)"); p.wait_for_timeout(1100)
        p.evaluate("() => {document.getElementById('b').onclick=()=>{document.getElementById('sec').hidden=false}}")
        p.click("#b"); p.wait_for_timeout(40)
        self.assertTrue(p.evaluate("document.getElementById('sec').classList.contains('ui-enter')"))

    def test_botao_que_dispara_requisicao_lenta_fica_ocupado_e_nao_envia_duas_vezes(self):
        p = self.page()
        p.evaluate("() => {window.n=0;document.getElementById('b').onclick=()=>{window.n++;fetch('/api/lento',{method:'POST'})}}")
        p.click("#b"); p.wait_for_timeout(300)
        self.assertEqual(p.get_attribute("#b", "aria-busy"), "true")
        self.assertTrue(p.evaluate("!!document.querySelector('.ui-progress')"))     # barra fina de progresso no topo
        p.click("#b", force=True); p.click("#b", force=True)
        self.assertEqual(p.evaluate("window.n"), 1)                                 # clique repetido durante a espera é ignorado
        p.wait_for_timeout(1100)
        self.assertIsNone(p.get_attribute("#b", "aria-busy"))
        self.assertFalse(p.evaluate("!!document.querySelector('.ui-progress')"))

    def test_requisicao_rapida_nao_pisca_spinner(self):
        p = self.page()
        p.evaluate("() => {document.getElementById('b').onclick=()=>fetch('/api/rapido',{method:'POST'})}")
        p.click("#b"); p.wait_for_timeout(60)
        self.assertIsNone(p.get_attribute("#b", "aria-busy"))

    def test_toast_aparece_com_papel_certo_e_some_sozinho(self):
        p = self.page()
        p.evaluate("AutodevUI.toast('Salvo com sucesso',{ms:300})"); p.wait_for_timeout(60)
        self.assertEqual(p.get_attribute(".ui-toast", "role"), "status")
        p.evaluate("AutodevUI.toast('Falhou',{type:'err',ms:300})")
        self.assertEqual(p.evaluate("[...document.querySelectorAll('.ui-toast')].map(e=>e.getAttribute('role')).join()"), "status,alert")
        p.wait_for_timeout(900)
        self.assertEqual(p.evaluate("document.querySelectorAll('.ui-toast').length"), 0)

    def test_quem_prefere_menos_movimento_nao_recebe_animacao(self):
        p = self.page(reduced_motion="reduce")
        p.evaluate("() => {document.getElementById('b').onclick=()=>{const d=document.createElement('p');d.id='novo';document.getElementById('lista').appendChild(d)}}")
        p.click("#b"); p.wait_for_timeout(40)
        self.assertFalse(p.evaluate("document.getElementById('novo').classList.contains('ui-enter')"))

    def test_carregar_duas_vezes_nao_duplica(self):
        p = self.page()
        p.evaluate(f"{JS.read_text()!r}.length && eval({JS.read_text()!r})")
        p.evaluate("() => {document.getElementById('b').onclick=()=>fetch('/api/lento',{method:'POST'})}")
        p.click("#b"); p.wait_for_timeout(300)
        self.assertEqual(p.evaluate("document.querySelectorAll('.ui-progress').length"), 1)

    def test_api_transicao_usa_view_transitions_quando_existe_e_sempre_atualiza(self):
        p = self.page()
        p.evaluate("window.ok=0;AutodevUI.transition(()=>{window.ok++})"); p.wait_for_timeout(400)
        self.assertEqual(p.evaluate("window.ok"), 1)


class Estatico(unittest.TestCase):
    def test_css_tem_movimento_e_estados_sem_tocar_na_pagina(self):
        css = CSS.read_text()
        for tok in ("--ui-dur-s", "--ui-dur-m", "--ui-ease", ".ui-enter", ".ui-skeleton", ".ui-toast", ".ui-progress", ".ui-busy", "@view-transition",
                    "prefers-reduced-motion", ":active", "transition:", "dialog"):
            self.assertIn(tok, css, tok)
        import re
        self.assertNotRegex(css, r"(?m)^\s*(body|html|\*)\s*\{")

    def test_js_so_usa_navegador_e_expoe_a_api(self):
        js = JS.read_text()
        for tok in ("window.AutodevUI", "toast", "busy", "transition", "prefers-reduced-motion", "MutationObserver"):
            self.assertIn(tok, js, tok)
        self.assertLess(len(js), 9000)
        self.assertNotIn("eval(", js)


if __name__ == "__main__":
    unittest.main()
