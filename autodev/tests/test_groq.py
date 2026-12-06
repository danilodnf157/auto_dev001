"""Groq em rodízio: guarda de chaves, rodízio/espera, laço de agente (servidor Groq de mentira, compatível com a API real) e integração
na política de modelos. Não fala com a internet."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import stat
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from autodev.engines import agent, runopts
from autodev.engines.groq import groq_agent, groqbrain, groqkeys

KA, KB, KC = ("gsk_" + c * 24 for c in "ABC")


class Fake:
    def __init__(self):
        self.modes, self.calls, self.tpm, self.toolfail = {}, [], "8000", 0
        self.hd, self.bad_models, self.models_seen = {}, set(), []


def handler(fake):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _send(self, code, obj, headers=None):
            raw = json.dumps(obj).encode()
            self.send_response(code)
            for k, v in {"Content-Type": "application/json", "Content-Length": str(len(raw)), **(headers or {})}.items():
                self.send_header(k, v)
            self.end_headers(); self.wfile.write(raw)

        def _key(self): return self.headers.get("Authorization", "").split()[-1]

        def do_GET(self):
            if fake.modes.get(self._key()) == "401":
                return self._send(401, {"error": {"message": "Invalid API Key " + self._key(), "code": "invalid_api_key"}})
            self._send(200, {"data": [{"id": "openai/gpt-oss-120b"}, {"id": "llama-3.3-70b-versatile"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = self._key(); fake.calls.append(key); fake.models_seen.append(body.get("model")); mode = fake.modes.get(key, "ok")
            hd = {"x-ratelimit-limit-tokens": fake.tpm, "x-ratelimit-limit-requests": "1000", **fake.hd}
            if body.get("model") in fake.bad_models: return self._send(404, {"error": {"message": "The model `x` does not exist or you do not have access to it.", "code": "model_not_found"}})
            ptok = len(json.dumps(body["messages"], ensure_ascii=False)) // 4
            if mode == "401": return self._send(401, {"error": {"message": "Invalid API Key " + key, "code": "invalid_api_key"}})
            if mode == "429": return self._send(429, {"error": {"message": "Rate limit reached ... Please try again in 29.5s", "code": "rate_limit_exceeded"}}, {"retry-after": "30"})
            if mode == "413": return self._send(413, {"error": {"message": "Request too large for model on tokens per minute (TPM): Limit 8000, Requested 20000", "code": "rate_limit_exceeded"}})
            if mode == "toolfail" and fake.toolfail < 1:
                fake.toolfail += 1
                return self._send(400, {"error": {"message": "Failed to call a function", "code": "tool_use_failed"}})
            def call(i, name, args): return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            if body.get("max_tokens") == 1:
                return self._send(200, {"choices": [{"message": {"role": "assistant", "content": "oi"}}], "usage": {"total_tokens": 5}}, hd)
            if mode == "loop":
                return self._send(200, {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [call(1, "run_command", {"command": "echo x"})]}}], "usage": {"total_tokens": 10}}, hd)
            if not any(m["role"] == "tool" for m in body["messages"]):
                msg = {"role": "assistant", "content": "", "tool_calls": [call(1, "write_file", {"path": "out/hello.txt", "content": "oi"}), call(2, "run_command", {"command": "cat out/hello.txt"})]}
                return self._send(200, {"choices": [{"message": msg}], "usage": {"total_tokens": 100, "completion_tokens": 20, "prompt_tokens": ptok}}, hd)
            self._send(200, {"choices": [{"message": {"role": "assistant", "content": "feito: hello.txt criado"}}], "usage": {"total_tokens": 50, "completion_tokens": 8, "prompt_tokens": ptok}}, hd)
    return H


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.fake = Fake(); self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.fake)); self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        _os.environ["AUTODEV_GROQ_BASE"] = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.cwd = Path(self.tmp.name) / "work"; self.cwd.mkdir(); agent.reset()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); _os.environ.pop("AUTODEV_GROQ_BASE", None); self.tmp.cleanup()

    def keys(self, *ks, enable=True):
        groqkeys.add_keys("\n".join(ks)); groqkeys.set_options(enabled=enable)
        return [k["id"] for k in groqkeys.load()["keys"]]


class KeysTest(Base):
    def test_colar_arquivo_inteiro_acha_as_chaves_sem_duplicar_e_guarda_com_permissao_600(self):
        txt = f'// keys.js\nconst KEYS = ["{KA}", "{KB}",\n  "{KA}"];\nGROQ_API_KEY={KC}\nlixo gsk_curta\n'
        r = groqkeys.add_keys(txt)
        self.assertEqual((r["added"], r["encontradas"]), (3, 4))                          # KA repetida no texto conta 1x
        self.assertEqual(groqkeys.add_keys(KA)["duplicadas"], 1)                          # já cadastrada
        self.assertEqual(groqkeys.add_keys("nada aqui")["encontradas"], 0)
        self.assertEqual(stat.S_IMODE(groqkeys.cfg_file().stat().st_mode), 0o600)
        self.assertEqual([k["key"] for k in groqkeys.load()["keys"]], [KA, KB, KC])

    def test_a_tela_nunca_recebe_a_chave_inteira(self):
        self.keys(KA, KB)
        v = json.dumps(groqbrain.view(), ensure_ascii=False)
        for k in (KA, KB): self.assertNotIn(k, v)
        self.assertIn("gsk_…AAAA", v)
        kid = groqkeys.load()["keys"][0]["id"]
        self.assertTrue(groqkeys.remove_key(kid)); self.assertFalse(groqkeys.remove_key(kid))
        self.assertEqual(len(groqbrain.view()["keys"]), 1)

    def test_rodizio_usa_sempre_a_menos_recente_e_pula_espera_e_invalida(self):
        a, b, c = self.keys(KA, KB, KC)
        self.assertEqual([groqkeys.pick(now=100 + i)["id"] for i in range(4)], [a, b, c, a])
        groqkeys.cooldown(b, 50, "429", now=200)                                           # b volta em 250
        groqkeys.kill(c, "401")
        self.assertEqual(groqkeys.pick(now=210)["id"], a)
        self.assertEqual(groqkeys.pick(now=211)["id"], a)                                  # só a está usável
        self.assertEqual(groqkeys.pick(now=300)["id"], b)                                  # b voltou (e é a mais antiga)
        self.assertIsNone(groqkeys.pick(exclude={a, b}, now=301))
        self.assertEqual(groqkeys.soonest(now=220), 0.0)                                   # a está livre
        groqkeys.cooldown(a, 30, "x", now=1000); groqkeys.cooldown(b, 90, "x", now=1000)
        self.assertAlmostEqual(groqkeys.soonest(now=1000), 30, delta=0.01)                 # c é inválida e não conta

    def test_cadeia_de_modelos(self):
        chain = ["gemini-3.8-flash-high", "gemini-4-neon-high"]
        self.assertEqual(groqbrain.adjust_chain(chain), chain)                              # sem chaves/desligado
        a, = self.keys(KA, enable=False); self.assertEqual(groqbrain.adjust_chain(chain), chain)
        groqkeys.set_options(enabled=True)
        self.assertEqual(groqbrain.adjust_chain(chain)[-1], "groq:openai/gpt-oss-120b")     # padrão: quando o Gemini acabar
        groqkeys.set_options(use="primary")
        self.assertEqual(groqbrain.adjust_chain(chain)[-1], "groq:openai/gpt-oss-120b")      # sem fase/tentativa conhecida: só reserva
        agent.set_context("builder", 1)
        try:
            self.assertEqual(groqbrain.adjust_chain(chain)[0], "groq:openai/gpt-oss-120b")  # no lugar do Gemini (fase elegível, 1ª tentativa)
            agent.set_context("builder", 3); self.assertEqual(groqbrain.adjust_chain(chain)[-1], "groq:openai/gpt-oss-120b")   # escalou: modelos fortes primeiro
            agent.set_context("assess_turn", 1); self.assertEqual(groqbrain.adjust_chain(chain)[-1], "groq:openai/gpt-oss-120b")  # estratégia nunca fica com o Groq na frente
        finally:
            agent.clear_context()
        self.assertEqual(groqbrain.adjust_chain(["claude-sonnet-5-5-high"])[-1], "groq:openai/gpt-oss-120b")   # claude: só no fim
        groqkeys.kill(a, "401"); self.assertEqual(groqbrain.adjust_chain(chain), chain)     # todas inválidas: não entra
        with self.assertRaises(ValueError): groqkeys.set_options(use="x")
        with self.assertRaises(ValueError): groqkeys.set_options(model="a b;rm")

    def test_testar_conexao_mostra_limite_real_e_avisa_quando_pequeno(self):
        a, b = self.keys(KA, KB)
        self.fake.modes[KB] = "401"
        r = groqkeys.test_key(a)
        self.assertTrue(r["ok"] and r["tem_modelo"]); self.assertEqual(r["tpm"], 8000); self.assertIn("pequeno", r["aviso"])
        self.assertEqual(groqbrain.view()["keys"][0]["tpm"], 8000)
        r = groqkeys.test_key(b)
        self.assertFalse(r["ok"]); self.assertEqual(r["status"], 401); self.assertNotIn(KB, json.dumps(r))     # a mensagem do servidor ecoava a chave
        self.assertEqual(groqbrain.view()["keys"][1]["status"], "invalida")
        self.assertNotIn(KB, groqkeys.state_file().read_text())
        self.fake.tpm = "250000"; self.assertNotIn("aviso", groqkeys.test_key(a))


class AgentTest(Base):
    def run_agent(self, events=None):
        return groq_agent.call_groq("crie out/hello.txt", self.cwd, "groq:openai/gpt-oss-120b", 60, (events.append if events is not None else None))

    def test_laco_completo_escreve_arquivo_roda_comando_e_conta_tokens(self):
        self.keys(KA); ev = []
        r = self.run_agent(ev)
        self.assertTrue(r.ok, r.error); self.assertEqual(r.text, "feito: hello.txt criado"); self.assertEqual(r.tokens, 150); self.assertEqual(r.tools, 2)
        self.assertEqual((self.cwd / "out/hello.txt").read_text(), "oi")
        done = [e for e in ev if e.get("estado") == "feito"]
        self.assertEqual([e["ferramenta"] for e in done], ["write_file", "run_command"]); self.assertIn("oi", done[1]["saida"]); self.assertIn("[exit 0]", done[1]["saida"])

    def test_429_troca_de_chave_na_hora_e_a_primeira_fica_em_espera(self):
        a, b = self.keys(KA, KB); self.fake.modes[KA] = "429"; ev = []
        r = self.run_agent(ev)
        self.assertTrue(r.ok, r.error); self.assertEqual(self.fake.calls[:2], [KA, KB])
        v = {k["id"]: k for k in groqbrain.view()["keys"]}
        m1 = "openai/gpt-oss-120b"
        self.assertAlmostEqual(v[a]["modelos"][m1]["espera"], 30, delta=2)                  # a espera é do PAR chave+modelo...
        self.assertEqual(v[a]["modelos"]["llama-3.3-70b-versatile"]["espera"], 0)           # ...os outros modelos da chave seguem livres
        self.assertEqual(v[b]["status"], "ok")
        self.assertTrue(any(e["tipo"] == "cota" and "próximo par chave/modelo" in e["resumo"] for e in ev))
        self.assertGreater(v[b]["tokens"], 0)

    def test_todas_em_espera_vira_resultado_de_cota_com_tempo_de_volta(self):
        self.keys(KA, KB); self.fake.modes.update({KA: "429", KB: "429"})
        r = self.run_agent()
        self.assertFalse(r.ok); self.assertTrue(r.quota); self.assertEqual(r.infra, "quota"); self.assertTrue(28 <= r.retry_after <= 33, r.retry_after)
        self.assertEqual(agent.classify_infra(r.error), "quota")                            # o resto do AutoDev reconhece como cota

    def test_401_marca_invalida_e_segue_para_a_proxima(self):
        a, b = self.keys(KA, KB); self.fake.modes[KA] = "401"
        r = self.run_agent()
        self.assertTrue(r.ok, r.error); self.assertEqual([k["status"] for k in groqbrain.view()["keys"]], ["invalida", "ok"])
        self.assertNotIn(KA, groqkeys.state_file().read_text())

    def test_413_nao_e_cota_nao_castiga_a_chave_e_explica(self):
        self.keys(KA); self.fake.modes[KA] = "413"
        r = self.run_agent()
        self.assertFalse(r.ok); self.assertIn("413", r.error); self.assertEqual(r.infra, "modelo")
        self.assertEqual(groqbrain.view()["keys"][0]["status"], "ok")                        # nada de espera/invalidação por isso

    def test_chamada_de_ferramenta_invalida_e_repetida_uma_vez(self):
        self.keys(KA); self.fake.modes[KA] = "toolfail"
        r = self.run_agent(); self.assertTrue(r.ok, r.error)

    def test_vigia_de_laco(self):
        self.keys(KA); self.fake.modes[KA] = "loop"
        r = self.run_agent(); self.assertFalse(r.ok); self.assertIn("laço detectado", r.error)

    def test_sem_chave_nenhuma_e_cota_nao_excecao(self):
        r = self.run_agent(); self.assertTrue(r.quota); self.assertIn("nenhuma chave", r.error)


class ToolsTest(Base):
    def test_arquivos_ficam_dentro_do_diretorio_de_trabalho(self):
        outside = Path(self.tmp.name) / "segredo.txt"; outside.write_text("senha")
        (self.cwd / "link").symlink_to(outside)
        for args in ({"path": "../segredo.txt"}, {"path": "/etc/passwd"}, {"path": "link"}):
            self.assertIn("fora do diretório", groq_agent.run_tool(self.cwd, "read_file", args), args)
        self.assertIn("fora do diretório", groq_agent.run_tool(self.cwd, "write_file", {"path": "../x.txt", "content": "a"}))
        self.assertFalse((Path(self.tmp.name) / "x.txt").exists())

    def test_editar_exige_trecho_unico_listar_e_buscar(self):
        (self.cwd / "a.py").write_text("x = 1\nx = 1\ny = 2\n")
        self.assertIn("2 vez", groq_agent.run_tool(self.cwd, "edit_file", {"path": "a.py", "old": "x = 1", "new": "x = 9"}))
        self.assertIn("editado", groq_agent.run_tool(self.cwd, "edit_file", {"path": "a.py", "old": "y = 2", "new": "y = 3"}))
        self.assertEqual((self.cwd / "a.py").read_text(), "x = 1\nx = 1\ny = 3\n")
        self.assertIn("a.py", groq_agent.run_tool(self.cwd, "list_dir", {}))
        self.assertIn("a.py:3:y = 3", groq_agent.run_tool(self.cwd, "grep", {"pattern": "y = 3"}))
        self.assertIn("[exit 3]", groq_agent.run_tool(self.cwd, "run_command", {"command": "exit 3"}))
        self.assertIn("desconhecida", groq_agent.run_tool(self.cwd, "rm_rf", {}))


class PolicyTest(Base):
    def quota_agy(self, calls):
        def f(prompt, cwd, model, timeout=900, on_event=None):
            calls.append(model); return agent.AgentResult(False, "", 0.0, error="quota", quota=True, infra="quota", retry_after=1)
        return f

    def test_quando_o_gemini_acaba_o_groq_responde(self):
        self.keys(KA); calls = []; orig = agent.call_agy; agent.call_agy = self.quota_agy(calls)
        try:
            r = agent.call_with_policy("faça", self.cwd, "gemini-3.8-flash-high", 30)
        finally:
            agent.call_agy = orig
        self.assertTrue(r.ok, r.error); self.assertEqual(r.model, "groq:openai/gpt-oss-120b"); self.assertEqual(calls[0], "gemini-3.8-flash-high")

    def test_modo_no_lugar_do_gemini_nem_chama_o_agy(self):
        self.keys(KA); groqkeys.set_options(use="primary"); calls = []; orig = agent.call_agy; agent.call_agy = self.quota_agy(calls)
        agent.set_context("builder", 1)
        try:
            r = agent.call_with_policy("faça", self.cwd, "gemini-3.8-flash-high", 30)
        finally:
            agent.call_agy = orig; agent.clear_context()
        self.assertTrue(r.ok, r.error); self.assertEqual(calls, [])


class ApiTest(Base):
    def test_endpoints_do_app_e_opcao_sem_parar(self):
        from autodev.app import server as appserver
        h = appserver.Harness(Path(self.tmp.name))
        r = h.groq_api("POST", "/api/groq/add", {"text": f"{KA} {KB}"}); self.assertTrue(r["ok"]); self.assertEqual(r["added"], 2); self.assertNotIn(KA, json.dumps(r))
        self.assertFalse(h.groq_api("POST", "/api/groq/add", {"text": "sem chave"})["ok"])
        self.assertTrue(h.groq_api("POST", "/api/groq/options", {"enabled": True, "use": "primary", "model": "llama-3.3-70b-versatile"})["enabled"])
        self.assertFalse(h.groq_api("POST", "/api/groq/options", {"use": "xx"})["ok"])
        t = h.groq_api("POST", "/api/groq/test", {})["testes"]; self.assertEqual(len(t), 2); self.assertTrue(all(x["ok"] for x in t.values()))
        self.assertEqual(h.groq_api("GET", "/api/groq", {})["model"], "llama-3.3-70b-versatile")
        self.assertEqual(h.groq_api("GET", "/api/groq", {})["models"][0], "llama-3.3-70b-versatile")                   # o preferido vai para a frente da lista
        self.assertEqual(h.groq_api("POST", "/api/groq/options", {"models": ["a/b-1", "c-2"]})["models"], ["a/b-1", "c-2"])
        self.assertFalse(h.groq_api("POST", "/api/groq/options", {"models": []})["ok"]); self.assertFalse(h.groq_api("POST", "/api/groq/options", {"models": ["x y"]})["ok"])
        self.assertIn("aprendizado", h.groq_api("GET", "/api/groq", {}))
        self.assertEqual(runopts.budget_args(), ["--max-turns", "250", "--hours", "6"])
        self.assertTrue(h.groq_api("POST", "/api/runopts", {"unlimited": True})["unlimited"])
        self.assertEqual(runopts.budget_args(), ["--max-turns", "1000000"]); self.assertNotIn("--hours", runopts.budget_args())
        h.groq_api("POST", "/api/runopts", {"unlimited": False}); self.assertIn("--hours", runopts.budget_args())


if __name__ == "__main__":
    unittest.main()
