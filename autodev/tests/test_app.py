"""O app (harness): API real num servidor real, Iniciar/Parar de verdade com um `agy` falso, e a regra de feedback no próprio app."""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from autodev.core.project import Project
from autodev.core.store import Store
from autodev.app import server as appserver

REPO = Path(__file__).resolve().parents[2]


def free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.home = cls.tmp / "home"; cls.old_home = os.environ.get("AUTODEV_HOME"); os.environ["AUTODEV_HOME"] = str(cls.home)
        cls.bin = cls.tmp / "bin"; cls.bin.mkdir()
        (cls.bin / "agy").write_text(f"#!/bin/sh\necho $$ > {cls.tmp}/agy.pid\nexec sleep 300\n"); (cls.bin / "agy").chmod(0o755)
        cls.oldpath = os.environ["PATH"]; os.environ["PATH"] = f"{cls.bin}:{cls.oldpath}"
        cls.root = cls.tmp / "root"; (cls.root / "projetos").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=cls.root, check=True)
        subprocess.run(["git", "config", "user.email", "t@t"], cwd=cls.root); subprocess.run(["git", "config", "user.name", "t"], cwd=cls.root)
        cls.p = Project.init(cls.root / "projetos" / "demo")
        cls.store = Store(cls.p.state_dir, cls.p.name)
        cls.h = appserver.Harness(cls.root)
        cls.port = free_port()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", cls.port), appserver.make_handler(cls.h)); cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close(); os.environ["PATH"] = cls.oldpath
        if cls.old_home is None: os.environ.pop("AUTODEV_HOME", None)
        else: os.environ["AUTODEV_HOME"] = cls.old_home

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as r:
            return r.read(), r.headers.get("content-type", "")

    def j(self, path, body=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode() if body is not None else None,
                                     headers={"content-type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_1_pagina_e_widget_de_feedback_estao_no_app(self):
        html, ct = self.get("/"); self.assertIn("text/html", ct)
        self.assertIn(b'data-autodev-feedback', html)            # a regra imutável vale para o próprio app
        js, _ = self.get("/autodev-feedback.js"); self.assertIn(b"AUTODEV_STATE", js)

    def test_2_lista_projetos_e_estado(self):
        code, lst = self.j("/api/projects"); self.assertIn("demo", [x["name"] for x in lst])
        code, st = self.j("/api/state?p=demo"); self.assertEqual(st["total"], 0); self.assertFalse(st["runner"]["running"])
        code, e = self.j("/api/state?p=naoexiste"); self.assertEqual(code, 400)

    def test_3_nada_para_fazer_nao_inicia(self):
        code, r = self.j("/api/start", {"p": "demo"}); self.assertFalse(r["ok"]); self.assertIn("nada", r["erro"])

    def test_4_iniciar_e_parar_de_verdade_sem_deixar_agente_orfao(self):
        self.store.add({"id": "T-001", "kind": "build", "title": "tarefa de teste", "goal": "g", "files": ["src/x.py"],
                        "test_file": "tests/test_x.py", "contract": "c", "spec": ["a", "b", "c"]})
        code, r = self.j("/api/start", {"p": "demo"}); self.assertTrue(r["ok"], r)
        marker = self.tmp / "agy.pid"; deadline = time.time() + 40
        while time.time() < deadline and not marker.exists():        # o processo de trabalho sobe o agente (falso) de verdade
            time.sleep(0.3)
        self.assertTrue(marker.exists(), "o agente nunca subiu: " + (self.p.state_dir / "runner.log").read_text()[-500:])
        agy_pid = int(marker.read_text().strip())
        code, st = self.j("/api/state?p=demo"); self.assertTrue(st["runner"]["running"])
        code, again = self.j("/api/start", {"p": "demo"}); self.assertFalse(again["ok"])    # não duplica
        self.j("/api/stop", {"p": "demo"})
        end = time.time() + 20
        while time.time() < end and self.j("/api/state?p=demo")[1]["runner"]["running"]:
            time.sleep(0.5)
        self.assertFalse(self.j("/api/state?p=demo")[1]["runner"]["running"], "Parar não parou")
        time.sleep(1)
        with self.assertRaises(ProcessLookupError):
            os.kill(agy_pid, 0)                                      # o agente morreu junto: nada de órfão
        ev = (self.p.state_dir / "events.jsonl").read_text()
        self.assertIn("app_start", ev); self.assertIn("app_stop", ev)

    def test_5_feedback_do_app_salva_e_gera_caixa_preta(self):
        code, r = self.j("/api/feedback", {"text": "o botão parar demora", "page": "/", "state": {"project": "demo", "aba": "live"}})
        self.assertEqual(code, 200); self.assertIn("key", r)
        code, lst = self.j("/api/feedback"); self.assertEqual(lst["itens"][0]["id"], r["id"]); self.assertTrue(lst["itens"][0]["blackbox"])   # já nasce com a caixa-preta
        code, up = self.j("/api/feedback", {"id": r["id"], "text": "o botão parar demora muito"}, {"x-feedback-key": r["key"]}); self.assertEqual(code, 200)
        code, bad = self.j("/api/feedback", {"id": r["id"], "text": "x"}, {"x-feedback-key": "errada"}); self.assertEqual(code, 403)
        code, _ = self.j("/api/feedback", {"text": "  "}); self.assertEqual(code, 400)

    def test_6_caixa_preta_tem_o_essencial(self):
        code, r = self.j("/api/blackbox", {"p": "demo", "reason": "teste"}); self.assertTrue(r["ok"])
        data, ct = self.get(f"/api/blackbox/download?p=demo&file={r['file']}"); self.assertEqual(ct, "application/zip")
        import io, zipfile
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        for must in ("LEIA-PRIMEIRO.md", "estado/tasks.json", "estado/events.jsonl", "ambiente.txt", "git/log.txt", "projeto/autodev.json"):
            self.assertIn(must, names)

    def test_9_porta_ocupada_por_outro_programa_nao_derruba_o_app(self):
        """O defeito real: outro programa na porta padrão fazia o app morrer em silêncio."""
        import socket
        squatters = []
        base = free_port()
        for off in range(3):                       # outro programa ocupando a porta pedida e as vizinhas
            sq = socket.socket(); sq.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sq.bind(("0.0.0.0", base + off)); sq.listen(1); squatters.append(sq)
            except OSError:
                sq.close()
        try:
            srv, real = appserver._bind(self.h, base)
            try:
                taken = {sq.getsockname()[1] for sq in squatters}
                self.assertNotIn(real, taken)                       # não brigou com o outro programa
                self.assertGreater(real, 0)
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                with urllib.request.urlopen(f"http://127.0.0.1:{real}/api/ping", timeout=5) as r:
                    self.assertTrue(json.loads(r.read()).get("autodev"))   # e o app responde na porta nova
            finally:
                srv.shutdown(); srv.server_close()
        finally:
            for sq in squatters:
                sq.close()

    def test_10_porta_do_arquivo_que_nao_e_do_autodev_e_ignorada(self):
        import socket
        sq = socket.socket(); sq.bind(("127.0.0.1", 0)); sq.listen(5); port = sq.getsockname()[1]
        try:
            appserver.port_file().parent.mkdir(parents=True, exist_ok=True)
            appserver.port_file().write_text(json.dumps({"port": port, "pid": 1}))
            self.assertIsNone(appserver.running_port())            # alguém escuta lá, mas não é o AutoDev
        finally:
            sq.close(); appserver.port_file().unlink(missing_ok=True)

    def test_11_pastas_abrir_listar_e_conversa(self):
        d = self.tmp / "meus" / "app-novo"
        code, r = self.j("/api/add-folder", {"path": str(d)}); self.assertTrue(r["ok"], r); self.assertTrue((d / "autodev.json").exists())
        code, lst = self.j("/api/projects"); self.assertIn("app-novo", [x["name"] for x in lst])
        code, fs = self.j("/api/fs?path=" + str(self.tmp / "meus")); self.assertIn("app-novo", [x["name"] for x in fs["dirs"]])
        self.assertTrue([x for x in fs["dirs"] if x["name"] == "app-novo"][0]["project"])
        p = Project(d); (p.state_dir).mkdir(parents=True, exist_ok=True)
        (p.state_dir / "ideas.jsonl").write_text(json.dumps({"t": 100.0, "text": "faça um blog"}) + "\n")
        st = Store(p.state_dir, p.name); st.set_active(task="T-001", phase="builder", model="m")
        st.live({"tipo": "ferramenta", "ferramenta": "run_command", "resumo": "ls", "estado": "rodando"}); st.event("task_done", task="T-001")
        code, tl = self.j("/api/timeline?p=app-novo&since=0")
        self.assertEqual([i["src"] for i in tl["items"]][0], "idea")                       # a ideia abre a conversa
        self.assertEqual({i["src"] for i in tl["items"]}, {"idea", "live", "event"})
        ts = [i["t"] for i in tl["items"]]; self.assertEqual(ts, sorted(ts))               # em ordem de tempo
        code, r = self.j("/api/remove-folder", {"p": "app-novo"}); self.assertTrue(r["ok"])
        self.assertTrue((d / "autodev.json").exists())                                     # só saiu da lista, nada apagado
        self.assertNotIn("app-novo", [x["name"] for x in self.j("/api/projects")[1]])

    def test_12_eventos_tem_horario_exato_para_ordenar_com_o_ao_vivo(self):
        self.store.event("task_start", task="T-100")
        ev = [json.loads(l) for l in (self.p.state_dir / "events.jsonl").read_text().splitlines()][-1]
        self.assertIsInstance(ev["t"], float)
        self.store.live({"tipo": "ferramenta", "ferramenta": "x", "resumo": "y", "estado": "rodando"})
        code, tl = self.j("/api/timeline?p=demo&since=" + str(ev["t"] - 0.001))
        order = [(i["src"], i["t"]) for i in tl["items"] if i["t"] >= ev["t"]]
        self.assertEqual(order[0][0], "event"); self.assertEqual(order[1][0], "live")      # o evento vem antes do que aconteceu depois dele

    def test_7_so_localhost_e_erro_de_interface_e_registrado(self):
        self.j("/api/ui-error", {"msg": "boom"}); self.assertIn("boom", self.h.err_log.read_text())

    def test_8_leitura_incremental_do_log_ao_vivo(self):
        self.store.set_active(task="T-009", phase="builder", model="m")
        self.store.live({"tipo": "ferramenta", "ferramenta": "run_command", "resumo": "ls", "estado": "rodando"})
        code, a = self.j("/api/live?p=demo&offset=-1"); n = len(a["lines"]); self.assertGreaterEqual(n, 1)
        self.store.live({"tipo": "erro", "resumo": "x"})
        code, b = self.j(f"/api/live?p=demo&offset={a['offset']}"); self.assertEqual(len(b["lines"]), 1)   # só o que é novo
        self.assertEqual(a["lines"][-1]["task"], "T-009")


if __name__ == "__main__":
    unittest.main()
