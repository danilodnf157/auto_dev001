"""Aprender com os próprios erros: barato, medido e sem envenenar a memória (autodev/knowledge/learning.py)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import unittest
from pathlib import Path

from autodev.tests import test_flow
from autodev.tests.test_groqbrain import FlowBase
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.knowledge import learning, memory
from autodev.workflow.runner import Runner

INFRA_ERR = 'agente falhou: status=ERROR invalid model selection (--model "gemini-4-neon-high")'


class ClassifyTest(unittest.TestCase):
    def test_classes_reais_do_gamecraft(self):
        self.assertEqual(learning.classify("pesquisa não produziu saídas válidas: assets/models/*.glb: não existe"), "pesquisa")
        self.assertEqual(learning.classify("código com placeholder/stub proibido: <input placeholder"), "stub")
        self.assertTrue(learning.is_infra("não foi possível obter um teste válido: " + INFRA_ERR))      # o caso real: virava triagem cara
        self.assertTrue(learning.is_infra("agente falhou: 429 Resets in 4h"))
        self.assertTrue(learning.is_infra("esgotadas as tentativas do builder. Último erro:\nagente falhou: status=ERROR authentication failed or timed out"))
        self.assertFalse(learning.is_infra("O teste da tarefa ainda falha"))


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _tf.TemporaryDirectory()
        from autodev.core.store import Store
        self.store = Store(Path(self.tmp.name), "p")

    def tearDown(self):
        self.tmp.cleanup()

    def fail(self, tid, cls):
        learning.record(self.store, "fail", task=tid, cls=cls)

    def test_sem_historico_nada_e_injetado(self):
        self.assertEqual(learning.guard_classes(self.store, {"id": "T-1", "kind": "research"}), [])
        self.assertEqual(learning.hint([], "researcher"), "")

    def test_uma_falha_de_outra_tarefa_nao_basta_duas_sim(self):
        self.fail("T-1", "pesquisa")
        self.assertEqual(learning.guard_classes(self.store, {"id": "T-2", "kind": "research"}), [])        # 1 tarefa: ainda é acaso
        self.fail("T-3", "pesquisa")
        self.assertEqual(learning.guard_classes(self.store, {"id": "T-4", "kind": "research"}), ["pesquisa"])
        self.assertEqual(learning.guard_classes(self.store, {"id": "T-4", "kind": "build"}), [])             # tipo de tarefa errado: sem custo de contexto

    def test_a_propria_tarefa_que_ja_falhou_recebe_a_guarda(self):
        self.fail("T-1", "stub")
        self.assertEqual(learning.guard_classes(self.store, {"id": "T-1", "kind": "build"}), ["stub"])

    def test_dica_so_na_fase_certa_e_curta(self):
        h = learning.hint(["pesquisa", "stub"], "researcher")
        self.assertIn("ls -l", h); self.assertNotIn("TODO", h)                                              # a de stub é do construtor
        self.assertEqual(learning.hint(["pesquisa"], "builder"), "")
        self.assertLess(len(learning.hint(list(learning.GUARDS), "builder")), 701)

    def test_guarda_que_nao_ajuda_e_aposentada(self):
        for t in ("T-1", "T-2"):
            self.fail(t, "pesquisa")
        for i in range(3):                                                                                   # 3 usos, nenhum bom
            learning.record(self.store, "guard", task=f"U-{i}", cls="pesquisa")
            learning.record(self.store, "outcome", task=f"U-{i}", ok=False, attempts=9)
        c = learning.stats(self.store)["classes"]["pesquisa"]
        self.assertEqual((c["guarda_usos"], c["guarda_ajudou"], c["ineficaz"]), (3, 0, True))
        self.assertEqual(learning.guard_classes(self.store, {"id": "T-9", "kind": "research"}), [])         # para de gastar contexto
        self.assertIn("não resolve", learning.summary(self.store)[0]["estado"])

    def test_guarda_que_ajuda_continua(self):
        for t in ("T-1", "T-2"):
            self.fail(t, "pesquisa")
        for i, (ok, att) in enumerate([(True, 1), (True, 2), (False, 9)]):
            learning.record(self.store, "guard", task=f"U-{i}", cls="pesquisa")
            learning.record(self.store, "outcome", task=f"U-{i}", ok=ok, attempts=att)
        c = learning.stats(self.store)["classes"]["pesquisa"]
        self.assertEqual((c["guarda_usos"], c["guarda_ajudou"], c["ineficaz"]), (3, 2, False))
        self.assertEqual(learning.guard_classes(self.store, {"id": "T-9", "kind": "research"}), ["pesquisa"])

    def test_passou_so_na_tentativa_5_nao_conta_como_ajuda(self):
        learning.record(self.store, "guard", task="U", cls="stub"); learning.record(self.store, "outcome", task="U", ok=True, attempts=5)
        self.assertEqual(learning.stats(self.store)["classes"]["stub"]["guarda_ajudou"], 0)

    def test_resumo_mostra_infra_poupada(self):
        learning.record(self.store, "infra", task="T-1", cls="infra_modelo")
        s = learning.summary(self.store)
        self.assertEqual((s[0]["classe"], s[0]["falhas"]), ("infra", 1))


class RunnerLearningTest(FlowBase):
    def test_falha_de_ambiente_nao_vira_triagem_nem_licao_e_volta_para_a_fila(self):
        calls = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            role = next(r for r in ("TESTER", "BUILDER", "TRIAGISTA") if f"Você é o {r}" in prompt)
            calls.append(role)
            if len(calls) <= 4:                                          # todas as tentativas do testador morrem por modelo inválido
                return AgentResult(False, "", 0.1, error=INFRA_ERR, infra="modelo")
            if role == "TESTER":
                return test_flow.writer({"tests/test_calc.py": test_flow.TEST_OK})(Path(cwd))
            return test_flow.writer({"src/calc.py": test_flow.IMPL_OK})(Path(cwd))
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=40); r.store.add(dict(test_flow.TASK))
        out = r.run(max_tasks=1)
        self.assertNotIn("TRIAGISTA", calls)                             # o modelo forte NÃO foi gasto numa falha que não era da tarefa
        t = r.store.get("T-001")
        self.assertEqual(t.get("infra_retries"), 1)                      # voltou uma vez para a fila
        self.assertEqual(t["status"], "pending")
        self.assertEqual(r.store.lessons(), "")                          # nenhuma "lição" falsa
        self.assertEqual(learning.stats(r.store)["infra_poupadas"], 1)
        self.assertEqual(out["failed"], ["T-001"])
        r2 = Runner(self.p, log=lambda *_: None, max_turns=40)           # na rodada seguinte o ambiente voltou: a mesma tarefa conclui
        self.assertEqual(r2.run()["done"], ["T-001"])

    def test_limite_de_retentativas_de_ambiente(self):
        agent.run = lambda *a, **k: AgentResult(False, "", 0.1, error=INFRA_ERR, infra="modelo")
        r = Runner(self.p, log=lambda *_: None, max_turns=200); r.store.add(dict(test_flow.TASK))
        r.run()
        t = r.store.get("T-001")
        self.assertEqual((t["status"], t["infra_retries"]), ("failed", learning.MAX_INFRA_RETRIES))       # não gira para sempre
        self.assertEqual(r.store.lessons(), "")

    def test_guarda_entra_no_prompt_certo_e_o_resultado_e_medido(self):
        for t in ("T-A", "T-B"):                                         # o projeto já viu 'teste_invalido' em 2 tarefas
            learning.record(Runner(self.p, log=lambda *_: None).store, "fail", task=t, cls="teste_invalido")
        prompts = {}

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            role = next(r for r in ("TESTER", "BUILDER") if f"Você é o {r}" in prompt)
            prompts[role] = prompt
            f = {"tests/test_calc.py": test_flow.TEST_OK} if role == "TESTER" else {"src/calc.py": test_flow.IMPL_OK}
            return test_flow.writer(f)(Path(cwd))
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=20); r.store.add(dict(test_flow.TASK))
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertIn("Cuidado: este tipo de erro já se repetiu", prompts["TESTER"])                       # a dica do testador chegou ao testador
        self.assertNotIn("Cuidado: este tipo de erro já se repetiu", prompts["BUILDER"])                   # e não polui o construtor
        c = learning.stats(r.store)["classes"]["teste_invalido"]
        self.assertEqual((c["guarda_usos"], c["guarda_ajudou"]), (1, 1))                                   # passou na 1ª tentativa: ajudou, medido


class LessonHygieneTest(unittest.TestCase):
    def test_licao_de_ambiente_nao_entra_na_memoria(self):
        with _tf.TemporaryDirectory() as d:
            self.assertIsNone(memory.from_lesson(Path(d), "T-1 falhou: " + INFRA_ERR))
            self.assertIsNotNone(memory.from_lesson(Path(d), "T-2 falhou: pesquisa não produziu saídas válidas: assets/x.glb: não existe"))


if __name__ == "__main__":
    unittest.main()
