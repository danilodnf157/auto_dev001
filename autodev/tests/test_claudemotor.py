"""Claude como motor opcional: desligado = zero Claude; ligado = só onde rende, com teto diário medido e saída por desempenho (autodev/engines/claude/claudemotor.py).
Nenhum token gasto: `agent.run`/`call_agy` falsos."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import time
import unittest
from pathlib import Path

from autodev.tests import test_flow
from autodev.tests.test_groqbrain import FlowBase
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.engines.claude import claude_agent, claudemotor
from autodev.engines.groq import groqbrain
from autodev.workflow.runner import Runner

CFG_BUILD = ["gemini-3.8-flash-high", "gemini-4-neon-high", "claude-sonnet-5-5-high"]      # o padrão do projeto


class Home(unittest.TestCase):
    """Cada teste com ~/.autodev próprio (config, consumo e livro-razão limpos)."""
    def setUp(self):
        self._tmp = _tf.TemporaryDirectory()
        self._old = _os.environ.get("AUTODEV_HOME")
        _os.environ["AUTODEV_HOME"] = self._tmp.name
        self._agy, self._claude = agent.call_agy, claude_agent.call_claude
        agent.reset()

    def tearDown(self):
        agent.call_agy, claude_agent.call_claude = self._agy, self._claude
        _os.environ["AUTODEV_HOME"] = self._old
        self._tmp.cleanup()
        agent.reset()


class PolicyTest(Home):
    def test_desligado_por_padrao_nenhum_claude_em_lugar_nenhum(self):
        self.assertFalse(claudemotor.load()["enabled"])
        self.assertEqual(claudemotor.ladder(CFG_BUILD, "build"), ["gemini-3.8-flash-high", "gemini-4-neon-high"])
        self.assertEqual(claudemotor.model_for("claude-sonnet-5-5-high", "assess_turn"), claudemotor.SAFE_STRONG)
        self.assertEqual(claudemotor.model_for("claude-sonnet-5-5-high", "plan_turn"), claudemotor.SAFE_STRONG)
        self.assertEqual(claudemotor.model_for("gemini-3.8-flash-high", "plan_turn"), "gemini-3.8-flash-high")      # quem não é Claude fica como está
        self.assertEqual(claudemotor.ladder(["claude-sonnet-5-5-high"], "build"), [claudemotor.SAFE_STRONG])          # nunca devolve lista vazia
        self.assertEqual(claudemotor.shape_chain(["gemini-4-neon-high", "gemini-3.8-flash-high", "claude-sonnet-5-5-high"], "builder"),
                         ["gemini-4-neon-high", "gemini-3.8-flash-high"])

    def test_economia_escala_depois_do_flash_e_julga_com_esforco_medio(self):
        claudemotor.set_options(enabled=True)
        self.assertEqual(claudemotor.ladder(CFG_BUILD, "build"), ["gemini-3.8-flash-high", "claude-sonnet-5-5-medium", "gemini-4-neon-high"])   # 2º degrau, nunca o 1º
        self.assertEqual(claudemotor.ladder(CFG_BUILD, "test"), ["gemini-3.8-flash-high", "gemini-4-neon-high"])                              # teste: sem Claude
        self.assertEqual(claudemotor.ladder(CFG_BUILD, "research"), ["gemini-3.8-flash-high", "gemini-4-neon-high"])
        self.assertEqual(claudemotor.model_for("claude-sonnet-5-5-high", "assess_turn"), "claude-sonnet-5-5-medium")
        self.assertEqual(claudemotor.model_for("claude-sonnet-5-5-high", "triage_turn"), "claude-sonnet-5-5-medium")
        self.assertEqual(claudemotor.model_for("claude-sonnet-5-5-high", "plan_turn"), claudemotor.SAFE_STRONG)      # plano lê o repo todo: fica com o Gemini
        self.assertEqual(claudemotor.shape_chain(["gemini-4-neon-high", "gemini-3.8-flash-high", "claude-sonnet-5-5-high"], "plan_turn")[-1], "claude-sonnet-5-5-medium")
        self.assertNotIn("opus", " ".join(claudemotor.ladder(CFG_BUILD, "build") + [claudemotor.model_for("claude-sonnet-5-5-high", "assess_turn")]))

    def test_modo_forte_vai_na_frente_no_codigo_e_avalia_com_esforco_alto(self):
        claudemotor.set_options(enabled=True, mode="forte")
        self.assertEqual(claudemotor.ladder(CFG_BUILD, "build")[0], "claude-sonnet-5-5-medium")
        self.assertEqual(claudemotor.model_for("claude-sonnet-5-5-high", "assess_turn"), "claude-sonnet-5-5-high")
        self.assertEqual(claudemotor.model_for("claude-sonnet-5-5-high", "plan_turn"), "claude-sonnet-5-5-medium")
        self.assertEqual(claudemotor.ladder(CFG_BUILD, "test"), ["gemini-3.8-flash-high", "gemini-4-neon-high"])     # teste continua sem ele

    def test_tarefa_com_modelos_fixos_so_perde_o_claude_se_ele_esta_fora(self):
        self.assertEqual(claudemotor.ladder(["claude-sonnet-5-5-high", "gemini-4-neon-high"], "build", pinned=True), ["gemini-4-neon-high"])
        claudemotor.set_options(enabled=True)
        self.assertEqual(claudemotor.ladder(["claude-sonnet-5-5-high", "gemini-4-neon-high"], "build", pinned=True), ["claude-sonnet-5-5-high", "gemini-4-neon-high"])

    def test_opcoes_validadas(self):
        with self.assertRaises(ValueError):
            claudemotor.set_options(mode="gastao")
        with self.assertRaises(ValueError):
            claudemotor.set_options(daily_cap=5)
        self.assertEqual(claudemotor.set_options(daily_cap=500_000)["daily_cap"], 500_000)


class BudgetTest(Home):
    def test_teto_diario_tira_o_claude_das_cadeias_e_a_janela_devolve(self):
        claudemotor.set_options(enabled=True, daily_cap=300_000)
        claudemotor.note("claude-sonnet-5-5-medium", 100_000, "assess_turn", True)
        self.assertTrue(claudemotor.usable("builder")[0])                                  # sobram 200 mil: cabe
        claudemotor.note("claude-sonnet-5-5-medium", 150_000, "builder", True)             # sobram 50 mil < MIN_CALL: uma chamada típica não cabe
        ok, why = claudemotor.usable("builder")
        self.assertEqual((ok, why), (False, "teto diário atingido"))
        self.assertEqual(claudemotor.ladder(CFG_BUILD, "build"), ["gemini-3.8-flash-high", "gemini-4-neon-high"])
        self.assertEqual(claudemotor.model_for("claude-sonnet-5-5-high", "assess_turn"), claudemotor.SAFE_STRONG)
        s = claudemotor.summary()
        self.assertEqual((s["usado_24h"], s["restante"], s["ativo"]), (250_000, 50_000, False))
        self.assertIn("teto diário", s["estado"])
        later = time.time() + 25 * 3600                                                    # 25 h depois a janela andou
        self.assertTrue(claudemotor.usable("builder", now=later)[0])

    def test_so_conta_tokens_do_claude(self):
        claudemotor.note("gemini-3.8-flash-high", 999_999, "builder", True)
        self.assertEqual(claudemotor.usage()["total"], 0)

    def test_chamada_pela_politica_registra_o_consumo(self):
        claudemotor.set_options(enabled=True)
        claude_agent.call_claude = lambda *a, **k: AgentResult(True, "ok", 0.1, tokens=42_000)
        agent.set_context(phase="assess_turn", attempt=1)
        try:
            r = agent.call_with_policy("p", Path("."), "claude-sonnet-5-5-medium", 30)
        finally:
            agent.clear_context()
        self.assertTrue(r.ok)
        self.assertEqual(claudemotor.usage()["by_phase"], {"assess_turn": 42_000})


class LedgerTest(Home):
    def test_claude_que_nao_resolve_numa_fase_sai_dela_por_24h(self):
        claudemotor.set_options(enabled=True)
        for _ in range(6):
            groqbrain.record("builder", "claude", False)
        ok, why = claudemotor.usable("builder")
        self.assertFalse(ok); self.assertIn("não resolveu", why)
        self.assertEqual(claudemotor.ladder(CFG_BUILD, "build"), ["gemini-3.8-flash-high", "gemini-4-neon-high"])
        self.assertTrue(claudemotor.usable("assess_turn")[0])                              # avaliar/triar não dependem do livro do código
        self.assertTrue(claudemotor.usable("builder", now=time.time() + 25 * 3600)[0])     # depois de 24 h ele é testado de novo

    def test_amostra_pequena_ou_acerto_bom_mantem(self):
        claudemotor.set_options(enabled=True)
        for _ in range(5):
            groqbrain.record("builder", "claude", False)
        self.assertTrue(claudemotor.usable("builder")[0])                                  # 5 amostras: pouco para condenar
        for _ in range(5):
            groqbrain.record("builder", "claude", True)
        self.assertTrue(claudemotor.usable("builder")[0])                                  # 5/10 = 50%: segue


class CoolingTest(Home):
    def test_modelo_sem_cota_nao_e_chamado_de_novo_ate_o_reset(self):
        calls = []

        def fake(prompt, cwd, model, timeout=900, on_event=None):
            calls.append(model)
            return AgentResult(False, "", 0.1, error="quota", quota=True, infra="quota", retry_after=3600) if model.startswith("claude") else AgentResult(True, "ok", 0.1)
        agent.call_agy = claude_agent.call_claude = fake
        r1 = agent.call_with_policy("p", Path("."), "claude-sonnet-5-5-high", 30)
        r2 = agent.call_with_policy("p", Path("."), "claude-sonnet-5-5-high", 30)
        self.assertTrue(r1.ok and r2.ok)
        self.assertEqual(calls, ["claude-sonnet-5-5-high", "gemini-4-neon-high", "gemini-4-neon-high"])         # a 2ª chamada NÃO gastou outra ida ao Claude
        self.assertGreater(agent.cooling("claude-sonnet-5-5-high"), 3000)
        self.assertGreater(claudemotor.cool_left(), 3000)                                   # a tela (outro processo) enxerga o mesmo aviso

    def test_todos_sem_cota_mantem_a_cadeia_inteira_para_esperar_o_reset(self):
        agent.cool("gemini-4-neon-high", 3600); agent.cool("gemini-3.8-flash-high", 3600); agent.cool("claude-sonnet-5-5-high", 3600)
        self.assertEqual(agent.model_chain("gemini-4-neon-high")[0], "gemini-4-neon-high")      # não devolve cadeia vazia

    def test_ligar_de_novo_limpa_o_aviso_de_cota(self):
        agent.cool("claude-sonnet-5-5-medium", 3600); claudemotor.mark_cool(3600)
        claudemotor.set_options(enabled=True)
        self.assertEqual((agent.cooling("claude-sonnet-5-5-medium"), claudemotor.cool_left()), (0, 0))

    def test_resposta_ok_do_claude_apaga_o_aviso_da_tela(self):
        claudemotor.mark_cool(3600)
        claude_agent.call_claude = lambda *a, **k: AgentResult(True, "ok", 0.1, tokens=10)
        agent.call_with_policy("p", Path("."), "claude-sonnet-5-5-medium", 30)
        self.assertEqual(claudemotor.cool_left(), 0)


class RunnerTest(FlowBase):
    def setUp(self):
        super().setUp()
        self._home = _tf.TemporaryDirectory()
        self._old = _os.environ.get("AUTODEV_HOME")
        _os.environ["AUTODEV_HOME"] = self._home.name

    def tearDown(self):
        _os.environ["AUTODEV_HOME"] = self._old
        self._home.cleanup()
        super().tearDown()

    def test_runner_so_chama_o_claude_depois_do_flash_falhar_duas_vezes_e_mede(self):
        claudemotor.set_options(enabled=True)
        self.p.cfg["models"]["build"] = CFG_BUILD
        used = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            role = next(r for r in ("TESTER", "BUILDER") if f"Você é o {r}" in prompt)
            if role == "TESTER":
                return test_flow.writer({"tests/test_calc.py": test_flow.TEST_OK})(Path(cwd))
            used.append(model)
            bad = model.startswith("gemini-3.8")                       # o Flash erra as 2 tentativas dele; o Claude acerta
            r = test_flow.writer({"src/calc.py": test_flow.IMPL_BAD if bad else test_flow.IMPL_OK})(Path(cwd))
            r.model = model
            return r
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=30); r.store.add(dict(test_flow.TASK))
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertEqual(used, ["gemini-3.8-flash-high", "gemini-3.8-flash-high", "claude-sonnet-5-5-medium"])
        self.assertEqual(groqbrain.stats()["builder"]["outros"], [0, 2])
        self.assertEqual(groqbrain._rate(groqbrain._led(), "builder", "claude")[:2], (1, 1.0))                  # o veredito do Claude foi medido

    def test_desligado_o_runner_nunca_chama_o_claude_mesmo_com_ele_na_config(self):
        self.p.cfg["models"]["build"] = CFG_BUILD
        used = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            role = next(r for r in ("TESTER", "BUILDER") if f"Você é o {r}" in prompt)
            used.append(model)
            f = {"tests/test_calc.py": test_flow.TEST_OK} if role == "TESTER" else {"src/calc.py": test_flow.IMPL_BAD}
            return test_flow.writer(f)(Path(cwd))
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=30); r.store.add(dict(test_flow.TASK))
        r.run()
        self.assertFalse([m for m in used if m.startswith("claude")], used)


if __name__ == "__main__":
    unittest.main()
