"""Harness para modelo fraco: edição que tolera diferença de espaço, edição que quebra a sintaxe é recusada, teste válido não é
descartado como "erro de sintaxe", teste frágil é barrado, "terminei" é conferido na mesma conversa e o raciocínio volta ao modelo."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import shutil
import tempfile
import time
import unittest
from pathlib import Path

from autodev.core import editing, testcheck, verify
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.engines.groq import groq_agent
from autodev.engines.sense import sense_agent
from autodev.workflow import bench

import test_flow
from test_flow import IMPL_BAD, IMPL_OK, TEST_OK, writer

NODE = shutil.which("node")
FILE = "function a() {\n    const x = 1;\n    return x;\n}\n\nfunction b() {\n    const y = 2;\n    return y;\n}\n"


class Pasta(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def edit(self, name, old, new):
        return groq_agent.run_tool(self.d, "edit_file", {"path": name, "old": old, "new": new})


class EdicaoToleranteTest(Pasta):
    def setUp(self):
        super().setUp()
        (self.d / "a.txt").write_text(FILE)

    def test_espaco_no_fim_da_linha_nao_impede(self):
        out = self.edit("a.txt", "    const y = 2;   \n    return y;  ", "    const y = 3;\n    return y;")
        self.assertTrue(out.startswith("editado"), out)
        self.assertIn("const y = 3;", (self.d / "a.txt").read_text())

    def test_indentacao_errada_aplica_e_realinha_o_novo_trecho(self):
        out = self.edit("a.txt", "const y = 2;\nreturn y;", "const y = 3;\nif (y) {\n  return y;\n}")
        self.assertTrue(out.startswith("editado"), out)
        self.assertIn("function b() {\n    const y = 3;\n    if (y) {\n      return y;\n    }\n}\n", (self.d / "a.txt").read_text())

    def test_nao_achou_mostra_o_trecho_mais_parecido_com_a_linha(self):
        out = self.edit("a.txt", "function b() {\n    const y = 99;\n    return y;\n}", "x")
        self.assertTrue(out.startswith("ERRO"), out)
        self.assertIn("linha 6", out)
        self.assertIn("    const y = 2;", out)
        self.assertEqual((self.d / "a.txt").read_text(), FILE)

    def test_trecho_repetido_diz_em_quais_linhas(self):
        out = self.edit("a.txt", "function ", "func ")
        self.assertTrue(out.startswith("ERRO"), out)
        self.assertIn("linhas 1, 6", out)

    def test_ambiguo_mesmo_com_tolerancia_nao_escolhe_sozinho(self):
        (self.d / "a.txt").write_text("  go();\n    go();\n")
        self.assertTrue(self.edit("a.txt", "go();  ", "stop();").startswith("ERRO"))


class SintaxeTest(Pasta):
    def test_edicao_que_quebra_python_e_recusada(self):
        (self.d / "m.py").write_text("def f():\n    return 1\n")
        out = self.edit("m.py", "return 1", "return (1")
        self.assertTrue(out.startswith("ERRO"), out)
        self.assertIn("sintaxe", out)
        self.assertEqual((self.d / "m.py").read_text(), "def f():\n    return 1\n")

    def test_arquivo_ja_quebrado_pode_ser_editado(self):
        (self.d / "m.py").write_text("def f(:\n    return 1\n")
        self.assertTrue(self.edit("m.py", "return 1", "return 2").startswith("editado"))

    def test_write_file_quebrado_e_gravado_com_aviso(self):
        out = groq_agent.run_tool(self.d, "write_file", {"path": "n.py", "content": "def f(:\n"})
        self.assertIn("sintaxe", out)
        self.assertTrue((self.d / "n.py").exists())                    # arquivo grande é escrito em partes: não apaga

    @unittest.skipUnless(NODE, "sem node")
    def test_edicao_que_quebra_javascript_e_recusada(self):
        (self.d / "m.js").write_text("export function f() {\n  return 1;\n}\n")
        (self.d / "package.json").write_text('{"type":"module"}')
        self.assertTrue(self.edit("m.js", "return 1;\n}", "return 1;\n").startswith("ERRO"))
        self.assertTrue(self.edit("m.js", "return 1;", "return 2;").startswith("editado"))


LINK = """TAP version 13
# file:///w/tests/ex.test.js:3
# import { resolveId } from '../public/examples.js';
# SyntaxError: The requested module '../public/examples.js' does not provide an export named 'resolveId'
not ok 1 - tests/ex.test.js
"""
TASK = {"files": ["public/examples.js"], "contract": "public/examples.js exporta resolveId(id)", "spec": ["a"], "goal": "g"}


class TesteVermelhoTest(Pasta):
    def setUp(self):
        super().setUp()
        (self.d / "tests").mkdir()
        self.t = self.d / "tests" / "ex.test.js"
        self.t.write_text("import { resolveId } from '../public/examples.js';\n")
        (self.d / "package.json").write_text('{"type":"module"}')

    def test_export_que_a_tarefa_vai_criar_e_vermelho_valido(self):
        self.assertIsNone(testcheck.red_problem(LINK, self.t, self.d, TASK))

    def test_export_inventado_de_modulo_alheio_e_recusado_com_o_motivo(self):
        msg = testcheck.red_problem(LINK, self.t, self.d, {**TASK, "files": ["src/outro.js"], "contract": "nada"})
        self.assertIn("resolveId", msg)
        self.assertIn("examples.js", msg)

    @unittest.skipUnless(NODE, "sem node")
    def test_erro_de_sintaxe_de_verdade_continua_recusado(self):
        self.t.write_text("import test from 'node:test';\ntest('x', () => {\n")
        self.assertIn("sintaxe", testcheck.red_problem("SyntaxError: Unexpected end of input", self.t, self.d, TASK))

    @unittest.skipUnless(NODE, "sem node")
    def test_falar_em_SyntaxError_na_saida_nao_condena_o_teste(self):
        self.assertIsNone(testcheck.red_problem("not ok 1 - JSON ruim lança SyntaxError\n  expected: 'SyntaxError'", self.t, self.d, TASK))


class ContagemNodeNovoTest(unittest.TestCase):
    def test_le_o_resumo_do_node_23_em_diante(self):
        self.assertEqual(verify.parse_counts("✔ a (1ms)\nℹ tests 3\nℹ pass 2\nℹ fail 1\n", 1), (3, 2, 1))


class TesteFragilTest(unittest.TestCase):
    def test_barra_o_que_quebra_com_qualquer_mudanca_alheia(self):
        for src in ("execSync('git diff --name-only')",
                    "execFileSync('node', ['--test', 'tests/a.test.js'])",
                    "spawnSync('node', ['bin/test.cjs'])",
                    "const src = readFileSync(p, 'utf8');\nassert.match(src, /import \\{ a, b \\} from \"\\/src\\/x\\.js\";/);",
                    "const source = fs.readFileSync(p);\nassert.ok(\n  source.includes('import { a } from \"./x.js\";'));",
                    "assert.ok(src.split('\\n').length < 4200);"):
            self.assertTrue(testcheck.brittle(src), src)

    def test_deixa_passar_teste_normal(self):
        for src in ("import { add } from '../src/calc.js';\nassert.equal(add(1, 2), 3);",
                    "const html = readFileSync('public/index.html', 'utf8');\nassert.match(html, /id=\"salvar\"/);",
                    "const child = spawn('node', ['src/server.js']);",
                    "assert.ok(lista.length < 10);",
                    "const r = build(code);\nassert.ok(r.code.includes('import { x } from \"./y.js\"'));",
                    "// não usa git diff\nassert.equal(parseGit('x'), 1);"):
            self.assertIsNone(testcheck.brittle(src), src)


def reply(content="", calls=None, extra=None):
    msg = {"role": "assistant", "content": content, **(extra or {})}
    if calls:
        msg["tool_calls"] = calls
    return {"choices": [{"message": msg, "finish_reason": "stop"}], "usage": {"total_tokens": 1}}, None, None


def chat_of(replies, seen):
    def chat(messages, pool, deadline, emit):
        seen.append(([dict(m) for m in messages], deadline))
        return replies.pop(0)
    return chat


class Laco(Pasta):
    def tearDown(self):
        agent.clear_context()
        super().tearDown()

    def loop(self, replies, gate, timeout=60, seen=None, **kw):
        agent.set_context(phase="builder", gate=gate)
        seen = [] if seen is None else seen
        r = groq_agent.run_loop("faça", self.d, "m", timeout, None, prefix="x:", label="x", chat=chat_of(replies, seen), pool=["m"], **kw)
        return r, seen


class PortaoTest(Laco):
    def test_terminei_com_erro_volta_para_a_mesma_conversa(self):
        answers = ["FALHOU: teste_a", None]
        r, seen = self.loop([reply("pronto"), reply("agora sim")], lambda text: answers.pop(0))
        self.assertTrue(r.ok)
        self.assertEqual(r.text, "agora sim")
        self.assertEqual(seen[1][0][-2], {"role": "assistant", "content": "pronto"})
        self.assertIn("FALHOU: teste_a", seen[1][0][-1]["content"])

    def test_no_maximo_tres_voltas(self):
        n = []
        r, seen = self.loop([reply("pronto")] * 4, lambda text: n.append(1) or "ainda falha")
        self.assertEqual((len(n), len(seen)), (3, 4))

    def test_bloqueio_declarado_nao_e_conferido(self):
        n = []
        self.loop([reply("PRECISA: um asset que não existe")], lambda text: n.append(1) or "x")
        self.assertEqual(n, [])

    def test_tempo_da_conferencia_nao_sai_do_tempo_do_modelo(self):
        answers = ["falha", None]
        r, seen = self.loop([reply("a"), reply("b")], lambda text: time.sleep(0.4) or answers.pop(0))
        self.assertGreaterEqual(seen[1][1] - seen[0][1], 0.4)
        self.assertLess(r.seconds, 0.4)

    def test_conferencia_que_estoura_nao_derruba_a_chamada(self):
        def gate(text):
            raise RuntimeError("x")
        self.assertTrue(self.loop([reply("pronto")], gate)[0].ok)

    def test_prazo_da_chamada_esgotado_nao_vira_falha_de_rede(self):
        def chat(messages, pool, deadline, emit):
            time.sleep(1.1)
            return None, None, AgentResult(False, "", 0, error="x: serviço/rede instável: TimeoutError", quota=True, infra="rede")
        r = groq_agent.run_loop("faça", self.d, "m", 1, None, prefix="x:", label="x", chat=chat, pool=["m"])
        self.assertEqual((r.infra, r.quota, r.error), ("", False, "timeout de 1s"))

    def test_rede_caida_no_comeco_continua_sendo_rede(self):
        def chat(messages, pool, deadline, emit):
            return None, None, AgentResult(False, "", 0, error="rede", quota=True, infra="rede")
        self.assertEqual(groq_agent.run_loop("faça", self.d, "m", 600, None, prefix="x:", label="x", chat=chat, pool=["m"]).infra, "rede")

    def test_sem_portao_nada_muda(self):
        r, seen = self.loop([reply("pronto")], None)
        self.assertEqual((r.text, len(seen)), ("pronto", 1))


class RaciocinioTest(Laco):
    CALL = [{"id": "1", "type": "function", "function": {"name": "list_dir", "arguments": "{}"}}]

    def test_raciocinio_volta_no_campo_do_provedor(self):
        _, seen = self.loop([reply(calls=self.CALL, extra={"reasoning": "pensei nisso"}), reply("fim")], None, keep_reasoning="reasoning")
        self.assertEqual(seen[1][0][2]["reasoning"], "pensei nisso")

    def test_corte_de_contexto_conta_e_descarta_raciocinio_antigo(self):
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
        for i in range(30):
            msgs += [{"role": "assistant", "content": "", "reasoning": "r" * 1000, "reasoning_content": "d"},
                     {"role": "tool", "name": "t", "content": "ok"}]
        self.assertTrue(groq_agent._trim(msgs, 10_000))
        self.assertNotIn("reasoning", msgs[2])
        self.assertIn("reasoning_content", msgs[2])                      # o DeepSeek exige o dele
        self.assertIn("reasoning", msgs[-2])

    def test_sensenova_devolve_raciocinio_e_da_mais_tempo_a_quem_implementa(self):
        got, orig = [], groq_agent.run_loop
        groq_agent.run_loop = lambda prompt, cwd, name, timeout, on_event, **kw: got.append((timeout, kw.get("keep_reasoning"))) or AgentResult(True, "", 0)
        try:
            for phase in ("builder", "tester"):
                agent.set_context(phase=phase)
                sense_agent.call_sense("p", self.d, "sense:m", 900)
        finally:
            groq_agent.run_loop = orig
        self.assertEqual(got, [(1350, "reasoning"), (900, "reasoning")])


class RunnerPortaoTest(unittest.TestCase):
    setUp = test_flow.FlowTest.setUp
    tearDown = test_flow.FlowTest.tearDown
    runner = test_flow.FlowTest.runner

    def test_builder_conserta_na_mesma_tentativa(self):
        seen = []

        def builder(cwd):
            writer({"src/calc.py": IMPL_BAD})(cwd)
            gate = agent.get_context()["gate"]
            seen.append(gate("pronto"))
            writer({"src/calc.py": IMPL_OK})(cwd)
            seen.append(gate("pronto"))
            return AgentResult(True, "feito", 0.1, 10)

        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", builder)])
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertIn("test_a", seen[0])
        self.assertIsNone(seen[1])
        self.assertIn("portao", r.store.events_file.read_text())
        self.assertIsNone(agent.get_context().get("gate"))

    def test_o_que_o_portao_aprovou_nao_roda_de_novo_se_nada_mudou(self):
        full = []
        orig = verify.run_cmd
        verify.run_cmd = lambda cmd, *a, **k: full.append(cmd) or orig(cmd, *a, **k)
        try:
            def builder(cwd):
                writer({"src/calc.py": IMPL_OK})(cwd)
                agent.get_context()["gate"]("pronto")
                return AgentResult(True, "feito", 0.1, 10)

            r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", builder)])
            self.assertEqual(r.run()["done"], ["T-001"])
        finally:
            verify.run_cmd = orig
        self.assertEqual(full.count(r.p.cfg["test_cmd"]), 2)             # base + portão; o fim reaproveita
        self.assertIn("suíte completa", Path(r.store.get("T-001")["evidence"]).read_text())

    def test_portao_avisa_quando_nada_mudou_e_quando_o_teste_foi_editado(self):
        seen = []

        def builder(cwd):
            gate = agent.get_context()["gate"]
            seen.append(gate("pronto"))
            (cwd / "tests" / "test_calc.py").write_text("# apaguei\n")
            writer({"src/calc.py": IMPL_BAD})(cwd)
            seen.append(gate("pronto"))
            writer({"src/calc.py": IMPL_OK})(cwd)
            return AgentResult(True, "feito", 0.1, 10)

        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", builder)])
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertIn("nenhum arquivo", seen[0])
        self.assertIn("descartadas", seen[1])

    def test_tester_recebe_o_problema_do_teste_na_mesma_conversa(self):
        seen = []

        def tester(cwd):
            gate = agent.get_context()["gate"]
            seen.append(gate("feito"))
            writer({"tests/test_calc.py": TEST_OK})(cwd)
            seen.append(gate("feito"))
            return AgentResult(True, "feito", 0.1, 10)

        r = self.runner([("TESTER", tester), ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        self.assertIn("não foi criado", seen[0])
        self.assertIsNone(seen[1])


class ProvaTest(unittest.TestCase):
    setUp = test_flow.FlowTest.setUp
    tearDown = test_flow.FlowTest.tearDown
    runner = test_flow.FlowTest.runner

    def test_tarefa_concluida_vira_caso_de_prova_partindo_de_antes_do_teste(self):
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        r.run()
        [c] = bench.candidates(self.dir, r.store.tasks())
        self.assertEqual((c["task"]["id"], c["test"]), ("T-001", TEST_OK))
        antes = bench.sh(self.dir, "ls-tree", "-r", "--name-only", c["base"])
        self.assertNotIn("test_calc.py", antes)
        self.assertNotIn("src/calc.py", antes)

    def test_relatorio_compara_so_pares_validos(self):
        def row(t, v, ok, estado="valido"):
            return {"task": t, "versao": v, "ok": ok, "estado": estado}
        txt = bench.report([row("A", "antes", False), row("A", "depois", True), row("B", "antes", True), row("B", "depois", True),
                            row("C", "antes", False), row("C", "depois", False, "infra")])
        self.assertIn("2 tarefas", txt)
        self.assertIn("antes:  1/2 (50%)", txt)
        self.assertIn("depois: 2/2 (100%)", txt)


if __name__ == "__main__":
    unittest.main()
