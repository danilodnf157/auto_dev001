"""As 10 melhorias de acerto: o modelo enxerga o erro de verdade, falha de código não vira "rede", trabalho pronto não é jogado fora,
teste instável não culpa ninguém, sobra de teste não entra no commit e as ferramentas do agente não travam, não cortam nem acusam laço à toa."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from autodev.core import verify
from autodev.engines import agent, modelmem
from autodev.engines.agent import AgentResult
from autodev.engines.claude import claude_agent
from autodev.engines.groq import groq_agent, groqbrain
from autodev.knowledge import learning
from autodev.workflow.runner import Runner

import test_flow
from test_flow import IMPL_OK, TEST_OK, writer

# saída TAP real do node, reduzida: 2 testes que PASSAM com "Error" no nome e 1 que falha no meio
PASSA = "".join(f"# Subtest: lança Error com code X caso {i}\nok {i} - lança Error com code X caso {i}\n  ---\n  duration_ms: 1.2\n  ...\n" for i in range(1, 200))
FALHA = """# Subtest: GET /api/status responde 200
    # Subtest: provider indisponível responde HTTP 503
    not ok 1 - provider indisponível responde HTTP 503
      ---
      duration_ms: 3.1
      location: '/w/tests/api.test.js:12:3'
      failureType: 'testCodeFailure'
      error: 'status errado'
      code: 'ERR_ASSERTION'
      expected: 503
      actual: 200
      ...
    1..1
not ok 200 - GET /api/status responde 200
  ---
  failureType: 'subtestsFailed'
  error: '1 subtest failed'
  ...
"""
TAP = "TAP version 13\n" + PASSA + FALHA + PASSA + "# tests 399\n# pass 398\n# fail 1\n"


class RetornoDeErroTest(unittest.TestCase):                              # 1
    def test_modelo_recebe_o_teste_que_falhou_com_esperado_e_obtido(self):
        t = verify.trim_failure(TAP)
        for trecho in ("provider indisponível responde HTTP 503", "expected: 503", "actual: 200", "api.test.js:12:3"):
            self.assertIn(trecho, t)
        self.assertNotIn("caso 7", t)                                    # nada de teste que passou
        self.assertLessEqual(len(t), 3500)

    def test_muitas_falhas_nenhum_nome_se_perde(self):
        out = "TAP version 13\n" + "".join(f"not ok {i} - quebrou numero {i}\n  ---\n  error: '{'x' * 900}'\n  ...\n" for i in range(1, 13))
        t = verify.trim_failure(out)
        for i in range(1, 13):
            self.assertIn(f"quebrou numero {i}", t)
        self.assertLessEqual(len(t), 3500)

    def test_unittest_continua_funcionando(self):
        out = "..F\nFAIL: test_a (t.T)\nTraceback (most recent call last):\n  File \"t.py\", line 3\nAssertionError: -1 != 5\n"
        self.assertIn("AssertionError: -1 != 5", verify.trim_failure(out))


class FalhaDeCodigoNaoEhRedeTest(unittest.TestCase):                     # 2
    def test_nome_de_teste_com_503_nao_vira_infra(self):
        err = ("esgotadas as tentativas do builder. Último erro:\nO teste da tarefa passa mas QUEBROU outros testes "
               "(FALHOU — 1687/1690 testes, 3 falhas (exit 1, 66.5s)):\nprovider responde HTTP 503, rate limit, ECONNREFUSED")
        self.assertEqual(learning.classify(err), "teste_falha")
        self.assertFalse(learning.is_infra("smoke_cmd falhou:\nGET / devolveu 503"))

    def test_agente_sem_resposta_continua_sendo_ambiente(self):
        self.assertEqual(learning.classify("esgotadas as tentativas do builder. Último erro:\nagente falhou: HTTP 503 service unavailable"), "infra_rede")


class FerramentasDoAgenteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def loop(self, calls):
        """Laço real com um provedor de mentira que pede as ferramentas da lista e depois responde texto."""
        fila = list(calls)

        def chat(messages, pool, deadline, emit):
            if not fila:
                return {"choices": [{"message": {"content": "fim"}}]}, None, None
            nome, args = fila.pop(0)
            return {"choices": [{"message": {"tool_calls": [{"id": "c", "function": {"name": nome, "arguments": json.dumps(args)}}]}}]}, None, None
        return groq_agent.run_loop("p", self.d, "m", 60, None, prefix="x:", label="x", chat=chat, pool=["m"])

    def test_cinco_edicoes_diferentes_no_mesmo_arquivo_nao_sao_laco(self):      # 7
        (self.d / "a.txt").write_text("1 2 3 4 5 6")
        r = self.loop([("edit_file", {"path": "a.txt", "old": str(i), "new": f"n{i}"}) for i in range(1, 7)])
        self.assertTrue(r.ok, r.error)
        self.assertEqual((self.d / "a.txt").read_text(), "n1 n2 n3 n4 n5 n6")

    def test_a_mesma_chamada_repetida_continua_sendo_laco(self):
        (self.d / "a.txt").write_text("x")
        r = self.loop([("read_file", {"path": "a.txt"})] * 6)
        self.assertFalse(r.ok)
        self.assertIn("laço detectado", r.error)

    def test_claude_edicoes_diferentes_no_mesmo_arquivo_nao_sao_laco(self):
        self.assertNotEqual(claude_agent.call_signature("Edit", {"file_path": "a", "old_string": "1"}, "ok"),
                            claude_agent.call_signature("Edit", {"file_path": "a", "old_string": "2"}, "ok"))

    def test_servidor_em_segundo_plano_nao_trava_e_morre_no_fim(self):          # 8
        marca = self.d / "pid"
        t0 = time.time()
        r = self.loop([("run_command", {"command": f"cd . && sleep 30 > log 2>&1 & echo $! > {marca.name}; echo pronto"})])
        self.assertTrue(r.ok, r.error)
        self.assertLess(time.time() - t0, 10)
        pid = marca.read_text().strip()
        time.sleep(0.3)
        vivo = subprocess.run(["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True).stdout.strip()
        self.assertTrue(vivo == "" or vivo.startswith("Z"), vivo)

    def test_saida_gigante_de_teste_chega_com_a_falha(self):                    # 9
        (self.d / "tap.txt").write_text(TAP)
        out = groq_agent.run_tool(self.d, "run_command", {"command": "cat tap.txt; exit 1"})
        for trecho in ("provider indisponível responde HTTP 503", "actual: 200", "# fail 1", "[exit 1]"):
            self.assertIn(trecho, out)
        self.assertLessEqual(len(out), groq_agent.TOOL_OUT + 200)

    def test_arquivo_grande_chega_sem_buraco_e_diz_como_continuar(self):        # 10
        (self.d / "g.js").write_text("".join(f"linha {i:04d} " + "x" * 90 + "\n" for i in range(300)))
        out = groq_agent.run_tool(self.d, "read_file", {"path": "g.js"})
        self.assertNotIn("caracteres omitidos", out)
        mostradas = [int(ln.split()[1]) for ln in out.splitlines() if ln.startswith("linha ")]
        self.assertEqual(mostradas, list(range(len(mostradas))))
        self.assertIn(f"offset={len(mostradas)}", out)
        resto = groq_agent.run_tool(self.d, "read_file", {"path": "g.js", "offset": len(mostradas)})
        self.assertTrue(resto.startswith(f"linha {len(mostradas):04d} "), resto[:30])


class FluxoTest(unittest.TestCase):
    setUp, tearDown, runner = test_flow.FlowTest.setUp, test_flow.FlowTest.tearDown, test_flow.FlowTest.runner

    def test_codigo_certo_de_uma_chamada_cortada_e_testado_e_aceito(self):      # 3
        def cortado(cwd):
            writer({"src/calc.py": IMPL_OK})(cwd)
            return AgentResult(False, "", 900.0, error="timeout de 900s")
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", cortado)])
        self.assertEqual(r.run()["done"], ["T-001"])

    def test_chamada_cortada_sem_mudanca_nao_roda_a_suite(self):
        vazio = lambda cwd: AgentResult(False, "", 900.0, error="timeout de 900s")
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", vazio),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertNotIn("attempt_failed", r.store.events_file.read_text())

    def test_teste_instavel_roda_de_novo_antes_de_culpar_o_modelo(self):        # 4
        marca = Path(self.tmp.name) / "ja_falhou"
        instavel = ("import os, unittest\nclass T(unittest.TestCase):\n    def test_instavel(self):\n"
                    f"        if os.path.exists('src/calc.py') and not os.path.exists({str(marca)!r}):\n"
                    f"            open({str(marca)!r}, 'w').close(); self.fail('piscou')\n")
        (self.dir / "tests").mkdir(exist_ok=True)
        (self.dir / "tests" / "test_a_instavel.py").write_text(instavel)
        subprocess.run(["git", "-C", str(self.dir), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.dir), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "instavel"], check=True)
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertIn("suite_instavel", r.store.events_file.read_text())
        self.assertIn("instável", Path(r.store.get("T-001")["evidence"]).read_text())

    def test_sobra_da_suite_e_pasta_temporaria_nao_entram_no_commit(self):      # 5
        suja = ("import pathlib, unittest\nclass T(unittest.TestCase):\n    def test_suja(self):\n"
                "        pathlib.Path('tests/sobra.log.txt').write_text('x')\n")
        (self.dir / "tests").mkdir(exist_ok=True)
        (self.dir / "tests" / "test_z_suja.py").write_text(suja)
        subprocess.run(["git", "-C", str(self.dir), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.dir), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "suja"], check=True)
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})),
                         ("BUILDER", writer({"src/calc.py": IMPL_OK, "tests/fixtures/gc-data-b80En5/package.json": "{}",
                                             "tests/fixtures/nivel-facil/a.json": "{}"}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        versionados = subprocess.run(["git", "-C", str(self.dir), "ls-files"], capture_output=True, text=True).stdout
        self.assertNotIn("sobra.log.txt", versionados)
        self.assertNotIn("gc-data-b80En5", versionados)
        self.assertIn("tests/fixtures/nivel-facil/a.json", versionados)         # fixture de verdade fica


class ZerarHistoricoTest(unittest.TestCase):                             # 6
    def test_esquece_so_a_fase_do_motor_pedido(self):
        for m in ("sense:sensenova-6.8-flash", "claude-sonnet-5-5-medium"):
            modelmem.record(m, "builder", "T-900", "builder:.js", False)
            modelmem.record(m, "tester", "T-901", "tester:.js", True)
        groqbrain.record("builder", "sense", False)
        groqbrain.record("builder", "claude", False)
        modelmem.forget("sense:", "builder")
        groqbrain.forget("sense", "builder")
        d = modelmem.load()
        self.assertNotIn("builder", d["m"]["sense:sensenova-6.8-flash"])
        self.assertIn("tester", d["m"]["sense:sensenova-6.8-flash"])
        self.assertIn("builder", d["m"]["claude-sonnet-5-5-medium"])
        self.assertNotIn("builder:.js", d["c"]["sense:sensenova-6.8-flash"])
        self.assertNotIn("sense:sensenova-6.8-flash", d["t"]["T-900"])
        self.assertIn("claude-sonnet-5-5-medium", d["t"]["T-900"])
        led = json.loads(groqbrain.ledger_file().read_text())
        self.assertNotIn("sense", led["builder"])
        self.assertIn("claude", led["builder"])


class BytecodeNaoEhMudancaDeTesteTest(unittest.TestCase):
    """Repositório que versiona tests/__pycache__: rodar a suíte reescreve o .pyc; isso não é o modelo mexendo em teste (o portão acusava e desfazia)."""
    def test_pyc_alterado_nao_vira_teste_descartado(self):
        from types import SimpleNamespace
        from autodev.workflow.git_ops import GitOps
        with tempfile.TemporaryDirectory() as t:
            wt = Path(t)
            (wt / "tests" / "__pycache__").mkdir(parents=True)
            (wt / "tests" / "test_a.py").write_text("x = 1\n")
            (wt / "tests" / "__pycache__" / "test_a.cpython-310.pyc").write_bytes(b"velho")
            g = lambda *a: subprocess.run(["git", "-C", str(wt), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout
            g("init", "-q"); g("add", "-A"); g("commit", "-qm", "base")
            ref = g("rev-parse", "HEAD").strip()
            (wt / "tests" / "__pycache__" / "test_a.cpython-310.pyc").write_bytes(b"novo, da suite")
            (wt / "tests" / "test_a.py").write_text("x = 2\n")
            ops = GitOps(); ops.p = SimpleNamespace(rel=Path("."), cfg={"test_dirs": ["tests"]})
            self.assertEqual(ops._protect_tests(wt, wt, ref), ["tests/test_a.py"])         # só o teste de verdade é desfeito e citado
            self.assertEqual((wt / "tests" / "test_a.py").read_text(), "x = 1\n")


if __name__ == "__main__":
    unittest.main()
