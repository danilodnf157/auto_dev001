"""'Preciso de você' nunca sem dizer O QUÊ: diagnóstico em português por código, motivo real da parada, segunda chance automática
e 'Resolver sozinho'. `agent.run` falso: nenhum token gasto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import unittest
from pathlib import Path

from autodev.tests.test_requirements import Base, task
from autodev.engines import agent
from autodev.knowledge import diagnose
from autodev.workflow import planner
from autodev.app import server as appserver


class DiagnoseTest(unittest.TestCase):
    def d(self, err):
        return diagnose.diagnose({"id": "T-1", "error": err})

    def test_classifica_os_erros_reais_do_gamecraft_em_portugues(self):
        cases = {
            "código com placeholder/stub proibido: <input placeholder=x>": "stub",
            "agente falhou: laço detectado: 5x o mesmo comando com a mesma saída": "laco",
            "BLOQUEIO declarado: o spec manda apagar public/home.html mas outro teste exige": "conflito",
            "pesquisa não produziu saídas válidas: há arquivos baixados mas o relatório não registra a licença": "pesquisa",
            "o total de testes diminuiu (271 -> 260): testes foram removidos": "testes_removidos",
            "a suíte ainda falha (FALHOU — 3/280 testes)": "teste_falha",
            "não foi possível obter um teste válido: o teste não nasceu vermelho": "teste_invalido",
            "algo totalmente inesperado": "desconhecida",
        }
        for err, cat in cases.items():
            r = self.d(err)
            self.assertEqual(r["categoria"], cat, err)
            self.assertTrue(r["titulo"] and r["explicacao"] and r["acao_auto"])
        self.assertIn("inesperado", self.d("algo totalmente inesperado\nsegunda linha")["detalhe"])      # nunca chuta: mostra o erro real

    def test_suite_base_vermelha_nao_vira_culpa_da_rede_no_titulo(self):     # caso real: 11 tarefas mostravam "Rede instável"
        err = "A suíte base JÁ FALHA antes da tarefa (FALHOU — 1654/1655 testes). Conserte primeiro:\nfetch failed: provedor indisponível"
        r = self.d(err)
        self.assertIn("já falhavam antes", r["titulo"]); self.assertNotIn("Rede", r["titulo"]); self.assertFalse(r["precisa_de_voce"])
        self.assertEqual(r["categoria"], diagnose._classify({"error": err})["categoria"])                    # o laço decide igual

    def test_infra_nao_e_culpa_da_tarefa_e_so_decisao_de_produto_precisa_do_dono(self):
        q = self.d("status=ERROR Individual quota reached. Resets in 4m10s")
        self.assertEqual(q["categoria"], "infra_quota"); self.assertIn("ambiente", q["titulo"]); self.assertFalse(q["precisa_de_voce"])
        self.assertFalse(self.d("invalid model selection model foo is not recognized as a known model")["precisa_de_voce"])
        self.assertTrue(self.d("preciso que você escolha entre as duas abordagens de salvar")["precisa_de_voce"])
        self.assertFalse(self.d("laço detectado: 5x")["precisa_de_voce"])

    def test_motivo_real_da_parada(self):
        ev = lambda *ks: [{"kind": k} for k in ks]
        self.assertEqual(diagnose.stop_reason(ev("app_start", "task_done"), True)["kind"], "rodando")
        self.assertEqual(diagnose.stop_reason(ev("app_start", "task_done", "app_stop", "interrompido"), False)["kind"], "pedido")
        self.assertIn("nada foi perdido", diagnose.stop_reason(ev("app_start", "app_stop"), False)["texto"])
        self.assertEqual(diagnose.stop_reason(ev("app_start", "interrompido"), False)["kind"], "interrompido")
        self.assertEqual(diagnose.stop_reason(ev("app_start", "budget_stop"), False)["kind"], "orcamento")
        self.assertEqual(diagnose.stop_reason(ev("app_start", "crash"), False)["kind"], "crash")
        self.assertEqual(diagnose.stop_reason(ev("app_start", "assess_falhou"), False)["kind"], "precisa")
        self.assertEqual(diagnose.stop_reason(ev("app_start", "assessed"), False)["kind"], "terminou")
        # parada ANTIGA não vale depois de um novo início
        self.assertEqual(diagnose.stop_reason(ev("app_start", "app_stop", "app_start", "assessed"), False)["kind"], "terminou")

    def test_lista_unica_de_pendencias_explicada(self):
        tasks = [{"id": "T-1", "title": "Tela X", "status": "failed", "error": "laço detectado: 5x"}, {"id": "T-2", "title": "ok", "status": "done"}]
        pbs = diagnose.problems(tasks, {"kind": "sem_avanco", "reason": "R-03 segue pendente"}, [{"id": "S-1", "status": "erro", "erro": "boom", "text": "quero x"}])
        self.assertEqual([p["origem"] for p in pbs], ["needs", "tarefa", "sugestao"])
        self.assertTrue(pbs[0]["precisa_de_voce"]); self.assertFalse(pbs[1]["precisa_de_voce"])
        self.assertEqual(pbs[1]["tarefa"], "Tela X")


class AutonomyTest(Base):
    def seed_failed(self, error="laço detectado: 5x o mesmo comando"):
        r = self.runner(PLANEJADOR=[""])
        planner.enqueue(r.store, [task("a"), task("b")], origin="t")
        ids = [t["id"] for t in r.store.tasks()]
        r.store.update(ids[0], status="failed", error=error, replans=2)
        return r, ids

    def test_segunda_chance_automatica_uma_vez_so_e_nao_para_decisao_de_produto(self):
        r, ids = self.seed_failed()
        r.store.update(ids[1], status="failed", error="preciso que você escolha o formato de save", replans=2)
        self.assertEqual(r._revive_failed(), [ids[0]])
        t = r.store.get(ids[0])
        self.assertEqual((t["status"], t["attempts"], t["replans"], t["error"], t["revives"]), ("pending", 0, 0, None, 1))
        self.assertEqual(r.store.get(ids[1])["status"], "failed")                               # só o dono decide
        r.store.update(ids[0], status="failed", error="laço detectado: 5x")
        self.assertEqual(r._revive_failed(), [])                                                # já usou a chance: não gira em falso
        self.assertIn("task_revived", [e["kind"] for e in r.store.tail_events(20)])

    def test_goal_reabre_a_falha_e_roda_antes_de_avaliar(self):
        from autodev.tests.test_requirements import fenced
        self.seed_matrix(n=10, core=3)
        r, ids = self.seed_failed()
        ran = []
        r.run_task = lambda tid: (ran.append(tid), r.store.update(tid, status="done"), True)[2]
        verdicts = [{"id": f"R-{i:02d}", "status": "atendido", "evidencia": "abri a tela e usei: funcionou"} for i in range(1, 4)] + \
                   [{"id": f"R-{i:02d}", "status": "nao_verificado", "evidencia": ""} for i in range(4, 11)]
        agent.run = lambda prompt, cwd, model, timeout=0, on_event=None: agent.AgentResult(True, fenced({"summary": "ok", "requirements": verdicts}), 0.1, 5)
        res = r.goal(None, rounds=3, replan=False)
        self.assertEqual(ran, [ids[1], ids[0]])                              # a fila normal roda; depois a falha é reaberta e executada, antes de avaliar
        self.assertTrue(res["done"])
        self.assertEqual(r.store.get(ids[0])["revives"], 1)

    def test_resolver_sozinho_reabre_falhas_limpa_needs_e_zera_o_contador(self):
        r, ids = self.seed_failed("Individual quota reached. Resets in 4m")
        r.store.update(ids[0], revives=1)
        (self.p.state_dir / "needs.json").write_text('{"kind":"sem_avanco","reason":"x"}')
        h = appserver.Harness(Path(self.tmp.name))
        h.project = lambda name: self.p
        h.runner = lambda p: {"running": False}
        h.start = lambda name, idea=None, by_pilot=False: {"ok": True, "pid": 1}
        res = h.resolve("proj")
        self.assertTrue(res["ok"]); self.assertEqual(res["reabertas"], [ids[0]])
        t = r.store.get(ids[0]); self.assertEqual((t["status"], t["revives"]), ("pending", 0))
        self.assertFalse((self.p.state_dir / "needs.json").exists())
        self.assertIn("resolver_sozinho", [e["kind"] for e in r.store.tail_events(20)])

    def test_estado_do_app_traz_motivo_da_parada_e_pendencias_explicadas(self):
        r, ids = self.seed_failed()
        r.store.event("app_start", comando="do"); r.store.event("app_stop", pid=1); r.store.event("interrompido", comando="do")
        h = appserver.Harness(Path(self.tmp.name))
        h.project = lambda name: self.p
        h.runner = lambda p: {"running": False}
        h.product_info = lambda name: {"running": False}
        st = h.state("proj")
        self.assertEqual(st["stop"]["kind"], "pedido")
        self.assertEqual(st["problems"][0]["categoria"], "laco"); self.assertFalse(st["problems"][0]["precisa_de_voce"])


if __name__ == "__main__":
    unittest.main()
