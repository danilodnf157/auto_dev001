"""Caixa de sugestões: o dono escreve enquanto o AutoDev trabalha; vira requisito + tarefas na fila, sem parar nada.
`agent.run` falso: nenhum token gasto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import unittest
from pathlib import Path

from autodev.tests.test_requirements import Base, fenced, Router, task
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.workflow import planner, requirements, suggestions
from autodev.app import server as appserver


class SuggestionsTest(Base):
    def plan_ok(self, *keys):
        return fenced({"tasks": [task(k, "R-11") for k in keys]})

    def test_guarda_e_dobra_atualizacoes_por_id(self):
        a = suggestions.add(self.p, "O botão Criar jogo está escondido; coloque grande na home")
        b = suggestions.add(self.p, "  Quero um modo escuro  ")
        self.assertEqual((a["id"], b["id"]), ("S-01", "S-02"))
        suggestions.mark(self.p, "S-01", status="na_fila", tasks=["T-001"])
        got = {i["id"]: i for i in suggestions.load(self.p)}
        self.assertEqual(got["S-01"]["status"], "na_fila"); self.assertEqual(got["S-01"]["tasks"], ["T-001"])
        self.assertEqual(got["S-02"]["text"], "Quero um modo escuro")
        self.assertEqual([i["id"] for i in suggestions.pending(self.p)], ["S-02"])
        with self.assertRaises(ValueError):
            suggestions.add(self.p, "   ")

    def test_vira_requisito_core_sem_perder_vereditos_e_o_pedido_cresce(self):
        self.seed_matrix(n=10, core=3)
        d = requirements.load(self.p); d["items"][0].update(status="atendido", evidencia="abri e vi funcionando"); requirements.save(self.p, d)
        suggestions.add(self.p, "O editor deveria ter desfazer e refazer")
        r = self.runner(PLANEJADOR=[self.plan_ok("a")])
        created = suggestions.ingest(self.p, r.store, agent, lambda *_: None)
        self.assertEqual(len(created), 1)
        data = requirements.load(self.p)
        new = data["items"][-1]
        self.assertEqual((new["id"], new["prioridade"], new["origem"]), ("R-11", "core", "S-01"))
        self.assertEqual(data["items"][0]["status"], "atendido")                              # veredito antigo intacto
        goal = (self.p.state_dir / "goal.txt").read_text()
        self.assertIn("SUGESTÃO DO DONO S-01", goal)
        self.assertEqual(data["goal_hash"], requirements.goal_hash(goal))                      # não dispara reextração do zero
        self.assertIn("R-11", agent.run.prompts[0][1])                                         # o planejador sabe qual requisito citar
        self.assertIn("desfazer e refazer", agent.run.prompts[0][1])

    def test_tarefa_entra_na_fila_a_frente_e_vira_aplicada_quando_conclui(self):
        self.seed_matrix(n=10, core=3)
        suggestions.add(self.p, "Mostrar o erro real quando a chave de API falhar")
        r = self.runner(PLANEJADOR=[self.plan_ok("a", "b")])
        suggestions.ingest(self.p, r.store, agent, lambda *_: None)
        s = suggestions.load(self.p)[0]
        self.assertEqual(s["status"], "na_fila"); self.assertEqual(len(s["tasks"]), 2)
        for tid in s["tasks"]:
            t = r.store.get(tid)
            self.assertEqual(t["priority"], suggestions.PRIORITY); self.assertTrue(t["origin"].startswith("sugestao:S-01"))
        self.assertEqual(suggestions.sync(self.p, r.store), [])                               # ainda não terminou
        for tid in s["tasks"]:
            r.store.update(tid, status="done")
        self.assertEqual(suggestions.sync(self.p, r.store), ["S-01"])
        self.assertEqual(suggestions.load(self.p)[0]["status"], "aplicada")
        self.assertEqual(suggestions.sync(self.p, r.store), [])                               # idempotente

    def test_falha_de_planejamento_tenta_duas_vezes_e_vira_erro_visivel(self):
        self.seed_matrix(n=10, core=3)
        suggestions.add(self.p, "Quero exportar o jogo em HTML único")
        r = self.runner(PLANEJADOR=[AgentResult(False, "", 0.1, error="boom")])
        self.assertEqual(suggestions.ingest(self.p, r.store, agent, lambda *_: None), [])
        self.assertEqual(suggestions.load(self.p)[0]["status"], "nova")                       # 1ª falha: tenta de novo
        suggestions.ingest(self.p, r.store, agent, lambda *_: None)
        s = suggestions.load(self.p)[0]
        self.assertEqual(s["status"], "erro"); self.assertIn("boom", s["erro"])
        self.assertEqual(suggestions.pending(self.p), [])                                      # não fica em laço gastando token
        self.assertEqual(len([i for i in requirements.load(self.p)["items"] if i.get("origem") == "S-01"]), 1)   # sem requisito duplicado
        self.assertTrue(suggestions.retry(self.p, "S-01"))
        self.assertEqual(suggestions.load(self.p)[0]["status"], "nova")
        self.assertFalse(suggestions.retry(self.p, "S-01"))                                    # só 'erro' pode ser reenviada

    def test_runner_pega_sugestao_entre_uma_tarefa_e_outra(self):
        self.seed_matrix(n=10, core=3)
        r = self.runner(PLANEJADOR=[self.plan_ok("x")])
        ran = []

        def fake_run_task(tid):
            ran.append(tid)
            if len(ran) == 1:                                    # o dono escreve ENQUANTO a 1ª tarefa roda
                suggestions.add(self.p, "Trocar a cor do botão principal para verde")
            r.store.update(tid, status="done")
            return True
        t0 = {"key": "t0", "kind": "build", "req": "R-01", "title": "primeira", "goal": "g", "files": ["src/t0.py"],
                              "test_file": "tests/test_t0.py", "contract": "src/t0.py exporta f(x)->x", "spec": ["a", "b", "c"]}
        planner.enqueue(r.store, [t0], origin="teste")
        r.run_task = fake_run_task
        r.run()
        self.assertEqual(len(ran), 2)                            # a tarefa da sugestão rodou na MESMA execução
        self.assertEqual(suggestions.load(self.p)[0]["status"], "na_fila")
        self.assertIn("sugestao_enfileirada", [e["kind"] for e in r.store.tail_events(30)])


class AppSuggestTest(Base):
    def test_app_guarda_na_hora_e_expoe_no_estado_e_na_conversa(self):
        h = appserver.Harness(Path(self.tmp.name))
        res = h.suggest("proj", "Quero um botão de desfazer")
        self.assertTrue(res["ok"]); self.assertFalse(res["rodando"]); self.assertEqual(res["item"]["id"], "S-01")
        self.assertFalse(h.suggest("proj", "  ")["ok"])
        st = h.state("proj")
        self.assertEqual(st["suggestions"][0]["text"], "Quero um botão de desfazer")
        tl = h.timeline("proj")["items"]
        self.assertTrue(any(i["src"] == "idea" and "Sugestão S-01" in i["text"] for i in tl))
        self.assertTrue(any(i["src"] == "event" and i["kind"] == "sugestao_recebida" for i in tl))


if __name__ == "__main__":
    unittest.main()
