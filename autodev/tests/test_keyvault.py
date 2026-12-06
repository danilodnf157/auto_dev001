"""Ver, copiar e baixar TODAS as chaves que o dono colou (Claude, DeepSeek, SenseNova, Groq).
O dono não conseguia ler nem levar as chaves para outra máquina. Só localhost, só com a intenção declarada, nunca em log."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from autodev.tests.test_sensenova import G1, K1 as SENSE_KEY
from autodev.engines import keyvault
from autodev.engines.claude import claude_agent
from autodev.engines.deepseek import deepseekkeys
from autodev.engines.groq import groqkeys
from autodev.engines.sense import sensekeys
from autodev.app import server as appserver
from autodev.tests import uisrc

DEEP = "sk-" + "0123456789abcdef" * 2
CLAUDE = "sk-ant-api03-" + "AbCdEfGhIjKlMnOpQrSt" * 2
HDR = {"x-autodev-intent": "export-keys", "content-type": "application/json"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("AUTODEV_HOME"); os.environ["AUTODEV_HOME"] = self.tmp.name
        claude_agent.set_auth(key=CLAUDE)
        groqkeys.add_keys(G1); sensekeys.add_keys(SENSE_KEY); deepseekkeys.add_keys(DEEP)

    def tearDown(self):
        if self.old is None: os.environ.pop("AUTODEV_HOME", None)
        else: os.environ["AUTODEV_HOME"] = self.old
        self.tmp.cleanup()


class Cofre(Base):
    def test_coleta_as_quatro_origens_com_a_chave_inteira(self):
        itens = keyvault.collect()
        self.assertEqual([(i["provider"], i["key"]) for i in itens],
                         [("claude", CLAUDE), ("deepseek", DEEP), ("sense", SENSE_KEY), ("groq", G1)])
        self.assertEqual([i["nome"] for i in itens], ["Claude", "DeepSeek", "SenseNova", "Groq"])

    def test_texto_tem_todas_as_chaves_agrupadas_e_o_aviso(self):
        t = keyvault.export_text(now=1767571200)                 # 2026-01-05 00:00 UTC
        for k in (CLAUDE, DEEP, SENSE_KEY, G1):
            self.assertIn(k, t)
        self.assertIn("[DeepSeek]", t); self.assertIn("[Groq]", t)
        self.assertIn("ATENÇÃO", t); self.assertIn("2026-01-05", t)

    def test_json_e_valido_e_completo(self):
        d = json.loads(keyvault.export_json(now=1767571200))
        self.assertEqual(d["exportado_em"], "2026-01-05 00:00 UTC")
        self.assertEqual(sorted(c["key"] for c in d["chaves"]), sorted([CLAUDE, DEEP, SENSE_KEY, G1]))
        self.assertEqual({c["provider"] for c in d["chaves"]}, {"claude", "deepseek", "sense", "groq"})

    def test_o_arquivo_baixado_volta_inteiro_pela_caixa_de_adicionar(self):
        """Leva o .txt para outra máquina: colar o arquivo todo na caixa 'Adicionar chaves' restaura tudo."""
        texto = keyvault.export_text()
        os.environ["AUTODEV_HOME"] = tempfile.mkdtemp()
        anth, resto = claude_agent.take_keys(texto)
        self.assertEqual(anth, [CLAUDE])
        self.assertEqual(groqkeys.add_keys(resto)["added"], 1)
        self.assertEqual(sensekeys.add_keys(resto)["added"], 1)
        self.assertEqual(deepseekkeys.add_keys(resto)["added"], 1)

    def test_sem_nenhuma_chave_nao_quebra(self):
        os.environ["AUTODEV_HOME"] = tempfile.mkdtemp()
        self.assertEqual(keyvault.collect(), [])
        self.assertEqual(json.loads(keyvault.export_json())["chaves"], [])

    def test_a_visao_normal_continua_mascarada(self):
        """Nada mudou para quem só olha a tela: a chave inteira só sai pelo pedido explícito."""
        h = appserver.Harness(Path(self.tmp.name))
        s = json.dumps(h.groq_api("GET", "/api/groq", {}))
        for k in (CLAUDE, DEEP, SENSE_KEY, G1):
            self.assertNotIn(k, s)

    def test_pedido_exige_intencao_e_host_local(self):
        self.assertTrue(keyvault.request_ok("127.0.0.1:47831", "export-keys", 47831))
        self.assertTrue(keyvault.request_ok("localhost:47831", "export-keys", 47831))
        self.assertFalse(keyvault.request_ok("127.0.0.1:47831", "", 47831))
        self.assertFalse(keyvault.request_ok("127.0.0.1:47831", "outra", 47831))
        self.assertFalse(keyvault.request_ok("evil.example.com:47831", "export-keys", 47831))   # DNS rebinding
        self.assertFalse(keyvault.request_ok("127.0.0.1:9999", "export-keys", 47831))


class Rota(Base):
    def setUp(self):
        super().setUp()
        self.h = appserver.Harness(Path(self.tmp.name))
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), appserver.make_handler(self.h)); self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); super().tearDown()

    def post(self, headers, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers)
        if host: h["Host"] = host
        c.request("POST", "/api/keys/export", body=b"{}", headers=h)
        r = c.getresponse(); body = r.read(); c.close()
        return r.status, r.getheader("cache-control"), json.loads(body)

    def test_com_intencao_devolve_tudo_sem_cache(self):
        st, cache, d = self.post(HDR)
        self.assertEqual(st, 200); self.assertEqual(cache, "no-store")
        self.assertEqual(d["count"], 4)
        self.assertEqual(sorted(c["key"] for c in d["chaves"]), sorted([CLAUDE, DEEP, SENSE_KEY, G1]))
        self.assertIn(G1, d["texto"]); self.assertIn(G1, d["json"])
        self.assertRegex(d["arquivo"], r"^autodev-chaves-\d{8}$")

    def test_sem_intencao_ou_com_host_estranho_e_recusado_e_nada_vaza(self):
        for headers, host in (({"content-type": "application/json"}, None), (HDR, f"atacante.com:{self.port}")):
            st, _, d = self.post(headers, host)
            self.assertEqual(st, 403)
            for k in (CLAUDE, DEEP, SENSE_KEY, G1):
                self.assertNotIn(k, json.dumps(d))

    def test_tela_tem_os_botoes(self):
        ui = uisrc.source()
        for txt in ("Baixar todas as chaves", "Copiar todas", "Mostrar", "/api/keys/export", "export-keys"):
            self.assertIn(txt, ui)


if __name__ == "__main__":
    unittest.main()
