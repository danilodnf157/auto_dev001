"""Pings: verificação ativa de cota. `agy` de mentira no PATH (nenhum token gasto), modelos marcados como esgotados por log antigo, ping que
solta o modelo no trabalhador e na tela, Claude (arquivo de espera), chaves dos provedores e rotas do app."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import stat
import tempfile
import time
import unittest
from pathlib import Path

from autodev.tests.test_sensenova import Base as SenseBase, K1, K2
from autodev.core.project import Project
from autodev.core.store import Store
from autodev.engines import agent, pings, usage
from autodev.engines.claude import claudemotor
from autodev.engines.groq import groqkeys
from autodev.engines.sense import sensekeys

FAKE_AGY = r'''#!/usr/bin/env python3
import sys, json, time
a = sys.argv; m = a[a.index("--model") + 1]
if m == "slow-model":
    time.sleep(30)
if m == "dead-model":
    sys.stderr.write("boom: not logged in"); sys.exit(3)
if "quota" in m:
    print(json.dumps({"event": "result", "result": {"status": "ERROR", "response": "", "error": "Third-party quota reached. Please switch to Gemini models. Resets in 2h30m0s.", "usage": {"total_tokens": 0}}}))
else:
    print(json.dumps({"event": "step_update", "step_update": {"state": "DONE"}}))
    print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "ok\n", "usage": {"total_tokens": 9473}}}))
'''


FAKE_CLAUDE = r'''#!/usr/bin/env python3
import sys, json
a = sys.argv; m = a[a.index("--model") + 1]; sys.stdin.read()
if "quota" in m:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Usage limit reached (quota). Resets in 2h30m0s."}))
else:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok", "usage": {"input_tokens": 5, "output_tokens": 2}}))
'''


class PingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.t = Path(self.tmp.name)
        _os.environ["AUTODEV_HOME"] = str(self.t / "home")
        pings._cache["m"] = -1.0
        bindir = self.t / "bin"; bindir.mkdir(); f = bindir / "agy"; f.write_text(FAKE_AGY); f.chmod(f.stat().st_mode | stat.S_IEXEC)
        c = bindir / "claude"; c.write_text(FAKE_CLAUDE); c.chmod(c.stat().st_mode | stat.S_IEXEC)
        self.path = _os.environ["PATH"]; _os.environ["PATH"] = f"{bindir}:{self.path}"
        agent.reset()

    def tearDown(self):
        _os.environ["PATH"] = self.path; self.tmp.cleanup()


class PingModelTest(PingBase):
    def test_ok_quota_erro_e_tempo_esgotado_viram_resultados_distintos(self):
        ok = pings.ping_model("gemini-4-neon-high")
        self.assertEqual((ok["ok"], ok["status"], ok["tokens"]), (True, "ok", 9473))
        q = pings.ping_model("claude-quota")
        self.assertEqual((q["ok"], q["status"], q["reset_s"]), (False, "quota", 2 * 3600 + 30 * 60)); self.assertIn("quota", q["error"])
        e = pings.ping_model("dead-model"); self.assertEqual((e["ok"], e["status"]), (False, "erro")); self.assertIn("not logged in", e["error"])
        t0 = time.time(); s = pings.ping_model("slow-model", timeout=1)
        self.assertEqual(s["status"], "erro"); self.assertIn("sem resposta", s["error"]); self.assertLess(time.time() - t0, 10)         # matou o processo

    def test_ping_roda_numa_pasta_vazia_fora_do_projeto(self):
        cwd = self.t / "cwd.txt"; f = self.t / "bin" / "agy"
        f.write_text(FAKE_AGY.replace("a = sys.argv;", f"import os; open({str(cwd)!r}, 'w').write(os.getcwd()); a = sys.argv;"))
        pings.ping_model("m-ok"); self.assertNotIn("teste_continuidade", cwd.read_text()); self.assertIn("autodev-ping-", cwd.read_text())


class EffectsTest(PingBase):
    def exhausted_log(self, model, resets_in="Resets in 108h0m0s"):
        p = Project.init(self.t / "proj"); s = Store(p.state_dir, p.name)
        s.live({"tipo": "erro", "resumo": f"Third-party quota reached. {resets_in}.", "modelo": model})
        return p

    def test_ping_ok_apaga_o_aviso_velho_da_tela_e_sem_ping_ele_continua(self):
        p = self.exhausted_log("gemini-4-neon-high")
        self.assertEqual([x["model"] for x in usage.scan([p.state_dir])["exhausted"]], ["gemini-4-neon-high"])      # só o log velho: marcado esgotado
        pings.run_one("gemini-4-neon-high")                                                                          # o ping prova que responde
        self.assertEqual(usage.scan([p.state_dir])["exhausted"], [])

    def test_ping_com_quota_mostra_o_reset_atual_e_quando_foi_conferido(self):
        p = self.exhausted_log("claude-quota", "Resets in 108h0m0s")
        r = pings.run_one("claude-quota")
        x = usage.scan([p.state_dir])["exhausted"][0]
        self.assertAlmostEqual(x["seconds_left"], 2 * 3600 + 30 * 60, delta=5)                                       # vale o reset do ping, não o do log
        self.assertAlmostEqual(x["verificado"], r["t"], delta=1)

    def test_quota_so_pelo_ping_tambem_aparece(self):
        p = Project.init(self.t / "proj")
        pings.run_one("claude-quota")
        self.assertEqual([x["model"] for x in usage.scan([p.state_dir])["exhausted"]], ["claude-quota"])

    def test_trabalhador_solta_o_modelo_assim_que_um_ping_posterior_der_ok(self):
        m = "gemini-4-neon-high"
        agent.cool(m, 3600); agent._COOL_AT[m] -= 100                                                                # a espera começou há 100 s
        self.assertGreater(agent.cooling(m), 3000)
        pings.record(m, {"ok": False, "status": "quota", "t": time.time()})                                          # ping ruim não solta
        self.assertGreater(agent.cooling(m), 3000)
        pings.record(m, {"ok": True, "status": "ok", "t": time.time()})
        self.assertEqual(agent.cooling(m), 0.0)
        time.sleep(0.02); agent.cool(m, 3600)                                                                        # nova espera DEPOIS do ping ok: vale de novo
        self.assertGreater(agent.cooling(m), 3000)

    def test_claude_ping_atualiza_o_arquivo_de_espera_nos_dois_sentidos(self):
        pings.run_one("claude-quota")
        self.assertAlmostEqual(claudemotor.cool_left(), 2 * 3600 + 30 * 60, delta=5)
        pings.run_one("claude-sonnet-5-5-low")                                                                      # respondeu: Claude voltou
        self.assertEqual(claudemotor.cool_left(), 0.0)


class PingerTest(PingBase):
    class H:
        def __init__(self, ex): self.ex = ex
        def usage(self): return {"exhausted": self.ex}

    def test_so_pinga_o_que_esta_marcado_e_vencido(self):
        called = []
        pg = pings.Pinger(self.H([{"model": "gemini-4-neon-high"}, {"model": "other-quota"}, {"model": "?"}]),
                          ping=lambda m: (called.append(m), {"ok": False, "status": "quota", "reset_s": 60, "t": time.time()})[1])
        self.assertEqual(sorted(pg.tick()), ["gemini-4-neon-high", "other-quota"])                                  # "?" (modelo desconhecido) fica de fora
        self.assertEqual(pg.tick(), [])                                                                              # acabou de pingar: não repete antes de 20 min
        self.assertEqual(pg.targets(time.time() + pings.EVERY + 5), ["gemini-4-neon-high", "other-quota"])
        self.assertEqual(len(called), 2)

    def test_claude_em_espera_pelo_arquivo_tambem_e_conferido(self):
        claudemotor.mark_cool(3600); called = []
        pg = pings.Pinger(self.H([]), ping=lambda m: (called.append(m), {"ok": True, "status": "ok", "t": time.time()})[1])
        self.assertEqual(pg.targets(), [])                                                                          # desligado = zero Claude, nem ping
        claudemotor.set_options(enabled=True); claudemotor.mark_cool(3600)
        pg.tick(); self.assertEqual(called, [pings.CLAUDE_PROBE]); self.assertEqual(claudemotor.cool_left(), 0.0)

    def test_nada_marcado_nao_gasta_nada(self):
        called = []; pg = pings.Pinger(self.H([]), ping=lambda m: called.append(m))
        self.assertEqual(pg.tick(), []); self.assertEqual(called, [])

    def test_erro_no_ping_nao_derruba_o_verificador(self):
        def boom(m): raise RuntimeError("falhou")
        pg = pings.Pinger(self.H([{"model": "x-model"}]), ping=boom)
        self.assertEqual(pg.tick(), []); self.assertIn("falhou", pg.last_error)

    def test_verificar_agora_roda_em_segundo_plano_e_nao_duplica(self):
        called = []
        pg = pings.Pinger(self.H([]), ping=lambda m: (called.append(m), time.sleep(0.3), {"ok": True, "status": "ok", "tokens": 5, "ms": 10, "t": time.time()})[2])
        self.assertTrue(pg.run_now(["a-model", "b-model", "-evil", "ok; rm -rf"]))
        self.assertFalse(pg.run_now()); self.assertTrue(pg.view()["rodando"])
        for _ in range(60):
            if not pg.view()["rodando"]: break
            time.sleep(0.1)
        self.assertEqual(called, ["a-model", "b-model"])                                                              # nome fora do formato nem chega ao agy
        v = {m["model"]: m for m in pg.view()["modelos"]}; self.assertTrue(v["a-model"]["ok"]); self.assertEqual(v["gemini-4-neon-high"]["status"], "nunca")


class ProvidersTest(SenseBase):
    def test_chave_em_espera_ou_invalida_volta_sozinha_quando_o_provedor_responde(self):
        sensekeys.add_keys(f"{K1} {K2}")
        sensekeys.cooldown(sensekeys.key_id(K1), "sensenova-6.8-flash", None, "quota")
        sensekeys.kill(sensekeys.key_id(K2), "401")
        r = pings.ping_providers()                                                                                   # só as marcadas; o servidor de mentira responde ok
        self.assertEqual(sorted(x["ok"] for x in r.values()), [True, True])
        v = {k["mask"][-4:]: k for k in sensekeys.view()["keys"]}
        self.assertEqual((v[K1[-4:]]["status"], v[K2[-4:]]["status"]), ("ok", "ok")); self.assertEqual(v[K1[-4:]]["pools"]["geral"]["espera"], 0)
        self.assertEqual(pings.ping_providers(), {})                                                                 # ninguém marcado: nada a gastar

    def test_chave_que_continua_invalida_fica_marcada(self):
        sensekeys.add_keys(K1); sensekeys.kill(sensekeys.key_id(K1), "401"); self.fake.modes[K1] = "401"
        r = pings.ping_providers(); self.assertEqual([x["ok"] for x in r.values()], [False])
        self.assertEqual(sensekeys.view()["keys"][0]["status"], "invalida")


class ApiTest(PingBase):
    def test_rotas_listam_e_disparam_a_verificacao(self):
        from autodev.app import server as appserver
        h = appserver.Harness(self.t)
        h.pinger.ping = lambda m: {"ok": True, "status": "ok", "tokens": 7, "ms": 5, "t": time.time()}
        v = h.groq_api("GET", "/api/pings", {}); self.assertTrue(v["ok"]); self.assertEqual(len(v["modelos"]), 2)     # Claude desligado: fora do ping
        claudemotor.set_options(enabled=True); self.assertEqual(len(h.groq_api("GET", "/api/pings", {})["modelos"]), 3)
        r = h.groq_api("POST", "/api/pings", {}); self.assertTrue(r["ok"])
        for _ in range(60):
            if not h.pinger.running: break
            time.sleep(0.1)
        self.assertEqual({m["model"]: m["status"] for m in h.groq_api("GET", "/api/pings", {})["modelos"]}["gemini-4-neon-high"], "ok")


if __name__ == "__main__":
    unittest.main()
