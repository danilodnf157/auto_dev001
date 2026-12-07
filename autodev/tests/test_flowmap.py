"""Mapa do fluxo de tokens: por projeto, quanto cada etapa gastou, quanto virou entrega, quanto foi desperdício e por quê (valores escritos à mão)."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import io
import json
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path

from autodev.workflow import flowmap


def _t(ts):
    return time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S"))


def ev(ts, kind, **f):
    return json.dumps({"ts": ts, "t": _t(ts), "kind": kind, **f})


# Dois dias, quatro tarefas: T-1 entregue de primeira, T-2 falhou de vez, T-3 em aberto, T-4 falhou e depois entregou.
EVENTS = "\n".join([
    ev("2026-12-06 10:00:00", "plan_turn", ok=True, tokens=1000, usd=0.01, model="sense:sensenova-6.8-flash", seconds=60),
    ev("2026-12-06 10:05:00", "task_start", task="T-1", title="um"),
    ev("2026-12-06 10:06:00", "agent_turn", task="T-1", phase="tester", model="x", model_real="sense:sensenova-6.8-flash", ok=True, tokens=200, usd=0.0, seconds=10, error=""),
    ev("2026-12-06 10:07:00", "agent_turn", task="T-1", phase="builder", model="x", model_real="deepseek:deepseek-flash", ok=True, tokens=800, usd=0.02, seconds=30, error=""),
    ev("2026-12-06 10:08:00", "task_done", task="T-1", commit="abc"),
    ev("2026-12-06 11:00:00", "task_start", task="T-2", title="dois"),
    ev("2026-12-06 11:01:00", "agent_turn", task="T-2", phase="tester", model="x", model_real="sense:sensenova-6.8-flash", ok=True, tokens=300, usd=0.0, seconds=10, error=""),
    ev("2026-12-06 11:02:00", "agent_turn", task="T-2", phase="builder", model="x", model_real="sense:sensenova-6.8-flash", ok=False, tokens=1500, usd=0.0, seconds=100,
       error="laço detectado: 5x o mesmo comando com a mesma saída (node --test)"),
    ev("2026-12-06 11:03:00", "agent_turn", task="T-2", phase="builder", model="x", model_real="sense:sensenova-6.8-flash", ok=False, tokens=2000, usd=0.0, seconds=900,
       error="sensenova: passou de 80 passos sem concluir"),
    ev("2026-12-06 11:04:00", "task_failed", task="T-2", reason="esgotadas"),
    ev("2026-12-06 11:05:00", "triage_turn", ok=True, tokens=100, usd=0.0, model="claude-sonnet-5-5-medium", seconds=5),
    ev("2026-12-07 09:00:00", "task_start", task="T-3", title="três"),
    ev("2026-12-07 09:01:00", "agent_turn", task="T-3", phase="builder", model="x", model_real="sense:sensenova-6.8-flash", ok=False, tokens=400, usd=0.0, seconds=900, error="timeout de 900s"),
    ev("2026-12-07 09:30:00", "assess_turn", ok=False, tokens=700, usd=0.0, model="sense:sensenova-6.8-flash", seconds=300),
    ev("2026-12-07 10:00:00", "agent_turn", task="T-4", phase="builder", model="x", model_real="sense:sensenova-6.8-flash", ok=False, tokens=50, usd=0.0, seconds=1350, error="timeout de 1350s"),
    ev("2026-12-07 10:01:00", "task_failed", task="T-4", reason="timeout"),
    ev("2026-12-07 10:02:00", "agent_turn", task="T-4", phase="builder", model="x", model_real="sense:sensenova-6.8-flash", ok=True, tokens=150, usd=0.0, seconds=20, error=""),
    ev("2026-12-07 10:03:00", "task_done", task="T-4", commit="def"),
    "linha quebrada que não é json",
])


class FlowMapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sd = Path(self.tmp.name) / "state"
        self.sd.mkdir()
        (self.sd / "events.jsonl").write_text(EVENTS + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_totais_e_custo_por_entrega(self):
        f = flowmap.project_flow(self.sd)
        self.assertEqual(f["tokens"], 7200)
        self.assertEqual(f["turns"], 11)
        self.assertAlmostEqual(f["usd"], 0.03)
        self.assertEqual(f["entregas"], 2)
        self.assertEqual(f["tokens_por_entrega"], 3600)

    def test_destino_dos_tokens(self):
        d = flowmap.project_flow(self.sd)["destino"]
        self.assertEqual(d, {"entregue": 1200, "desperdicio": 3800, "em_aberto": 400, "coordenacao": 1800})
        self.assertEqual(flowmap.project_flow(self.sd)["desperdicio_pct"], 53)

    def test_etapas_em_ordem_do_fluxo(self):
        st = {s["id"]: s for s in flowmap.project_flow(self.sd)["etapas"]}
        self.assertEqual([s["id"] for s in flowmap.project_flow(self.sd)["etapas"]], ["plan", "tester", "builder", "assess", "triage"])
        self.assertEqual((st["builder"]["turns"], st["builder"]["tokens"], st["builder"]["ok"], st["builder"]["ok_pct"]), (6, 4900, 2, 33))
        self.assertEqual((st["tester"]["turns"], st["tester"]["tokens"], st["tester"]["ok_pct"]), (2, 500, 100))
        self.assertEqual((st["assess"]["tokens"], st["assess"]["ok_pct"]), (700, 0))
        self.assertEqual(st["plan"]["rotulo"], "Planejar")
        self.assertEqual(st["builder"]["pct"], 68)              # 4900 de 7200

    def test_causas_do_desperdicio(self):
        c = flowmap.project_flow(self.sd)["causas"]
        self.assertEqual([(x["id"], x["turns"], x["tokens"]) for x in c],
                         [("passos", 1, 2000), ("laco", 1, 1500), ("sem_resultado", 1, 700), ("timeout", 2, 450)])

    def test_modelos(self):
        m = {x["modelo"]: x for x in flowmap.project_flow(self.sd)["modelos"]}
        self.assertEqual((m["deepseek:deepseek-flash"]["turns"], m["deepseek:deepseek-flash"]["tokens"], m["deepseek:deepseek-flash"]["ok_pct"]), (1, 800, 100))
        self.assertEqual(m["sense:sensenova-6.8-flash"]["tokens"], 6300)

    def test_dias(self):
        d = {x["dia"]: x for x in flowmap.project_flow(self.sd)["dias"]}
        self.assertEqual((d["2026-12-06"]["tokens"], d["2026-12-06"]["entregas"]), (5900, 1))
        self.assertEqual((d["2026-12-07"]["tokens"], d["2026-12-07"]["entregas"]), (1300, 1))

    def test_janela_conta_so_o_periodo_mas_o_destino_olha_a_historia(self):
        f = flowmap.project_flow(self.sd, since=_t("2026-12-07 00:00:00"))
        self.assertEqual(f["tokens"], 1300)
        self.assertEqual(f["entregas"], 1)
        self.assertEqual(f["destino"], {"entregue": 200, "desperdicio": 0, "em_aberto": 400, "coordenacao": 700})

    def test_alerta_em_portugues_claro(self):
        a = flowmap.project_flow(self.sd)["alertas"]
        self.assertIn("53%", a[0])
        self.assertTrue(any("limite de passos" in x for x in a))

    def test_numeros_escritos_como_na_tela(self):
        self.assertEqual([flowmap._fmt(n) for n in (115_812_345, 72_500_000, 8_630_000, 124_000, 1_110_000_000, 999, None)],
                         ["116M", "72,5M", "8,63M", "124k", "1,11B", "999", "—"])

    def test_projeto_sem_eventos(self):
        vazio = Path(self.tmp.name) / "vazio"; vazio.mkdir()
        f = flowmap.project_flow(vazio)
        self.assertEqual((f["tokens"], f["entregas"], f["tokens_por_entrega"], f["etapas"], f["alertas"]), (0, 0, None, [], []))

    def test_visao_de_todos_os_projetos(self):
        outro = Path(self.tmp.name) / "outro"; outro.mkdir()
        (outro / "events.jsonl").write_text(ev("2026-12-07 09:00:00", "plan_turn", ok=True, tokens=99, usd=0.5, model="m", seconds=1) + "\n")
        o = flowmap.overview({"a": self.sd, "b": outro})
        self.assertEqual([p["nome"] for p in o["projetos"]], ["a", "b"])        # quem gastou mais primeiro
        self.assertEqual((o["total"]["tokens"], o["total"]["entregas"]), (7299, 2))
        self.assertAlmostEqual(o["total"]["usd"], 0.53)

    def test_comando_flow(self):
        out = io.StringIO()
        with redirect_stdout(out):
            flowmap.print_overview(flowmap.overview({"a": self.sd}))
        txt = out.getvalue()
        self.assertIn("Construir", txt)
        self.assertIn("53%", txt)

    def test_endpoint_do_app(self):
        from autodev.app import server as appserver
        from autodev.core.project import Project
        root = Path(self.tmp.name) / "root"; (root / "projetos").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        p = Project.init(root / "projetos" / "x"); p.state_dir.mkdir(parents=True, exist_ok=True)
        (p.state_dir / "events.jsonl").write_text(EVENTS + "\n")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(appserver.Harness(root))); srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            o = json.load(urllib.request.urlopen(base + "/api/flow"))
            x = [pp for pp in o["projetos"] if pp["nome"] == "x"][0]
            self.assertEqual((x["tokens"], x["entregas"]), (7200, 2))
            o = json.load(urllib.request.urlopen(base + "/api/flow?dias=1&agora=" + str(_t("2026-12-07 23:00:00"))))
            x = [pp for pp in o["projetos"] if pp["nome"] == "x"][0]
            self.assertEqual(x["tokens"], 1300)
        finally:
            srv.shutdown(); srv.server_close()


class FlowScreenTest(unittest.TestCase):
    """A tela "Fluxo de tokens" existe, está no menu, lê /api/flow e mostra cada parte do mapa."""
    def test_tela_ligada_no_menu_e_na_api(self):
        from autodev.tests import uisrc
        html, js = uisrc.html(), uisrc.js()
        self.assertIn('id="navFlow"', html)
        self.assertIn('id="viewFlow"', html)
        self.assertIn('<script src="/ui/js/flow.js"></script>', html)
        self.assertIn('"/api/flow', js)
        for part in ("Etapas do fluxo", "Para onde foram os tokens", "Por que desperdiçou", "Custo por entrega, dia a dia"):
            self.assertIn(part, js)


if __name__ == "__main__":
    unittest.main()
