"""Claude Code como motor (autodev/engines/claude/claude_agent.py): conta (assinatura x chave), ambiente limpo, stream -> eventos, limite do plano e conta recusada.
Nenhum token gasto: um `claude` falso no PATH responde o formato stream-json."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import stat
import sys
import time
import unittest
from pathlib import Path

from autodev.engines import agent, credits, runopts
from autodev.engines.claude import claude_agent, claudemotor
from autodev.app import server as appserver

KEY = "sk-ant-api03-" + "A1b2C3d4_-" * 4 + "WXYZ"

FAKE = r'''#!{py}
import json, os, sys, time
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": True, "planTier": "max_20x", "email": "dono@exemplo.com"}})); sys.exit(0)
mode = open(os.path.join({box!r}, "mode")).read() if os.path.exists(os.path.join({box!r}, "mode")) else "ok"
json.dump({{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "env": {{k: v for k, v in os.environ.items() if k.startswith(("CLAUDE", "ANTHROPIC_"))}}, "cwd": os.getcwd()}},
          open(os.path.join({box!r}, "seen.json"), "w"))
def out(o): print(json.dumps(o), flush=True)
out({{"type": "system", "subtype": "init", "model": "claude-sonnet-5-5"}})
reset = int(time.time()) + 3600
if mode == "limit":
    out({{"type": "rate_limit_event", "rate_limit_info": {{"status": "rejected", "resetsAt": reset, "unifiedWindows": {{"seven_day": {{"utilization": 1.0, "resetsAt": reset}}}}}}}})
    out({{"type": "result", "subtype": "success", "is_error": True, "result": "You've hit your weekly limit"}}); sys.exit(1)
if mode == "auth":
    out({{"type": "result", "subtype": "success", "is_error": True, "result": "Invalid API key · Please run /login (key {key})"}}); sys.exit(1)
u = {{"input_tokens": 2, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 9000, "output_tokens": 10}}
out({{"type": "assistant", "message": {{"id": "m1", "model": "claude-sonnet-5-5", "usage": u, "content": [{{"type": "tool_use", "id": "t1", "name": "Write", "input": {{"file_path": "a.txt"}}}}]}}}})
open("a.txt", "w").write("feito")
out({{"type": "user", "message": {{"content": [{{"type": "tool_result", "tool_use_id": "t1", "content": "arquivo criado"}}]}}}})
out({{"type": "rate_limit_event", "rate_limit_info": {{"status": "allowed", "unifiedWindows": {{"seven_day": {{"utilization": 0.25, "resetsAt": reset}}}}}}}})
out({{"type": "result", "subtype": "success", "is_error": False, "result": "pronto", "usage": u, "total_cost_usd": 0.02}})
'''


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = _tf.TemporaryDirectory(); t = Path(self._tmp.name)
        self.box, self.work = t / "box", t / "work"; self.box.mkdir(); self.work.mkdir(); (t / "bin").mkdir()
        f = t / "bin" / "claude"; f.write_text(FAKE.format(py=sys.executable, box=str(self.box), key=KEY)); f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self._env = dict(_os.environ)
        _os.environ.update(AUTODEV_HOME=str(t / "home"), PATH=f"{t / 'bin'}:{self._env['PATH']}", CLAUDECODE="1", CLAUDE_CODE_ENTRYPOINT="cli", ANTHROPIC_API_KEY="sk-ant-do-shell")
        claude_agent._ACCOUNT["v"] = None
        agent.reset()

    def tearDown(self):
        _os.environ.clear(); _os.environ.update(self._env)
        claude_agent._ACCOUNT["v"] = None
        agent.reset(); self._tmp.cleanup()

    def mode(self, m):
        (self.box / "mode").write_text(m)

    def seen(self):
        return json.loads((self.box / "seen.json").read_text())


class MotorTest(Base):
    def test_claude_nao_passa_mais_pelo_agy_e_o_ambiente_nasce_limpo(self):
        events = []
        r = agent.call_model("faça o arquivo", self.work, "claude-sonnet-5-5-medium", 30, events.append)
        self.assertTrue(r.ok, r.error); self.assertEqual((r.text, r.tools, r.tokens, r.cost), ("pronto", 1, 112, 0.0))   # leitura de cache não conta; assinatura não cobra
        self.assertEqual((self.work / "a.txt").read_text(), "feito")
        s = self.seen()
        self.assertEqual(s["stdin"], "faça o arquivo"); self.assertEqual(s["env"], {})                                     # nada herdado, nem a chave do shell
        a = s["argv"]
        self.assertEqual((a[a.index("--model") + 1], a[a.index("--effort") + 1]), ("claude-sonnet-5-5", "medium"))
        self.assertEqual(a[a.index("--permission-prompts") + 1], "none")
        self.assertNotIn("--dangerously-skip-permissions", a); self.assertNotIn("--bare", a)
        self.assertEqual([e["tipo"] for e in events], ["inicio", "pensamento", "ferramenta", "ferramenta", "resposta"])
        self.assertEqual((events[3]["estado"], events[3]["saida"]), ("feito", "arquivo criado"))
        self.assertEqual(claude_agent.plan_usage()["windows"]["seven_day"]["pct"], 25.0)

    def test_modo_chave_de_api_usa_so_a_chave_com_teto_em_dolar(self):
        claude_agent.set_auth(key=KEY)
        self.assertEqual(stat.S_IMODE(claude_agent.auth_file().stat().st_mode), 0o600)
        r = claude_agent.call_claude("x", self.work, "claude-sonnet-5-5-high", 30)
        self.assertTrue(r.ok, r.error); self.assertEqual(r.cost, 0.02)
        s = self.seen()
        self.assertEqual(s["env"], {"ANTHROPIC_API_KEY": KEY}); self.assertIn("--bare", s["argv"]); self.assertIn("--max-budget-usd", s["argv"])
        self.assertNotIn(KEY, json.dumps(s["argv"]))                                                                      # a chave nunca vai na linha de comando

    def test_limite_do_plano_vira_espera_ate_o_reset(self):
        self.mode("limit")
        r = claude_agent.call_claude("x", self.work, "claude-sonnet-5-5-medium", 30)
        self.assertEqual((r.ok, r.quota, r.infra), (False, True, "quota")); self.assertGreater(r.retry_after, 3500)

    def test_conta_recusada_tira_o_claude_das_cadeias_e_mostra_o_erro_sem_a_chave(self):
        claudemotor.set_options(enabled=True); self.mode("auth")
        r = claude_agent.call_claude("x", self.work, "claude-sonnet-5-5-medium", 30)
        self.assertEqual((r.ok, r.infra), (False, "modelo"))
        self.assertEqual(claudemotor.usable("builder"), (False, "conta recusada (teste a conexão)"))
        s = claudemotor.summary()
        self.assertIn("Invalid API key", s["conexao"]["erro"]); self.assertNotIn(KEY, json.dumps(s)); self.assertNotIn(KEY, r.error)
        self.assertEqual([x["principal"] for x in credits.summary()["linhas"] if x["id"] == "claude"], ["conta recusada"])
        self.mode("ok")
        self.assertTrue(claudemotor.test_connection()["ok"])
        self.assertEqual(claudemotor.usable("builder"), (True, ""))                                                       # testou e passou: volta na hora

    def test_testar_conexao_nao_da_ferramentas_e_conta_no_teto(self):
        res = claudemotor.test_connection()
        self.assertEqual((res["ok"], res["modelo"]), (True, "claude-sonnet-5-5"))
        a = self.seen()["argv"]
        self.assertEqual(a[a.index("--tools") + 1], ""); self.assertNotIn("--allowedTools", a)
        self.assertEqual(claudemotor.usage()["by_phase"], {"teste": 112})

    def test_so_o_claude_disponivel_ele_trabalha_sozinho(self):
        runopts.set_gemini(False)
        claudemotor.set_options(enabled=True)
        self.assertEqual(agent.model_chain("gemini-3.8-flash-high"), ["claude-sonnet-5-5-medium"])


class ServerTest(Base):
    def test_chave_colada_vai_para_o_claude_e_nunca_volta_inteira(self):
        h = appserver.Harness(Path(self._tmp.name))
        r = h.groq_api("POST", "/api/keys/add", {"text": f"minha chave: {KEY}"})
        self.assertEqual((r["ok"], r["claude_novas"], r["sense_novas"], r["deepseek_novas"]), (True, 1, 0, 0))             # sk-ant- não é confundida com sk-
        self.assertEqual((r["claude"]["conexao"]["auth"], r["claude"]["conexao"]["chave"]), ("api", "sk-ant-…WXYZ"))
        for resp in (r, h.groq_api("GET", "/api/groq", {}), h.groq_api("GET", "/api/claude", {})):
            self.assertNotIn(KEY, json.dumps(resp)); self.assertNotIn("dono@exemplo.com", json.dumps(resp))
        r = h.groq_api("POST", "/api/claude/auth", {"key": ""})
        self.assertEqual((r["claude"]["conexao"]["auth"], r["claude"]["conexao"]["chave"]), ("login", ""))
        self.assertEqual(r["claude"]["conexao"]["login"], {"logged": True, "plan": "max_20x"})

    def test_erros_de_conta_aparecem_na_resposta(self):
        h = appserver.Harness(Path(self._tmp.name))
        self.assertIn("sk-ant-", h.groq_api("POST", "/api/claude/auth", {"key": "abc"})["erro"])
        self.assertIn("cole primeiro", h.groq_api("POST", "/api/claude/auth", {"auth": "api"})["erro"])
        self.mode("auth")
        t = h.groq_api("POST", "/api/claude/test", {})["teste"]
        self.assertFalse(t["ok"]); self.assertIn("Invalid API key", t["erro"]); self.assertNotIn(KEY, t["erro"])


if __name__ == "__main__":
    unittest.main()
