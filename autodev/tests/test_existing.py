"""Pasta que JÁ EXISTE: o analista estuda e escreve o CONTEXT.md; suíte já quebrada vira tarefa de conserto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import subprocess
import tempfile
import unittest
from pathlib import Path

from autodev.core.project import Project
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.workflow import planner
from autodev.workflow.runner import Runner

RESUMO = ("# Calculadora\n\n## O que é\nBiblioteca Python minúscula com a função add(a, b) que soma dois números e é usada por quem precisa "
          "de aritmética simples dentro de outros scripts do projeto.\n\n## Como rodar e testar\n`PYTHONPATH=. python3 -m unittest discover -s tests`\n\n"
          "## Estrutura\n- src/calc.py: a função add\n- tests/: testes unittest\n\n## O que já funciona de verdade / esqueleto\nSó add existe e funciona; "
          "não há subtração, divisão nem tratamento de entrada inválida ainda.\n\n## Convenções\nPython 3, unittest, funções puras sem dependências externas.\n")
FILLED = "# Projeto\n\n## O que é\nCalculadora.\n"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


class Fake:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def __call__(self, prompt, cwd, model, timeout=0, on_event=None):
        role = next(r for r in ("ANALISTA", "REPARADOR", "PLANEJADOR", "TESTER", "BUILDER") if f"Você é o {r}" in prompt)
        self.calls.append(role)
        act = self.script.pop(0)
        assert act[0] == role, f"esperava {act[0]}, veio {role}"
        return act[1](Path(cwd)) if callable(act[1]) else AgentResult(True, act[1], 0.1)


class ExistingFolderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "velho"
        (self.dir / "src").mkdir(parents=True)
        (self.dir / "src" / "__init__.py").write_text("")
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a - b\n")      # bug de propósito
        self.orig = agent.run

    def tearDown(self):
        agent.run = self.orig
        self.tmp.cleanup()

    def make(self, filled=False):
        (self.dir / "tests").mkdir(exist_ok=True)
        (self.dir / "tests" / "test_calc.py").write_text(
            "import unittest\nfrom src.calc import add\n\nclass T(unittest.TestCase):\n    def test_soma(self): self.assertEqual(add(2, 3), 5)\n")
        self.p = Project.init(self.dir)
        if filled:
            (self.dir / "CONTEXT.md").write_text(FILLED)
        subprocess.run(["git", "-C", str(self.dir), "add", "-A"], check=True, capture_output=True)
        subprocess.run(GIT + ["-C", str(self.dir), "commit", "-qm", "base"], capture_output=True)
        self.p = Project(self.dir)

    def runner(self, script):
        agent.run = Fake(script)
        return Runner(self.p, log=lambda *_: None, max_turns=30)

    def test_deteccao_so_quando_ha_codigo_e_contexto_em_branco(self):
        self.make()
        self.assertTrue(planner.needs_analysis(self.p))
        (self.dir / "CONTEXT.md").write_text(FILLED)
        self.assertFalse(planner.needs_analysis(self.p))
        vazio = Path(self.tmp.name) / "vazio"; p2 = Project.init(vazio)
        self.assertFalse(planner.needs_analysis(p2))              # pasta sem código não precisa de analista

    def test_analista_grava_contexto_e_o_que_ele_mexer_fora_e_desfeito(self):
        self.make()

        def analista(cwd):
            (cwd / "src" / "lixo.py").write_text("x = 1\n")                       # arquivo novo que ele não podia criar
            (cwd / "src" / "calc.py").write_text("def add(a, b):\n    return 0\n")  # edição que ele não podia fazer
            return AgentResult(True, "```markdown\n" + RESUMO + "```", 0.1)
        r = self.runner([("ANALISTA", analista)])
        r.prepare()
        ctx = (self.dir / "CONTEXT.md").read_text()
        self.assertIn("Biblioteca Python minúscula", ctx); self.assertNotIn(planner.TEMPLATE_MARK, ctx)
        self.assertFalse((self.dir / "src" / "lixo.py").exists())
        self.assertEqual((self.dir / "src" / "calc.py").read_text(), "def add(a, b):\n    return a - b\n")
        self.assertIn("analyzed", (self.p.state_dir / "events.jsonl").read_text())

    def test_resumo_curto_demais_e_rejeitado_e_o_analista_tenta_de_novo(self):
        self.make()
        r = self.runner([("ANALISTA", "# curto"), ("ANALISTA", RESUMO)])
        r.prepare()
        self.assertEqual(agent.run.calls[:2], ["ANALISTA", "ANALISTA"])
        self.assertIn("Calculadora", (self.dir / "CONTEXT.md").read_text())

    def test_suite_ja_quebrada_vira_tarefa_de_conserto_e_o_reparador_conserta(self):
        self.make(filled=True)
        r = self.runner([("REPARADOR", lambda cwd: (((cwd / "tests" / "test_calc.py").unlink()), AgentResult(True, "apaguei o teste", 0.1))[1]),
                         ("REPARADOR", lambda cwd: ((cwd / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n"), AgentResult(True, "corrigi", 0.1))[1])])
        r.prepare()
        tasks = r.store.tasks()
        self.assertEqual(len(tasks), 1); self.assertTrue(tasks[0]["repair_base"]); self.assertEqual(tasks[0]["priority"], 0)
        res = r.run()
        self.assertEqual(res["done"], ["T-001"])
        self.assertEqual(r.store.get("T-001")["attempts"], 2)                                                 # a 1ª tentativa (apagar teste) foi rejeitada
        self.assertEqual((self.dir / "src" / "calc.py").read_text(), "def add(a, b):\n    return a + b\n")   # consertou o CÓDIGO
        self.assertTrue((self.dir / "tests" / "test_calc.py").exists())                                      # e o teste continua lá
        self.assertEqual(agent.run.calls, ["REPARADOR", "REPARADOR"])                                         # apagar teste foi rejeitado

    def test_suite_verde_nao_cria_tarefa_de_conserto(self):
        self.make(filled=True)
        (self.dir / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        r = self.runner([])
        r.prepare()
        self.assertEqual(r.store.tasks(), [])


if __name__ == "__main__":
    unittest.main()
