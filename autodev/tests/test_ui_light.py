"""Tela leve: o /api/state não manda o texto longo das tarefas, responde 304 quando nada mudou, o arquivo de tarefas não é relido à toa,
a tela não recria o que não mudou e desacelera com a aba escondida. Caso real (29/11/2026): 418 tarefas = 844 KB a cada 1,5 s (34 MB por minuto)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import re
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from autodev.app import server as appserver
from autodev.project import Project
from autodev.store import Store
from autodev.tests.test_ui import SKIP

LONGO = "criterio muito longo " * 50


def make_root(tmp: Path):
    root = tmp / "root"; (root / "projetos").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    p = Project.init(root / "projetos" / "leve"); s = Store(p.state_dir, p.name)
    for i in range(1, 4):
        s.add({"id": f"T-{i:03d}", "title": f"Tarefa {i}", "goal": LONGO, "spec": [LONGO], "kind": "build", "files": [], "status": "done"})
    return root, p, s


class Served(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.root, self.p, self.s = make_root(Path(self._t.name))
        self.h = appserver.Harness(self.root)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(self.h)); self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self._t.cleanup()

    def get(self, path, tag=None):
        req = urllib.request.Request(self.url + path, headers={"if-none-match": tag} if tag else {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read(), r.headers.get("etag")
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get("etag")


class AnimationTest(unittest.TestCase):
    def test_o_que_gira_ou_pisca_sem_fim_anda_em_passos_e_o_decorativo_fica_parado(self):
        css = Path(appserver.__file__).with_name("ui.html").read_text()
        loops = re.findall(r"animation:(?!none)([^;}!]*infinite)", css)
        lisas = [a for a in loops if "steps(" not in a and not a.startswith("shimmer")]     # shimmer só existe enquanto carrega
        self.assertTrue(loops); self.assertEqual(lisas, [])                               # a 60 quadros/s a tela parada gastava quase um núcleo
        self.assertFalse([a for a in loops if a.split()[0] in ("ring", "stripes")])


class StateTest(Served):
    def test_lista_vai_sem_o_texto_longo_e_o_detalhe_continua_completo(self):
        _, body, _ = self.get("/api/state?p=leve")
        self.assertNotIn(b"criterio muito longo", body)
        self.assertEqual([t["title"] for t in json.loads(body)["tasks"]], ["Tarefa 1", "Tarefa 2", "Tarefa 3"])
        task = json.loads(self.get("/api/task?p=leve&id=T-001")[1])["task"]
        self.assertEqual((task["goal"], task["spec"]), (LONGO, [LONGO]))

    def test_sem_mudanca_responde_304_vazio_e_com_mudanca_manda_de_novo(self):
        code, _, tag = self.get("/api/state?p=leve"); self.assertEqual(code, 200); self.assertTrue(tag)
        code, body, again = self.get("/api/state?p=leve", tag)                         # só o relógio `now` andou
        self.assertEqual((code, body, again), (304, b"", tag))
        self.s.update("T-002", status="failed")
        code, body, new = self.get("/api/state?p=leve", tag)
        self.assertEqual(code, 200); self.assertNotEqual(new, tag); self.assertEqual(json.loads(body)["counts"]["failed"], 1)


class TasksCacheTest(unittest.TestCase):
    def test_copia_nova_a_cada_leitura_e_enxerga_quem_gravou_por_fora(self):
        with tempfile.TemporaryDirectory() as t:
            s = Store(Path(t), "x"); s.add({"id": "T-001", "title": "a"})
            first = s.tasks(); first[0]["title"] = "mexido"; first[0]["spec"].append("lixo")
            self.assertEqual((s.tasks()[0]["title"], s.tasks()[0]["spec"]), ("a", []))
            Store(Path(t), "x").update("T-001", title="b")                              # outro processo/objeto grava
            self.assertEqual(s.tasks()[0]["title"], "b")


@unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
class BrowserTest(Served):
    def test_parado_nao_baixa_nem_recria_nada_e_escondido_desacelera(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.firefox.launch(); pg = b.new_page(viewport={"width": 1300, "height": 800}); errs, codes = [], []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("response", lambda r: codes.append(r.status) if "/api/state" in r.url else None)
            pg.goto(self.url); pg.wait_for_selector(".folder", timeout=8000)
            pg.wait_for_function("document.querySelector('#orb svg') && document.querySelector('#kpis .kpi')", timeout=8000)
            pg.wait_for_timeout(2000)
            pg.evaluate("['#orb svg', '#lprog .pt', '#kpis .kpi', '#attn svg', '#send svg'].forEach(q => { document.querySelector(q).dataset.marca = '1' })")
            codes.clear(); pg.wait_for_timeout(4000)
            self.assertEqual(pg.locator("[data-marca]").count(), 5)                        # o ícone que gira não é recriado a cada volta
            self.assertGreaterEqual(len(codes), 2); self.assertEqual(set(codes), {304})
            self.assertIn("Tarefa", pg.inner_text("#tasks"))                               # e a tela continua com o conteúdo
            self.s.update("T-002", status="failed")                                        # mudou: aparece sozinho
            pg.wait_for_function("document.querySelector('#kpis').textContent.includes('1falh')", timeout=8000)
            pg.evaluate("Object.defineProperty(document, 'hidden', {configurable: true, get: () => true})")
            pg.wait_for_timeout(1700); codes.clear(); pg.wait_for_timeout(5000)
            self.assertLessEqual(len(codes), 1)                                            # aba escondida: de 10 em 10 s
            pg.evaluate("Object.defineProperty(document, 'hidden', {configurable: true, get: () => false}); document.dispatchEvent(new Event('visibilitychange'))")
            pg.wait_for_timeout(600); self.assertTrue(codes)                               # voltou: atualiza na hora
            self.assertEqual(errs, []); b.close()


if __name__ == "__main__":
    unittest.main()
