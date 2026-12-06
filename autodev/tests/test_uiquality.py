"""Qualidade de interface MEDIDA por código num navegador real (celular, tablet, desktop), o sistema de design instalado em todo projeto web
e as diretrizes que o modelo recebe. Motivo: os produtos saíam com botão cru do navegador, texto quebrado, "Carregando..." preso e página
que transborda no celular, e nada no AutoDev media nem exigia isso."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import functools
import json
import subprocess
import tempfile
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from autodev.core.project import Project
from autodev.quality import invariants, probe, uiquality, visual
from autodev.workflow import planner

CSS = Path(__file__).resolve().parents[1] / "templates" / "design" / "autodev-ui.css"

RUIM = """<!doctype html><html><body>
<h1 style="color:#bbb;background:#fff">Titulo claro demais</h1>
<p style="color:#c8c8c8;background:#fff;font-size:16px">Texto cinza claro sobre branco que ninguem consegue ler direito</p>
<button>Nova campanha</button> <select><option>Restaurante</option></select>
<input type="text"><div style="width:900px;background:#eee">largo demais para o celular</div>
<a href="#a" style="display:inline-block;height:16px;font-size:10px">x</a><a href="#b" style="display:inline-block;height:16px">y</a><a href="#c" style="display:inline-block;height:16px">z</a>
<p id="c">Carregando...</p>
<button style="width:60px;border:1px solid #333;background:#fff">Escolha o mundo inteiro agora</button>
</body></html>"""

BOM = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Painel</title><link rel="stylesheet" href="autodev-ui.css"></head><body>
<main class="ui-container ui-stack"><h1>Painel</h1>
<div class="ui-grid"><section class="ui-card"><h2>Clientes</h2><p class="ui-muted">2 ativos</p></section><section class="ui-card"><h2>Campanhas</h2><p class="ui-muted">3 em andamento</p></section></div>
<form class="ui-stack"><div class="ui-field"><label for="n">Nome</label><input id="n" type="text"></div>
<div class="ui-field"><label for="t">Tipo</label><select id="t"><option>Restaurante</option></select></div>
<div class="ui-row"><button class="ui-btn primary" type="button">Salvar</button><button class="ui-btn" type="button">Cancelar</button></div></form>
<p class="ui-empty">Nenhuma campanha ainda. Crie a primeira.</p></main></body></html>"""


def serve(root: Path):
    h = functools.partial(SimpleHTTPRequestHandler, directory=str(root))
    h.log_message = lambda *a, **k: None
    srv = ThreadingHTTPServer(("127.0.0.1", 0), h); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def kinds(achados):
    return {a["kind"] for a in achados}


@unittest.skipIf(probe.available(), "precisa de Playwright + Firefox")
class Auditoria(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); root = Path(cls.tmp.name)
        (root / "ruim.html").write_text(RUIM); (root / "bom.html").write_text(BOM); (root / "autodev-ui.css").write_text(CSS.read_text() if CSS.exists() else "")
        cls.srv = serve(root); cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start(); cls.browser = cls.pw.firefox.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.srv.shutdown(); cls.tmp.cleanup()

    def test_pagina_ruim_tem_todos_os_defeitos_medidos(self):
        a = uiquality.audit(self.browser, self.base, ["/ruim.html"])
        self.assertEqual(kinds(a), {"controle_cru", "overflow_horizontal", "alvo_pequeno", "texto_quebrado", "carregando_preso", "contraste_baixo",
                                    "sem_meta_viewport", "sem_titulo", "sem_lang", "campo_sem_rotulo"})
        por = {x["kind"]: x for x in a}
        self.assertEqual(por["overflow_horizontal"]["severity"], "grave"); self.assertEqual(por["controle_cru"]["severity"], "grave")
        self.assertIn("Nova campanha", por["controle_cru"]["msg"])             # diz QUAL botão está cru, não só "tem defeito"
        self.assertIn("Carregando", por["carregando_preso"]["msg"])
        self.assertIn("390", por["overflow_horizontal"]["msg"])                # em que largura de tela
        self.assertTrue(all(x["page"] == "/ruim.html" for x in a))

    def test_pagina_boa_com_o_sistema_de_design_nao_tem_achado_nenhum(self):
        self.assertEqual(uiquality.audit(self.browser, self.base, ["/bom.html"]), [])

    def test_texto_do_relatorio_orienta_o_conserto(self):
        txt = uiquality.render(uiquality.audit(self.browser, self.base, ["/ruim.html"]))
        self.assertIn("autodev-ui.css", txt); self.assertIn("controle_cru", txt)
        self.assertEqual(uiquality.render([]), "")


class Instalacao(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.d = Path(self.tmp.name) / "site"
        (self.d / "public").mkdir(parents=True)
        (self.d / "public" / "index.html").write_text(RUIM.replace("<html><body>", '<html lang="pt"><head><title>t</title><link rel="stylesheet" href="/estilo.css"></head><body>', 1))
        (self.d / "public" / "outra.html").write_text("<html><body>sem head</body></html>")
        (self.d / "public" / "estilo.css").write_text("h1{color:red}")
        (self.d / "autodev.json").write_text(json.dumps({"name": "site", "test_cmd": "true", "test_file_cmd": "true"}))
        subprocess.run(["git", "-C", str(self.d), "init", "-q"], check=True)
        self.p = Project(self.d)

    def tearDown(self):
        self.tmp.cleanup()

    def test_o_css_do_modelo_de_design_existe_e_usa_especificidade_zero_no_que_ja_existe(self):
        css = CSS.read_text()
        for tok in (".ui-btn", ".ui-card", ".ui-grid", ".ui-field", ".ui-empty", ".ui-loading", ".ui-alert", ".ui-tabs", ":focus-visible", "--ui-accent", "prefers-reduced-motion"):
            self.assertIn(tok, css, tok)
        self.assertIn(":where(button", css)                                    # elemento cru ganha estilo, mas o CSS do produto sempre vence
        self.assertNotRegex(css, r"(?m)^\s*(body|html|\*)\s*\{")               # nunca mexe no corpo/página do produto

    def test_instala_por_codigo_linka_antes_do_css_do_produto_e_e_idempotente(self):
        ch = invariants.install_ui(self.p)
        self.assertIn("public/autodev-ui.css", ch); self.assertEqual((self.d / "public/autodev-ui.css").read_text(), CSS.read_text())
        t = (self.d / "public/index.html").read_text()
        self.assertLess(t.index("autodev-ui.css"), t.index("estilo.css"))      # base primeiro: o CSS do produto sobrescreve
        self.assertEqual(t.count("autodev-ui.css"), 1)
        self.assertIn("autodev-ui.css", (self.d / "public/outra.html").read_text())   # página sem <head> também
        self.assertEqual(invariants.install_ui(self.p), [])                    # segunda vez: nada a fazer

    def test_o_css_instalado_e_servido_de_verdade_pelo_produto(self):
        invariants.install_ui(self.p)
        proc, port, err = visual.start_product(Project(self.d), timeout=15)
        try:
            self.assertIsNotNone(proc, err)
            import urllib.request
            href = [l for l in (self.d / "public/index.html").read_text().split('"') if l.endswith("autodev-ui.css")][0]
            r = urllib.request.urlopen(f"http://127.0.0.1:{port}{href}", timeout=5)
            self.assertEqual(r.status, 200); self.assertIn("css", r.headers.get("content-type", ""))
        finally:
            visual.stop(proc)

    def test_css_alterado_e_restaurado_e_a_regra_aparece_nas_violacoes(self):
        self.assertIn("ui", invariants.violations(self.p))                     # produto novo sem a base: regra violada
        invariants.install_ui(self.p)
        self.assertNotIn("ui", invariants.violations(self.p))
        (self.d / "public/autodev-ui.css").write_text("/* mexeram */")
        self.assertIn("ui", invariants.violations(self.p))
        invariants.install_ui(self.p)
        self.assertEqual((self.d / "public/autodev-ui.css").read_text(), CSS.read_text())

    def test_ensure_instala_sem_gastar_modelo_nem_criar_tarefa(self):
        from autodev.core.store import Store
        store = Store(self.p.state_dir, self.p.name)
        criadas = invariants.ensure(self.p, store)
        self.assertNotIn("ui", [t.get("origin", "").split(":")[-1] for t in store.tasks()])
        self.assertTrue((self.d / "public/autodev-ui.css").exists()); self.assertEqual(criadas, [])

    def test_projeto_sem_produto_web_nao_e_tocado(self):
        d = Path(self.tmp.name) / "lib"; (d / "src").mkdir(parents=True); (d / "src/x.py").write_text("x=1\n")
        (d / "autodev.json").write_text(json.dumps({"name": "lib", "test_cmd": "true", "test_file_cmd": "true"}))
        subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
        self.assertEqual(invariants.install_ui(Project(d)), []); self.assertFalse(list(d.rglob("autodev-ui.css")))

    def test_sem_o_servidor_servir_o_css_nao_linka_e_pede_conserto(self):
        d = Path(self.tmp.name) / "node"; (d / "public").mkdir(parents=True); (d / "src").mkdir()
        (d / "public/index.html").write_text("<html><head></head><body>oi</body></html>")
        (d / "src/server.js").write_text('require("http").createServer((q,r)=>{r.setHeader("content-type","text/html");r.end(require("fs").readFileSync("public/index.html"))}).listen(process.env.PORT)\n')
        (d / "autodev.json").write_text(json.dumps({"name": "node", "test_cmd": "true", "test_file_cmd": "true"}))
        subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
        p = Project(d)
        invariants.install_ui(p)
        self.assertEqual((d / "public/index.html").read_text(), "<html><head></head><body>oi</body></html>")   # não põe link que daria 404
        self.assertIn("ui", invariants.violations(p))
        self.assertIn("serve", " ".join(invariants.violations(p)["ui"]))
        self.assertIn("autodev-ui.css", invariants.INVARIANTS[-1].task(p)["goal"])


class Diretrizes(unittest.TestCase):
    def test_planejador_deixa_polir_quando_ha_defeito_medido(self):
        self.assertNotRegex(planner.RULES, r"Nada de \"melhorar/refatorar/polir\" sem valor medível\.")
        self.assertIn("defeito de interface medido", planner.RULES)
        self.assertIn("autodev-ui.css", planner.POLICY)

    def test_guia_tem_o_essencial_e_e_curto(self):
        g = uiquality.GUIDE.lower()
        for t in ("autodev-ui.css", "390", "40 px", "carregando", "vazio", "contraste", "label for", "ação principal"):
            self.assertIn(t, g, t)
        self.assertLess(len(uiquality.GUIDE), 4200)                            # modelo fraco: curto para ser lido

    def test_construtor_recebe_o_guia_so_quando_a_tarefa_mexe_na_interface(self):
        from autodev.workflow.runner import Runner
        d = Path(tempfile.mkdtemp()) / "p"; (d / "public").mkdir(parents=True); (d / "public/index.html").write_text("<html></html>")
        (d / "autodev.json").write_text(json.dumps({"name": "p", "test_cmd": "true", "test_file_cmd": "true", "product": {"type": "web", "serve_cmd": "x", "web_dir": "public"}}))
        subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
        r = Runner(Project(d))
        base = {"id": "T-1", "title": "t", "goal": "g", "contract": "c", "spec": ["s"], "test_file": "tests/a.test.js", "files": ["public/index.html"], "reads": []}
        self.assertIn(uiquality.GUIDE[:60], r._prompts(base, d, d)[1])
        back = dict(base, files=["src/calc.js"])
        self.assertNotIn(uiquality.GUIDE[:60], r._prompts(back, d, d)[1])


class Ligacao(unittest.TestCase):
    """Ligado ou não existe: a medição entra na sonda, o comando existe e a base é aplicada depois de cada tela nova."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.d = Path(self.tmp.name) / "site"; (self.d / "public").mkdir(parents=True)
        (self.d / "public/index.html").write_text(RUIM)
        (self.d / "autodev.json").write_text(json.dumps({"name": "site", "test_cmd": "true", "test_file_cmd": "true"}))
        subprocess.run(["git", "-C", str(self.d), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.d), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", "--allow-empty"], check=True)
        self.p = Project(self.d)

    def tearDown(self):
        self.tmp.cleanup()

    @unittest.skipIf(probe.available(), "precisa de Playwright + Firefox")
    def test_sonda_traz_os_achados_de_interface_junto_com_os_funcionais(self):
        rep = probe.run(self.p, Path(self.tmp.name) / "ev", max_pages=2, max_clicks=3, budget_s=10)
        self.assertTrue(rep["ok"], rep.get("motivo"))
        ks = kinds(rep["achados"])
        self.assertIn("controle_cru", ks); self.assertIn("overflow_horizontal", ks)
        self.assertIn("QUALIDADE", probe.render(rep) + uiquality.render(rep["achados"]))

    @unittest.skipIf(probe.available(), "precisa de Playwright + Firefox")
    def test_comando_ui_imprime_e_devolve_1_se_ha_defeito_grave(self):
        import contextlib, io
        from autodev import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.cmd_ui(self.p, type("A", (), {"apply": False})())
        self.assertEqual(rc, 1); self.assertIn("controle_cru", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.cmd_ui(self.p, type("A", (), {"apply": True})())
        self.assertTrue((self.d / "public/autodev-ui.css").exists())

    def test_check_apply_instala_a_base(self):
        import contextlib, io
        from autodev import cli
        with contextlib.redirect_stdout(io.StringIO()):
            cli.cmd_check(self.p, type("A", (), {"apply": True, "fix": False})())
        self.assertTrue((self.d / "public/autodev-ui.css").exists())

    def test_cli_conhece_o_comando_ui(self):
        from autodev import cli
        self.assertIn("ui", cli.KNOWN)

    def test_requisito_e_rebaixado_por_overflow_e_controle_cru(self):
        from autodev.workflow import requirements
        self.assertIn("overflow_horizontal", requirements.GRAVE); self.assertIn("controle_cru", requirements.GRAVE)
        self.assertNotIn("controle_cru", requirements.BLOQUEIA_DONE)           # não trava o "pronto" sozinho: rebaixa o requisito afetado

    def test_depois_de_integrar_tela_nova_a_base_entra_por_codigo(self):
        from autodev.workflow.runner import Runner
        r = Runner(self.p)
        self.assertTrue(r._touches_ui({"files": ["public/index.html"]})); self.assertFalse(r._touches_ui({"files": ["src/x.py"]}))
        import inspect
        self.assertIn("install_ui", inspect.getsource(Runner._finish))         # o gancho existe no fluxo de merge


if __name__ == "__main__":
    unittest.main()
