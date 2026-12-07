"""Harness para modelo fraco, parte 2: parar quem não progride (vigia de progresso), pular o degrau que empacou, entregar no limite de passos
e conferir o JSON de planejar/avaliar/triar NA MESMA conversa (sem refazer a exploração do zero)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import unittest
from pathlib import Path

from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.engines.groq import groq_agent
from autodev.workflow import flowmap, planner

import test_flow
from test_flow import IMPL_OK, TEST_OK, writer
from test_harness import Laco, reply


def call(i, name, args):
    return [{"id": str(i), "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]


def tap(passed, failed, note):
    return f"printf '# tests {passed + failed}\\n# pass {passed}\\n# fail {failed}\\n' # {note}"


def cycles(fails, then="fim"):
    """Um ciclo = edita um arquivo e roda os testes; `fails` = quantos testes falham em cada rodada."""
    out, i = [], 0
    for n, f in enumerate(fails):
        out.append(reply(calls=call(i, "write_file", {"path": "a.js", "content": f"v{n}"}))); i += 1
        out.append(reply(calls=call(i, "run_command", {"command": tap(10 - f, f, n)}))); i += 1
    out.append(reply(then))
    return out


class VigiaDeProgressoTest(Laco):
    def test_editar_e_testar_sem_melhorar_para_a_chamada(self):
        r, seen = self.loop(cycles([5] * 8), None)
        self.assertFalse(r.ok)
        self.assertTrue(r.error.startswith("sem progresso"), r.error)
        self.assertIn("5 falhas", r.error)
        self.assertEqual(len(seen), 2 * (groq_agent.STALL_CYCLES + 1))    # 1ª rodada é a base; parou na 5ª seguida sem melhora, não no passo 80

    def test_melhora_zera_a_contagem(self):
        r, _ = self.loop(cycles([5, 5, 5, 5, 4, 4, 4, 4, 4]), None)          # melhorou no 5º ciclo; depois só 4 sem melhora
        self.assertTrue(r.ok, r.error)

    def test_rodar_teste_sem_editar_nao_conta_como_ciclo(self):
        rs = [reply(calls=call(0, "write_file", {"path": "a.js", "content": "v"}))]
        rs += [reply(calls=call(i, "run_command", {"command": tap(5, 5, i)})) for i in range(1, 9)]
        r, _ = self.loop(rs + [reply("fim")], None)
        self.assertTrue(r.ok, r.error)

    def test_tudo_passando_nunca_empaca(self):
        r, _ = self.loop(cycles([0] * 8), None)
        self.assertTrue(r.ok, r.error)

    def test_saida_que_nao_e_de_teste_nao_conta(self):
        rs = []
        for i in range(8):
            rs.append(reply(calls=call(2 * i, "write_file", {"path": "a.js", "content": f"v{i}"})))
            rs.append(reply(calls=call(2 * i + 1, "run_command", {"command": f"echo build {i}"})))
        r, _ = self.loop(rs + [reply("fim")], None)
        self.assertTrue(r.ok, r.error)

    def test_conferencia_reprovada_recomeca_a_contagem(self):
        answers = ["AINDA FALHA: 5 testes", None]
        rs = cycles([5, 5, 5, 5], then="pronto") + cycles([5, 5, 5, 5], then="agora sim")
        r, _ = self.loop(rs, lambda text: answers.pop(0))
        self.assertTrue(r.ok, r.error)

    def test_contagem_do_mapa_de_fluxo(self):
        self.assertEqual(flowmap.cause_of("sem progresso: 5 ciclos de editar e testar sem passar nenhum teste a mais (melhor: 5 falhas)"), "estagnou")


class LimiteDePassosTest(Laco):
    def test_perto_do_limite_o_modelo_e_mandado_entregar(self):
        def chat(messages, pool, deadline, emit):
            seen.append(1)
            if "limite de passos" in messages[-1]["content"] and messages[-1]["role"] == "user":
                return reply('{"ok": true}')
            return reply(calls=call(len(seen), "run_command", {"command": f"echo passo {len(seen)}"}))
        seen = []
        agent.set_context(phase="assess_turn")
        r = groq_agent.run_loop("avalie", self.d, "m", 600, None, prefix="x:", label="x", chat=chat, pool=["m"])
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.text, '{"ok": true}')
        self.assertEqual(len(seen), groq_agent.MAX_STEPS - groq_agent.STEP_WRAP + 1)


class EscadaTest(unittest.TestCase):
    setUp, tearDown, runner = test_flow.FlowTest.setUp, test_flow.FlowTest.tearDown, test_flow.FlowTest.runner

    def test_degrau_que_empacou_nao_ganha_segunda_tentativa(self):
        empacou = lambda cwd: AgentResult(False, "", 50.0, 900, error="sem progresso: 5 ciclos de editar e testar sem passar nenhum teste a mais (melhor: 2 falhas)")
        r = self.runner([("TESTER", writer({"tests/test_calc.py": TEST_OK})), ("BUILDER", empacou), ("BUILDER", writer({"src/calc.py": IMPL_OK}))])
        self.assertEqual(r.run()["done"], ["T-001"])
        builders = [m for role, m in agent.run.calls if role == "BUILDER"]
        self.assertEqual(builders, ["gemini-3.8-flash-high", "gemini-4-neon-high"])     # pulou a 2ª tentativa no degrau que empacou


class PlanoNaMesmaConversaTest(unittest.TestCase):
    """O JSON de planejar/avaliar/triar é conferido DENTRO da chamada: o modelo corrige sem reexplorar o projeto."""
    def setUp(self):
        self.tmp = _tf.TemporaryDirectory()
        from autodev.core.project import Project
        from autodev.core.store import Store
        self.p = Project.init(Path(self.tmp.name) / "p")
        self.store = Store(self.p.state_dir, self.p.name)
        self.orig = agent.run

    def tearDown(self):
        agent.run = self.orig
        agent.clear_context()
        self.tmp.cleanup()

    def test_json_recusado_volta_ao_modelo_na_mesma_chamada(self):
        problems, calls = [], []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            calls.append(1)
            gate = agent.get_context()["gate"]
            problems.append(gate("não sei"))                                   # sem JSON
            problems.append(gate('```json\n{"n": 0}\n```'))                      # JSON que o validador recusa
            problems.append(gate('```json\n{"n": 2}\n```'))                      # certo
            return AgentResult(True, '```json\n{"n": 2}\n```', 1.0, 10)
        agent.run = fake
        data, errs = planner._ask(self.p, self.store, agent, "PLANEJE", "plan_turn", lambda d: [] if d.get("n") == 2 else ["n deve ser 2"])
        self.assertEqual((data, errs, len(calls)), ({"n": 2}, [], 1))
        self.assertIn("JSON", problems[0])
        self.assertIn("n deve ser 2", problems[1])
        self.assertIsNone(problems[2])


if __name__ == "__main__":
    unittest.main()
