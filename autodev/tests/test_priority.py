"""Escolher o melhor caminho: ranking por valor com motivo, anti-acúmulo, checkpoint, requisitos órfãos e substituídos (autodev/workflow/priority.py)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import unittest
from pathlib import Path

from autodev.tests import test_flow
from autodev.tests.test_groqbrain import FlowBase
from autodev.core.store import Store
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.workflow import priority, requirements


def req(i, prio="core", status="parcial", title=None, cen="abra a tela e faça o fluxo completo do começo ao fim"):
    return {"id": f"R-{i:02d}", "titulo": title or f"requisito {i}", "cenario": cen, "prioridade": prio, "status": status, "evidencia": ""}


def task(i, r=None, status="pending", dep=(), prio=None, origin="plan:x", files=("a.js",)):
    t = {"id": f"T-{i:03d}", "kind": "build", "title": f"t{i}", "status": status, "depends_on": list(dep), "files": list(files), "origin": origin}
    if r:
        t["req"] = r
    if prio is not None:
        t["priority"] = prio
    return t


class ScoreTest(unittest.TestCase):
    def reqs(self, *items):
        return {"items": list(items)}

    def test_defeito_core_vence_funcionalidade_extra_nova(self):
        R = self.reqs(req(1, "core", "falhou"), req(2, "extra", "nao_verificado"))
        order = [t["id"] for t in priority.rank([task(1, "R-02"), task(2, "R-01")], R)]
        self.assertEqual(order, ["T-002", "T-001"])                                    # o plano listou R-02 antes; o valor inverte

    def test_status_ordena_falhou_parcial_nao_verificado(self):
        R = self.reqs(req(1, status="nao_verificado"), req(2, status="parcial"), req(3, status="falhou"))
        order = [t["req"] for t in priority.rank([task(1, "R-01"), task(2, "R-02"), task(3, "R-03")], R)]
        self.assertEqual(order, ["R-03", "R-02", "R-01"])

    def test_prioridade_explicita_continua_mandando(self):
        R = self.reqs(req(1, "core", "falhou"), req(2, "extra", "nao_verificado"))
        order = [t["id"] for t in priority.rank([task(1, "R-01"), task(2, "R-02", prio=50), task(3, "R-02", prio=0)], R)]
        self.assertEqual(order, ["T-003", "T-002", "T-001"])                          # 0 (conserto) > 50 (dono) > 100 (resto), mesmo com valor menor

    def test_destravar_outras_tarefas_pontua(self):
        R = self.reqs(req(1), req(2))
        ts = [task(1, "R-01"), task(5, "R-01"), task(2, "R-02"), task(3, "R-02", dep=["T-002"]), task(4, "R-02", dep=["T-003"])]
        r = priority.rank(ts, R)
        self.assertEqual(r[0]["id"], "T-002"); self.assertIn("destrava 2 tarefa(s)", r[0]["_why"])

    def test_fechar_o_que_falta_de_um_requisito_pontua(self):
        R = self.reqs(req(1), req(2))
        ts = [task(1, "R-01"), task(2, "R-01"), task(3, "R-02")]                       # R-02 só tem esta tarefa: concluí-la fecha o requisito
        r = {t["id"]: t for t in priority.rank(ts, R)}
        self.assertIn("fecha o que falta de R-02", r["T-003"]["_why"]); self.assertNotIn("fecha o que falta de R-01", r["T-001"]["_why"])

    def test_anti_acumulo_para_de_empilhar_tarefa_em_requisito_que_nao_fecha(self):
        R = self.reqs(req(1), req(2))
        done = [task(i, "R-01", status="done") for i in range(10, 17)]                # 7 tarefas feitas e R-01 segue parcial
        r = priority.rank(done + [task(1, "R-01"), task(2, "R-02")], R)
        self.assertEqual([t["id"] for t in r], ["T-002", "T-001"])
        self.assertTrue(any("já teve 7 tarefas e não fechou" in w for w in r[1]["_why"]))
        R2 = self.reqs(req(1, status="atendido"), req(2))                              # requisito atendido não sofre a penalidade
        self.assertFalse(any("não fechou" in w for t in priority.rank(done + [task(1, "R-01")], R2) for w in t["_why"]))

    def test_origem_feedback_e_sem_requisito(self):
        R = self.reqs(req(1))
        r = {t["id"]: t for t in priority.rank([task(1, "R-01"), task(2, "R-01", origin="feedback:fb-1"), task(3)], R)}
        self.assertGreater(r["T-002"]["_score"], r["T-001"]["_score"]); self.assertGreater(r["T-001"]["_score"], r["T-003"]["_score"])
        self.assertIn("sem requisito ligado", r["T-003"]["_why"])

    def test_deterministico_e_estavel_no_empate(self):
        R = self.reqs(req(1))
        ts = [task(i, "R-01") for i in (5, 3, 4)]
        self.assertEqual([t["id"] for t in priority.rank(ts, R)], ["T-005", "T-003", "T-004"])      # empate: ordem do plano
        self.assertEqual(priority.rank(ts, R), priority.rank(ts, R))

    def test_sem_matriz_ainda_ordena(self):
        self.assertEqual([t["id"] for t in priority.rank([task(1), task(2, prio=0)], None)], ["T-002", "T-001"])

    def test_so_o_que_esta_pronto(self):
        ts = [task(1, status="done"), task(2, dep=["T-001"]), task(3, dep=["T-009"]), task(4, status="running")]
        self.assertEqual([t["id"] for t in priority.rank(ts, None)], ["T-002"])


class CheckpointOrphanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _tf.TemporaryDirectory(); self.store = Store(Path(self.tmp.name), "p")

    def tearDown(self):
        self.tmp.cleanup()

    def done(self, *ids):
        for i in ids:
            self.store.event("task_done", task=i)

    def test_checkpoint_por_quantidade_e_zera_na_avaliacao(self):
        self.done(*[f"T-{i}" for i in range(11)])
        self.assertIsNone(priority.needs_checkpoint(self.store, [], None))
        self.done("T-11")
        self.assertIn("12 tarefas", priority.needs_checkpoint(self.store, [], None))
        self.store.event("assessed", done=False)
        self.assertIsNone(priority.needs_checkpoint(self.store, [], None))                              # avaliou: contagem recomeça

    def test_checkpoint_antecipado_quando_requisito_acumula_sem_fechar(self):
        R = {"items": [req(1)]}
        old = [task(i, "R-01", status="done") for i in range(10, 15)]                                  # 5 já feitas em R-01
        new = [task(20, "R-01", status="done"), task(21, "R-01", status="done"), task(22, "R-02", status="done"), task(23, "R-02", status="done")]
        self.done("T-020", "T-021", "T-022", "T-023")
        self.assertIn("R-01 acumulou 7 tarefas", priority.needs_checkpoint(self.store, old + new, R))
        R["items"][0]["status"] = "atendido"
        self.assertIsNone(priority.needs_checkpoint(self.store, old + new, R))

    def test_orfaos_so_core_nao_atendido_sem_tarefa_viva(self):
        R = {"items": [req(1, "core", "falhou"), req(2, "core", "parcial"), req(3, "extra", "falhou"), req(4, "core", "atendido"),
                       req(5, "core", "substituido"), req(6, "core", "nao_verificado")]}
        ts = [task(1, "R-02"), task(2, "R-06", status="done")]
        self.assertEqual([i["id"] for i in priority.orphans(ts, R)], ["R-01", "R-06"])                  # falhou antes; R-02 tem tarefa; extra/atendido/substituído não contam


class RetireTest(unittest.TestCase):
    DEC = [{"id": "M-020", "kind": "decisao", "pin": True, "text": "SUGESTÃO DO DONO S-05: esse exporta html nao serve de nada remova ele"}]
    DATA = {"items": [req(10, "core", "falhou", title="Exportar o jogo como um único HTML jogável", cen="clique em Exportar HTML e abra o arquivo baixado sozinho"),
                      req(11, "core", "parcial", title="Salvar projeto")]}

    def v(self, **kw):
        return [{"id": "R-10", "status": "substituido", "evidencia": "o dono mandou remover", **kw}]

    def test_aceita_quando_a_decisao_fixada_existe_e_fala_do_mesmo_assunto(self):
        out = requirements.vet_retired(self.v(decisao="M-020"), self.DATA, self.DEC)
        self.assertEqual(out[0]["status"], "substituido"); self.assertIn("M-020", out[0]["evidencia"])

    def test_recusa_decisao_inexistente_nao_fixada_ou_de_outro_assunto(self):
        for dec, cited in ((self.DEC, "M-999"), ([{**self.DEC[0], "pin": False}], "M-020"),
                           ([{**self.DEC[0], "text": "o botão de salvar fica verde"}], "M-020")):
            out = requirements.vet_retired(self.v(decisao=cited), self.DATA, dec)
            self.assertEqual(out[0]["status"], "falhou", (cited, dec)); self.assertIn("substituição recusada", out[0]["evidencia"])

    def test_substituido_sai_da_cobertura_e_permite_pronto(self):
        data = {"items": [req(10, "core", "falhou", title=self.DATA["items"][0]["titulo"], cen=self.DATA["items"][0]["cenario"]),
                          {**req(11, "core", "parcial"), "status": "atendido", "evidencia": "abri e funciona na tela"}]}
        vs = self.v(decisao="M-020") + [{"id": "R-11", "status": "atendido", "evidencia": "abri e funciona na tela"}]
        done, cov, new = requirements.decide(data, vs, None, self.DEC)
        self.assertTrue(done); self.assertEqual((cov["total"], cov["core_total"]), (1, 1))
        self.assertEqual(requirements.pending(new), [])
        self.assertNotIn("R-10", requirements.render(new))
        done2, _, _ = requirements.decide(data, vs, None, None)                                      # sem a memória, ninguém se substitui sozinho
        self.assertFalse(done2)


class RunnerPriorityTest(FlowBase):
    def seed_reqs(self, items):
        requirements.save(self.p, {"goal_hash": "x", "created": "x", "items": items})

    def test_runner_executa_o_defeito_core_antes_do_plano_original(self):
        self.seed_reqs([req(1, "extra", "nao_verificado"), req(2, "core", "falhou")])
        order = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            role = next(r for r in ("TESTER", "BUILDER") if f"Você é o {r}" in prompt)
            order.append(role)
            f = {"tests/test_calc.py": test_flow.TEST_OK} if role == "TESTER" else {"src/calc.py": test_flow.IMPL_OK}
            return test_flow.writer(f)(Path(cwd))
        agent.run = fake
        r = Runner_(self.p); a = dict(test_flow.TASK, id="T-001", req="R-01"); b = dict(test_flow.TASK, id="T-002", req="R-02", title="outra")
        r.store.add(a); r.store.add(b)
        r.run(max_tasks=1)
        self.assertEqual(r.store.get("T-002")["status"], "done"); self.assertEqual(r.store.get("T-001")["status"], "pending")
        pick = [e for e in r.store.tail_events(50) if e["kind"] == "task_pick"][0]
        self.assertEqual(pick["task"], "T-002"); self.assertIn("R-02 é core", pick["motivos"])        # a escolha é explicável

    def test_checkpoint_para_a_fila_cedo_so_no_fluxo_goal(self):
        agent.run = lambda *a, **k: self.fail("não deveria rodar tarefa: o checkpoint vem antes")
        r = Runner_(self.p); r.store.add(dict(test_flow.TASK))
        for i in range(priority.CHECKPOINT_EVERY):
            r.store.event("task_done", task=f"X-{i}")
        r.checkpoints = True
        out = r.run()
        self.assertIn("12 tarefas", out["checkpoint"]); self.assertEqual(out["done"], [])
        self.assertEqual(r.store.get("T-001")["status"], "pending")

    def test_sem_flag_o_run_manual_nao_para_no_checkpoint(self):
        def fake(prompt, cwd, model, timeout=0, on_event=None):
            role = next(r for r in ("TESTER", "BUILDER") if f"Você é o {r}" in prompt)
            f = {"tests/test_calc.py": test_flow.TEST_OK} if role == "TESTER" else {"src/calc.py": test_flow.IMPL_OK}
            return test_flow.writer(f)(Path(cwd))
        agent.run = fake
        r = Runner_(self.p); r.store.add(dict(test_flow.TASK))
        for i in range(priority.CHECKPOINT_EVERY):
            r.store.event("task_done", task=f"X-{i}")
        self.assertEqual(r.run()["done"], ["T-001"])

    def test_orfao_vira_tarefa_planejada_uma_vez(self):
        self.seed_reqs([{**req(1, "core", "falhou", title="AI 3D Studio ligado ao produto"), "verificado": "2026-11-25T10:00:00", "provado": True}])     # lacuna PROVADA (cenário executado)
        plan = {"tasks": [dict(test_flow.TASK, key="ligar-studio", req="R-01", title="Ligar o AI 3D Studio")]}
        for k in ("id",):
            plan["tasks"][0].pop(k, None)
        seen = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            seen.append(prompt)
            return AgentResult(True, "```json\n" + json.dumps(plan) + "\n```", 0.1)
        agent.run = fake
        r = Runner_(self.p)
        r._plan_orphans("construir o produto")
        tasks = r.store.tasks()
        self.assertEqual([(t["req"], t["title"]) for t in tasks], [("R-01", "Ligar o AI 3D Studio")])
        self.assertIn("NÃO atendidos e NÃO têm nenhuma tarefa", seen[0])
        n = len(seen); r._plan_orphans("construir o produto")                                          # já tentado: não gasta outra chamada
        self.assertEqual(len(seen), n)

    def test_orfao_sem_prova_atual_nao_gasta_planejamento(self):
        """Requisito nunca verificado pode já estar pronto: verificar custa menos que planejar tarefa no escuro."""
        self.seed_reqs([req(1, "core", "parcial", title="AI 3D Studio ligado ao produto")])               # verificado=None
        seen = []
        agent.run = lambda *a, **k: seen.append(1) or AgentResult(True, "{}", 0.1)
        r = Runner_(self.p)
        r._plan_orphans("construir o produto")
        self.assertEqual((seen, r.store.tasks()), ([], []))
        self.assertEqual([i["id"] for i in priority.orphans([], requirements.load(self.p))], ["R-01"])     # a tela ainda mostra "sem tarefa na fila"


def Runner_(p):
    from autodev.workflow.runner import Runner
    return Runner(p, log=lambda *_: None, max_turns=40)


if __name__ == "__main__":
    unittest.main()


class GoalCheckpointTest(unittest.TestCase):
    """Fluxo `goal` real: a fila para cedo, avalia, e o checkpoint NÃO gasta rodada."""
    def test_checkpoint_avalia_sem_gastar_rodada(self):
        from autodev.tests import test_requirements as tr
        t = tr.Base("setUp"); t.setUp()
        try:
            t.seed_matrix()
            ok = tr.fenced({"summary": "tudo certo", "requirements": [{"id": f"R-{i:02d}", "status": "atendido" if i <= 3 else "nao_verificado",
                                                                       "evidencia": "abri e usei: funcionou"} for i in range(1, 11)]})
            gap = tr.fenced({"summary": "falta", "requirements": [{"id": f"R-{i:02d}", "status": "parcial" if i <= 3 else "nao_verificado", "evidencia": "visto parcialmente na tela"} for i in range(1, 11)],
                             "gaps": [tr.task("g1", "R-01")]})
            r = t.runner(AVALIADOR=[gap, ok], PLANEJADOR=[tr.fenced({"tasks": [tr.task("p1", "R-02")]})])
            calls = []

            def fake_run(*a, **k):
                calls.append(1)
                for x in r.store.tasks():
                    if x["status"] == "pending":
                        r.store.update(x["id"], status="done"); r.store.event("task_done", task=x["id"])
                return {"done": [], "failed": [], "blocked": [], "turns": 0, "checkpoint": "12 tarefas concluídas desde a última avaliação" if len(calls) == 1 else ""}
            r.run = fake_run
            res = r.goal(None, rounds=1, replan=False)
            self.assertEqual(len(calls), 2)                                    # com rounds=1 rodou DUAS vezes: o checkpoint não consumiu a rodada
            self.assertTrue(res["done"]); self.assertEqual(res["rounds"], 1)
            self.assertEqual([x for x, _ in agent.run.prompts].count("AVALIADOR"), 2)
        finally:
            t.tearDown()
