"""Botão "Reabrir app": o próprio app se reinicia (mesma porta, mesma raiz, mesmo processo) para carregar código novo,
sem o dono ir ao terminal. Teste com um app de verdade em segundo plano (raiz temporária: nunca toca nos projetos reais)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from autodev.app import server as appserver

REPO = Path(__file__).resolve().parents[2]
UI = (REPO / "autodev" / "app" / "ui.html").read_text()


def free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def call(port, path, body=None, headers=None, timeout=5):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class Comando(unittest.TestCase):
    def test_argv_mantem_porta_raiz_e_nao_abre_outra_aba(self):
        a = appserver.relaunch_argv(48123, True, Path("/x/raiz"))
        self.assertEqual(a[:5], [sys.executable, "-m", "autodev.cli", "app", "--port"])
        self.assertEqual(a[5], "48123")
        self.assertIn("--no-browser", a)            # a aba que já está aberta reconecta sozinha
        self.assertEqual(a[a.index("--root") + 1], "/x/raiz")
        self.assertNotIn("--no-auto", a)
        self.assertIn("--no-auto", appserver.relaunch_argv(1, False, Path("/x")))


class Tela(unittest.TestCase):
    def test_botao_existe_com_texto_e_ligado_ao_endpoint(self):
        self.assertIn('id="reopen"', UI)
        self.assertIn("Reabrir app", UI)
        self.assertIn("/api/app/reopen", UI)
        self.assertIn("x-autodev-intent", UI.split("/api/app/reopen")[1][:400])   # mesma trava das chaves
        self.assertIn("location.replace(location.pathname)", UI)   # carrega o código novo, sem o ?auto=1 (não religa o que o dono parou)


class AppDeVerdade(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        (cls.tmp / "root" / "projetos").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=cls.tmp / "root", check=True)
        cls.port = free_port()
        env = {**os.environ, "AUTODEV_HOME": str(cls.tmp / "home"), "PYTHONPATH": str(REPO)}
        cls.proc = subprocess.Popen([sys.executable, "-m", "autodev.cli", "app", "--port", str(cls.port), "--no-browser", "--no-auto", "--root", str(cls.tmp / "root")],
                                    cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        cls.ping0 = cls.wait_ping()

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()

    @classmethod
    def wait_ping(cls, different_from=None, secs=30):
        end = time.time() + secs
        while time.time() < end:
            try:
                st, r = call(cls.port, "/api/ping", timeout=1)
                if st == 200 and r.get("autodev") and (different_from is None or r.get("started") != different_from):
                    return r
            except Exception:
                pass
            time.sleep(0.2)
        raise AssertionError("o app não respondeu a tempo")

    def test_recusa_sem_a_intencao_do_proprio_app(self):
        antes = call(self.port, "/api/ping")[1]["started"]
        st, r = call(self.port, "/api/app/reopen", {})
        self.assertEqual(st, 403)
        self.assertFalse(r["ok"])
        time.sleep(1.2)                                             # mais que o atraso do desligamento: se fosse reiniciar, já teria
        self.assertEqual(call(self.port, "/api/ping")[1]["started"], antes)    # nada reiniciou

    def test_recusa_host_estranho(self):
        st, _ = call(self.port, "/api/app/reopen", {}, {"x-autodev-intent": "reopen-app", "Host": "evil.example:80"})
        self.assertEqual(st, 403)

    def test_reabre_de_verdade_mesma_porta_mesmo_processo_e_raiz(self):
        ping = call(self.port, "/api/ping")[1]
        self.assertIn("started", ping)
        st, r = call(self.port, "/api/app/reopen", {}, {"x-autodev-intent": "reopen-app"})
        self.assertEqual((st, r.get("ok")), (200, True))
        novo = self.wait_ping(different_from=ping["started"])
        self.assertEqual(novo["pid"], ping["pid"])           # exec: mesmo processo, quem abriu continua dono dele
        self.assertIsNone(self.proc.poll())
        self.assertEqual(call(self.port, "/api/projects")[0], 200)  # e já serve a API de novo, na mesma raiz temporária
        info = json.loads((self.tmp / "home" / "app.json").read_text())
        self.assertEqual(info["port"], self.port)


if __name__ == "__main__":
    unittest.main()
