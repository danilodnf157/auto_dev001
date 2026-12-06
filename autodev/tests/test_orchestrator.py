"""Orquestrador: vários projetos ao mesmo tempo, fila de espera, limite de vagas, cota, e git serializado entre processos."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from autodev.core import project
from autodev.core.project import git, Project, repo_lock, worker_is_repo_safe
from autodev.workflow import orchestrator
from autodev.workflow.orchestrator import Orchestrator


class FakeHarness:
    """Dois (ou mais) projetos reais em repositórios temporários; start/stop só marcam estado (nenhum processo, nenhum token)."""
    def __init__(self, tmp: Path, names, shared=None):
        self.projs, self.running, self.started = {}, {}, []
        for n in names:
            d = (Path(shared) / n) if shared else tmp / n
            self.projs[n] = Project.init(d)
        self.fail_start = {}

    def projects(self): return {n: p.dir for n, p in self.projs.items()}
    def project(self, n): return self.projs[n]
    def runner(self, p):
        r = self.running.get(p.name)
        return {"running": bool(r), "pid": r, "since": time.time() if r else None, "cmd": "", "lastExit": None}
    def start(self, name, idea=None):
        if name in self.fail_start:
            return {"ok": False, "erro": self.fail_start[name]}
        self.running[name] = 4242 + len(self.started); self.started.append(name)
        p = self.projs[name]; p.state_dir.mkdir(parents=True, exist_ok=True)
        (p.state_dir / "caps.json").write_text(json.dumps({"pid": self.running[name], "repo_lock": True}))
        return {"ok": True, "pid": self.running[name]}
    def stop(self, name):
        self.running.pop(name, None); return {"ok": True}



class OrchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.h = FakeHarness(Path(self.tmp.name), ["a", "b", "c"])
        self.o = Orchestrator(self.h, tick=0.05)

    def tearDown(self):
        self.o.stop(); self.tmp.cleanup()

    def test_padrao_e_limites_do_paralelismo(self):
        self.assertEqual(self.o.load()["max_parallel"], 2)
        self.assertEqual(self.o.set_max(99)["max_parallel"], orchestrator.MAX_LIMIT)
        self.assertEqual(self.o.set_max(0)["max_parallel"], 1)
        self.assertEqual(json.loads(orchestrator.cfg_file().read_text())["max_parallel"], 1)   # persistiu

    def test_fila_respeita_vagas_e_promove_quando_libera(self):
        self.o.set_max(2)
        for n in ("a", "b", "c"):
            self.o.enqueue(n)
        self.assertEqual(self.h.started, ["a", "b"])                 # c espera: só 2 vagas
        self.assertEqual(self.o.load()["queue"], ["c"])
        ov = self.o.overview()
        self.assertEqual((ov["running"], ov["slots"]), (2, 0))
        self.assertEqual({p["name"]: p["queued"] for p in ov["projects"]}["c"], 1)
        self.h.stop("a")                                              # a termina -> a vaga abre
        self.assertEqual(self.o.tick(), ["c"])
        self.assertEqual(self.o.load()["queue"], [])

    def test_cota_esgotada_segura_a_fila(self):
        self.o.enqueue("a")
        st = self.h.projs["a"].state_dir; (st / "status.json").write_text(json.dumps({"active": {"cota": {"msg": "cota", "t": 1}}}))
        self.o.enqueue("b")
        self.assertEqual(self.h.started, ["a"])                       # b espera porque o modelo está sem cota
        self.assertEqual(self.o.overview()["quota"], ["a"])
        (st / "status.json").write_text(json.dumps({"active": {}}))
        self.assertEqual(self.o.tick(), ["b"])

    def test_nome_inexistente_e_dequeue_e_auto_desligado(self):
        self.assertFalse(self.o.enqueue("zzz")["ok"])
        self.o.set_auto(False)
        self.o.enqueue("a")
        self.assertEqual(self.h.started, [])                          # automático desligado: só enfileira
        self.assertEqual(self.o.load()["queue"], ["a"])
        self.o.dequeue("a"); self.assertEqual(self.o.load()["queue"], [])

    def test_erro_de_start_fica_visivel_e_nao_derruba(self):
        self.h.fail_start["a"] = "boom real"
        self.o.enqueue("a")
        ov = self.o.overview()
        self.assertIn("boom real", ov["erro"]); self.assertEqual(ov["queue"], ["a"])

    def test_laco_em_segundo_plano_promove_sozinho(self):
        self.o.set_max(1); self.o.enqueue("a"); self.o.enqueue("b")
        self.o.start(); self.h.stop("a")
        t0 = time.time()
        while "b" not in self.h.started and time.time() - t0 < 5: time.sleep(0.05)
        self.assertIn("b", self.h.started)


class SameRepoTest(unittest.TestCase):
    def test_mesmo_repo_so_bloqueia_com_trabalhador_sem_selo(self):
        with tempfile.TemporaryDirectory() as t:
            _os.environ["AUTODEV_HOME"] = str(Path(t) / "home")
            shared = Path(t) / "repo"; shared.mkdir(); subprocess.run(["git", "-C", str(shared), "init", "-q"], check=True)
            h = FakeHarness(Path(t), ["x", "y"], shared=shared)
            o = Orchestrator(h, tick=0.05)
            self.assertEqual(h.projs["x"].repo, h.projs["y"].repo)
            h.running["x"] = 777                                      # trabalhador ANTIGO: vivo, sem selo
            o.enqueue("y")
            self.assertEqual(h.started, [])                           # y espera em vez de dar erro
            self.assertEqual(o.overview()["projects"][1]["blockedBy"], "x")
            (h.projs["x"].state_dir).mkdir(parents=True, exist_ok=True)
            (h.projs["x"].state_dir / "caps.json").write_text(json.dumps({"pid": 777, "repo_lock": True}))   # agora protege o git
            self.assertEqual(o.tick(), ["y"])
            self.assertFalse(worker_is_repo_safe(h.projs["y"].state_dir, 1))                                 # pid diferente do selo: não vale


class GitLockTest(unittest.TestCase):
    def test_lock_serializa_entre_threads_e_processos(self):
        with tempfile.TemporaryDirectory() as t:
            r = Path(t); subprocess.run(["git", "-C", t, "init", "-q"], check=True)
            order = []
            def w(tag):
                with repo_lock(r):
                    order.append(tag + "+"); time.sleep(0.15); order.append(tag + "-")
            ts = [threading.Thread(target=w, args=(x,)) for x in "ab"]
            [x.start() for x in ts]; [x.join() for x in ts]
            self.assertIn(order, (["a+", "a-", "b+", "b-"], ["b+", "b-", "a+", "a-"]))      # nunca intercala
            code = ("import sys,time;from pathlib import Path;from autodev.core.project import repo_lock\n"
                    "with repo_lock(Path(sys.argv[1])): print('got',flush=True);time.sleep(0.6)")
            held = subprocess.Popen(["python3", "-c", code, t], stdout=subprocess.PIPE, text=True, env={**_os.environ, "PYTHONPATH": str(Path(project.__file__).parent.parent)})
            held.stdout.readline()                                    # outro processo está segurando
            t0 = time.time()
            with repo_lock(r):
                waited = time.time() - t0
            held.wait(); held.stdout.close()
            self.assertGreater(waited, 0.25)

    def test_git_comuns_continuam_funcionando_com_commits_paralelos(self):
        with tempfile.TemporaryDirectory() as t:
            r = Path(t); subprocess.run(["git", "-C", t, "init", "-q"], check=True)
            def work(i):
                git(r, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", f"c{i}")
            ts = [threading.Thread(target=work, args=(i,)) for i in range(6)]
            [x.start() for x in ts]; [x.join() for x in ts]
            self.assertEqual(len(git(r, "log", "--oneline").splitlines()), 6)          # sem index.lock perdido


if __name__ == "__main__":
    unittest.main()
