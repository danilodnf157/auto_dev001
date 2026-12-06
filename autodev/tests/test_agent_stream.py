"""O parser de streaming do agy, com um `agy` falso que emite eventos no formato real."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))   # testes nunca tocam ~/.autodev

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from autodev.engines import agent
from autodev.engines.claude import claude_agent

EVENTS = [
    {"event": "init", "conversation_id": "c1", "init": {"model": "m", "cwd": "/x", "tools": ["run_command"]}},
    {"event": "step_update", "step_update": {"step_index": 2, "state": "ACTIVE", "step_type": "tool", "tool_name": "run_command",
                                             "tool_info": {"name": "run_command", "parameters": {"CommandLine": "ls -la"}}}},
    {"event": "step_update", "step_update": {"step_index": 2, "state": "DONE", "step_type": "tool", "tool_name": "run_command", "duration_seconds": 0.2,
                                             "tool_info": {"name": "run_command", "parameters": {"CommandLine": "ls -la"}, "output": "total 8\nfoo"}}},
    {"event": "step_update", "step_update": {"step_index": 3, "state": "DONE", "step_type": "agent_response", "duration_seconds": 1.5, "usage": {"output_tokens": 7}}},
    {"event": "result", "result": {"status": "SUCCESS", "response": "pronto\n", "usage": {"total_tokens": 123}}},
]


def fake_agy(tmp: Path, events, exit_code=0, stderr=""):
    script = tmp / "agy"
    script.write_text("#!/usr/bin/env python3\nimport sys, json\n" +
                      f"EV = {json.dumps(events)}\nfor e in EV:\n    print(json.dumps(e), flush=True)\n" +
                      (f"sys.stderr.write({stderr!r})\n" if stderr else "") + f"sys.exit({exit_code})\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)


class StreamTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = os.environ["PATH"]
        os.environ["PATH"] = f"{self.tmp}:{self.old}"
        agent.reset()

    def tearDown(self):
        os.environ["PATH"] = self.old

    def test_sucesso_extrai_resposta_tokens_e_eventos_ao_vivo(self):
        fake_agy(self.tmp, EVENTS)
        seen = []
        r = agent.call_agy("oi", self.tmp, "m", 30, on_event=seen.append)
        self.assertTrue(r.ok); self.assertEqual(r.text, "pronto\n"); self.assertEqual(r.tokens, 123); self.assertEqual(r.tools, 1)
        tipos = [(e["tipo"], e.get("estado")) for e in seen]
        self.assertIn(("ferramenta", "rodando"), tipos); self.assertIn(("ferramenta", "feito"), tipos)
        feito = next(e for e in seen if e.get("estado") == "feito")
        self.assertEqual(feito["resumo"], "ls -la"); self.assertIn("foo", feito["saida"])

    def test_falha_sem_result_vira_erro_com_stderr(self):
        fake_agy(self.tmp, EVENTS[:2], exit_code=1, stderr="cota excedida")
        r = agent.call_agy("oi", self.tmp, "m", 30)
        self.assertFalse(r.ok); self.assertIn("cota excedida", r.error)

    def test_timeout_mata_o_agente_e_avisa(self):
        script = self.tmp / "agy"
        script.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n"); script.chmod(0o755)
        r = agent.call_agy("oi", self.tmp, "m", 1)
        self.assertFalse(r.ok); self.assertIn("timeout", r.error)

    def test_vigia_mata_agente_preso_em_laco(self):
        tool = lambda: {"event": "step_update", "step_update": {"step_index": 2, "state": "DONE", "step_type": "tool", "tool_name": "run_command", "duration_seconds": 0.1,
                                                                 "tool_info": {"name": "run_command", "parameters": {"CommandLine": "npm test"}, "output": "FAIL igual"}}}
        script = self.tmp / "agy"
        script.write_text("#!/usr/bin/env python3\nimport json, sys, time\nfor _ in range(9):\n    print(json.dumps(%r), flush=True)\ntime.sleep(30)\n" % tool())
        script.chmod(0o755)
        seen = []
        t0 = __import__("time").time()
        r = agent.call_agy("oi", self.tmp, "m", 60, on_event=seen.append)
        self.assertFalse(r.ok); self.assertIn("laço detectado", r.error); self.assertLess(__import__("time").time() - t0, 20)   # não esperou os 30 s
        self.assertTrue(any(e.get("tipo") == "erro" for e in seen))

    def test_resposta_final_do_modelo_aparece_ao_vivo(self):
        fake_agy(self.tmp, EVENTS)
        seen = []
        agent.call_agy("oi", self.tmp, "m", 30, on_event=seen.append)
        self.assertIn("pronto", [e["resumo"].strip() for e in seen if e.get("tipo") == "resposta"])

    def test_kill_all_nao_deixa_agente_orfao(self):
        import threading, time
        script = self.tmp / "agy"
        script.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n"); script.chmod(0o755)
        out = {}
        th = threading.Thread(target=lambda: out.update(r=agent.call_agy("oi", self.tmp, "m", 60))); th.start()
        time.sleep(1.0); agent.kill_all(); th.join(10)
        self.assertFalse(th.is_alive()); self.assertFalse(out["r"].ok); self.assertIn("interrompido", out["r"].error)


if __name__ == "__main__":
    unittest.main()


QUOTA_EVENTS = [{"event": "result", "result": {"status": "ERROR", "error": "Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 4m10s."}}]


class QuotaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = os.environ["PATH"]
        os.environ["PATH"] = f"{self.tmp}:{self.old}"
        agent.reset()
        self._call, self._wait, self._claude = agent.call_agy, agent.MAX_QUOTA_WAIT, claude_agent.call_claude

    def tearDown(self):
        os.environ["PATH"] = self.old
        agent.call_agy, agent.MAX_QUOTA_WAIT = self._call, self._wait
        claude_agent.call_claude = self._claude

    def test_cota_do_log_real_e_reconhecida_sem_repetir_em_vao(self):
        fake_agy(self.tmp, QUOTA_EVENTS)
        t0 = __import__("time").time()
        r = agent.call_agy("oi", self.tmp, "claude-x", 30)
        self.assertTrue(r.quota); self.assertEqual(r.retry_after, 250); self.assertFalse(r.ok)
        self.assertLess(__import__("time").time() - t0, 2.5)          # não gasta a 2ª tentativa nem o sleep

    def test_parse_de_tempo_de_reset(self):
        self.assertEqual(agent.retry_after_seconds("Resets in 4m10s."), 250)
        self.assertEqual(agent.retry_after_seconds("retry in 1h 5m"), 3900)
        self.assertEqual(agent.retry_after_seconds("erro qualquer"), 0)

    def test_claude_sem_cota_cai_para_gemini_e_avisa(self):
        calls, seen = [], []
        def fake(prompt, cwd, model, timeout=900, on_event=None):
            calls.append(model)
            return agent.AgentResult(False, "", 0.1, error="quota", quota=True, retry_after=60) if model.startswith("claude") else agent.AgentResult(True, "ok", 0.1)
        agent.call_agy = claude_agent.call_claude = fake
        r = agent.call_with_policy("p", self.tmp, "claude-sonnet-5-5-high", 30, on_event=seen.append)
        self.assertTrue(r.ok); self.assertEqual(r.model, "gemini-4-neon-high"); self.assertEqual(calls, ["claude-sonnet-5-5-high", "gemini-4-neon-high"])
        self.assertTrue(any(e["tipo"] == "cota" for e in seen))

    def test_todos_sem_cota_espera_o_reset_e_retoma(self):
        state = {"n": 0}; seen = []
        def fake(prompt, cwd, model, timeout=900, on_event=None):
            state["n"] += 1
            return agent.AgentResult(False, "", 0.1, error="quota", quota=True, retry_after=1) if state["n"] <= 3 else agent.AgentResult(True, "voltou", 0.1)
        agent.call_agy = claude_agent.call_claude = fake
        r = agent.call_with_policy("p", self.tmp, "claude-sonnet-5-5-high", 30, on_event=seen.append)   # 3 modelos sem cota -> espera ~6s -> volta
        self.assertTrue(r.ok); self.assertEqual(r.text, "voltou")
        self.assertTrue(any("retomo sozinho" in e["resumo"] for e in seen))

    def test_espera_longa_demais_devolve_a_falha_em_vez_de_travar(self):
        agent.MAX_QUOTA_WAIT = 10
        agent.call_agy = claude_agent.call_claude = lambda *a, **k: agent.AgentResult(False, "", 0.1, error="quota", quota=True, retry_after=3600)
        r = agent.call_with_policy("p", self.tmp, "claude-sonnet-5-5-high", 30)
        self.assertFalse(r.ok); self.assertTrue(r.quota)

    def test_erro_comum_nao_dispara_fallback(self):
        calls = []
        def fake(prompt, cwd, model, timeout=900, on_event=None):
            calls.append(model); return agent.AgentResult(False, "", 0.1, error="status=ERROR arquivo inválido")
        agent.call_agy = claude_agent.call_claude = fake
        r = agent.call_with_policy("p", self.tmp, "claude-sonnet-5-5-high", 30)
        self.assertFalse(r.ok); self.assertEqual(len(calls), 1)


class InfraTest(unittest.TestCase):
    def test_classifica_modelo_rede_e_cota(self):
        c = agent.classify_infra
        self.assertEqual(c('invalid model selection (--model "x"): model x is not recognized as a known model'), "modelo")
        self.assertEqual(c("503 Service Unavailable"), "rede")
        self.assertEqual(c("Individual quota reached. Resets in 4m"), "quota")
        self.assertEqual(c("status=ERROR authentication failed or timed out"), "rede")       # caso real do gamecraft: 7 turnos perdidos e uma tarefa 'failed' sem culpa
        self.assertEqual(c("arquivo inválido"), "")

    def test_modelo_nao_reconhecido_cai_para_reserva_sem_virar_falha_da_tarefa(self):
        calls = []
        def fake(prompt, cwd, model, timeout=900, on_event=None):
            calls.append(model)
            if model.startswith("gemini-3.8"):
                return agent.AgentResult(False, "", 0.1, error="invalid model selection: not recognized as a known model", quota=True, infra="modelo", retry_after=60)
            return agent.AgentResult(True, "ok", 0.1)
        old = agent.call_agy; agent.call_agy = fake
        try:
            r = agent.call_with_policy("p", Path(tempfile.mkdtemp()), "gemini-3.8-flash-high", 30)
        finally:
            agent.call_agy = old
        self.assertTrue(r.ok); self.assertEqual(r.model, "gemini-4-neon-high")
