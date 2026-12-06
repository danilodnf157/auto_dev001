"""'Rodar produto' em TODO projeto que tem algo para abrir (node, python ou só páginas), inclusive os criados depois.
Antes só o gamecraft tinha o botão: a detecção só existia no `init` e só entendia servidor node."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import tempfile
import unittest
import urllib.request
from pathlib import Path

from autodev.core.project import detect_product, Project
from autodev.quality import invariants, visual

PY_SERVER = '''import os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .app import ola

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        b = ola().encode()
        self.send_response(200); self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass

def main():
    porta = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORTA", "8000"))
    ThreadingHTTPServer(("127.0.0.1", porta), H).serve_forever()

if __name__ == "__main__":
    main()
'''
NODE_SERVER = 'import http from "node:http";\nhttp.createServer((q, r) => r.end("ok")).listen(process.env.PORT || 3000);\n'
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


def mk(tmp, name, files):
    d = Path(tmp) / name
    for rel, txt in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(txt)
    (d / "autodev.json").write_text(json.dumps({"name": name, "test_cmd": "true", "test_file_cmd": "true"}))
    subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
    return d


class DeteccaoDoProduto(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_node_sem_product_no_json_ganha_o_botao_sem_escrever_no_disco(self):
        d = mk(self.tmp.name, "n", {"public/index.html": "<html></html>", "src/server.js": NODE_SERVER})
        antes = (d / "autodev.json").read_text()
        prod = Project(d).cfg["product"]
        self.assertEqual(prod["serve_cmd"], "node src/server.js")
        self.assertEqual(prod["type"], "web")                      # node: a regra de feedback vale
        self.assertEqual((d / "autodev.json").read_text(), antes)  # nada foi reescrito no projeto do dono

    def test_python_com_imports_relativos_roda_como_modulo_com_a_porta_certa(self):
        d = mk(self.tmp.name, "py", {"public/index.html": "<html></html>", "src/__init__.py": "", "src/app.py": "def ola():\n    return 'oi'\n", "src/server.py": PY_SERVER})
        prod = Project(d).cfg["product"]
        self.assertEqual(prod["serve_cmd"], 'PYTHONPATH=. python3 -m src.server "$PORT"')
        self.assertEqual(prod["port_env"], "PORTA")
        self.assertEqual(prod["type"], "web-lite")                 # só abrir; o feedback em node não cabe num servidor python
        self.assertFalse(invariants.feedback_applies(Project(d)))

    def test_so_paginas_sobe_servidor_estatico_na_pasta_certa(self):
        d = mk(self.tmp.name, "est", {"public/index.html": "<html>oi</html>"})
        self.assertEqual(Project(d).cfg["product"]["serve_cmd"], 'python3 -m http.server "$PORT" --bind 127.0.0.1 --directory public')
        d2 = mk(self.tmp.name, "raiz", {"index.html": "<html>oi</html>"})
        self.assertEqual(Project(d2).cfg["product"]["serve_cmd"], 'python3 -m http.server "$PORT" --bind 127.0.0.1 --directory .')

    def test_projeto_vazio_ou_biblioteca_nao_tem_produto(self):
        d = mk(self.tmp.name, "lib", {"src/calc.py": "def add(a, b):\n    return a + b\n", "tests/test_x.py": ""})
        self.assertNotIn("product", Project(d).cfg)
        self.assertIsNone(detect_product(d))

    def test_dono_pode_desligar_e_o_que_ele_escreveu_vale_mais(self):
        d = mk(self.tmp.name, "off", {"public/index.html": "<html></html>"})
        cfg = json.loads((d / "autodev.json").read_text()); cfg["product"] = False
        (d / "autodev.json").write_text(json.dumps(cfg))
        self.assertFalse(Project(d).cfg.get("product"))
        d2 = mk(self.tmp.name, "meu", {"public/index.html": "<html></html>"})
        cfg = json.loads((d2 / "autodev.json").read_text()); cfg["product"] = {"type": "web", "serve_cmd": "make serve"}
        (d2 / "autodev.json").write_text(json.dumps(cfg))
        self.assertEqual(Project(d2).cfg["product"], {"type": "web", "serve_cmd": "make serve"})

    def test_projeto_criado_depois_ganha_o_botao_quando_o_produto_aparece(self):
        d = mk(self.tmp.name, "futuro", {"tests/test_00.py": ""})
        self.assertNotIn("product", Project(d).cfg)                # nasce vazio, como todo projeto novo
        (d / "public").mkdir(); (d / "public/index.html").write_text("<html></html>")
        self.assertEqual(Project(d).cfg["product"]["serve_cmd"], 'python3 -m http.server "$PORT" --bind 127.0.0.1 --directory public')


class RodaDeVerdade(unittest.TestCase):
    """Sobe o servidor detectado de verdade e lê a resposta (nada de simulação)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _get(self, d):
        proc, port, err = visual.start_product(Project(d), timeout=15)
        try:
            self.assertIsNotNone(proc, err)
            return urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode()
        finally:
            visual.stop(proc)

    def test_python_modulo(self):
        d = mk(self.tmp.name, "py", {"public/index.html": "x", "src/__init__.py": "", "src/app.py": "def ola():\n    return 'resposta-python'\n", "src/server.py": PY_SERVER})
        self.assertEqual(self._get(d), "resposta-python")
        self.assertEqual(list(d.rglob("__pycache__")), [])         # testar o produto nunca suja o projeto do dono (.pyc versionado vira "modificado")

    def test_estatico(self):
        d = mk(self.tmp.name, "est", {"public/index.html": "<html>pagina-estatica</html>"})
        self.assertIn("pagina-estatica", self._get(d))


if __name__ == "__main__":
    unittest.main()
