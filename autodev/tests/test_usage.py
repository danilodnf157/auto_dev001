"""Uso semanal do agy: só dados medidos (tokens por turno, 'Resets in' dos erros 429), limite opcional do dono."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import tempfile
import time
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from autodev.engines import usage
from autodev.app import server as appserver

NOW = 1_800_000_000.0
H = 3600


def turn(t, model, tokens, ok=True):
    return json.dumps({"ts": "x", "t": t, "kind": "agent_turn", "model": model, "ok": ok, "tokens": tokens, "task": "T-001"})


def err(t, model, msg):
    return json.dumps({"ts": "x", "t": t, "tipo": "erro", "modelo": model, "resumo": msg})


QUOTA = "quota indisponível em {m}: status=ERROR Individual quota reached. Please upgrade your subscription. Resets in 155h25m37s."


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.home = Path(self.tmp.name) / "home"; _os.environ["AUTODEV_HOME"] = str(self.home)
        self.a, self.b = Path(self.tmp.name) / "a", Path(self.tmp.name) / "b"
        for d in (self.a, self.b): d.mkdir()
        usage._cache.update(t=0, v=None, key="")

    def tearDown(self): self.tmp.cleanup()

    def test_soma_7_dias_de_todos_os_projetos_por_modelo_e_familia(self):
        (self.a / "events.jsonl").write_text("\n".join([
            turn(NOW - 1 * H, "gemini-3.8-flash-high", 1000), turn(NOW - 30 * H, "gemini-3.8-flash-high", 2000),
            turn(NOW - 8 * 86400, "gemini-3.8-flash-high", 999_999),                 # fora da janela de 7 dias
            json.dumps({"kind": "task_done", "t": NOW - H})]))
        (self.b / "events.jsonl").write_text(turn(NOW - 2 * H, "claude-sonnet-5-5-high", 500) + "\n" + turn(NOW - 3 * H, "gemini-4-neon-high", 250))
        r = usage.scan([self.a, self.b], now=NOW)
        self.assertEqual(r["total"], 1000 + 2000 + 500 + 250)
        self.assertEqual(r["by_family"], {"Gemini": 3250, "Claude": 500})
        self.assertEqual(r["by_model"]["gemini-3.8-flash-high"], 3000)
        self.assertEqual(r["turns"], 4)
        self.assertEqual(r["daily"][6], 1000 + 500 + 250)                                # hoje
        self.assertEqual(r["daily"][5], 2000)                                            # ontem (30h atrás)
        self.assertTrue(r["partial"] is False)                                           # há evento com mais de 7 dias: histórico completo

    def test_historico_curto_e_marcado_como_parcial_e_sem_arquivo_nao_quebra(self):
        (self.a / "events.jsonl").write_text(turn(NOW - 2 * H, "gemini-3.8-flash-high", 10))
        r = usage.scan([self.a, self.b], now=NOW)                                        # b nem existe
        self.assertTrue(r["partial"]); self.assertEqual(r["total"], 10)
        self.assertEqual(usage.scan([], now=NOW)["total"], 0)

    def test_esgotado_vem_do_resets_in_real_e_some_quando_o_reset_passa_ou_o_modelo_volta(self):
        seen = NOW - 2 * H
        (self.a / "live.jsonl").write_text("\n".join([err(seen - 3600, "claude-sonnet-5-5-high", QUOTA.format(m="claude").replace("155h25m37s", "10h")), err(seen, "claude-sonnet-5-5-high", QUOTA.format(m="claude")),
                                                      err(seen, "gemini-3.8-flash-high", "outro erro qualquer sem reset")]))
        r = usage.scan([self.a], now=NOW)
        self.assertEqual([x["model"] for x in r["exhausted"]], ["claude-sonnet-5-5-high"])
        self.assertEqual(r["exhausted"][0]["family"], "Claude")
        self.assertEqual(r["exhausted"][0]["seconds_left"], int(seen + 155 * H + 25 * 60 + 37 - NOW))   # usa o aviso MAIS RECENTE
        self.assertEqual(usage.scan([self.a], now=seen + 156 * H)["exhausted"], [])                    # reset passou
        (self.a / "events.jsonl").write_text(turn(NOW - H, "claude-sonnet-5-5-high", 1))                 # respondeu depois do aviso
        self.assertEqual(usage.scan([self.a], now=NOW)["exhausted"], [])

    def test_limite_opcional_vira_porcentagem_e_valida(self):
        (self.a / "events.jsonl").write_text(turn(NOW - H, "gemini-3.8-flash-high", 2_500_000))
        self.assertIsNone(usage.scan([self.a], now=NOW)["percent"])
        self.assertEqual(usage.set_limit(10_000_000), 10_000_000)
        r = usage.scan([self.a], now=NOW); self.assertEqual((r["limit"], r["percent"]), (10_000_000, 25.0))
        with self.assertRaises(ValueError): usage.set_limit(5)
        self.assertIsNone(usage.set_limit(None)); self.assertIsNone(usage.get_limit())


class UsageApiTest(unittest.TestCase):
    def test_endpoints_do_app(self):
        with tempfile.TemporaryDirectory() as t:
            _os.environ["AUTODEV_HOME"] = str(Path(t) / "home"); usage._cache.update(t=0, v=None, key="")
            import subprocess
            from autodev.core.project import Project
            root = Path(t) / "root"; (root / "projetos").mkdir(parents=True); subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            p = Project.init(root / "projetos" / "x"); p.state_dir.mkdir(parents=True, exist_ok=True)
            import time as _t
            (p.state_dir / "events.jsonl").write_text(turn(_t.time() - 60, "gemini-3.8-flash-high", 4242))
            srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(appserver.Harness(root))); srv.daemon_threads = True
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            u = json.load(urllib.request.urlopen(base + "/api/usage")); self.assertEqual(u["total"], 4242)
            req = urllib.request.Request(base + "/api/usage/limit", data=json.dumps({"limit": 20000}).encode(), headers={"content-type": "application/json"})
            u = json.load(urllib.request.urlopen(req)); self.assertEqual((u["limit"], u["percent"]), (20000, 21.2))
            bad = urllib.request.Request(base + "/api/usage/limit", data=json.dumps({"limit": 3}).encode(), headers={"content-type": "application/json"})
            self.assertFalse(json.load(urllib.request.urlopen(bad))["ok"])
            srv.shutdown(); srv.server_close()


class RealModelTest(unittest.TestCase):
    def test_conta_quem_respondeu_e_ignora_o_claude_antigo_do_agy(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t); now = time.time()
            (d / "events.jsonl").write_text(json.dumps({"kind": "agent_turn", "t": now - 60, "model": "gemini-3.8-flash-high", "model_real": "deepseek:deepseek-flash", "tokens": 70, "ok": True}) + "\n")
            (d / "live.jsonl").write_text(json.dumps({"tipo": "erro", "t": now - 30, "modelo": "claude-sonnet-5-5-medium", "resumo": "quota: Third-party quota reached. Resets in 100h0m0s."}) + "\n")
            r = usage.scan([d])
            self.assertEqual((r["by_model"], r["by_family"], r["exhausted"]), ({"deepseek:deepseek-flash": 70}, {"DeepSeek": 70}, []))


if __name__ == "__main__":
    unittest.main()
