"""Node velho no PATH (app aberto pelo ícone) é trocado pelo Node do nvm (autodev/core/toolchain.py). Executáveis falsos."""
import os
import tempfile
import unittest
from pathlib import Path

from autodev.core import toolchain


def fake_node(d: Path, version: str) -> str:
    d.mkdir(parents=True, exist_ok=True)
    f = d / "node"; f.write_text(f"#!/bin/sh\necho {version}\n"); f.chmod(0o755)
    return str(d)


class NodeTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(); self.t = Path(self._t.name)
        self.old = fake_node(self.t / "sys", "v12.22.9")
        self.env = {"PATH": self.old, "NVM_DIR": str(self.t / "nvm")}

    def tearDown(self):
        self._t.cleanup()

    def test_node_velho_da_lugar_ao_mais_novo_do_nvm(self):
        fake_node(self.t / "nvm/versions/node/v9.0.0/bin", "v9.0.0")
        new = fake_node(self.t / "nvm/versions/node/v20.19.5/bin", "v20.19.5")
        self.assertEqual(toolchain.ensure_node(self.env), new)
        self.assertEqual(self.env["PATH"], new + os.pathsep + self.old)
        self.assertIsNone(toolchain.ensure_node(self.env))                       # já está bom: não repete

    def test_o_padrao_escolhido_no_nvm_vale_mais_que_o_mais_novo(self):       # caso real: padrão 20, e no 24 cinco testes do produto quebravam
        padrao = fake_node(self.t / "nvm/versions/node/v20.19.5/bin", "v20.19.5")
        fake_node(self.t / "nvm/versions/node/v24.22.2/bin", "v24.22.2")
        (self.t / "nvm/alias").mkdir(); (self.t / "nvm/alias/default").write_text("20\n")
        self.assertEqual(toolchain.ensure_node(self.env), padrao)

    def test_padrao_do_nvm_velho_ou_desconhecido_cai_no_mais_novo(self):
        novo = fake_node(self.t / "nvm/versions/node/v20.19.5/bin", "v20.19.5")
        fake_node(self.t / "nvm/versions/node/v16.0.0/bin", "v16.0.0")
        (self.t / "nvm/alias").mkdir()
        for alias in ("16", "lts/*", "2"):                                        # "2" não pode casar com o 20
            (self.t / "nvm/alias/default").write_text(alias)
            self.env["PATH"] = self.old
            self.assertEqual(toolchain.ensure_node(self.env), novo, alias)

    def test_sem_nvm_ou_so_com_versao_velha_nao_mexe(self):
        self.assertIsNone(toolchain.ensure_node(self.env))
        fake_node(self.t / "nvm/versions/node/v16.0.0/bin", "v16.0.0")
        self.assertIsNone(toolchain.ensure_node(self.env))
        self.assertEqual(self.env["PATH"], self.old)


if __name__ == "__main__":
    unittest.main()
