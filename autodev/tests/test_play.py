"""`autodev play`: o script para TESTAR os produtos de todos os projetos que já existem (e os futuros), sem abrir o painel."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import os
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from autodev.core.project import Project
from autodev.delivery import play


def mk(root, name, files):
    d = Path(root) / "projetos" / name
    for rel, txt in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(txt)
    (d / "autodev.json").write_text(json.dumps({"name": name, "test_cmd": "true", "test_file_cmd": "true"}))
    subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
    return d


class Play(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("AUTODEV_HOME"); os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.root = Path(self.tmp.name) / "raiz"
        mk(self.root, "site", {"public/index.html": "<html>site-a</html>"})
        mk(self.root, "outro", {"index.html": "<html>site-b</html>"})
        mk(self.root, "biblioteca", {"src/calc.py": "def add(a, b):\n    return a + b\n"})

    def tearDown(self):
        if self.old is None: os.environ.pop("AUTODEV_HOME", None)
        else: os.environ["AUTODEV_HOME"] = self.old
        self.tmp.cleanup()

    def test_lista_diz_quem_tem_produto_e_quem_e_so_biblioteca(self):
        r = {x["name"]: x for x in play.products(self.root)}
        self.assertEqual(sorted(r), ["biblioteca", "outro", "site"])
        self.assertTrue(r["site"]["runnable"]); self.assertTrue(r["outro"]["runnable"]); self.assertFalse(r["biblioteca"]["runnable"])
        self.assertEqual(r["site"]["cmd"], 'python3 -m http.server "$PORT" --bind 127.0.0.1 --directory public')

    def test_play_sobe_todos_de_verdade_imprime_a_porta_e_desliga_ao_parar(self):
        linhas, stop = [], threading.Event()
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("rc", play.play(None, self.root, open_browser=False, stop=stop, out=linhas.append, wait_s=0.1)))
        t.start()
        try:
            for _ in range(100):
                if sum("http://127.0.0.1:" in l for l in linhas) >= 2:
                    break
                threading.Event().wait(0.2)
            urls = [l.split("http://", 1)[1].split()[0] for l in linhas if "http://127.0.0.1:" in l]
            self.assertEqual(len(urls), 2)                                              # a biblioteca não tem o que abrir
            corpos = sorted(urllib.request.urlopen("http://" + u, timeout=5).read().decode() for u in urls)
            self.assertEqual(corpos, ["<html>site-a</html>", "<html>site-b</html>"])
            self.assertTrue(any("biblioteca" in l and "sem produto" in l for l in linhas))
        finally:
            stop.set(); t.join(20)
        self.assertEqual(res["rc"], 0)
        for u in urls:                                                                  # desligou mesmo
            with self.assertRaises(Exception):
                urllib.request.urlopen("http://" + u, timeout=2)

    def test_play_de_um_nome_so_sobe_aquele_e_nome_errado_falha_claro(self):
        linhas = []
        self.assertEqual(play.play(["nao-existe"], self.root, open_browser=False, stop=threading.Event(), out=linhas.append, wait_s=0.1), 2)
        self.assertTrue(any("nao-existe" in l and "não encontrado" in l for l in linhas))
        linhas.clear()
        self.assertEqual(play.play(["biblioteca"], self.root, open_browser=False, stop=threading.Event(), out=linhas.append, wait_s=0.1), 1)
        self.assertTrue(any("sem produto" in l for l in linhas))


if __name__ == "__main__":
    unittest.main()
