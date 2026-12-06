"""Matriz de requisitos (quem decide 'pronto' é o código), planner com requisitos, avaliação que nunca termina em silêncio
(cota esgotada) e estado exposto ao app. Tudo com `agent.run` falso: nenhum token gasto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))   # testes nunca tocam ~/.autodev

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from autodev.core.project import Project
from autodev.engines import agent
from autodev.engines.agent import AgentResult
from autodev.workflow import planner, requirements
from autodev.workflow.runner import Runner
from autodev.app import server as appserver


def reqs_json(n=10, core=3):
    return {"requirements": [{"id": f"R-{i:02d}", "titulo": f"Capacidade {i}", "cenario": f"Abrir a tela {i}, clicar no botão {i} e ver o resultado {i}",
                              "prioridade": "core" if i <= core else "extra"} for i in range(1, n + 1)]}


def task(key, req="R-01"):
    return {"key": key, "kind": "build", "req": req, "title": f"fazer {key}", "goal": "g", "files": [f"src/{key}.py"],
            "test_file": f"tests/test_{key}.py", "contract": f"src/{key}.py exporta f(x)->x", "spec": ["f(1)=1", "f(2)=2", "f(0)=0"]}


def fenced(d):
    return f"```json\n{json.dumps(d)}\n```"


class Router:
    """Agente falso: responde por papel (reconhecido no prompt) com a fila de respostas daquele papel."""
    def __init__(self, **by_role):
        self.by_role, self.prompts = {k: list(v) for k, v in by_role.items()}, []

    def __call__(self, prompt, cwd, model, timeout=0, on_event=None):
        role = next(r for r in ("EXTRATOR DE REQUISITOS", "PLANEJADOR", "AVALIADOR", "TRIAGISTA", "ANALISTA") if f"Você é o {r}" in prompt)
        self.prompts.append((role, prompt))
        q = self.by_role[role]
        out = q.pop(0) if len(q) > 1 else q[0]
        return out if isinstance(out, AgentResult) else AgentResult(True, out, 0.1, 5)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "proj"
        self.p = Project.init(self.dir)
        (self.dir / "src").mkdir(exist_ok=True); (self.dir / "src" / "__init__.py").write_text("")
        subprocess.run(["git", "-C", str(self.dir), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.dir), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"], check=True)
        self.p = Project(self.dir)
        self.orig = agent.run

    def tearDown(self):
        agent.run = self.orig
        self.tmp.cleanup()

    def runner(self, **roles):
        agent.run = Router(**roles)
        return Runner(self.p, log=lambda *_: None, max_turns=30)

    def seed_matrix(self, idea="Faça o produto X", n=10, core=3):
        d = reqs_json(n, core)
        items = [{**r, "status": "nao_verificado", "evidencia": "", "verificado": None} for r in d["requirements"]]
        requirements.save(self.p, {"goal_hash": requirements.goal_hash(idea), "created": "x", "items": items})
        (self.p.state_dir).mkdir(parents=True, exist_ok=True)
        (self.p.state_dir / "goal.txt").write_text(idea)


class MatrixTest(Base):
    def test_validacao_recusa_matriz_ruim(self):
        self.assertTrue(requirements.validate({"requirements": reqs_json(3)["requirements"]}))                 # poucos itens
        bad = reqs_json(10)["requirements"]; bad[0]["cenario"] = "curto"; bad[1]["prioridade"] = "talvez"
        errs = requirements.validate({"requirements": bad})
        self.assertTrue(any("cenario" in e for e in errs) and any("prioridade" in e for e in errs), errs)
        sem_core = reqs_json(10, core=0)
        self.assertTrue(any("core" in e for e in requirements.validate(sem_core)))
        dup = reqs_json(10)["requirements"]; dup[1]["id"] = "R-01"
        self.assertTrue(any("duplicados" in e for e in requirements.validate({"requirements": dup})))
        self.assertEqual(requirements.validate(reqs_json(10)), [])

    def test_extracao_tenta_de_novo_e_grava_so_o_valido(self):
        r = self.runner(**{"EXTRATOR DE REQUISITOS": [fenced(reqs_json(4)), fenced(reqs_json(12, core=4))]})
        ok, err = requirements.ensure(self.p, r.store, agent, "Faça o produto X", planner._ask)
        self.assertTrue(ok, err)
        data = requirements.load(self.p)
        self.assertEqual(len(data["items"]), 12)
        self.assertTrue(all(i["status"] == "nao_verificado" for i in data["items"]))
        self.assertEqual(requirements.coverage(data)["core_total"], 4)
        self.assertIn("SUA RESPOSTA ANTERIOR FOI REJEITADA", agent.run.prompts[1][1])      # o validador explicou o erro ao modelo

    def test_so_reextrai_quando_o_pedido_muda_e_preserva_status(self):
        r = self.runner(**{"EXTRATOR DE REQUISITOS": [fenced(reqs_json(10))]})
        requirements.ensure(self.p, r.store, agent, "pedido A", planner._ask)
        d = requirements.load(self.p); d["items"][0].update(status="atendido", evidencia="abri e vi funcionando"); requirements.save(self.p, d)
        requirements.ensure(self.p, r.store, agent, "pedido A", planner._ask)
        self.assertEqual(len(agent.run.prompts), 1)                                          # mesmo pedido: não gasta turno
        requirements.ensure(self.p, r.store, agent, "pedido A + coisa nova", planner._ask)
        self.assertEqual(len(agent.run.prompts), 2)
        self.assertEqual(requirements.load(self.p)["items"][0]["status"], "atendido")      # mesmo título: mantém o veredito

    def test_falha_do_agente_nao_grava_nada(self):
        r = self.runner(**{"EXTRATOR DE REQUISITOS": [AgentResult(False, "", 0.1, error="status=ERROR Individual quota reached")]})
        ok, err = requirements.ensure(self.p, r.store, agent, "x", planner._ask)
        self.assertFalse(ok); self.assertIn("quota", err)
        self.assertIsNone(requirements.load(self.p))


class CoverageTest(Base):
    def items(self):
        self.seed_matrix(); return requirements.load(self.p)

    def v(self, status, ids, ev="abri a tela e usei: funcionou"):
        return [{"id": i, "status": status, "evidencia": ev} for i in ids]

    def test_done_so_com_todos_os_core_atendidos_com_evidencia(self):
        d = self.items()
        done, cov, _ = requirements.decide(d, self.v("atendido", ["R-01", "R-02"]))
        self.assertFalse(done); self.assertEqual((cov["core_atendidos"], cov["core_total"]), (2, 3))
        done, cov, _ = requirements.decide(d, self.v("atendido", ["R-01", "R-02", "R-03"]))
        self.assertTrue(done); self.assertEqual(cov["atendidos"], 3)                              # extras pendentes não impedem

    def test_atendido_sem_evidencia_vira_parcial(self):
        d = self.items()
        done, cov, new = requirements.decide(d, self.v("atendido", ["R-01", "R-02", "R-03"], ev=""))
        self.assertFalse(done); self.assertEqual(cov["atendidos"], 0)
        self.assertEqual({i["status"] for i in new["items"] if i["id"] in ("R-01", "R-02", "R-03")}, {"parcial"})

    def test_achado_grave_rebaixa_requisitos_afetados_e_veta_done(self):
        d = self.items()
        todos = self.v("atendido", ["R-01", "R-02", "R-03"])
        for kind in requirements.BLOQUEIA_DONE:
            done, _, new = requirements.decide(d, todos, [{"severity": "grave", "kind": kind, "page": "/", "msg": "x"}])
            self.assertFalse(done, kind)
            self.assertTrue(all(i["status"] == "parcial" for i in new["items"] if i["id"] in ("R-01", "R-02", "R-03")), kind)
        # achado numa página que nenhum requisito cita: não rebaixa ninguém, mas ainda veta o 'pronto'
        done, cov, _ = requirements.decide(d, todos, [{"severity": "grave", "kind": "erro_js", "page": "/zzz", "msg": "x"}])
        self.assertFalse(done); self.assertEqual(cov["core_atendidos"], 3)
        # aviso não veta
        done, _, _ = requirements.decide(d, todos, [{"severity": "aviso", "kind": "botoes_mortos", "page": "/", "msg": "x"}])
        self.assertTrue(done)

    def test_pendentes_vem_com_core_primeiro(self):
        d = self.items(); d["items"][0]["status"] = "atendido"; d["items"][0]["evidencia"] = "evidência suficiente"
        p = requirements.pending(d)
        self.assertEqual(p[0]["id"], "R-02"); self.assertNotIn("R-01", [i["id"] for i in p])
        self.assertEqual([i["prioridade"] for i in p][:2], ["core", "core"])


class PlannerTest(Base):
    def test_planner_recebe_pendentes_e_exige_req(self):
        self.seed_matrix()
        d = requirements.load(self.p); d["items"][0].update(status="atendido", evidencia="já funciona e vi na tela"); requirements.save(self.p, d)
        r = self.runner(PLANEJADOR=[fenced({"tasks": [task("a", req="R-99")]}), fenced({"tasks": [task("a", req="R-02")]})])
        created, errs = planner.plan(self.p, r.store, agent, "Faça o produto X", 8)
        self.assertEqual(errs, [])
        first = agent.run.prompts[0][1]
        self.assertIn("REQUISITOS AINDA NÃO ATENDIDOS", first)
        self.assertIn("R-02", first); self.assertNotIn("- R-01 [core]", first)                    # o atendido não entra na pauta
        self.assertIn("corrida de módulos", first.lower())                                      # política injetada
        self.assertEqual(created[0]["req"], "R-02")
        self.assertIn("rejeitada", agent.run.prompts[1][1].lower())                              # 1ª resposta citava R-99 (inexistente)

    def test_tarefa_sem_req_e_recusada_quando_ha_matriz(self):
        errs = planner.validate_batch([{**task("a"), "req": ""}], ["tests"], [], ["R-01", "R-02"])
        self.assertTrue(any("req" in e for e in errs), errs)
        self.assertEqual(planner.validate_batch([task("a")], ["tests"], [], ["R-01"]), [])
        self.assertEqual(planner.validate_batch([{**task("a"), "req": ""}], ["tests"], []), [])   # sem matriz: comportamento antigo


class AssessAndGoalTest(Base):
    def verdicts(self, status, ids, ev="abri e usei: funcionou"):
        return [{"id": f"R-{i:02d}", "status": status if i in ids else "falhou", "evidencia": ev if i in ids else ""} for i in range(1, 11)]

    def test_done_e_decidido_pelo_codigo_nao_pelo_modelo(self):
        self.seed_matrix()
        # o modelo 'acha' que está pronto, mas só 2 dos 3 core estão atendidos: tem de pedir gaps
        r = self.runner(AVALIADOR=[fenced({"done": True, "summary": "tudo ótimo", "requirements": self.verdicts("atendido", [1, 2]), "gaps": []}),
                                   fenced({"summary": "falta R-03", "requirements": self.verdicts("atendido", [1, 2]), "gaps": [task("g", "R-03")]})])
        v, errs = planner.assess(self.p, r.store, agent, "Faça o produto X", "evidência")
        self.assertEqual(errs, []); self.assertFalse(v["done"])
        self.assertIn("devolva gaps", agent.run.prompts[1][1])                                    # a 1ª resposta foi recusada por falta de gaps
        self.assertEqual([t["req"] for t in r.store.tasks()], ["R-03"])
        self.assertEqual(requirements.coverage(requirements.load(self.p))["core_atendidos"], 2)

    def test_pronto_quando_todos_core_atendidos(self):
        self.seed_matrix()
        r = self.runner(AVALIADOR=[fenced({"summary": "ok", "requirements": self.verdicts("atendido", [1, 2, 3])})])
        v, errs = planner.assess(self.p, r.store, agent, "x", "ev")
        self.assertEqual(errs, []); self.assertTrue(v["done"]); self.assertEqual(v["coverage"]["core_atendidos"], 3)
        self.assertEqual(r.store.tasks(), [])

    def test_sonda_com_achado_grave_veta_pronto_mesmo_com_tudo_atendido(self):
        self.seed_matrix()
        f = [{"severity": "grave", "kind": "painel_falso", "page": "/", "msg": "a home é painel do AutoDev"}]
        r = self.runner(AVALIADOR=[fenced({"summary": "ok", "requirements": self.verdicts("atendido", [1, 2, 3]), "gaps": [task("fix", "R-01")]})])
        v, errs = planner.assess(self.p, r.store, agent, "x", "ev", findings=f)
        self.assertEqual(errs, []); self.assertFalse(v["done"]); self.assertEqual(v["coverage"]["core_atendidos"], 0)
        self.assertIn("painel_falso", v["blockers"][0])
        self.assertIn("NÃO pode ser 'atendido'", agent.run.prompts[0][1])

    def test_avaliacao_com_cota_esgotada_nunca_termina_em_silencio(self):
        self.seed_matrix()
        quota = AgentResult(False, "", 0.2, error="status=ERROR Individual quota reached. Resets in 4m10s")
        r = self.runner(AVALIADOR=[quota])
        res = r.goal(None, replan=False)
        self.assertFalse(res["done"])
        self.assertTrue(res["summary"].startswith("NÃO AVALIADO"), res["summary"])
        self.assertIn("quota", res["summary"])
        self.assertEqual(res["needs"], "nao_avaliado")
        needs = json.loads((self.p.state_dir / "needs.json").read_text())
        self.assertEqual(needs["kind"], "nao_avaliado"); self.assertIn("quota", needs["reason"])
        kinds = [e["kind"] for e in r.store.tail_events(200)]
        self.assertIn("assess_falhou", kinds); self.assertNotIn("assessed", kinds)
        # o app mostra isso como 'Preciso de você' e o cartão final não diz 'pronto'
        h = appserver.Harness(Path(self.tmp.name))
        h.project = lambda name: self.p
        h.runner = lambda p: {"running": False}
        h.product_info = lambda name: {"running": False}
        s = h.state("proj")
        self.assertEqual(s["needs"]["kind"], "nao_avaliado")
        self.assertEqual(s["coverage"]["atendidos"], 0); self.assertEqual(len(s["requirements"]), 10)
        # 'Tentar de novo' = reexecutar só a avaliação (sem replanejar): a próxima rodada com cota volta limpa
        agent.run = Router(AVALIADOR=[fenced({"summary": "ok", "requirements": self.verdicts("atendido", [1, 2, 3])})])
        res2 = Runner(self.p, log=lambda *_: None, max_turns=30).goal(None, replan=False)
        self.assertTrue(res2["done"]); self.assertFalse((self.p.state_dir / "needs.json").exists())
        self.assertEqual([r_ for r_, _ in agent.run.prompts], ["AVALIADOR"])                       # não replanejou nem refez tarefas

    def test_sem_avanco_em_duas_rodadas_pede_ajuda_em_vez_de_girar(self):
        self.seed_matrix()
        stuck = fenced({"summary": "ainda falta", "requirements": self.verdicts("atendido", [1]), "gaps": [task("g1", "R-02")]})
        r = self.runner(AVALIADOR=[stuck], PLANEJADOR=[fenced({"tasks": [task("p1", "R-03")]})])     # R-03 (core) fica sem tarefa: o código manda planejar
        # as tarefas de gap nunca são executadas aqui (sem TESTER/BUILDER falsos): marcamos como feitas para o laço seguir
        orig_run = r.run
        def fake_run(*a, **k):
            for t in r.store.tasks():
                if t["status"] == "pending":
                    r.store.update(t["id"], status="done")
            return {"done": [], "failed": [], "blocked": [], "turns": 0}
        r.run = fake_run
        res = r.goal(None, rounds=6, replan=False)
        self.assertFalse(res["done"]); self.assertEqual(res["needs"], "sem_avanco")
        self.assertTrue(res["summary"].startswith("SEM AVANÇO"))
        self.assertLessEqual(res["rounds"], 4)
        self.assertEqual(json.loads((self.p.state_dir / "needs.json").read_text())["kind"], "sem_avanco")
        self.assertEqual([x for x, _ in agent.run.prompts].count("PLANEJADOR"), 1)               # requisito órfão planejado uma vez só, sem girar

    def test_pedido_novo_soma_ao_mandato_em_vez_de_apagar(self):
        self.seed_matrix("Mandato original")
        r = self.runner(AVALIADOR=[AgentResult(False, "", 0.1, error="x")], **{"EXTRATOR DE REQUISITOS": [fenced(reqs_json(10))]})
        r.goal("Adicione tema escuro", replan=False)
        g = (self.p.state_dir / "goal.txt").read_text()
        self.assertIn("Mandato original", g); self.assertIn("Adicione tema escuro", g)


class StoreCotaTest(Base):
    def test_evento_de_cota_marca_active_e_limpa_quando_o_agente_volta(self):
        from autodev.core.store import Store
        s = Store(self.p.state_dir, self.p.name)
        s.set_active(task="T-001", phase="builder")
        s.live({"tipo": "cota", "resumo": "Cota do Claude esgotada — usando Gemini"})
        st = json.loads(s.status_file.read_text())["active"]
        self.assertIn("Gemini", st["cota"]["msg"])
        s.live({"tipo": "ferramenta", "ferramenta": "x", "resumo": "y", "estado": "rodando"})
        self.assertNotIn("cota", json.loads(s.status_file.read_text())["active"])


if __name__ == "__main__":
    unittest.main()
