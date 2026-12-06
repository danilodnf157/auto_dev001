"""Piloto automático (autodev/workflow/supervisor.py): retoma, reinicia e recarrega sozinho; o disjuntor pede o dono só quando reiniciar não adianta.
Sem processos reais e sem tokens: harness falso e agente falso."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import json
import subprocess
import time
import unittest
from pathlib import Path

from autodev.tests import test_flow
from autodev.tests.test_groqbrain import FlowBase
from autodev.core.project import Project
from autodev.core.store import Store
from autodev.engines import agent, runopts
from autodev.engines.agent import AgentResult
from autodev.knowledge import diagnose
from autodev.workflow import requirements, supervisor
from autodev.workflow.runner import Runner
from autodev.app import common

OLD = 10_000.0


def ctx(**kw):
    base = {"on": True, "paused": False, "running": False, "silent_s": None, "waiting_quota": False, "work_left": True, "stop_kind": "orcamento",
            "failed_auto": 0, "down_s": 9999, "restarts": [], "progress": 5}
    base.update(kw)
    return base


def rs(n, progress=5, why="retomada: crash"):
    return [{"t": OLD + i, "why": why, "progress": progress} for i in range(n)]


class DecideTest(unittest.TestCase):
    def test_trabalhando_normal_nao_mexe(self):
        self.assertEqual(supervisor.decide(ctx(running=True, silent_s=120))["action"], "none")

    def test_travado_sem_atividade_reinicia(self):
        d = supervisor.decide(ctx(running=True, silent_s=supervisor.STALL_S + 60))
        self.assertEqual(d["action"], "restart"); self.assertIn("travado", d["why"])

    def test_esperando_cota_em_silencio_nao_e_travamento(self):
        self.assertEqual(supervisor.decide(ctx(running=True, silent_s=2 * 3600, waiting_quota=True))["action"], "none")     # espera de até 3 h é normal
        self.assertEqual(supervisor.decide(ctx(running=True, silent_s=supervisor.QUOTA_STALL_S + 60, waiting_quota=True))["action"], "restart")

    def test_pausado_ou_desligado_nunca_age(self):
        self.assertEqual(supervisor.decide(ctx(paused=True))["action"], "none")
        self.assertEqual(supervisor.decide(ctx(on=False))["action"], "none")
        self.assertEqual(supervisor.decide(ctx(paused=True, running=True, silent_s=99999))["action"], "none")

    def test_parou_sem_nada_pendente_terminou_de_verdade(self):
        self.assertEqual(supervisor.decide(ctx(work_left=False))["action"], "none")

    def test_parou_com_trabalho_retoma_depois_de_uma_espera_curta(self):
        d = supervisor.decide(ctx(down_s=3))
        self.assertEqual(d["action"], "wait"); self.assertIn("retomo sozinho", d["why"])
        self.assertEqual(supervisor.decide(ctx(down_s=supervisor.BACKOFF[0] + 1))["action"], "start")

    def test_espera_cresce_a_cada_reinicio_sem_progresso(self):
        self.assertEqual(supervisor.decide(ctx(restarts=rs(2), down_s=supervisor.BACKOFF[2] - 5))["action"], "wait")
        self.assertEqual(supervisor.decide(ctx(restarts=rs(2), down_s=supervisor.BACKOFF[2] + 1))["action"], "start")

    def test_progresso_zera_a_contagem(self):
        self.assertEqual(supervisor.futile_count(rs(4, progress=3), progress=5), 0)                 # andou desde então
        self.assertEqual(supervisor.futile_count(rs(3, progress=5), progress=5), 3)
        mixed = rs(2, progress=4) + rs(2, progress=5)
        self.assertEqual(supervisor.futile_count(mixed, progress=5), 2)

    def test_disjuntor_pausa_e_explica_depois_de_varios_reinicios_inuteis(self):
        d = supervisor.decide(ctx(restarts=rs(supervisor.MAX_FUTILE)))
        self.assertEqual(d["action"], "pause"); self.assertIn("sem nenhum avanço", d["why"]); self.assertIn("orcamento", d["why"])

    def test_recarga_de_codigo_e_rapida_e_nao_conta_como_tentativa_inutil(self):
        d = supervisor.decide(ctx(stop_kind="recarga", down_s=supervisor.RELOAD_DELAY + 1, restarts=rs(8, why="reload: recarga")))
        self.assertEqual(d["action"], "start")                                                      # nem o disjuntor nem o backoff seguram uma recarga
        self.assertEqual(supervisor.decide(ctx(stop_kind="recarga", down_s=1))["action"], "wait")

    def test_faltou_etapa_ou_falha_reabrivel_reabre_antes_de_retomar(self):
        self.assertEqual(supervisor.decide(ctx(stop_kind="precisa"))["action"], "resolve_start")
        self.assertEqual(supervisor.decide(ctx(stop_kind="terminou", failed_auto=2))["action"], "resolve_start")
        self.assertEqual(supervisor.decide(ctx(stop_kind="orcamento", failed_auto=2))["action"], "start")


class FakeH:
    """Harness falso: um projeto real, sem processo. Registra o que o piloto pediu."""
    def __init__(self, tmp):
        self.p = Project.init(Path(tmp) / "proj")
        self.running, self.calls = False, []

    def projects(self): return {"proj": self.p.dir}
    def project(self, n): return self.p
    def runner(self, p): return {"running": self.running, "pid": 4242 if self.running else None, "since": time.time(), "cmd": "", "lastExit": None}
    def event(self, name, kind, **f): Store(self.p.state_dir, "proj").event(kind, **f)
    def start(self, name, idea=None, by_pilot=False): self.calls.append(("start", by_pilot)); self.running = True; return {"ok": True}
    def resolve(self, name, by_pilot=False): self.calls.append(("resolve", by_pilot)); self.running = True; return {"ok": True}
    def restart(self, name, by_pilot=False): self.calls.append(("restart", by_pilot)); return {"ok": True}


class TickTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _tf.TemporaryDirectory()
        _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.h = FakeH(self.tmp.name)
        self.store = Store(self.h.p.state_dir, "proj")
        self.store.add(dict(test_flow.TASK))                                                        # há trabalho pendente
        self.sup = supervisor.Supervisor(self.h)

    def tearDown(self):
        self.tmp.cleanup()

    def started_before(self, kind="budget_stop"):
        (self.h.p.state_dir / "app_run.json").write_text(json.dumps({"pid": 1, "started": time.time() - 100}))
        self.store.event("app_start", comando="do")
        self.store.event(kind, reason="tempo limite atingido")

    def test_projeto_que_nunca_foi_iniciado_nao_e_comecado_pelo_piloto(self):
        self.assertEqual(self.sup.tick(), [])
        self.assertEqual(self.h.calls, [])

    def test_bateu_o_teto_o_piloto_retoma_sozinho_e_registra(self):
        self.started_before()
        self.assertEqual(self.sup.tick(now=time.time()), [])                                        # acabou de cair: espera a pausa curta
        self.assertEqual(self.sup.tick(now=time.time() + 30), ["proj:start"])
        self.assertEqual(self.h.calls, [("start", True)])                                           # by_pilot: não zera o disjuntor
        ap = supervisor.load(self.h.p.state_dir)
        self.assertEqual(len(ap["restarts"]), 1); self.assertIn("orcamento", ap["restarts"][0]["why"])
        self.assertTrue(any(e["kind"] == "piloto_retomou" for e in self.store.tail_events(20)))

    def test_o_dono_parou_o_piloto_respeita(self):
        self.started_before()
        supervisor.pause(self.h.p.state_dir, "parado por você")
        self.assertEqual(self.sup.tick(now=time.time() + 9999), [])
        self.assertEqual(self.h.calls, [])

    def test_trabalhador_vivo_e_mudo_e_reiniciado(self):
        self.started_before(); self.h.running = True
        for n in ("live.jsonl", "events.jsonl", "status.json", "runner.log"):
            f = self.h.p.state_dir / n
            if f.exists():
                _os.utime(f, (time.time() - 3 * 3600, time.time() - 3 * 3600))
        self.assertEqual(self.sup.tick(), ["proj:restart"])
        self.assertEqual(self.h.calls, [("restart", True)])

    def test_disjuntor_para_o_ciclo_e_o_texto_diz_o_que_nao_andou(self):
        self.started_before()
        p = supervisor.progress_of(self.store, requirements.load(self.h.p))
        for i in range(supervisor.MAX_FUTILE):
            supervisor.record_restart(self.h.p.state_dir, "retomada: crash", p, now=OLD + i)
        self.assertEqual(self.sup.tick(now=time.time() + 99999), ["proj:pause"])
        info = self.sup.info("proj")
        self.assertTrue(info["paused"]); self.assertIn("sem nenhum avanço", info["reason"])
        self.assertEqual(self.sup.tick(now=time.time() + 99999), [])                               # pausado: não insiste
        supervisor.resume(self.h.p.state_dir)                                                       # o dono mandou retomar: zera
        self.assertEqual(supervisor.load(self.h.p.state_dir)["restarts"], [])

    def test_info_para_a_tela(self):
        self.started_before()
        i = self.sup.info("proj")
        self.assertEqual((i["on"], i["paused"], i["acao"]), (True, False, "wait"))
        self.assertIn("retomo sozinho", i["texto"])


class ReloadTest(FlowBase):
    def test_codigo_novo_recarrega_entre_tarefas_e_nunca_no_meio(self):
        calls = []

        def fake(prompt, cwd, model, timeout=0, on_event=None):
            role = next(r for r in ("TESTER", "BUILDER") if f"Você é o {r}" in prompt)
            calls.append(role)
            f = {"tests/test_calc.py": test_flow.TEST_OK} if role == "TESTER" else {"src/calc.py": test_flow.IMPL_OK}
            return test_flow.writer(f)(Path(cwd))
        agent.run = fake
        r = Runner(self.p, log=lambda *_: None, max_turns=40)
        r.store.add(dict(test_flow.TASK))
        real = supervisor.code_stamp
        try:
            supervisor.code_stamp = lambda: r._code_stamp + 100          # alguém melhorou o harness enquanto o trabalhador rodava
            out = r.run()
        finally:
            supervisor.code_stamp = real
        self.assertTrue(out["reload"]); self.assertEqual((out["done"], calls), ([], []))           # saiu ANTES de pegar a tarefa
        self.assertTrue(any(e["kind"] == "reload_codigo" for e in r.store.tail_events(10)))
        self.assertEqual(r.store.get("T-001")["status"], "pending")                                 # nada ficou pela metade
        r2 = Runner(self.p, log=lambda *_: None, max_turns=40)                                      # o processo novo, com o código novo, segue
        self.assertEqual(r2.run()["done"], ["T-001"])

    def test_sem_mudanca_de_codigo_nao_recarrega(self):
        agent.run = lambda prompt, cwd, model, timeout=0, on_event=None: test_flow.writer(
            {"tests/test_calc.py": test_flow.TEST_OK} if "Você é o TESTER" in prompt else {"src/calc.py": test_flow.IMPL_OK})(Path(cwd))
        r = Runner(self.p, log=lambda *_: None, max_turns=40); r.store.add(dict(test_flow.TASK))
        out = r.run()
        self.assertFalse(out["reload"]); self.assertEqual(out["done"], ["T-001"])


class HarnessTest(unittest.TestCase):
    """O app de verdade (Harness), com o processo do trabalhador substituído por um marcador."""
    def setUp(self):
        from autodev.app import server as appserver
        self.tmp = _tf.TemporaryDirectory()
        _os.environ["AUTODEV_HOME"] = str(Path(self.tmp.name) / "home")
        self.p = Project.init(Path(self.tmp.name) / "proj")
        self.store = Store(self.p.state_dir, "proj"); self.store.add(dict(test_flow.TASK))
        self.h = appserver.Harness(Path(self.tmp.name))
        self.h.project = lambda name: self.p
        self.alive, self.killed = {"v": False}, []
        self.h.runner = lambda p: {"running": self.alive["v"], "pid": 777 if self.alive["v"] else None, "since": time.time()}
        self.srv = appserver
        self._alive, self._kill = common._alive, self.h._kill
        common._alive = lambda pid: bool(self.alive["v"]) and pid == 777
        self.h._kill = lambda pid: (self.killed.append(pid), self.alive.update(v=False))

    def tearDown(self):
        common._alive = self._alive
        self.tmp.cleanup()

    def test_parar_pausa_o_piloto_e_iniciar_religa(self):
        self.alive["v"] = True
        self.assertTrue(self.h.stop("proj")["ok"])
        ap = supervisor.load(self.p.state_dir)
        self.assertEqual((ap["paused"], ap["reason"]), (True, "parado por você"))
        spawned = []

        class FakeProc:
            pid = 31337
            def poll(self): return None
        real = subprocess.Popen
        fake = lambda cmd, *a, **k: (spawned.append(cmd), FakeProc())[1] if "autodev.cli" in " ".join(map(str, cmd)) else real(cmd, *a, **k)
        subprocess.Popen = fake                                                         # NUNCA subir trabalhador de verdade num teste (git etc. seguem reais)
        try:
            self.alive["v"] = False
            self.assertTrue(self.h.start("proj")["ok"])                                          # o dono mandou iniciar
        finally:
            subprocess.Popen = real
        self.assertEqual(len(spawned), 1)
        self.assertFalse(supervisor.load(self.p.state_dir)["paused"])
        supervisor.pause(self.p.state_dir, "parado por você"); self.alive["v"] = False
        subprocess.Popen = fake
        try:
            self.assertTrue(self.h.start("proj", by_pilot=True)["ok"])                          # o piloto retomando NÃO desfaz a pausa do dono
        finally:
            subprocess.Popen = real
        self.assertTrue(supervisor.load(self.p.state_dir)["paused"])

    def test_reiniciar_para_espera_sair_e_inicia_de_novo_sem_pausar_o_piloto(self):
        self.alive["v"] = True
        started = []
        self.h.start = lambda name, idea=None, by_pilot=False: (started.append(by_pilot), {"ok": True, "pid": 9})[1]
        res = self.h.restart("proj")
        self.assertTrue(res["ok"]); self.assertEqual((self.killed, started), ([777], [False]))
        self.assertFalse(supervisor.load(self.p.state_dir)["paused"])
        self.assertTrue(any(e["kind"] == "app_restart" for e in self.store.tail_events(10)))

    def test_estado_do_app_traz_o_piloto(self):
        self.h.product_info = lambda name: {"running": False}
        st = self.h.state("proj")
        self.assertEqual(st["autopilot"]["on"], True); self.assertIn("paused", st["autopilot"])


class StopReasonTest(unittest.TestCase):
    def test_motivos_novos_e_sem_pedir_clique(self):
        ev = lambda *k: [{"kind": "app_start"}] + [{"kind": x} for x in k]
        self.assertEqual(diagnose.stop_reason(ev("reload_codigo"), False)["kind"], "recarga")
        self.assertEqual(diagnose.stop_reason(ev("app_restart"), False)["kind"], "reinicio")
        for k in ("budget_stop", "app_stop", "interrompido"):
            self.assertNotIn("Clique", diagnose.stop_reason(ev(k), False)["texto"])                # o texto não pede ação ao dono
            self.assertNotIn("clique", diagnose.stop_reason(ev(k), False)["texto"])


class OptionsTest(unittest.TestCase):
    def test_piloto_vem_ligado_por_padrao_e_o_interruptor_persiste(self):
        with _tf.TemporaryDirectory() as d:
            old = _os.environ["AUTODEV_HOME"]; _os.environ["AUTODEV_HOME"] = d
            try:
                self.assertTrue(runopts.autopilot())
                runopts.set_autopilot(False); self.assertFalse(runopts.autopilot())
                runopts.set_unlimited(True); self.assertFalse(runopts.autopilot()); self.assertTrue(runopts.unlimited())      # um não apaga o outro
            finally:
                _os.environ["AUTODEV_HOME"] = old


if __name__ == "__main__":
    unittest.main()
