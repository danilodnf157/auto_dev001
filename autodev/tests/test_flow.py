"""Testa o fluxo completo do runner com um agente falso (sem gastar tokens)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))   # testes nunca tocam ~/.autodev

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from autodev.core.project import Project
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.workflow import planner
from autodev.workflow.runner import Runner

TEST_OK = '''import unittest
from src.calc import add

class T(unittest.TestCase):
    def test_a(self): self.assertEqual(add(2, 3), 5)
    def test_b(self): self.assertEqual(add(-1, 1), 0)
    def test_c(self): self.assertEqual(add(0, 0), 0)
'''
TEST_TAUTOLOGY = '''import unittest

class T(unittest.TestCase):
    def test_a(self): self.assertTrue(True)
    def test_b(self): self.assertTrue(True)
    def test_c(self): self.assertTrue(True)
'''
IMPL_OK = "def add(a, b):\n    return a + b\n"
IMPL_BAD = "def add(a, b):\n    return a - b\n"

TASK = {"id": "T-001", "kind": "build", "title": "somar", "goal": "somar dois números",
        "files": ["src/calc.py"], "test_file": "tests/test_calc.py",
        "contract": "src/calc.py exporta add(a,b)->soma", "spec": ["add(2,3)=5", "add(-1,1)=0", "add(0,0)=0"]}


class Fake:
    """Roteiro do agente: lista de (papel, ação) consumida na ordem das chamadas."""
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def __call__(self, prompt, cwd, model, timeout=0, on_event=None):
        role = next(r for r in ("TESTER", "BUILDER", "PESQUISADOR", "TRIAGISTA", "PLANEJADOR") if f"Você é o {r}" in prompt)
        self.calls.append((role, model))
        act = self.script.pop(0)
        assert act[0] == role, f"esperava {act[0]}, veio {role}"
        return act[1](Path(cwd)) if callable(act[1]) else AgentResult(True, act[1], 0.1)


def writer(files, text="feito"):
    def f(cwd):
        for name, content in files.items():
            (cwd / name).parent.mkdir(parents=True, exist_ok=True)
            (cwd / name).write_text(content)
        return AgentResult(True, text, 0.1, 10)
    return f


class FlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "proj"
        self.p = Project.init(self.dir)
        (self.dir / "src").mkdir(exist_ok=True)
        (self.dir / "src" / "__init__.py").write_text("")
        subprocess.run(["git", "-C", str(self.dir), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.dir), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"], check=True)
        self.p = Project(self.dir)
        self.orig = agent.run

    def tearDown(self):
        agent.run = self.orig
        self.tmp.cleanup()

    def runner(self, script):
        agent.run = Fake(script)
        r = Runner(self.p, log=lambda *_: None, max_turns=30)
        r.store.add(dict(TASK))
        return r

    def test_caminho_feliz_teste_vermelho_depois_verde_e_merge(self):
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        res = r.run()
        self.assertEqual(res["done"], ["T-001"])
        t = r.store.get("T-001")
        self.assertEqual(t["status"], "done")
        self.assertTrue((self.dir / "src" / "calc.py").exists())      # integrado na branch principal
        self.assertTrue((self.dir / "tests" / "test_calc.py").exists())
        self.assertIn("suíte completa", Path(t["evidence"]).read_text())

    def test_teste_tautologico_e_rejeitado(self):
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_TAUTOLOGY})),
                         ("TESTER", writer({"tests/test_calc.py": TEST_OK})),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])

    def test_escalona_modelo_quando_o_fraco_erra(self):
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})),
                         ("BUILDER", writer({"src/calc.py": IMPL_BAD})),
                         ("BUILDER", writer({"src/calc.py": IMPL_BAD})),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        models = [m for role, m in agent.run.calls if role == "BUILDER"]
        self.assertEqual(models, ["gemini-3.8-flash-high", "gemini-3.8-flash-high", "gemini-4-neon-high"])

    def test_builder_nao_pode_editar_o_teste(self):
        cheat = writer({"tests/test_calc.py": TEST_TAUTOLOGY, "src/calc.py": IMPL_BAD})
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", cheat),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertIn("add(2, 3), 5", (self.dir / "tests" / "test_calc.py").read_text())

    def test_placeholder_e_proibido(self):
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})),
                         ("BUILDER", writer({"src/calc.py": "def add(a, b):\n    return a + b  # TODO depois\n"})),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])

    def test_bloqueio_vira_triagem_que_cria_pesquisa_antes(self):
        triage = json.dumps({"analysis": "falta estudar o formato", "actions": [
            {"op": "add", "before": True, "task": {
                "key": "r1", "kind": "research", "title": "estudar formato", "goal": "entender o formato X",
                "spec": ["qual o cabeçalho do formato"], "outputs": ["docs/research/formato.md"]}}]})
        report = "# Formato\n" + "texto util " * 60 + "\n## Fontes\nhttps://exemplo.org/a\nhttps://exemplo.org/b\n"
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})),
                         ("BUILDER", "PRECISA: preciso do formato X que não existe no projeto"),
                         ("TRIAGISTA", f"```json\n{triage}\n```"),
                         ("PESQUISADOR", writer({"docs/research/formato.md": report})),
                         # tarefa original volta: teste já existe? não (worktree novo) -> tester de novo
                         ("TESTER", writer({"tests/test_calc.py": TEST_OK})),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        res = r.run()
        self.assertEqual(sorted(res["done"]), ["T-001", "T-002"])
        self.assertEqual(r.store.get("T-001")["depends_on"], ["T-002"])
        self.assertTrue((self.dir / "docs/research/formato.md").exists())

    def test_pesquisa_rejeita_pagina_html_no_lugar_do_arquivo(self):
        t = {"id": "T-009", "kind": "research", "title": "baixar", "goal": "g", "spec": ["s"],
             "outputs": ["docs/r.md", "assets/modelo.glb"]}
        r = self.runner([])
        d = self.dir
        (d / "docs").mkdir(); (d / "assets").mkdir()
        (d / "docs/r.md").write_text("x" * 500 + "\nhttps://a.org\nhttps://b.org\n licença MIT")
        (d / "assets/modelo.glb").write_text("<!DOCTYPE html><html>404</html>")
        errs = r._check_research(t, d)
        self.assertTrue(any("HTML" in e for e in errs), errs)

    def test_validador_do_plano_recusa_tarefa_vaga(self):
        errs = planner.validate_batch([{"key": "a", "title": "melhorar", "goal": "g", "files": ["x.py"],
                                        "test_file": "tests/t.py", "spec": ["funciona"], "contract": "x"}], ["tests"], [])
        self.assertGreaterEqual(len(errs), 2)

    def test_ultima_suite_medida_sobrevive_a_outro_processo(self):
        from autodev.core.store import Store
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        r.run()
        fresh = Store(self.p.state_dir, self.p.name)
        fresh.event("qualquer")
        self.assertGreaterEqual(fresh.suite.get("total", 0), 2)

    def test_orcamento_de_turnos_interrompe_e_preserva_estado(self):
        agent.run = Fake([("TESTER", writer({"tests/test_calc.py": TEST_OK}))])
        r = Runner(self.p, log=lambda *_: None, max_turns=1)
        r.store.add(dict(TASK))
        r.run()
        self.assertEqual(r.store.get("T-001")["status"], "pending")


if __name__ == "__main__":
    unittest.main()


class ResearchGlobTest(unittest.TestCase):
    def test_planner_recusa_output_com_curinga_ou_texto_livre(self):
        from autodev.workflow import planner
        base = {"title": "x", "goal": "y", "kind": "research", "spec": ["a"]}
        for bad in ("assets/models/*.glb", "assets/<nome>.glb", "assets/models/ (um arquivo .glb)"):
            errs = planner.validate_task({**base, "outputs": [bad]}, ["tests"])
            self.assertTrue(any("caminho exato" in e for e in errs), bad)
        self.assertFalse(any("caminho exato" in e for e in planner.validate_task({**base, "outputs": ["assets/models/arvore.glb"]}, ["tests"])))
