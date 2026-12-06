"""Sonda de uso real e regra imutável de ERROS VISÍVEIS, provadas num Firefox de verdade (Playwright) contra páginas locais."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))   # testes nunca tocam ~/.autodev

import json
import subprocess
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from autodev.core.project import Project
from autodev.quality import invariants, probe

ROOT = Path(__file__).resolve().parents[2]
WIDGET = ROOT / "autodev" / "templates" / "errors" / "autodev-errors.js"
SKIP = probe.available()

HEAD = '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{t}</title>' \
       '<link rel="stylesheet" href="/autodev-ui.css"><style>:root{{--ui-accent:#0b7a5b}}</style></head>'
HEALTHY = {      # saudável DE VERDADE: sem erro de JS e também com a base de interface (controles estilizados, rótulo, título, idioma, viewport)
    "index.html": HEAD.format(t="Loja") + '<body><main class="ui-container ui-stack"><h1>Minha loja de plantas</h1><p>Escolha uma planta para ver os detalhes.</p>'
                  '<div class="ui-field"><label for="q">Buscar</label><input id="q" placeholder="buscar"></div>'
                  '<div class="ui-row"><button class="ui-btn primary" onclick="document.getElementById(\'out\').textContent=\'3 plantas encontradas\'">Buscar</button></div>'
                  '<div id="out"></div><p><a href="/sobre.html">Sobre a loja</a></p></main></body></html>',
    "sobre.html": HEAD.format(t="Sobre") + '<body><main class="ui-container"><h1>Sobre</h1><p>Somos uma loja pequena que vende plantas de verdade.</p><p><a href="/">Voltar</a></p></main></body></html>',
}
BAD = {
    "index.html": '<!doctype html><html><body><h1>O CONSTRUTOR — AUTODEV ENGINE FACTORY</h1><p>Pipeline ativo de engenharia · 152 testes físicos no disco · '
                  'feed de commits git em tempo real · progresso dos motores</p>'
                  '<a href="/err.html">erro</a> <a href="/dead.html">mortos</a> <a href="/blank.html">branco</a> <a href="/missing.html">quebrado</a></body></html>',
    "err.html": '<!doctype html><html><body><h1>Página com bug</h1><p>Esta página tem texto suficiente.</p><script>throw new Error("boom de teste")</script></body></html>',
    "dead.html": '<!doctype html><html><body><h1>Botões</h1><p>Nenhum deles faz nada ao clicar.</p><button>Um</button><button>Dois</button><button>Três</button><button>Quatro</button></body></html>',
    "blank.html": "<!doctype html><html><body></body></html>",
}


def make_site(tmp: Path, pages: dict) -> Project:
    d = tmp / "site"
    (d / "public").mkdir(parents=True)
    (d / "package.json").write_text('{"name":"site","type":"module"}')
    for n, html in pages.items():
        (d / "public" / n).write_text(html)
    (d / "public" / "autodev-ui.css").write_text((ROOT / "autodev" / "templates" / "design" / "autodev-ui.css").read_text())
    Project.init(d)
    cfg = json.loads((d / "autodev.json").read_text())
    cfg["product"] = {"type": "web", "serve_cmd": "cd public && exec python3 -m http.server $PORT --bind 127.0.0.1", "port_env": "PORT",
                      "web_dir": "public", "server_file": "src/server.js", "feedback_dir": "feedback"}
    (d / "autodev.json").write_text(json.dumps(cfg))
    return Project(d)


@unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
class ProbeTest(unittest.TestCase):
    def run_probe(self, pages):
        with tempfile.TemporaryDirectory() as t:
            p = make_site(Path(t), pages)
            rep = probe.run(p, Path(t) / "ev", max_pages=6, max_clicks=12, budget_s=20)
            self.assertTrue(rep["ok"], rep.get("motivo"))
            self.assertTrue(Path(rep["arquivo"]).exists())                                   # evidência gravada em disco
            return rep

    def test_pagina_saudavel_nao_e_acusada(self):
        rep = self.run_probe(HEALTHY)
        self.assertEqual(rep["achados"], [], json.dumps(rep["achados"], ensure_ascii=False))
        home = rep["paginas"][0]
        self.assertGreaterEqual(home["cliques"], 2)                                          # digitou no campo e clicou no botão
        self.assertEqual(home["mortos"], [])
        self.assertEqual({p["pagina"] for p in rep["paginas"]}, {"/", "/sobre.html"})
        self.assertIn("nenhum erro", probe.render(rep))

    def test_detecta_painel_falso_erro_js_botao_morto_pagina_em_branco_e_link_quebrado(self):
        rep = self.run_probe(BAD)
        by = {}
        for a in rep["achados"]:
            by.setdefault((a["kind"], a["page"]), a)
        self.assertIn(("painel_falso", "/"), by); self.assertEqual(by[("painel_falso", "/")]["severity"], "grave")
        self.assertIn(("link_quebrado", "/"), by); self.assertIn("missing.html", by[("link_quebrado", "/")]["msg"])
        self.assertIn(("erro_js", "/err.html"), by); self.assertIn("boom", by[("erro_js", "/err.html")]["msg"])
        self.assertIn(("botoes_mortos", "/dead.html"), by); self.assertEqual(by[("botoes_mortos", "/dead.html")]["severity"], "grave")
        self.assertIn(("pagina_vazia", "/blank.html"), by)
        txt = probe.render(rep)
        self.assertIn("ACHADOS GRAVES", txt); self.assertIn("NÃO PODE marcar", txt)

    def test_analise_pura_painel_falso_e_um_botao_morto_so_avisa(self):
        self.assertTrue(probe.fake_dashboard("Bem-vindo ao AutoDev Engine Factory"))
        self.assertTrue(probe.fake_dashboard("Pipeline de commits"))                         # 2 termos fracos
        self.assertEqual(probe.fake_dashboard("Minha loja de plantas: veja os motores de busca"), [])    # 1 termo fraco não basta
        base = {"pagina": "/x", "console_erros": [], "erros_js": [], "requisicoes_falhas": [], "requisicoes_pos_clique": [], "texto_visivel": 50,
                "midia_visivel": 0, "pixels": {"dominante": 0.5}, "links_quebrados": [], "mortos": ["Salvar"]}
        f = probe.analyze([base])
        self.assertEqual([(a["kind"], a["severity"]) for a in f], [("botoes_mortos", "aviso")])


@unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
class ErrorsWidgetTest(unittest.TestCase):
    """O painel de erros visíveis funcionando de verdade num navegador."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        (cls.tmp / "autodev-errors.js").write_text(WIDGET.read_text())
        (cls.tmp / "index.html").write_text('<!doctype html><html><body><h1>Produto</h1><p>conteúdo</p><script src="/autodev-errors.js"></script></body></html>')
        cls.posts = []
        posts = cls.posts

        class H(SimpleHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("content-length", 0) or 0)).decode()
                if self.path.startswith("/api/feedback"):
                    posts.append(json.loads(body)); out, code = b'{"id":"fb-1"}', 200
                elif self.path == "/api/generate":
                    out, code = json.dumps({"erro": "chave inválida"}).encode(), 401
                else:
                    out, code = b"{}", 404
                self.send_response(code); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(out))); self.end_headers(); self.wfile.write(out)

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(H, directory=str(cls.tmp)))
        cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.firefox.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.srv.shutdown(); cls.srv.server_close()

    def page(self):
        pg = self.browser.new_page()
        pg.goto(f"http://127.0.0.1:{self.srv.server_address[1]}/index.html")
        self.assertEqual(pg.locator("#autodev-errors-panel").is_visible(), False)           # sem erro: painel não aparece
        self.addCleanup(pg.close)
        return pg

    def panel(self, pg):
        pg.wait_for_selector("#autodev-errors-panel", state="visible", timeout=5000)
        return pg.inner_text("#autodev-errors-panel")

    def test_erro_de_js_aparece_com_a_mensagem_real(self):
        pg = self.page()
        pg.evaluate("setTimeout(() => { throw new Error('forçado pelo teste') }, 0)")
        self.assertIn("forçado pelo teste", self.panel(pg))

    def test_promessa_rejeitada(self):
        pg = self.page()
        pg.evaluate("() => { Promise.reject(new Error('promessa quebrada')); }")
        self.assertIn("promessa quebrada", self.panel(pg))

    def test_fetch_404_e_401_mostram_metodo_rota_status_e_mensagem(self):
        pg = self.page()
        pg.evaluate("fetch('/rota-que-nao-existe')")
        self.assertIn("GET /rota-que-nao-existe → 404", self.panel(pg))
        pg.evaluate("fetch('/api/generate', {method: 'POST', body: '{}'})")
        pg.wait_for_function("document.getElementById('autodev-errors-panel').innerText.includes('chave inválida')")
        self.assertIn("POST /api/generate → 401: chave inválida", pg.inner_text("#autodev-errors-panel"))

    def test_xhr_com_falha_de_rede_e_recurso_que_nao_carrega(self):
        pg = self.page()
        pg.evaluate("const x = new XMLHttpRequest(); x.open('GET', '/xhr-ausente'); x.send()")
        self.assertIn("GET /xhr-ausente → 404", self.panel(pg))
        pg.evaluate("const i = document.createElement('img'); i.src = '/imagem-ausente.png'; document.body.appendChild(i)")
        pg.wait_for_function("document.getElementById('autodev-errors-panel').innerText.includes('Não carregou')")

    def test_acumula_ate_5_agrupa_repetidos_copia_e_dispensa(self):
        pg = self.page()
        pg.evaluate("for (let i = 0; i < 8; i++) window.AutodevErrors.report('erro número ' + i)")
        self.panel(pg)
        self.assertEqual(pg.evaluate("window.AutodevErrors.list().length"), 5)
        self.assertEqual(pg.locator("#autodev-errors-panel").inner_text().count("erro número"), 5)
        pg.evaluate("window.AutodevErrors.report('erro número 7'); window.AutodevErrors.report('erro número 7')")
        self.assertIn("×3", pg.inner_text("#autodev-errors-panel"))
        self.assertTrue(pg.locator("#autodev-errors-panel button[aria-label='Copiar erros']").is_visible())
        pg.click("#autodev-errors-panel button[aria-label='Dispensar painel']")
        self.assertFalse(pg.locator("#autodev-errors-panel").is_visible())

    def test_envia_ao_servidor_de_feedback_sem_laco(self):
        n0 = len(self.posts)
        pg = self.page()
        pg.evaluate("window.AutodevErrors.report('GET /x → 500: banco fora do ar'); window.AutodevErrors.report('GET /x → 500: banco fora do ar')")
        pg.wait_for_timeout(600)
        novos = self.posts[n0:]
        self.assertEqual(len(novos), 1)                                                      # repetido não reenvia
        self.assertTrue(novos[0]["text"].startswith("[erro automático]") and "banco fora do ar" in novos[0]["text"])
        self.assertEqual(novos[0]["state"]["kind"], "error")


def make_web_project(tmp: Path, pages: dict, feedback_exclude=None) -> Project:
    d = tmp / "prod"
    (d / "public").mkdir(parents=True); (d / "src").mkdir()
    (d / "package.json").write_text('{"name":"prod","type":"module"}')
    for n, html in pages.items():
        (d / "public" / n).write_text(html)
    Project.init(d)
    cfg = json.loads((d / "autodev.json").read_text())
    cfg["product"] = {"type": "web", "serve_cmd": "node src/server.js", "port_env": "PORT", "web_dir": "public", "server_file": "src/server.js",
                      "feedback_dir": "feedback", "feedback_exclude": feedback_exclude or []}
    (d / "autodev.json").write_text(json.dumps(cfg))
    return Project(d)


class ErrorsInvariantTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_violacao_cria_tarefa_com_fixtures_e_contrato_protegido(self):
        from autodev.core.store import Store
        p = make_web_project(self.t, {"index.html": "<html><body>oi</body></html>"})
        self.assertTrue(any("ausente" in e for e in invariants.errors_check(p)))
        self.assertIn("errors", invariants.violations(p))
        store = Store(p.state_dir, p.name)
        invariants.ensure(p, store)
        t = next(x for x in store.tasks() if x["origin"] == "invariant:errors")
        self.assertEqual(t["priority"], 0); self.assertEqual(t["test_file"], "tests/autodev_errors_contract.test.js")
        self.assertIn("public/autodev-errors.js", t["fixtures"]); self.assertIn("public/autodev-errors.js", t["protect"])
        self.assertIn("errors", invariants.rules_text(p))
        n = len(store.tasks()); invariants.ensure(p, store)
        self.assertEqual(len(store.tasks()), n)                                              # idempotente: não duplica a tarefa

    def test_install_e_idempotente_usa_prefixo_do_feedback_e_passa_o_contrato_no_node(self):
        pages = {"index.html": '<html><body>a<script src="/public/autodev-feedback.js" data-autodev-feedback></script></body></html>',
                 "outra.html": "<html><body>b</body></html>", "standalone.html": "<html><body>c</body></html>"}
        p = make_web_project(self.t, pages, feedback_exclude=["public/standalone.html"])
        ch = invariants.install_errors(p)
        self.assertIn("public/autodev-errors.js", ch); self.assertIn("public/index.html", ch); self.assertIn("public/outra.html", ch)
        self.assertNotIn("public/standalone.html", ch)                                       # exclusões respeitadas
        self.assertIn('src="/public/autodev-errors.js"', (p.dir / "public/index.html").read_text())   # mesmo prefixo do feedback
        self.assertIn('src="/public/autodev-errors.js"', (p.dir / "public/outra.html").read_text())
        self.assertEqual(invariants.errors_check(p), [])
        self.assertEqual(invariants.install_errors(p), [])                                   # 2ª vez: nada a fazer
        self.assertEqual((p.dir / "public/index.html").read_text().count("autodev-errors.js"), 1)
        r = subprocess.run(["node", "--test", "tests/autodev_errors_contract.test.js"], cwd=p.dir, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout[-800:])

    def test_adulterar_widget_ou_contrato_ou_esquecer_pagina_e_violacao(self):
        p = make_web_project(self.t, {"index.html": "<html><body>a</body></html>"})
        invariants.install_errors(p)
        self.assertEqual(invariants.errors_check(p), [])
        w = p.dir / "public/autodev-errors.js"; orig = w.read_text()
        w.write_text(orig + "\n// editado pelo modelo"); self.assertTrue(any("alterado" in e for e in invariants.errors_check(p)))
        w.write_text(orig)
        c = p.dir / "tests/autodev_errors_contract.test.js"; corig = c.read_text()
        c.write_text(corig.replace("assert.deepEqual", "// assert.deepEqual")); self.assertTrue(any("ALTERADO" in e for e in invariants.errors_check(p)))
        c.write_text(corig)
        (p.dir / "public/nova.html").write_text("<html><body>sem painel</body></html>")
        self.assertTrue(any("nova.html" in e for e in invariants.errors_check(p)))
        r = subprocess.run(["node", "--test", "tests/autodev_errors_contract.test.js"], cwd=p.dir, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)                                                 # o contrato do node também reprova

    def test_projeto_sem_web_nao_tem_a_regra(self):
        d = self.t / "cli"; d.mkdir(); (d / "package.json").write_text('{"name":"cli","type":"module"}')
        p = Project.init(d)
        cfg = json.loads((d / "autodev.json").read_text()); cfg.pop("product", None); (d / "autodev.json").write_text(json.dumps(cfg))
        p = Project(d)
        self.assertNotIn("errors", invariants.violations(p)); self.assertEqual(invariants.install_errors(p), [])


if __name__ == "__main__":
    unittest.main()
