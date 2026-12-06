"""O sistema de feedback (regra imutável) provado de verdade: contrato com servidor real, e widget num Firefox real."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))   # testes nunca tocam ~/.autodev

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from autodev.core.project import Project
from autodev.quality import invariants

ROOT = Path(__file__).resolve().parents[2]
TPL = ROOT / "autodev" / "templates" / "feedback"
FIREFOX = next(iter(sorted(Path.home().glob(".cache/ms-playwright/firefox-*/firefox/firefox"))), None)

SERVER = '''import http from "node:http";
import fs from "node:fs";
import { createFeedback } from "./autodev_feedback.mjs";
const feedback = createFeedback({ dir: new URL("../feedback", import.meta.url).pathname });
http.createServer(async (req, res) => {
  if (await feedback(req, res)) return;
  const f = "public" + (req.url === "/" ? "/index.html" : req.url.split("?")[0].replace(/^\\/public/, ""));
  if (!fs.existsSync(f)) { res.writeHead(404); return res.end("nao"); }
  res.writeHead(200, { "content-type": f.endsWith(".js") ? "text/javascript" : f.endsWith(".css") ? "text/css" : "text/html" }); res.end(fs.readFileSync(f));
}).listen(process.env.PORT || 3000);
'''
PAGE_OK = '<html><body>oi<script src="/autodev-feedback.js" data-autodev-feedback></script></body></html>'
PAGE_SEM = "<html><body>oi sem botao</body></html>"


def make_product(tmp: Path, page: str) -> Project:
    d = tmp / "prod"
    (d / "src").mkdir(parents=True); (d / "public").mkdir()
    (d / "package.json").write_text('{"name":"prod","type":"module"}')
    (d / "src/server.js").write_text(SERVER)
    (d / "public/index.html").write_text(page)
    p = Project.init(d)
    cfg = json.loads((d / "autodev.json").read_text())
    cfg["product"] = {"type": "web", "serve_cmd": "node src/server.js", "port_env": "PORT", "web_dir": "public", "server_file": "src/server.js", "feedback_dir": "feedback"}
    (d / "autodev.json").write_text(json.dumps(cfg))
    p = Project(d)
    for rel, content in invariants.feedback_fixtures(p).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(content)
    return p


class ContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_produto_integrado_passa_o_contrato(self):
        p = make_product(Path(self.tmp.name), PAGE_OK)
        self.assertNotIn("feedback", invariants.violations(p))              # a regra de erros visíveis tem testes próprios (test_probe)
        invariants.install_errors(p)
        invariants.install_ui(p)                                            # a base de interface também é regra imutável (test_uiquality)
        self.assertEqual(invariants.violations(p), {}, invariants.violations(p))

    def test_pagina_sem_botao_viola_a_regra(self):
        p = make_product(Path(self.tmp.name), PAGE_SEM)
        v = invariants.violations(p)
        self.assertIn("feedback", v)
        self.assertIn("data-autodev-feedback", v["feedback"][0])

    def test_contrato_adulterado_e_detectado(self):
        p = make_product(Path(self.tmp.name), PAGE_OK)
        c = p.dir / invariants.feedback_paths(p)["contract"]
        c.write_text(c.read_text() + "\n// afrouxei o teste\n")
        self.assertIn("ALTERADO", invariants.violations(p)["feedback"][0])

    def test_sem_contrato_cria_tarefa_de_prioridade_maxima_uma_unica_vez(self):
        from autodev.core.store import Store
        p = make_product(Path(self.tmp.name), PAGE_OK)
        (p.dir / invariants.feedback_paths(p)["contract"]).unlink()
        s = Store(p.state_dir, p.name)
        invariants.install_errors(p)                                        # isola a regra de feedback
        invariants.install_ui(p)
        a = invariants.ensure(p, s)
        b = invariants.ensure(p, s)
        self.assertEqual(len(a), 1); self.assertEqual(b, [])
        t = s.get(a[0])
        self.assertEqual(t["priority"], 0)
        self.assertIn("autodev-feedback.js", json.dumps(t["fixtures"]))


@unittest.skipUnless(FIREFOX, "Firefox (playwright) não encontrado")
class WidgetFirefoxTest(unittest.TestCase):
    def test_botao_aparece_digita_e_salva_com_estado_no_servidor_real(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "fb").mkdir()
            shutil.copy(TPL / "autodev_feedback.mjs", tmp / "autodev_feedback.mjs")
            shutil.copy(TPL / "autodev-feedback.js", tmp / "autodev-feedback.js")
            (tmp / "package.json").write_text('{"type":"module"}')
            (tmp / "t.html").write_text('''<html><body><h1>teste</h1><img src="/lento"><canvas id="c" width="20" height="20"></canvas>
<script>window.AUTODEV_STATE=()=>({nivel:"caverna",pontos:3});</script>
<script src="/autodev-feedback.js" data-autodev-feedback></script>
<script>setTimeout(()=>{const t=document.getElementById("autodev-feedback-tab");const vis=t&&getComputedStyle(t).position==="fixed";
 t.click();const ta=document.querySelector('[data-fb="texto"]');ta.value="porta nao abre no Firefox";ta.dispatchEvent(new Event("input",{bubbles:true}));
 window.__vis=vis;},300);</script></body></html>''')
            (tmp / "srv.mjs").write_text('''import http from "node:http"; import fs from "node:fs"; import { createFeedback } from "./autodev_feedback.mjs";
const fb = createFeedback({ dir: "./fb" });
http.createServer(async (req,res)=>{ if (await fb(req,res)) return;
  if (req.url==="/lento") { setTimeout(()=>{res.writeHead(200,{"content-type":"image/gif"});res.end(Buffer.from("R0lGODlhAQABAAAAACw=","base64"));},3500); return; }
  const f="."+(req.url==="/t"?"/t.html":req.url); if(!fs.existsSync(f)){res.writeHead(404);return res.end("x");}
  res.writeHead(200,{"content-type":f.endsWith(".js")?"text/javascript":"text/html"});res.end(fs.readFileSync(f)); }).listen(Number(process.env.PORT));''')
            port = 39000 + os.getpid() % 900
            srv = subprocess.Popen(["node", "srv.mjs"], cwd=tmp, env={**os.environ, "PORT": str(port)})
            try:
                import time; time.sleep(1.0)
                prof = tmp / "prof"; prof.mkdir()
                r = subprocess.run([str(FIREFOX), "--headless", "--no-remote", "--profile", str(prof), "--screenshot", str(tmp / "s.png"), f"http://127.0.0.1:{port}/t"],
                                   capture_output=True, text=True, timeout=90)
                files = list((tmp / "fb").glob("fb-*.json"))
                self.assertEqual(len(files), 1, f"o widget não gravou feedback. firefox: {r.stderr[-400:]}")
                item = json.loads(files[0].read_text())
                self.assertEqual(item["text"], "porta nao abre no Firefox")
                self.assertEqual(item["state"], {"nivel": "caverna", "pontos": 3})
                self.assertEqual(item["page"], "/t")
                self.assertTrue(item["screen"]["largura"] > 0)
                self.assertTrue((tmp / "s.png").stat().st_size > 1000)
            finally:
                srv.kill(); srv.wait()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class IngestTest(unittest.TestCase):
    def test_feedback_vira_tarefa_com_fixture_e_depois_fica_resolvido(self):
        from autodev.engines import agent
        from autodev.workflow import feedback
        from autodev.engines.agent import AgentResult
        from autodev.core.store import Store
        tmp = tempfile.TemporaryDirectory()
        try:
            p = make_product(Path(tmp.name), PAGE_OK)
            fdir = feedback.folder(p); fdir.mkdir(exist_ok=True)
            (fdir / "fb-20261124000000-aaaaaa.json").write_text(json.dumps(
                {"id": "fb-20261124000000-aaaaaa", "status": "novo", "text": "a porta não abre com a chave", "expected": "abrir",
                 "page": "/play", "screen": {"largura": 800}, "state": {"pontos": 2, "temChave": True}, "tasks": []}))
            plan = {"tasks": [{"key": "porta", "kind": "build", "title": "Abrir a porta quando o jogador tem a chave",
                               "goal": "corrigir o bug do feedback", "files": ["src/porta.js"], "test_file": "tests/porta.test.js",
                               "contract": "src/porta.js exporta abrir(estado) -> boolean", "spec": ["abrir({temChave:true}) é true", "abrir({temChave:false}) é false", "abrir(null) lança erro"]}]}
            seen = {}
            orig = agent.run
            def fake(prompt, cwd, model, timeout=0, on_event=None):
                seen["prompt"] = prompt
                return AgentResult(True, "```json\n" + json.dumps(plan) + "\n```", 0.1)
            agent.run = fake
            try:
                s = Store(p.state_dir, p.name)
                created = feedback.ingest(p, s, agent, log=lambda *_: None)
            finally:
                agent.run = orig
            self.assertEqual(len(created), 1)
            self.assertIn("a porta não abre com a chave", seen["prompt"])      # o texto do usuário chegou ao planejador
            self.assertIn("temChave", seen["prompt"])                          # junto com o estado anexo
            t = s.get(created[0]["id"])
            self.assertIn("tests/fixtures/fb-20261124000000-aaaaaa.json", t["fixtures"])   # estado vira fixture para reproduzir
            self.assertIn("tests/fixtures/fb-20261124000000-aaaaaa.json", t["reads"])
            item = json.loads((fdir / "fb-20261124000000-aaaaaa.json").read_text())
            self.assertEqual(item["status"], "em-triagem"); self.assertEqual(item["tasks"], [t["id"]])
            self.assertEqual(feedback.pending(p), [])                          # não reingere
            self.assertEqual(feedback.sync_resolved(p, s), [])                 # tarefa ainda pendente
            s.update(t["id"], status="done")
            self.assertEqual(feedback.sync_resolved(p, s, "abc123"), ["fb-20261124000000-aaaaaa"])
            self.assertEqual(json.loads((fdir / "fb-20261124000000-aaaaaa.json").read_text())["status"], "resolvido")
        finally:
            tmp.cleanup()
