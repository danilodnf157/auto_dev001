"""O cérebro do Groq: limites medidos por par chave x modelo, fatiar no tempo/pacote, escada de qualidade e livro-razão de resultados.
Servidor Groq de mentira (o mesmo de test_groq); nenhum teste fala com a internet."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import time
import unittest
from pathlib import Path

from autodev.tests import test_flow
from autodev.tests.test_groq import Base, KA, KB, KC
from autodev.core.project import Project
from autodev.core.store import Store
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.engines.groq import groq_agent, groqbrain, groqkeys
from autodev.knowledge.context import build_pack
from autodev.workflow.runner import Runner

M1, M2, M3 = groqkeys.DEFAULT_MODELS


def pair(kid, m):
    return groqkeys.state().get(kid, {}).get("models", {}).get(m, {})


class BucketsTest(Base):
    def test_duracoes_do_groq(self):
        self.assertAlmostEqual(groqkeys.parse_dur("2m59.56s"), 179.56, places=2)
        self.assertAlmostEqual(groqkeys.parse_dur("7.66s"), 7.66, places=2)
        self.assertEqual(groqkeys.parse_dur("1h2m"), 3720); self.assertAlmostEqual(groqkeys.parse_dur("150ms"), 0.15); self.assertEqual(groqkeys.parse_dur(""), 0)
        self.assertAlmostEqual(groqkeys.wait_seconds({}, "Rate limit reached. Please try again in 1m26.4s."), 86.4, places=1)     # 429 de verdade do Groq
        self.assertEqual(groqkeys.wait_seconds({"retry-after": "7"}, "x"), 7)

    def test_cabecalhos_viram_balde_do_par_e_o_modelo_do_resultado_e_o_real(self):
        a, = self.keys(KA); groqkeys.set_options(models=[M1])
        self.fake.hd = {"x-ratelimit-remaining-tokens": "5000", "x-ratelimit-reset-tokens": "2.5s", "x-ratelimit-remaining-requests": "990"}
        r = groq_agent.call_groq("crie out/hello.txt", self.cwd, "groq:" + M1, 60)
        self.assertTrue(r.ok, r.error); self.assertEqual(r.model, "groq:" + M1)
        p = pair(a, M1)
        self.assertEqual((p["tpm"], p["tpm_rem"], p["rpd"], p["rpd_rem"]), (8000, 5000, 1000, 990))
        self.assertAlmostEqual(p["tpm_reset"] - time.time(), 2.5, delta=1.5)

    def test_chars_por_token_e_calibrado_com_a_contagem_real(self):
        self.keys(KA); before = groqbrain.cpt()
        self.assertTrue(groq_agent.call_groq("crie out/hello.txt", self.cwd, "groq:" + M1, 60).ok)
        self.assertNotEqual(groqbrain.cpt(), before); self.assertTrue(3.5 < groqbrain.cpt() < 4.5, groqbrain.cpt())      # o servidor de mentira conta ~4 chars/token


class PickTest(Base):
    def test_modelo_forte_primeiro_depois_rodizio_de_chave_e_cai_para_o_proximo_modelo(self):
        a, b = self.keys(KA, KB)
        seq = [groqbrain.pick_pair(100, [M1, M2], now=100 + i) for i in range(3)]
        self.assertEqual([(x["key"]["id"], x["model"]) for x in seq], [(a, M1), (b, M1), (a, M1)])
        groqkeys.cooldown(a, 60, "429", now=200, model=M1); groqkeys.cooldown(b, 60, "429", now=200, model=M1)
        x = groqbrain.pick_pair(100, [M1, M2], now=210)
        self.assertEqual(x["model"], M2)                                                  # o M1 esgotou em todas as chaves: segue o M2
        self.assertEqual(groqbrain.pick_pair(100, [M1, M2], now=300)["model"], M1)        # a espera passou
        groqkeys.mark_model_bad(a, M2, 1000, "404"); groqkeys.mark_model_bad(b, M2, 1000, "404")
        groqkeys.cooldown(a, 60, "429", now=time.time(), model=M1); groqkeys.cooldown(b, 60, "429", now=time.time(), model=M1)
        r = groqbrain.pick_pair(100, [M1, M2]); self.assertIsNone(r["key"]); self.assertEqual(r["why"], "espera"); self.assertTrue(0 < r["wait"] <= 61)

    def test_nunca_cabe_vs_cabe_depois_de_esperar(self):
        a, = self.keys(KA)
        groqkeys.learn_limit(a, M1, 8000)
        r = groqbrain.pick_pair(20000, [M1]); self.assertEqual((r["key"], r["why"], r["maxfit"]), (None, "nunca_cabe", 8000))
        groqkeys.note_ok(a, 0, {"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "100", "x-ratelimit-reset-tokens": "5s"}, M1)
        r = groqbrain.pick_pair(3000, [M1]); self.assertEqual(r["key"]["id"], a); self.assertTrue(3 < r["wait"] <= 5)   # cabe, mas só depois do reset
        r = groqbrain.pick_pair(3000, [M1], now=time.time() + 10); self.assertEqual(r["wait"], 0.0)                     # depois do reset: livre
        r = groqbrain.pick_pair(50, [M1]); self.assertEqual(r["wait"], 0.0)                                              # pedido pequeno cabe no que resta


class FitTest(Base):
    def test_pacote_que_nunca_cabe_e_pulado_sem_gastar_a_chamada(self):
        a, = self.keys(KA)
        for m in groqkeys.DEFAULT_MODELS: groqkeys.learn_limit(a, m, 8000)
        r = groq_agent.call_groq("x" * 80000, self.cwd, "groq:" + M1, 30)
        self.assertFalse(r.ok); self.assertTrue(r.quota); self.assertEqual(r.infra, "modelo"); self.assertIn("não cabe", r.error); self.assertIn("8000", r.error)
        self.assertEqual(self.fake.calls, [])                                              # nenhuma chamada foi feita

    def test_espera_a_janela_de_tokens_em_vez_de_levar_429(self):
        a, = self.keys(KA); groqkeys.set_options(models=[M1]); ev = []
        groqkeys.note_ok(a, 0, {"x-ratelimit-limit-tokens": "10000", "x-ratelimit-remaining-tokens": "100", "x-ratelimit-reset-tokens": "1s"}, M1)
        t0 = time.time(); r = groq_agent.call_groq("crie out/hello.txt", self.cwd, "groq:" + M1, 60, ev.append)
        self.assertTrue(r.ok, r.error); self.assertGreater(time.time() - t0, 0.9)
        self.assertTrue(any("janela de tokens" in e.get("resumo", "") for e in ev))

    def test_espera_longa_demais_vira_resultado_de_cota_para_a_politica_seguir(self):
        a, = self.keys(KA); groqkeys.set_options(models=[M1])
        groqkeys.note_ok(a, 0, {"x-ratelimit-limit-tokens": "10000", "x-ratelimit-remaining-tokens": "100", "x-ratelimit-reset-tokens": "120s"}, M1)
        r = groq_agent.call_groq("crie out/hello.txt", self.cwd, "groq:" + M1, 60)
        self.assertFalse(r.ok); self.assertTrue(r.quota); self.assertTrue(100 <= r.retry_after <= 125, r.retry_after); self.assertEqual(self.fake.calls, [])

    def test_413_ensina_o_limite_real_e_tenta_outra_chave(self):
        a, b = self.keys(KA, KB); self.fake.modes[KA] = "413"
        r = groq_agent.call_groq("crie out/hello.txt", self.cwd, "groq:" + M1, 60)
        self.assertTrue(r.ok, r.error)                                                     # a chave B atendeu
        self.assertEqual(pair(a, M1)["tpm"], 8000)                                         # "Limit 8000" da mensagem do Groq virou o limite do par

    def test_modelo_inexistente_na_chave_e_marcado_e_nao_e_tentado_de_novo(self):
        a, = self.keys(KA); self.fake.bad_models = {M1}
        r = groq_agent.call_groq("crie out/hello.txt", self.cwd, "groq:" + M1, 60)
        self.assertTrue(r.ok, r.error); self.assertEqual(r.model, "groq:" + M2)
        self.assertGreater(pair(a, M1)["bad_until"], time.time())
        self.fake.models_seen.clear(); self.fake.calls.clear()
        self.assertTrue(groq_agent.call_groq("crie out/hello.txt", self.cwd, "groq:" + M1, 60).ok)
        self.assertNotIn(M1, self.fake.models_seen)


class LedgerTest(Base):
    def put(self, phase, engine, results, t=None):
        for ok in results: groqbrain.record(phase, engine, ok)
        if t is not None:
            d = json.loads(groqbrain.ledger_file().read_text()); d[phase][engine]["t"] = t; groqbrain.ledger_file().write_text(json.dumps(d))

    def test_tentativas_do_groq_seguem_o_desempenho_medido(self):
        self.assertEqual(groqbrain.groq_attempts("builder"), 2)                           # sem dados: padrão
        self.put("builder", "groq", [False] * 3); self.assertEqual(groqbrain.groq_attempts("builder"), 2)    # amostra pequena não decide
        self.put("builder", "groq", [False] * 3); self.assertEqual(groqbrain.groq_attempts("builder"), 0)    # 0/6: sai da frente
        self.put("builder", "groq", [False], t=time.time() - 2 * 86400); self.assertEqual(groqbrain.groq_attempts("builder"), 1)   # 24h depois: volta a ser testado
        self.assertEqual(groqbrain.groq_attempts("tester"), 2)                            # outra fase não é afetada
        self.assertEqual(groqbrain.groq_attempts("assess_turn"), 0); self.assertEqual(groqbrain.groq_attempts("plan_turn"), 0)   # estratégia nunca

    def test_vai_bem_ganha_tentativa_e_vai_mal_comparado_aos_outros_perde(self):
        self.put("tester", "groq", [True] * 5 + [False]); self.assertEqual(groqbrain.groq_attempts("tester"), 3)       # 83%
        self.put("repairer", "groq", [True] * 3 + [False] * 3); self.put("repairer", "outros", [True] * 6)
        self.assertEqual(groqbrain.groq_attempts("repairer"), 0)                          # 50% contra 100% dos outros
        st = groqbrain.stats(); self.assertEqual(st["tester"]["groq"], [5, 6]); self.assertEqual(st["repairer"]["outros"], [6, 6]); self.assertEqual(st["repairer"]["tentativas_groq"], 0)

    def test_dica_de_rota_so_com_groq_ligado_no_modo_certo_e_dentro_das_tentativas(self):
        a, = self.keys(KA, enable=False)
        self.assertEqual(groqbrain.route_hint("builder", 1), {"groq_first": False, "budget_chars": None})                # desligado
        groqkeys.set_options(enabled=True); self.assertFalse(groqbrain.route_hint("builder", 1)["groq_first"])          # modo reserva
        groqkeys.set_options(use="primary")
        h = groqbrain.route_hint("builder", 1); self.assertTrue(h["groq_first"]); self.assertIsNone(h["budget_chars"])    # limite ainda não medido
        self.assertFalse(groqbrain.route_hint("builder", 3)["groq_first"]); self.assertFalse(groqbrain.route_hint("plan_turn", 1)["groq_first"])
        for m in groqkeys.DEFAULT_MODELS: groqkeys.learn_limit(a, m, 25000)
        want = int((int(25000 * 0.6) - groqbrain.EXPECT_OUT - int(groqbrain.SCHEMA_CHARS / groqbrain.cpt())) * groqbrain.cpt())
        self.assertEqual(groqbrain.route_hint("builder", 2)["budget_chars"], want)

    def test_limite_medido_baixo_demais_deixa_o_groq_so_de_reserva(self):
        """Caso real: 3 chaves de 8.000 tokens/min. Um turno de código (6-7 mil tokens e crescendo) espera a janela inteira a cada passo e o Groq acertou 0 de 6."""
        ks = self.keys(KA, enable=True)
        groqkeys.set_options(use="primary")
        for k in ks:
            for m in groqkeys.DEFAULT_MODELS: groqkeys.learn_limit(k, m, 8000)
        self.assertEqual((groqbrain.front_capacity(), groqbrain.front_capable()), (8000, False))
        self.assertEqual(groqbrain.route_hint("builder", 1), {"groq_first": False, "budget_chars": None})
        self.assertEqual(groqbrain.route_hint("tester", 1)["groq_first"], False)
        v = groqbrain.view(); self.assertEqual((v["tpm_max"], v["na_frente"]), (8000, False))
        for m in groqkeys.DEFAULT_MODELS: groqkeys.learn_limit(ks[0], m, 30000)      # um plano maior: volta a ir na frente
        self.assertTrue(groqbrain.route_hint("builder", 1)["groq_first"])


class SlicePackTest(Base):
    def test_pacote_remontado_menor_quando_o_motor_tem_janela_pequena(self):
        d = Path(self.tmp.name) / "proj"; p = Project.init(d); (d / "src").mkdir(exist_ok=True)
        (d / "src" / "big.py").write_text("def f():\n    return 1\n" * 4000); (d / "src" / "__init__.py").write_text("")
        subprocess.run(["git", "-C", str(d), "add", "-A"], check=True); subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b"], check=True)
        p = Project(d); store = Store(p.state_dir, p.name); store.add_lesson("lição " * 4000)
        task = {"id": "T-001", "title": "x", "goal": "y", "files": ["src/big.py"], "test_file": "tests/test_big.py", "spec": ["a"]}
        full = build_pack(p, d, store, task, extra="e" * 20000)
        slim = build_pack(p, d, store, task, extra="e" * 20000, budget=9000)
        self.assertLess(len(slim), len(full) / 2); self.assertLess(len(slim), 9000 * 1.3)
        self.assertEqual(build_pack(p, d, store, task, extra="e" * 20000, budget=10 ** 7), full)      # orçamento maior que o padrão: nada muda


class FlowBase(unittest.TestCase):
    """Só o cenário (projeto git + runner) do test_flow, sem herdar os testes dele."""
    setUp = test_flow.FlowTest.setUp
    tearDown = test_flow.FlowTest.tearDown


class RunnerLedgerTest(FlowBase):
    """O runner informa fase/tentativa à política e grava o veredito de cada tentativa no livro-razão."""
    def test_vereditos_e_contexto(self):
        _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        seen = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            role = next(r for r in ("TESTER", "BUILDER") if f"Você é o {r}" in prompt)
            ctx = agent.get_context(); seen.append((role, ctx.get("phase"), ctx.get("attempt")))
            if role == "TESTER":
                r = test_flow.writer({"tests/test_calc.py": test_flow.TEST_OK})(Path(cwd)); r.model = "groq:" + M1; return r
            n = sum(1 for x in seen if x[0] == "BUILDER")
            r = test_flow.writer({"src/calc.py": test_flow.IMPL_BAD if n <= 2 else test_flow.IMPL_OK})(Path(cwd))
            r.model = "groq:" + M1 if n <= 2 else "gemini-4-neon-high"; return r
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=30); r.store.add(dict(test_flow.TASK))
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertEqual(seen, [("TESTER", "tester", 1), ("BUILDER", "builder", 1), ("BUILDER", "builder", 2), ("BUILDER", "builder", 3)])
        self.assertEqual(agent.get_context(), {})                                         # fora de uma tentativa, nenhuma fase "vaza"
        st = groqbrain.stats()
        self.assertEqual(st["tester"]["groq"], [1, 1])                                    # teste vermelho válido pelo Groq
        self.assertEqual(st["builder"]["groq"], [0, 2]); self.assertEqual(st["builder"]["outros"], [1, 1])


class EndToEndTest(FlowBase):
    """Runner real + política real + laço do Groq por HTTP (servidor de mentira) + agy falso: o Groq faz o teste, erra o código duas vezes
    e a escada de qualidade escala sozinha para o Gemini na 3ª tentativa."""
    def test_groq_na_frente_escala_para_o_gemini_e_o_livro_razao_registra(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        log = {"groq": [], "agy": []}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); user = body["messages"][1]["content"]
                role = "TESTER" if "Você é o TESTER" in user else "BUILDER"
                if not any(m["role"] == "tool" for m in body["messages"]):
                    log["groq"].append(role)
                    f, c = ("tests/test_calc.py", test_flow.TEST_OK) if role == "TESTER" else ("src/calc.py", test_flow.IMPL_BAD)
                    msg = {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": f, "content": c})}}]}
                else:
                    msg = {"role": "assistant", "content": "feito"}
                raw = json.dumps({"choices": [{"message": msg, "finish_reason": "stop"}], "usage": {"total_tokens": 80, "prompt_tokens": 60, "completion_tokens": 20}}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw)))
                self.send_header("x-ratelimit-limit-tokens", "250000"); self.send_header("x-ratelimit-remaining-tokens", "249000"); self.send_header("x-ratelimit-reset-tokens", "1s")
                self.end_headers(); self.wfile.write(raw)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H); srv.daemon_threads = True; threading.Thread(target=srv.serve_forever, daemon=True).start()
        _os.environ["AUTODEV_GROQ_BASE"] = f"http://127.0.0.1:{srv.server_address[1]}"

        def gemini(prompt, cwd, model, timeout=900, on_event=None):
            log["agy"].append((model, agent.get_context().get("attempt")))
            files = {"src/calc.py": test_flow.IMPL_OK} if "Você é o BUILDER" in prompt else {"tests/test_calc.py": test_flow.TEST_OK}
            return test_flow.writer(files)(Path(cwd))
        orig_agy = agent.call_agy; agent.call_agy = gemini
        try:
            groqkeys.add_keys(KA); groqkeys.set_options(enabled=True, use="primary", models=[M1])
            r = Runner(self.p, log=lambda *_: None, max_turns=30); r.store.add(dict(test_flow.TASK))
            self.assertEqual(r.run()["done"], ["T-001"])
        finally:
            agent.call_agy = orig_agy; srv.shutdown(); srv.server_close(); _os.environ.pop("AUTODEV_GROQ_BASE", None)
        self.assertEqual(log["groq"], ["TESTER", "BUILDER", "BUILDER"])                       # Groq: o teste e as 2 primeiras tentativas de código
        self.assertEqual(log["agy"], [("gemini-4-neon-high", 3)])                            # a 3ª tentativa escalou para o modelo MAIS FORTE da escada
        st = groqbrain.stats()
        self.assertEqual((st["tester"]["groq"], st["builder"]["groq"], st["builder"]["outros"]), ([1, 1], [0, 2], [1, 1]))
        self.assertEqual(r.store.get("T-001")["model"], "gemini-4-neon-high")


if __name__ == "__main__":
    unittest.main()
