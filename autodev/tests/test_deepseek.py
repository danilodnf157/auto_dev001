"""DeepSeek: chaves (hex minúsculo), custo em dólar pela tabela oficial, cadeia com o Gemini desligado, laço de ferramentas contra um servidor de mentira com o
formato REAL medido (reasoning_content, cache hit/miss, saldo em /user/balance, 402 sem saldo), memória de acertos por modelo/tarefa e rotas do app.
Não fala com a internet e não gasta um centavo."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import stat
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from autodev.tests.test_sensenova import G1, K1 as SENSE_KEY
from autodev.engines import agent, modelmem, runopts
from autodev.engines.deepseek import deepseek_agent, deepseekkeys
from autodev.engines.groq import groqkeys
from autodev.engines.sense import sensekeys

D1 = "sk-" + "0123456789abcdef" * 2
D2 = "sk-" + "fedcba9876543210" * 2


def ts(y, mo, d, h):
    return datetime(y, mo, d, h, 0, tzinfo=timezone.utc).timestamp()


class Fake:
    def __init__(self):
        self.modes, self.bodies, self.balance = {}, [], {}


def handler(fake):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _send(self, code, obj):
            raw = json.dumps(obj).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

        def _key(self): return self.headers.get("Authorization", "").split()[-1]

        def do_GET(self):
            key, mode = self._key(), None
            mode = fake.modes.get(key, "ok")
            if mode == "401":
                return self._send(401, {"error": {"message": "Authentication Fails"}})
            if self.path.startswith("/user/balance"):
                v = fake.balance.get(key, "1.88")
                return self._send(200, {"is_available": float(v) > 0, "balance_infos": [{"currency": "USD", "total_balance": v}]})
            self._send(200, {"data": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = self._key(); fake.bodies.append({"key": key, **body})
            mode = fake.modes.get(key, "ok")
            if mode == "401":
                return self._send(401, {"error": {"message": "Authentication Fails"}})
            if mode == "402":
                return self._send(402, {"error": {"message": "Insufficient Balance", "type": "unknown_error"}})
            if mode == "429-1" and sum(1 for b in fake.bodies if b["key"] == key) == 1:
                return self._send(429, {"error": {"message": "Rate limit reached"}})
            if mode == "429":
                return self._send(429, {"error": {"message": "Rate limit reached"}})
            if mode == "404":
                return self._send(404, {"error": {"message": "model not found"}})
            usage = {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200, "prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200,
                     "completion_tokens_details": {"reasoning_tokens": 50}}
            if body.get("max_tokens") == 300:
                return self._send(200, {"choices": [{"message": {"role": "assistant", "content": "ok", "reasoning_content": "x"}, "finish_reason": "stop"}], "usage": usage})
            if not any(m["role"] == "tool" for m in body["messages"]):
                call = {"index": 0, "id": "c1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": "out/hello.txt", "content": "oi"})}}
                return self._send(200, {"choices": [{"message": {"role": "assistant", "content": "", "reasoning_content": "vou criar o arquivo", "tool_calls": [call]}, "finish_reason": "tool_calls"}], "usage": usage})
            self._send(200, {"choices": [{"message": {"role": "assistant", "content": "feito", "reasoning_content": "ok"}, "finish_reason": "stop"}], "usage": usage})
    return H


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.fake = Fake(); self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.fake)); self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        _os.environ["AUTODEV_DEEPSEEK_BASE"] = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.cwd = Path(self.tmp.name) / "work"; self.cwd.mkdir(); agent.reset(); agent.clear_context()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); _os.environ.pop("AUTODEV_DEEPSEEK_BASE", None); agent.clear_context(); self.tmp.cleanup()

    def kid(self, key): return deepseekkeys.key_id(key)


class KeysTest(Base):
    def test_chave_hex_e_do_deepseek_as_outras_nao_sao_e_ligam_sozinho(self):
        r = deepseekkeys.add_keys(f"{D1}\n{D2}, {D2}\n{SENSE_KEY} {G1}")
        self.assertEqual((r["added"], r["duplicadas"], r["encontradas"]), (2, 0, 3))               # SenseNova e Groq no meio não são do DeepSeek
        d = deepseekkeys.load(); self.assertTrue(d["enabled"]); self.assertEqual(d["use"], "primary")
        self.assertEqual([k["label"] for k in d["keys"]], ["deepseek 1", "deepseek 2"])

    def test_sensenova_nao_engole_a_chave_do_deepseek(self):
        self.assertEqual(sensekeys.add_keys(f"{D1} {SENSE_KEY}")["added"], 1)
        self.assertEqual([k["key"] for k in sensekeys.load()["keys"]], [SENSE_KEY])

    def test_arquivo_privado_e_chave_nunca_aparece(self):
        deepseekkeys.add_keys(D1)
        self.assertEqual(stat.S_IMODE(deepseekkeys.cfg_file().stat().st_mode), 0o600)
        v = json.dumps(deepseekkeys.view(), ensure_ascii=False); self.assertNotIn(D1, v); self.assertIn("sk-…" + D1[-4:], v)
        self.assertNotIn(D1, groqkeys.redact(f"erro com {D1}"))


class CostTest(Base):
    def test_tabela_oficial_pico_e_fora_do_pico(self):
        peak, off = ts(2026, 11, 23, 2), ts(2026, 11, 22, 12)                                          # segunda 02h UTC / domingo
        self.assertTrue(deepseekkeys.is_peak(peak)); self.assertFalse(deepseekkeys.is_peak(off))
        self.assertFalse(deepseekkeys.is_peak(ts(2026, 11, 23, 12)))                                   # segunda 12h: fora do pico
        u = {"prompt_cache_hit_tokens": 1_000_000, "prompt_cache_miss_tokens": 1_000_000, "completion_tokens": 1_000_000}
        self.assertAlmostEqual(deepseekkeys.cost_of("deepseek-flash", u, peak), 1.506, places=6)       # 0,006 + 0,30 + 1,20
        self.assertAlmostEqual(deepseekkeys.cost_of("deepseek-flash", u, off), 0.753, places=6)
        self.assertAlmostEqual(deepseekkeys.cost_of("deepseek-v4-pro", u, peak), 5.324, places=6)      # 0,044 + 1,32 + 3,96

    def test_sem_campos_de_cache_usa_o_prompt_inteiro_como_perdido(self):
        c = deepseekkeys.cost_of("deepseek-flash", {"prompt_tokens": 1_000_000, "completion_tokens": 0}, ts(2026, 11, 23, 2))
        self.assertAlmostEqual(c, 0.30, places=6)

    def test_gasto_do_dia_cache_e_saldo_estimado(self):
        deepseekkeys.add_keys(D1); kid = self.kid(D1); deepseekkeys.set_balance(kid, 1.0)
        u = {"prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200, "completion_tokens": 200}
        usd = deepseekkeys.note_ok(kid, "deepseek-flash", u)
        v = deepseekkeys.view()
        self.assertAlmostEqual(v["gasto_hoje"]["usd"], round(usd, 4), places=4); self.assertEqual(v["gasto_hoje"]["cache_pct"], 80.0)
        self.assertAlmostEqual(v["saldo"], round(1.0 - usd, 4), places=4)


class ChainTest(Base):
    def setUp(self):
        super().setUp(); deepseekkeys.add_keys(D1)

    def test_gemini_desligado_degrau_fraco_vira_flash_forte_vira_pro(self):
        runopts.set_gemini(False)
        agent.set_context(phase="builder", attempt=1)
        self.assertEqual(deepseekkeys.adjust_chain(["gemini-3.8-flash-high", "gemini-4-neon-high"]), ["deepseek:deepseek-flash"])
        self.assertEqual(deepseekkeys.adjust_chain(["gemini-4-neon-high", "gemini-3.8-flash-high"]), ["deepseek:deepseek-v4-pro"])
        agent.clear_context()                                                                           # planejar/avaliar/triar: fora de uma tentativa
        self.assertEqual(deepseekkeys.adjust_chain(["gemini-3.8-flash-high"]), ["deepseek:deepseek-v4-pro"])

    def test_gemini_ligado_vira_reserva_e_claude_continua_na_frente_das_decisoes(self):
        agent.set_context(phase="builder", attempt=1)
        self.assertEqual(deepseekkeys.adjust_chain(["gemini-3.8-flash-high", "gemini-4-neon-high"]), ["deepseek:deepseek-flash", "gemini-3.8-flash-high", "gemini-4-neon-high"])
        runopts.set_gemini(False); agent.clear_context()
        self.assertEqual(deepseekkeys.adjust_chain(["claude-sonnet-5-5-high", "gemini-4-neon-high"]), ["claude-sonnet-5-5-high", "deepseek:deepseek-v4-pro"])

    def test_modo_reserva_entra_depois_do_gemini_e_antes_do_groq(self):
        deepseekkeys.set_options(use="fallback"); agent.set_context(phase="builder", attempt=1)
        self.assertEqual(deepseekkeys.adjust_chain(["gemini-3.8-flash-high", "groq:x"]), ["gemini-3.8-flash-high", "deepseek:deepseek-flash", "groq:x"])

    def test_sem_saldo_sai_da_cadeia_e_sem_gemini_sobra_o_resto(self):
        runopts.set_gemini(False); deepseekkeys.mark_broke(self.kid(D1), "402")
        self.assertEqual(deepseekkeys.adjust_chain(["gemini-3.8-flash-high", "sense:x"]), ["sense:x"])
        self.assertEqual(deepseekkeys.adjust_chain(["gemini-3.8-flash-high"]), ["gemini-3.8-flash-high"])   # nada mais existe: mantém (a política espera)

    def test_cadeia_completa_do_agente_tem_deepseek_na_frente_e_sense_depois(self):
        runopts.set_gemini(False); sensekeys.add_keys(SENSE_KEY); agent.set_context(phase="builder", attempt=1)
        self.assertEqual(agent.model_chain("gemini-3.8-flash-high"), ["deepseek:deepseek-flash", "sense:sensenova-6.8-flash"])
        sensekeys.set_options(use="primary")                                                            # mesmo "no lugar do Gemini", o DeepSeek continua na frente
        self.assertEqual(agent.model_chain("gemini-3.8-flash-high")[0], "deepseek:deepseek-flash")


class LoopTest(Base):
    def run_ds(self, model="deepseek:deepseek-flash", **ctx):
        agent.set_context(**{"phase": "builder", "attempt": 1, **ctx}); ev = []
        r = deepseek_agent.call_deepseek("faça", self.cwd, model, 60, ev.append); return r, ev

    def test_laco_cria_arquivo_devolve_o_raciocinio_e_conta_o_dinheiro(self):
        deepseekkeys.add_keys(D1); deepseekkeys.set_balance(self.kid(D1), 1.88)
        r, ev = self.run_ds()
        self.assertTrue(r.ok, r.error); self.assertEqual((self.cwd / "out/hello.txt").read_text(), "oi")
        self.assertEqual((r.model, r.tokens, r.tools), ("deepseek:deepseek-flash", 2400, 1))
        self.assertEqual(self.fake.bodies[1]["messages"][2]["reasoning_content"], "vou criar o arquivo")   # a API exige o raciocínio de volta com ferramentas
        self.assertNotIn("index", json.dumps(self.fake.bodies[1]["messages"]))
        one = deepseekkeys.cost_of("deepseek-flash", {"prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200, "completion_tokens": 200})
        self.assertAlmostEqual(r.cost, 2 * one, places=9)
        th = [e for e in ev if e["tipo"] == "pensamento"]; self.assertEqual([e["cache"] for e in th], [800, 800]); self.assertAlmostEqual(sum(e["custo"] for e in th), r.cost, places=9)

    def test_esforco_vem_da_fase_e_da_tentativa(self):
        deepseekkeys.add_keys(D1)
        self.run_ds(phase="researcher"); self.assertEqual(self.fake.bodies[0]["reasoning_effort"], "low")
        self.run_ds(phase="builder"); self.assertEqual(self.fake.bodies[2]["reasoning_effort"], "high")
        self.run_ds("deepseek:deepseek-v4-pro", phase="builder", attempt=3); self.assertEqual(self.fake.bodies[4]["reasoning_effort"], "max")

    def test_historico_nao_e_enxugado_para_nao_perder_o_cache(self):
        self.assertEqual(deepseek_agent.LIMIT_CHARS, 360_000)                                         # só enxuga acima de ~100 mil tokens

    def test_402_tira_a_chave_e_usa_a_outra(self):
        deepseekkeys.add_keys(f"{D1} {D2}"); self.fake.modes[D1] = "402"; deepseekkeys.set_balance(self.kid(D1), 9); deepseekkeys.set_balance(self.kid(D2), 1)
        r, ev = self.run_ds(); self.assertTrue(r.ok, r.error)
        v = {k["mask"][-4:]: k for k in deepseekkeys.view()["keys"]}; self.assertEqual(v[D1[-4:]]["status"], "sem_saldo"); self.assertEqual(v[D2[-4:]]["status"], "ok")
        self.assertTrue(any("sem saldo" in e["resumo"] for e in ev if e["tipo"] == "cota"))

    def test_todas_sem_saldo_vira_resultado_de_cota_para_a_politica(self):
        deepseekkeys.add_keys(D1); self.fake.modes[D1] = "402"
        r, _ = self.run_ds(); self.assertFalse(r.ok); self.assertTrue(r.quota); self.assertEqual(r.infra, "quota")
        self.assertFalse(deepseekkeys.available())                                                       # a cadeia já não inclui o DeepSeek
        self.fake.modes[D1] = "ok"; self.fake.balance[D1] = "5.00"
        out = deepseekkeys.refresh_balances(); self.assertEqual(out["deepseek:" + self.kid(D1)]["saldo"], 5.0)   # a conferência (grátis) devolve a chave
        self.assertTrue(deepseekkeys.available()); r, _ = self.run_ds(); self.assertTrue(r.ok)

    def test_401_marca_invalida(self):
        deepseekkeys.add_keys(D1); self.fake.modes[D1] = "401"
        r, _ = self.run_ds(); self.assertFalse(r.ok); self.assertEqual(deepseekkeys.view()["keys"][0]["status"], "invalida")

    def test_429_de_concorrencia_espera_e_repete_sem_marcar_a_chave(self):
        deepseekkeys.add_keys(D1); self.fake.modes[D1] = "429-1"
        old = deepseekkeys.CONCURRENCY_WAIT; deepseekkeys.CONCURRENCY_WAIT = (0, 0, 0)
        try:
            r, ev = self.run_ds()
        finally:
            deepseekkeys.CONCURRENCY_WAIT = old
        self.assertTrue(r.ok, r.error); self.assertEqual(deepseekkeys.view()["keys"][0]["status"], "ok")

    def test_429_que_nao_acaba_cede_a_vez_como_falha_de_rede(self):
        deepseekkeys.add_keys(D1); self.fake.modes[D1] = "429"
        old = deepseekkeys.CONCURRENCY_WAIT; deepseekkeys.CONCURRENCY_WAIT = (0, 0)
        try:
            r, _ = self.run_ds()
        finally:
            deepseekkeys.CONCURRENCY_WAIT = old
        self.assertFalse(r.ok); self.assertEqual((r.quota, r.infra), (True, "rede"))

    def test_modelo_inexistente_vira_falha_de_infra_do_tipo_modelo(self):
        deepseekkeys.add_keys(D1); self.fake.modes[D1] = "404"
        r, _ = self.run_ds(); self.assertEqual((r.quota, r.infra), (True, "modelo"))

    def test_politica_completa_gemini_desligado_roda_so_no_deepseek(self):
        runopts.set_gemini(False); deepseekkeys.add_keys(D1); agent.set_context(phase="builder", attempt=1)
        r = agent.call_with_policy("faça", self.cwd, "gemini-3.8-flash-high", 60)
        self.assertTrue(r.ok, r.error); self.assertEqual(r.model, "deepseek:deepseek-flash")


class TestKeyTest(Base):
    def test_testar_chave_mostra_saldo_custo_e_os_dois_modelos(self):
        deepseekkeys.add_keys(D1); t = deepseekkeys.test_key(self.kid(D1))
        self.assertTrue(t["ok"], t); self.assertEqual(t["saldo"], 1.88); self.assertEqual(sorted(t["modelos"]), ["deepseek-flash", "deepseek-v4-pro"]); self.assertGreater(t["custo_usd"], 0)
        self.assertEqual([b["model"] for b in self.fake.bodies], ["deepseek-flash", "deepseek-v4-pro"])
        self.fake.modes[D1] = "401"; self.assertFalse(deepseekkeys.test_key(self.kid(D1))["ok"])

    def test_saldo_baixo_marca_sem_saldo(self):
        deepseekkeys.add_keys(D1); self.fake.balance[D1] = "0.00"
        self.assertEqual(deepseekkeys.fetch_balance(self.kid(D1))["status"], "sem_saldo"); self.assertFalse(deepseekkeys.available())


class ModelMemTest(Base):
    def rec(self, model, phase, ok, n=1, task=None, cls=None, usd=0.0):
        for _ in range(n):
            modelmem.record(model, phase, task, cls, ok, 1000, usd, 5.0)

    def ident(self, m): return m

    def test_sem_amostra_vale_a_ordem_configurada(self):
        out, why = modelmem.arrange(["flash", "pro"], self.ident, "builder", "T-1", "builder:.js")
        self.assertEqual((out, why), (["flash", "pro"], []))

    def test_quem_ja_passou_a_tarefa_volta_na_frente_e_quem_falhou_duas_vezes_vai_para_o_fim(self):
        self.rec("pro", "builder", True, task="T-1"); self.rec("flash", "builder", False, 2, task="T-1")
        out, why = modelmem.arrange(["flash", "pro"], self.ident, "builder", "T-1", None)
        self.assertEqual(out, ["pro", "flash"]); self.assertEqual(len(why), 2)
        self.assertEqual(modelmem.arrange(["flash", "pro"], self.ident, "builder", "T-2", None)[0], ["flash", "pro"])      # outra tarefa: sem memória
        self.assertEqual(modelmem.summary()["decisoes"][0]["texto"].split(" · ")[0], "T-1")

    def test_uma_falha_so_nao_basta_para_condenar(self):
        self.rec("flash", "builder", False, 1, task="T-1")
        self.assertEqual(modelmem.arrange(["flash", "pro"], self.ident, "builder", "T-1", None)[0], ["flash", "pro"])

    def test_custo_esperado_barato_que_erra_muito_perde_para_o_caro_que_acerta(self):
        # flash acerta 1 de 12 (chance suavizada 0,2) a US$ 0,04 -> US$ 0,20 por acerto; pro acerta 11 de 12 a US$ 0,15 -> ~US$ 0,17 por acerto
        self.rec("flash", "builder", True, 1, usd=0.04); self.rec("flash", "builder", False, 11, usd=0.04)
        self.rec("pro", "builder", True, 11, usd=0.15); self.rec("pro", "builder", False, 1, usd=0.15)
        p_flash, n = modelmem.chance("flash", "builder"); self.assertEqual(n, 12); self.assertAlmostEqual(p_flash, (1 + 4 * 0.55) / 16, places=9)   # 0,2
        self.assertAlmostEqual(modelmem.expected_cost("flash", "builder"), 0.04 / ((1 + 2.2) / 16), places=9)                                   # 0,04 / 0,2
        out, why = modelmem.arrange(["flash", "pro"], self.ident, "builder", "T-9", None)
        self.assertEqual(out, ["pro", "flash"]); self.assertIn("custo esperado", why[0])

    def test_flash_que_acerta_bem_continua_na_frente(self):
        self.rec("flash", "builder", True, 10, usd=0.04); self.rec("flash", "builder", False, 2, usd=0.04)
        self.rec("pro", "builder", True, 10, usd=0.15); self.rec("pro", "builder", False, 2, usd=0.15)
        self.assertEqual(modelmem.arrange(["flash", "pro"], self.ident, "builder", "T-9", None)[0], ["flash", "pro"])

    def test_classe_de_tarefa_puxa_para_a_fase_e_pesa_com_amostra(self):
        self.rec("flash", "builder", True, 8)                                                   # fase: 8/8
        p_fase, _ = modelmem.chance("flash", "builder")
        self.rec("flash", "builder", False, 6, cls="builder:.html")                             # nesta classe: 0/6 (e a fase passa a 8/14)
        p_cls, _ = modelmem.chance("flash", "builder", "builder:.html")
        self.assertLess(p_cls, modelmem.chance("flash", "builder")[0]); self.assertLess(p_cls, p_fase)

    def test_degraus_que_resolvem_para_o_mesmo_modelo_viram_um(self):
        out, _ = modelmem.arrange(["g-flash", "g-neon", "claude"], lambda m: "deepseek:flash" if m == "g-flash" else "deepseek:pro" if m == "g-neon" else m, "builder", "T-1", None)
        self.assertEqual(out, ["g-flash", "g-neon", "claude"])
        out, _ = modelmem.arrange(["g-flash", "g-neon", "claude"], lambda m: "deepseek:pro" if m in ("g-neon", "claude") else "deepseek:flash", "builder", "T-1", None)
        self.assertEqual(out, ["g-flash", "g-neon"])

    def test_classe_da_tarefa_e_a_fase_mais_a_extensao(self):
        self.assertEqual(modelmem.task_class("builder", {"files": ["src/game.js"]}), "builder:.js"); self.assertEqual(modelmem.task_class("tester", {}), "tester:-")

    def test_tarefas_antigas_sao_esquecidas_e_o_resumo_traz_media_de_dolar(self):
        self.rec("flash", "builder", True, 3, task="T-1", usd=0.02); s = modelmem.summary()
        self.assertEqual(s["tarefas"], 1); self.assertEqual((s["linhas"][0]["acertos"], s["linhas"][0]["n"], s["linhas"][0]["usd_tentativa"]), (3, 3, 0.02))


class AppTest(Base):
    def test_rotas_colar_chave_testar_saldo_e_gemini(self):
        from autodev.app import server as appserver
        h = appserver.Harness(Path(self.tmp.name))
        r = h.groq_api("POST", "/api/keys/add", {"text": f"{D1}\n{SENSE_KEY}\n{G1}"})
        self.assertTrue(r["ok"]); self.assertEqual((r["deepseek_novas"], r["sense_novas"], r["groq_novas"]), (1, 1, 1))
        self.assertNotIn(D1, json.dumps(r))
        g = h.groq_api("GET", "/api/groq", {}); self.assertTrue(g["gemini"]); self.assertEqual(len(g["deepseek"]["keys"]), 1); self.assertIn("linhas", g["memoria"])
        self.assertFalse(h.groq_api("POST", "/api/runopts", {"gemini": False})["gemini"]); self.assertFalse(runopts.gemini_on())
        b = h.groq_api("POST", "/api/deepseek/balance", {}); self.assertEqual(b["deepseek"]["saldo"], 1.88)
        t = h.groq_api("POST", "/api/deepseek/test", {}); self.assertTrue(list(t["testes"].values())[0]["ok"])
        self.assertTrue(h.groq_api("POST", "/api/deepseek/options", {"use": "fallback"})["deepseek"]["use"] == "fallback")
        self.assertTrue(h.groq_api("POST", "/api/deepseek/remove", {"id": self.kid(D1)})["ok"]); self.assertEqual(h.groq_api("GET", "/api/groq", {})["deepseek"]["keys"], [])


class RunnerIntegrationTest(Base):
    def setUp(self):
        super().setUp()
        from autodev.core.project import Project
        self.p = Project.init(Path(self.tmp.name) / "proj"); self._run = agent.run

    def tearDown(self):
        agent.run = self._run; super().tearDown()

    def test_dolar_da_tarefa_acumula_na_tela_e_o_veredito_entra_na_memoria(self):
        from autodev.workflow.runner import Runner
        from autodev.engines.agent import AgentResult
        r = Runner(self.p, log=lambda *_: None, max_turns=50)
        r.store.set_active(task="T-001", phase="builder", model="gemini-3.8-flash-high", attempt=1)
        snaps = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            on_event({"tipo": "pensamento", "resumo": "x", "modelo": "deepseek:deepseek-flash", "tokens": 700, "custo": 0.01})
            snaps.append(dict(r.store.active))
            res = AgentResult(True, "ok", 1, 1000, cost=0.03); res.model = "deepseek:deepseek-flash"
            return res
        agent.run = fake
        res = r._turn("p", Path(self.tmp.name), "gemini-3.8-flash-high", "builder")
        self.assertEqual((snaps[0]["model_live"], snaps[0]["usd_task"]), ("deepseek:deepseek-flash", 0.01))
        self.assertEqual(r.store.active["usd_task"], 0.03)
        r._turn("p", Path(self.tmp.name), "gemini-3.8-flash-high", "builder"); self.assertEqual(r.store.active["usd_task"], 0.06)       # acumula entre tentativas
        r._cls["T-001"] = "builder:.js"; r._verdict("builder", res, False)
        m = modelmem.load()
        self.assertEqual(m["t"]["T-001"]["deepseek:deepseek-flash"], {"n": 1, "ok": 0}); self.assertEqual(m["c"]["deepseek:deepseek-flash"]["builder:.js"], {"n": 1, "ok": 0})
        self.assertEqual(m["m"]["deepseek:deepseek-flash"]["builder"]["usd"], [0.03])

    def test_escada_do_runner_usa_a_memoria_e_junta_degraus_que_viram_o_mesmo_modelo(self):
        from autodev.workflow.runner import Runner
        runopts.set_gemini(False); deepseekkeys.add_keys(D1)
        r = Runner(self.p, log=lambda *_: None, max_turns=50)
        t = {"id": "T-007", "files": ["src/x.js"]}
        self.assertEqual(r._models("build", t), ["gemini-3.8-flash-high", "gemini-4-neon-high"])             # flash, depois pro (claude desligado)
        modelmem.record("deepseek:deepseek-v4-pro", "builder", "T-007", None, True); modelmem.record("deepseek:deepseek-flash", "builder", "T-007", None, False)
        modelmem.record("deepseek:deepseek-flash", "builder", "T-007", None, False)
        self.assertEqual(r._models("build", t), ["gemini-4-neon-high", "gemini-3.8-flash-high"])             # o pro já passou esta tarefa: na frente; flash falhou 2x: fim
        self.assertEqual(r._cls["T-007"], "builder:.js")

    def test_planejar_tambem_mostra_o_modelo_real_e_o_custo(self):
        from autodev.workflow import planner
        from autodev.core.store import Store
        st = Store(self.p.state_dir, self.p.name); st.set_active(task=None, phase="plan_turn", model="gemini-4-neon-high"); cb = planner._live_cb(st, "gemini-4-neon-high")
        self.assertEqual(st.active["model_live"], "gemini-4-neon-high")
        cb({"tipo": "pensamento", "resumo": "x", "modelo": "deepseek:deepseek-v4-pro", "tokens": 500, "custo": 0.02})
        self.assertEqual((st.active["model_live"], st.active["tok_turn"], st.active["usd_task"]), ("deepseek:deepseek-v4-pro", 500, 0.02))


class SmallWorkTest(Base):
    """Trabalho pequeno vai primeiro para os motores GRÁTIS; o pago (DeepSeek) só entra se eles falharem."""
    def setUp(self):
        super().setUp(); deepseekkeys.add_keys(D1); sensekeys.add_keys(SENSE_KEY); runopts.set_gemini(False)

    def ctx(self, phase, attempt=1, chars=20000):
        agent._CTX.v = {"phase": phase, "attempt": attempt, "task": None, "chars": chars}

    def test_destilar_pequeno_vai_primeiro_no_sensenova_e_o_deepseek_fica_de_reserva(self):
        self.ctx("destilar_turn")
        self.assertEqual(agent.model_chain("gemini-4-neon-high"), ["sense:sensenova-6.8-flash", "deepseek:deepseek-flash"])

    def test_pacote_grande_segunda_tentativa_e_fase_critica_vao_direto_ao_deepseek(self):
        self.ctx("destilar_turn", chars=200000); self.assertEqual(agent.model_chain("gemini-4-neon-high")[0], "deepseek:deepseek-flash")   # grande: pago, mas o Flash primeiro
        self.ctx("destilar_turn", attempt=2); self.assertEqual(agent.model_chain("gemini-4-neon-high")[0], "deepseek:deepseek-v4-pro")      # o validador recusou: escala
        self.ctx("assess_turn"); self.assertEqual(agent.model_chain("gemini-4-neon-high")[0], "deepseek:deepseek-flash")                   # julgar não é trabalho pequeno (e custa: Flash primeiro)
        self.ctx("builder", chars=200000); self.assertEqual(agent.model_chain("gemini-3.8-flash-high")[0], "deepseek:deepseek-flash")    # código grande: direto no pago

    def test_teste_pesquisa_e_codigo_pequenos_tambem(self):
        for ph in ("tester", "researcher", "builder", "repairer"):
            self.ctx(ph, chars=30000); self.assertEqual(agent.model_chain("gemini-3.8-flash-high")[0], "sense:sensenova-6.8-flash", ph)

    def test_livro_razao_ruim_tira_o_sensenova_da_frente(self):
        from autodev.engines.groq import groqbrain
        for _ in range(8):
            groqbrain.record("destilar_turn", "sense", False)
        self.ctx("destilar_turn"); self.assertEqual(agent.model_chain("gemini-4-neon-high")[0], "deepseek:deepseek-flash")

    def test_groq_e_sensenova_se_revezam_no_pequeno_e_ambos_ficam_na_cadeia(self):
        groqkeys.add_keys("gsk_" + "G" * 24); groqkeys.set_options(enabled=True)
        firsts = []
        for _ in range(4):
            self.ctx("destilar_turn", chars=9000); c = agent.model_chain("gemini-4-neon-high"); firsts.append(c[0].split(":")[0])
            self.assertEqual(sorted(x.split(":")[0] for x in c), ["deepseek", "groq", "sense"])
        self.assertEqual(sorted(set(firsts)), ["groq", "sense"]); self.assertNotEqual(firsts[0], firsts[1])

    def test_groq_so_pega_o_que_cabe_no_limite_medido(self):
        groqkeys.add_keys("gsk_" + "G" * 24); groqkeys.set_options(enabled=True)
        kid = groqkeys.load()["keys"][0]["id"]; mdl = groqkeys.load()["models"][0]; groqkeys.learn_limit(kid, mdl, 8000)
        self.ctx("destilar_turn", chars=40000)                                                         # ~12 mil tokens: não cabe nos 8 mil por minuto
        self.assertEqual([x.split(":")[0] for x in agent.model_chain("gemini-4-neon-high")][:2], ["sense", "deepseek"]); self.assertEqual(agent.model_chain("gemini-4-neon-high")[-1].split(":")[0], "groq")

    def test_pedido_real_pequeno_cai_no_deepseek_quando_o_gratis_recusa(self):
        _os.environ["AUTODEV_SENSE_BASE"] = "http://127.0.0.1:9"                                        # SenseNova fora do ar
        self.ctx("destilar_turn")
        agent.set_context(phase="destilar_turn", attempt=1)
        try:
            old = agent.call_with_policy
            r = agent.call_with_policy("faça um resumo", self.cwd, "gemini-4-neon-high", 60)
        finally:
            _os.environ.pop("AUTODEV_SENSE_BASE", None)
        self.assertTrue(r.ok, r.error); self.assertEqual(r.model, "deepseek:deepseek-flash")


class CreditsTest(Base):
    def test_painel_traz_deepseek_em_destaque_com_saldo_gasto_e_dias(self):
        from autodev.engines import credits
        deepseekkeys.add_keys(D1); kid = self.kid(D1); deepseekkeys.set_balance(kid, 1.5)
        deepseekkeys.note_ok(kid, "deepseek-flash", {"prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200, "completion_tokens": 200})
        c = credits.summary(); r = c["linhas"][0]
        self.assertEqual((r["id"], r["destaque"], r["estado"]), ("deepseek", True, "ok")); self.assertIn("saldo US$ 1,50", r["principal"]); self.assertIn("hoje US$", r["detalhe"])
        deepseekkeys.set_balance(kid, 0.3); self.assertEqual(credits.summary()["linhas"][0]["estado"], "aviso")
        deepseekkeys.mark_broke(kid, "402"); self.assertEqual(credits.summary()["linhas"][0]["estado"], "sem")

    def test_sensenova_sem_recusa_nao_inventa_limite_e_gemini_desligado_some(self):
        from autodev.engines import credits
        sensekeys.add_keys(SENSE_KEY); sensekeys.note_ok(sensekeys.key_id(SENSE_KEY), "sensenova-6.8-flash", 1_800_000)
        runopts.set_gemini(False)
        import json as _j
        from autodev.engines import pings
        pings.record("gemini-4-neon-high", {"ok": False, "status": "quota", "reset_s": 500000, "t": time.time()})
        rows = {x["id"]: x for x in credits.summary()["linhas"]}
        self.assertIn("1,8M em 5 h", rows["sense"]["detalhe"]); self.assertIn("limite real desconhecido", rows["sense"]["detalhe"])
        self.assertNotIn("gemini", rows)                                                     # assinatura desligada: o Gemini some da tela

    def test_rota(self):
        from autodev.app import server as appserver
        deepseekkeys.add_keys(D1); h = appserver.Harness(Path(self.tmp.name))
        self.assertEqual(h.groq_api("GET", "/api/credits", {})["linhas"][0]["id"], "deepseek")


class PlannerVerdictTest(Base):
    def test_validador_alimenta_o_livro_razao_e_a_memoria_de_acertos(self):
        from autodev.engines.groq import groqbrain
        from autodev.workflow import planner
        from autodev.engines.agent import AgentResult
        from autodev.core.project import Project
        from autodev.core.store import Store
        p = Project.init(Path(self.tmp.name) / "proj"); st = Store(p.state_dir, p.name)

        class A:
            outs = ["nada de json", '```json\n{"x":1}\n```']
            def run(self, prompt, cwd, model, timeout=0, on_event=None):
                r = AgentResult(True, self.outs.pop(0), 1, 100, cost=0.01); r.model = "sense:sensenova-6.8-flash" if len(self.outs) == 1 else "deepseek:deepseek-v4-pro"; return r
        data, errs = planner._ask(p, st, A(), "p", "destilar_turn", lambda d: [], tries=2)
        self.assertEqual((data, errs), ({"x": 1}, []))
        led = groqbrain._led()["destilar_turn"]; self.assertEqual(led["sense"]["last"], [0]); self.assertEqual(led["outros"]["last"], [1])
        self.assertEqual(modelmem.load()["m"]["sense:sensenova-6.8-flash"]["destilar_turn"]["last"], [0])


class WrapUpTest(Base):
    def test_perto_do_tempo_o_modelo_e_mandado_entregar_o_que_ja_apurou(self):
        from autodev.engines.groq import groq_agent
        seen = []

        def chat(messages, pool, deadline, emit):
            seen.append([m["content"] for m in messages if m["role"] == "user"])
            return {"choices": [{"message": {"role": "assistant", "content": "resultado parcial"}, "finish_reason": "stop"}], "usage": {"total_tokens": 10}, "_model": "m"}, None, None
        old = groq_agent.WRAP_AT; groq_agent.WRAP_AT = 0.0
        try:
            r = groq_agent.run_loop("faça", self.cwd, "m", 60, None, prefix="x:", label="x", chat=chat, pool=["m"])
        finally:
            groq_agent.WRAP_AT = old
        self.assertTrue(r.ok); self.assertTrue(any("O tempo está acabando" in u for u in seen[0]))
        seen.clear(); groq_agent.run_loop("faça", self.cwd, "m", 60, None, prefix="x:", label="x", chat=chat, pool=["m"])
        self.assertFalse(any("O tempo está acabando" in u for u in seen[0]))                           # com tempo de sobra, nada muda

    def test_avaliacao_tem_o_dobro_do_tempo_dos_demais_turnos_do_planejador(self):
        from autodev.workflow import planner
        from autodev.engines.agent import AgentResult
        from autodev.core.project import Project
        from autodev.core.store import Store
        p = Project.init(Path(self.tmp.name) / "proj"); st = Store(p.state_dir, p.name); got = {}

        class A:
            def run(self, prompt, cwd, model, timeout=0, on_event=None):
                got[len(got)] = timeout; r = AgentResult(True, '```json\n{}\n```', 1, 1); r.model = model; return r
        planner._ask(p, st, A(), "p", "assess_turn", lambda d: [], tries=1); planner._ask(p, st, A(), "p", "triage_turn", lambda d: [], tries=1)
        self.assertEqual(got, {0: 2 * p.cfg["agent_timeout"], 1: p.cfg["agent_timeout"]})


class TopupTest(Base):
    def test_recarga_e_reconhecida_no_proximo_minuto_e_aparece_no_painel(self):
        from autodev.engines import credits
        deepseekkeys.add_keys(D1); kid = self.kid(D1); deepseekkeys.set_balance(kid, 1.0, now=time.time() - 120)
        self.fake.balance[D1] = "3.00"                                                                   # o dono recarregou na plataforma
        out = deepseekkeys.refresh_balances()                                                            # conferência periódica (a última tem >55 s)
        self.assertEqual(out[f"deepseek:{kid}"]["saldo"], 3.0)
        r = credits.summary()["linhas"][0]; self.assertIn("saldo US$ 3,00", r["principal"]); self.assertIn("recarga de US$ 2,00 reconhecida", r["detalhe"])
        self.assertEqual(deepseekkeys.refresh_balances(), {})                                             # acabou de conferir: não repete antes de ~1 min

    def test_gasto_normal_nao_vira_recarga(self):
        deepseekkeys.add_keys(D1); kid = self.kid(D1); deepseekkeys.set_balance(kid, 1.0); deepseekkeys.set_balance(kid, 0.9)
        self.assertIsNone(deepseekkeys.view()["keys"][0]["recarga"])


class SpendControlTest(Base):
    """Onde o dinheiro vai: Flash primeiro em ler/verificar, Pro no julgamento e nas tentativas seguintes, orçamento por chamada e gasto por fase."""
    def setUp(self):
        super().setUp(); deepseekkeys.add_keys(D1); runopts.set_gemini(False)

    def chain(self, phase, attempt=1, model="gemini-4-neon-high"):
        agent._CTX.v = {"phase": phase, "attempt": attempt, "task": None, "chars": 999999}
        return agent.model_chain(model)[0]

    def test_politica_de_degrau_por_fase_e_tentativa(self):
        F, P = "deepseek:deepseek-flash", "deepseek:deepseek-v4-pro"
        for ph in ("plan_turn", "assess_turn", "destilar_turn", "requisitos_turn"):
            self.assertEqual(self.chain(ph), F, ph); self.assertEqual(self.chain(ph, 2), P, ph)
        self.assertEqual(self.chain("triage_turn"), P); self.assertEqual(self.chain("analise"), P)                       # julgar falha / entender o projeto: Pro
        self.assertEqual(self.chain("builder", model="gemini-3.8-flash-high"), F); self.assertEqual(self.chain("builder", model="gemini-4-neon-high"), P)

    def test_memoria_mostra_flash_caro_ate_acertar_e_o_pro_vai_na_frente(self):
        for _ in range(8):
            modelmem.record("deepseek:deepseek-flash", "assess_turn", None, None, False, 1000, 0.05)
            modelmem.record("deepseek:deepseek-v4-pro", "assess_turn", None, None, True, 1000, 0.15)
        self.assertEqual(self.chain("assess_turn"), "deepseek:deepseek-v4-pro")
        self.assertEqual(self.chain("plan_turn"), "deepseek:deepseek-flash")                                              # outra fase, sem amostra: padrão

    def test_orcamento_por_chamada_manda_fechar_aos_80_e_corta_aos_125(self):
        from autodev.engines.groq import groq_agent
        seen = []; n = [0]

        def chat(messages, pool, deadline, emit):
            n[0] += 1; seen.append([m["content"] for m in messages if m["role"] == "user"])
            call = {"id": f"c{n[0]}", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}
            return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [call]}, "finish_reason": "tool_calls"}], "usage": {"total_tokens": 10}, "_model": "m", "_cost": 0.05}, None, None
        r = groq_agent.run_loop("faça", self.cwd, "m", 600, None, prefix="x:", label="x", chat=chat, pool=["m"], budget=0.10)
        self.assertFalse(r.ok); self.assertIn("orçamento da chamada esgotado", r.error)
        self.assertEqual(n[0], 3); self.assertAlmostEqual(r.cost, 0.15, places=6)                                         # 0,05 + 0,05 (80% = 0,08 -> pede fechar) + 0,05 -> 0,15 >= 125% de 0,10
        self.assertFalse(any("acabando" in u for u in seen[0]) or any("acabando" in u for u in seen[1])); self.assertTrue(any("acabando" in u for u in seen[2]))

    def test_gasto_por_fase_vai_para_a_tela_e_o_deepseek_recebe_o_orcamento_da_fase(self):
        agent.set_context(phase="assess_turn", attempt=1)
        r = deepseek_agent.call_deepseek("faça", self.cwd, "deepseek:deepseek-flash", 60, None)
        self.assertTrue(r.ok); v = deepseekkeys.view()
        self.assertEqual(list(v["por_fase"]), ["assess_turn"]); self.assertAlmostEqual(v["por_fase"]["assess_turn"], round(r.cost, 4), places=4)
        self.assertEqual(deepseekkeys.budget_for("assess_turn"), 0.25); self.assertEqual(deepseekkeys.budget_for("builder"), 0.15); self.assertEqual(deepseekkeys.budget_for(None), 0.15)


class MaskingTest(unittest.TestCase):
    """Mascaramento de observações em LOTE (JetBrains: metade do custo; a cada passo quebraria o cache de prefixo)."""
    def msgs(self, n, size=1000):
        m = [{"role": "system", "content": "s"}, {"role": "user", "content": "p"}]
        for i in range(n):
            m.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}"}]}); m.append({"role": "tool", "tool_call_id": f"c{i}", "name": "read_file", "content": "x" * size})
        return m

    def tool(self, m): return [x["content"] for x in m if x["role"] == "tool"]

    def test_abaixo_do_limite_nada_muda_e_o_cache_fica_intacto(self):
        from autodev.engines.groq import groq_agent
        m = self.msgs(30); before = json.dumps(m)
        self.assertFalse(groq_agent._trim(m, 100_000)); self.assertEqual(json.dumps(m), before)

    def test_estourou_mascara_as_antigas_em_lote_ate_60_porcento_e_poupa_as_10_ultimas(self):
        from autodev.engines.groq import groq_agent
        m = self.msgs(30)                                                                              # 30 observações de 1000 = 30.000 caracteres
        self.assertTrue(groq_agent._trim(m, 25_000))
        t = self.tool(m); masked = [c for c in t if c.startswith("[saída antiga")]
        self.assertTrue(all(c == "x" * 1000 for c in t[-10:]))                                         # as 10 mais recentes intactas
        self.assertIn("1000 caracteres) de read_file: rode de novo se precisar", masked[0])
        self.assertLessEqual(sum(len(str(x.get("content") or "")) for x in m), 25_000 * 0.6 + 2000)     # parou perto de 60% do limite (de uma vez só)
        self.assertFalse(groq_agent._trim(m, 25_000))                                                   # já enxuto: o passo seguinte não mexe em nada (cache estável)
        self.assertEqual([x["tool_call_id"] for x in m if x["role"] == "tool"], [f"c{i}" for i in range(30)])    # estrutura de chamadas preservada

    def test_nunca_mexe_nas_10_ultimas_mesmo_que_estoure(self):
        from autodev.engines.groq import groq_agent
        m = self.msgs(10, 5000); groq_agent._trim(m, 1000)
        self.assertEqual(self.tool(m), ["x" * 5000] * 10)

    def test_arquivo_grande_sem_recorte_devolve_o_comeco_e_ensina_a_ler_o_resto(self):
        from autodev.engines.groq import groq_agent
        d = Path(tempfile.mkdtemp()); (d / "g.txt").write_text("\n".join(f"l{i}" for i in range(1000)))
        out = groq_agent.run_tool(d, "read_file", {"path": "g.txt"})
        self.assertIn("l399", out); self.assertNotIn("l400\n", out + "\n"); self.assertIn("arquivo com 1000 linhas; mostrei 1-400", out)
        self.assertIn("l999", groq_agent.run_tool(d, "read_file", {"path": "g.txt", "offset": 990, "limit": 10}))
        (d / "p.txt").write_text("a\nb"); self.assertEqual(groq_agent.run_tool(d, "read_file", {"path": "p.txt"}), "a\nb")


class DedupeTest(Base):
    """Feedback repetido não gera a mesma correção de novo (antes: 'Servir estáticos de Buffer' 4 vezes, cada uma custando dinheiro)."""
    def setUp(self):
        super().setUp()
        from autodev.core.project import Project
        from autodev.core.store import Store
        self.p = Project.init(Path(self.tmp.name) / "proj"); self.st = Store(self.p.state_dir, self.p.name)

    def task(self, key, title, files=("src/a.js",), test="tests/a.test.js", deps=()):
        return {"key": key, "title": title, "goal": "g", "files": list(files), "test_file": test, "spec": ["a", "b", "c"], "depends_on": list(deps)}

    def test_titulos_muito_parecidos_viram_uma_tarefa_so_e_a_origem_soma(self):
        from autodev.workflow import planner
        planner.enqueue(self.st, [self.task("a", "Servir estáticos de Buffer em memória com Content-Length, ETag, 304, HEAD e gzip", test="tests/t1.js")], "plan:fb1", dedupe=True)
        m = planner.enqueue(self.st, [self.task("b", "Servir estáticos de Buffer atômico com Content-Length, ETag, 304 e HEAD seguro", test="tests/t2.js")], "plan:fb2", dedupe=True)
        self.assertEqual(len(self.st.tasks()), 1); self.assertEqual(m["b"], "T-001")
        self.assertIn("plan:fb1", self.st.get("T-001")["origin"]); self.assertIn("plan:fb2", self.st.get("T-001")["origin"])
        self.assertTrue(any(e.get("kind") == "tarefa_duplicada" for e in map(json.loads, (self.st.dir / "events.jsonl").read_text().splitlines())))

    def test_mesmo_arquivo_de_teste_e_duplicata_mesmo_com_titulo_diferente(self):
        from autodev.workflow import planner
        planner.enqueue(self.st, [self.task("a", "Consertar o carregamento", test="tests/boot.test.js")], "o", dedupe=True)
        planner.enqueue(self.st, [self.task("b", "Algo totalmente outro", test="tests/boot.test.js")], "o", dedupe=True); self.assertEqual(len(self.st.tasks()), 1)

    def test_tarefas_diferentes_nao_sao_fundidas_e_dependencias_seguem_a_existente(self):
        from autodev.workflow import planner
        planner.enqueue(self.st, [self.task("a", "Servir estáticos de Buffer com ETag", test="tests/t1.js")], "o", dedupe=True)
        m = planner.enqueue(self.st, [self.task("b", "Servir estáticos de Buffer com ETag e 304", test="tests/t2.js"),
                                      self.task("c", "Pré-carregar three.js no boot do jogo", files=("src/boot.js",), test="tests/t3.js", deps=["b"])], "o", dedupe=True)
        self.assertEqual(m["b"], "T-001"); self.assertEqual(len(self.st.tasks()), 2)
        self.assertEqual(self.st.get(m["c"])["depends_on"], ["T-001"])                                       # c depende da tarefa que já existia

    def test_tarefa_concluida_ou_triagem_nao_conta_como_duplicata(self):
        from autodev.workflow import planner
        planner.enqueue(self.st, [self.task("a", "Servir estáticos de Buffer com ETag")], "o", dedupe=True); self.st.update("T-001", status="done")
        planner.enqueue(self.st, [self.task("b", "Servir estáticos de Buffer com ETag", test="tests/other.js")], "o", dedupe=True); self.assertEqual(len(self.st.tasks()), 2)
        planner.enqueue(self.st, [self.task("c", "Servir estáticos de Buffer com ETag", test="tests/third.js")], "triage:T-002")           # sem dedupe (replanejamento)
        self.assertEqual(len(self.st.tasks()), 3)


if __name__ == "__main__":
    unittest.main()
