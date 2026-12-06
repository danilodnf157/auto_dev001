"""Verificação em fatias: o código escolhe poucos requisitos por avaliação, o avaliador PROVA cada um, e 'pronto' só vale com tudo provado
depois da última mudança (requirements.stale/verification_slice, planner.assess, priority.needs_checkpoint). Agente falso: nenhum token gasto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import time
import unittest

from autodev.tests.test_requirements import Base, fenced, task as plan_task
from autodev.engines import agent
from autodev.workflow import planner, priority, requirements

NOW = time.time()


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts))


def item(i, prio="core", status="parcial", ver=None, title=None):
    return {"id": f"R-{i:02d}", "titulo": title or f"Capacidade {i}", "cenario": f"Abrir a tela {i}, clicar no botão {i} e ver o resultado {i}",
            "prioridade": prio, "status": status, "evidencia": "", "verificado": iso(ver) if ver else None, "provado": bool(ver)}


def done(i, req, when):
    return {"id": f"T-{i:03d}", "status": "done", "req": req, "updated": when}


class StaleTest(unittest.TestCase):
    def test_nunca_verificado_vem_primeiro_core_antes_de_extra(self):
        d = {"items": [item(1, "extra"), item(2, "core", ver=NOW - 100), item(3, "core"), item(4, "core", "falhou")]}
        ids = [i["id"] for i in requirements.stale(d, [])]
        self.assertEqual(ids, ["R-04", "R-03", "R-01"])                      # core nunca verificado antes de extra; dentro do core, falhou antes de parcial
        self.assertNotIn("R-02", ids)                                        # verificado e nada mudou: não gasta token reverificando
        self.assertEqual(requirements.stale(d, [])[0]["_porque"], "nunca verificado")

    def test_tarefa_propria_concluida_depois_da_prova_invalida_a_prova(self):
        d = {"items": [item(1, ver=NOW - 3600), item(2, ver=NOW - 3600)]}
        tasks = [done(1, "R-01", NOW - 60), done(2, "R-02", NOW - 7200)]       # só a do R-01 foi depois da prova
        got = requirements.stale(d, tasks)
        self.assertEqual([i["id"] for i in got], ["R-01"])
        self.assertIn("própria", got[0]["_porque"])

    def test_lista_de_requisitos_na_tarefa_tambem_vale(self):
        d = {"items": [item(1, ver=NOW - 3600)]}
        self.assertEqual([i["id"] for i in requirements.stale(d, [done(1, ["R-09", "R-01"], NOW)])], ["R-01"])

    def test_deriva_global_invalida_a_prova_de_quem_ninguem_tocou(self):
        d = {"items": [item(1, ver=NOW - 3600)]}
        few = [done(i, "R-99", NOW - 10) for i in range(requirements.STALE_DRIFT - 1)]
        self.assertEqual(requirements.stale(d, few), [])
        self.assertEqual([i["id"] for i in requirements.stale(d, few + [done(99, "R-99", NOW - 5)])], ["R-01"])      # o código mudou por baixo dela

    def test_substituido_nao_entra_e_a_fatia_respeita_o_limite(self):
        d = {"items": [item(1, status="substituido")] + [item(i) for i in range(2, 20)]}
        s = requirements.verification_slice(d, [])
        self.assertEqual(len(s), requirements.SLICE)
        self.assertNotIn("R-01", [i["id"] for i in s])

    def test_carimbo_antigo_ou_sem_execucao_nao_e_prova(self):
        legado = {k: v for k, v in item(1, ver=NOW - 60).items() if k != "provado"}          # formato anterior à verificação em fatias
        olhou = {**item(2, ver=NOW - 60), "provado": False}                                 # o avaliador admitiu que só olhou
        d = {"items": [legado, olhou, item(3, ver=NOW - 60)]}
        got = requirements.stale(d, [])
        self.assertEqual([i["id"] for i in got], ["R-01", "R-02"])
        self.assertIn("não executou", got[0]["_porque"])

    def test_atendido_sem_execucao_e_recusado_pelo_codigo(self):
        d = {"items": [item(1, status="nao_verificado")]}
        new = requirements.merged(d, [{"id": "R-01", "status": "atendido", "executado": False, "evidencia": "li o código e parece certo"}])
        it = new["items"][0]
        self.assertEqual((it["status"], it["provado"]), ("parcial", False))
        self.assertIn("não executado", it["evidencia"])
        self.assertEqual([i["id"] for i in requirements.stale(new, [])], ["R-01"])             # segue na fila de prova
        ok = requirements.merged(d, [{"id": "R-01", "status": "atendido", "executado": True, "evidencia": "abri e usei: funcionou"}])["items"][0]
        self.assertEqual((ok["status"], ok["provado"]), ("atendido", True))
        self.assertEqual(requirements.stale({"items": [ok]}, []), [])

    def test_tarefa_no_mesmo_segundo_da_prova_nao_invalida(self):
        v = NOW - 5
        d = {"items": [item(1, ver=v)]}
        self.assertEqual(requirements.stale(d, [done(1, "R-01", int(v) + 0.9)]), [])


class AssessSliceTest(Base):
    def setUp(self):
        super().setUp()
        self.seed_matrix(n=12, core=6)                                         # 12 requisitos: não cabem numa fatia de 6
        self.store = self.runner(AVALIADOR=[fenced({"summary": "x", "requirements": []})]).store

    def verdicts(self, ids, status="parcial", ev="abri o produto e executei os passos: o botão não responde"):
        return [{"id": i, "status": status, "evidencia": ev} for i in ids]

    def assess(self, *answers, findings=None):
        agent.run = self._router(list(answers))
        return planner.assess(self.p, self.store, agent, "Faça o produto X", "evidência", findings=findings or [])

    def _router(self, answers):
        from autodev.tests.test_requirements import Router
        return Router(AVALIADOR=answers)

    def test_prompt_pede_prova_so_da_fatia_e_lista_os_outros_sem_cenario(self):
        ids = [f"R-{i:02d}" for i in range(1, 7)]
        data, errs = self.assess(fenced({"summary": "x", "requirements": self.verdicts(ids)}))
        self.assertEqual(errs, [])
        prompt = agent.run.prompts[0][1]
        self.assertIn("REQUISITOS PARA PROVAR AGORA (6 de 12", prompt)
        self.assertIn("clicar no botão 1 e ver o resultado 1", prompt)                  # cenário da fatia
        self.assertNotIn("clicar no botão 9 e ver o resultado 9", prompt)               # fora da fatia: só id e título (menos tokens)
        self.assertIn("R-09", prompt)                                                   # mas o id existe para `req` das tarefas
        self.assertIn("navegador real", prompt)

    def test_so_a_fatia_e_obrigatoria_e_o_resto_fica_como_estava(self):
        ids = [f"R-{i:02d}" for i in range(1, 7)]
        data, errs = self.assess(fenced({"summary": "x", "requirements": self.verdicts(ids)}))
        self.assertEqual(errs, [])
        by = {i["id"]: i for i in requirements.load(self.p)["items"]}
        self.assertEqual((by["R-01"]["status"], bool(by["R-01"]["verificado"])), ("parcial", True))
        self.assertEqual((by["R-09"]["status"], by["R-09"]["verificado"]), ("nao_verificado", None))      # não foi julgado: continua pendente de prova
        self.assertEqual((data["verificados"], data["restam_verificar"], data["reverify"]), (6, 6, True))

    def test_faltando_veredito_da_fatia_e_recusado(self):
        _, errs = self.assess(fenced({"summary": "x", "requirements": self.verdicts(["R-01", "R-02"])}), fenced({"summary": "x", "requirements": self.verdicts(["R-01", "R-02"])}))
        self.assertTrue(any("faltam vereditos" in e for e in errs), errs)

    def test_fatia_sem_defeito_provado_nao_obriga_a_inventar_tarefa(self):
        ids = [f"R-{i:02d}" for i in range(1, 7)]
        data, errs = self.assess(fenced({"summary": "x", "requirements": self.verdicts(ids)}))        # só parcial por falta de prova: sem gaps
        self.assertEqual((errs, data["done"]), ([], False))
        self.assertEqual(self.store.tasks(), [])

    def test_defeito_provado_exige_tarefa_que_o_conserte(self):
        ids = [f"R-{i:02d}" for i in range(1, 7)]
        vs = self.verdicts(ids); vs[0]["status"] = "falhou"
        _, errs = self.assess(fenced({"summary": "x", "requirements": vs}), fenced({"summary": "x", "requirements": vs}))
        self.assertTrue(any("gaps" in e for e in errs), errs)
        data, errs = self.assess(fenced({"summary": "x", "requirements": vs, "gaps": [plan_task("conserta", "R-01")]}))
        self.assertEqual(errs, [])
        self.assertEqual([t["req"] for t in self.store.tasks()], ["R-01"])

    def test_pronto_so_com_todos_provados_depois_da_ultima_mudanca(self):
        core = [f"R-{i:02d}" for i in range(1, 7)]
        data, errs = self.assess(fenced({"summary": "x", "requirements": self.verdicts(core, "atendido", "abri e usei: funcionou")}))
        self.assertEqual(errs, [])
        self.assertTrue(data["coverage"]["done"])                                      # todos os core atendidos...
        self.assertFalse(data["done"])                                                 # ...mas os extras ainda não foram provados
        self.assertTrue(data["reverify"])
        extras = [f"R-{i:02d}" for i in range(7, 13)]
        data, errs = self.assess(fenced({"summary": "x", "requirements": self.verdicts(extras, "atendido", "abri e usei: funcionou")}))
        self.assertEqual((errs, data["done"], data["restam_verificar"], data["reverify"]), ([], True, 0, False))

    def test_matriz_que_cabe_numa_fatia_avalia_tudo_como_antes(self):
        self.seed_matrix(n=6, core=3)
        ids = [f"R-{i:02d}" for i in range(1, 7)]
        data, errs = self.assess(fenced({"summary": "x", "requirements": self.verdicts(ids, "atendido", "abri e usei: funcionou")}))
        self.assertEqual(errs, [])
        self.assertNotIn("PARA PROVAR AGORA", agent.run.prompts[0][1])
        self.assertTrue(data["done"])


class DebtCheckpointTest(unittest.TestCase):
    class S:                                                                          # loja mínima: só o arquivo de eventos
        def __init__(self, path):
            self.events_file = path

    def store(self, n_done):
        d = _tf.mkdtemp()
        import pathlib
        f = pathlib.Path(d) / "events.jsonl"
        f.write_text("".join(f'{{"kind": "task_done", "task": "X-{i}"}}\n' for i in range(n_done)))
        return self.S(f)

    def test_divida_de_verificacao_antecipa_o_checkpoint(self):
        reqs = {"items": [item(i) for i in range(1, 8)]}                                # 7 core nunca verificados
        self.assertIsNone(priority.needs_checkpoint(self.store(priority.DEBT_EVERY - 1), [], reqs))
        why = priority.needs_checkpoint(self.store(priority.DEBT_EVERY), [], reqs)
        self.assertIn("sem prova atual", why)

    def test_sem_divida_so_o_ritmo_normal(self):
        reqs = {"items": [item(i, ver=NOW) for i in range(1, 8)]}
        self.assertIsNone(priority.needs_checkpoint(self.store(priority.DEBT_EVERY), [], reqs))
        self.assertIn("tarefas concluídas", priority.needs_checkpoint(self.store(priority.CHECKPOINT_EVERY), [], reqs))


if __name__ == "__main__":
    unittest.main()
