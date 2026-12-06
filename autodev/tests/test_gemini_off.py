"""Assinatura do Gemini cancelada = nenhum `gemini-*` chamado, mostrado como se fosse responder, nem repetido no histórico.
Caso real: com o DeepSeek sem saldo, cada passo tentava gemini-3.8 e gemini-4 antes de chegar ao SenseNova."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import time
import unittest
from pathlib import Path

from autodev.core.project import Project
from autodev.core.store import Store
from autodev.engines import agent, runopts
from autodev.engines.claude import claudemotor
from autodev.engines.deepseek import deepseekkeys
from autodev.engines.sense import sensekeys
from autodev.workflow.runner import Runner
from autodev.app import server as appserver

DS = "sk-" + "d" * 32
SENSE = "sk-" + "S9x" * 16


class Base(unittest.TestCase):
    def setUp(self):
        self._t = _tf.TemporaryDirectory(); self.t = Path(self._t.name)
        self._home = _os.environ.get("AUTODEV_HOME"); _os.environ["AUTODEV_HOME"] = str(self.t / "home")
        agent.reset(); agent.clear_context(); runopts.set_gemini(False)
        self._agy = agent.call_agy
        agent.call_agy = lambda *a, **k: self.fail("o agy (Gemini) foi chamado com a assinatura cancelada")

    def tearDown(self):
        agent.call_agy = self._agy; agent.reset(); agent.clear_context()
        _os.environ["AUTODEV_HOME"] = self._home; self._t.cleanup()

    def broke_deepseek(self):
        deepseekkeys.add_keys(DS); deepseekkeys.mark_broke(deepseekkeys.key_id(DS), "402")


class ChainTest(Base):
    def test_deepseek_sem_saldo_nao_traz_o_gemini_de_volta(self):
        self.broke_deepseek(); sensekeys.add_keys(SENSE)
        for asked in ("gemini-3.8-flash-high", "gemini-4-neon-high", "claude-sonnet-5-5-high"):
            chain = agent.model_chain(asked)
            self.assertEqual([m for m in chain if m.startswith("gemini")], [], asked)
            self.assertTrue(any(m.startswith("sense:") for m in chain), (asked, chain))

    def test_claude_de_reserva_continua_depois_do_motor_barato(self):
        self.broke_deepseek(); sensekeys.add_keys(SENSE); claudemotor.set_options(enabled=True)
        agent.set_context(phase="builder", attempt=3)
        chain = agent.model_chain("gemini-3.8-flash-high")
        self.assertLess([m.split(":")[0] for m in chain].index("sense"), next(i for i, m in enumerate(chain) if m.startswith("claude")), chain)

    def test_sem_nenhum_motor_nao_chama_o_gemini_e_nao_quebra(self):
        self.assertEqual(agent.model_chain("gemini-3.8-flash-high"), [])
        old = agent.MAX_QUOTA_WAIT; agent.MAX_QUOTA_WAIT = 0
        try:
            r = agent.call_with_policy("x", self.t, "gemini-3.8-flash-high", 5)
        finally:
            agent.MAX_QUOTA_WAIT = old
        self.assertEqual((r.ok, r.infra), (False, "quota")); self.assertIn("nenhum motor", r.error)

    def test_com_a_assinatura_ligada_nada_muda(self):
        runopts.set_gemini(True)
        self.assertEqual(agent.model_chain("gemini-3.8-flash-high")[0], "gemini-3.8-flash-high")
        self.assertEqual(agent.shown("gemini-4-neon-high"), "gemini-4-neon-high")


class HistoryTest(Base):
    def test_avisos_antigos_do_gemini_somem_do_historico(self):
        d = self.t / "projetos" / "p"; d.mkdir(parents=True); subprocess.run(["git", "init", "-q", str(d)], check=True)
        (d / "autodev.json").write_text(json.dumps({"name": "p", "test_cmd": "true"}))
        h = appserver.Harness(self.t)
        s = Store(h.project("p").state_dir, "p")
        s.live({"tipo": "cota", "resumo": "cota esgotada em gemini-3.8-flash-high — tentando sense:sensenova-6.8-flash"})
        s.live({"tipo": "cota", "resumo": "serviço/rede instável em sense:sensenova-6.8-flash — tentando groq:openai/gpt-oss-120b"})
        s.event("attempt_failed", task="T-1", attempt=1, model="gemini-4-neon-high", line="FALHOU")
        items = h.timeline("p")["items"]
        texto = json.dumps(items, ensure_ascii=False)
        self.assertNotIn("gemini", texto); self.assertIn("rede instável em sense", texto); self.assertIn("FALHOU", texto)
        self.assertEqual(agent.shown("gemini-4-neon-high"), "")

    def test_a_barra_agora_nao_mostra_o_nome_do_degrau_antes_da_resposta(self):    # caso real: "Gemini 3.8" na tela com o SenseNova trabalhando
        d = self.t / "projetos" / "q"; d.mkdir(parents=True); subprocess.run(["git", "init", "-q", str(d)], check=True)
        (d / "autodev.json").write_text(json.dumps({"name": "q", "test_cmd": "true"}))
        r = Runner(Project(d)); seen = {}
        old = agent.run
        def fake(*a, **k):
            seen.update(r.store.active)
            return agent.AgentResult(True, "ok", 0.1, model="sense:sensenova-6.8-flash")
        agent.run = fake
        try:
            r.store.set_active(task="T-1", title="x", phase="implementando", attempt=1)
            r._turn("x", d, "gemini-3.8-flash-high", "builder")
        finally:
            agent.run = old
        self.assertEqual((seen["model"], seen["model_live"]), ("", ""))
        self.assertEqual(r.store.active["model_live"], "sense:sensenova-6.8-flash")


if __name__ == "__main__":
    unittest.main()
