"""Ponteiros dos caminhos antigos: o processo que ainda importa `autodev.runner` recebe o módulo novo (o MESMO objeto), e nada disso vai para o repositório."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from autodev.delivery import legacy, release

PKG = Path(__file__).resolve().parents[1]


class Ponteiros(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(PKG, cls.tmp / "autodev", ignore=shutil.ignore_patterns("__pycache__", "tests"))
        cls.written = legacy.write_shims(cls.tmp / "autodev")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def py(self, code):
        env = {**os.environ, "PYTHONPATH": str(self.tmp), "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run([sys.executable, "-c", code], cwd=str(self.tmp), env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return r.stdout.strip()

    def test_todo_modulo_antigo_tem_ponteiro_para_um_modulo_que_existe(self):
        for old, new in legacy.LEGACY.items():
            self.assertTrue((PKG.joinpath(*new.split(".")[1:]).with_suffix(".py")).exists(), f"{old} -> {new} não existe")
            self.assertTrue(legacy.is_shim(self.tmp / "autodev" / f"{old}.py"))
        self.assertEqual(len(self.written), len(legacy.LEGACY))

    def test_o_caminho_antigo_devolve_o_mesmo_objeto_do_novo(self):
        out = self.py("import autodev.agent as a, autodev.engines.agent as b, autodev.runner as r, autodev.workflow.runner as r2\n"
                      "print(a is b, r is r2)")
        self.assertEqual(out, "True True")

    def test_import_from_do_estilo_antigo_funciona(self):
        out = self.py("from autodev import planner, project\nfrom autodev.store import Store\nprint(planner.__name__, project.__name__, Store.__name__)")
        self.assertEqual(out, "autodev.workflow.planner autodev.core.project Store")

    def test_funcao_que_mudou_de_modulo_ainda_e_achada_pelo_nome_antigo(self):
        out = self.py("from autodev import groqkeys, memory, claude_agent\n"
                      "print(callable(groqkeys.adjust_chain), callable(groqkeys.view), callable(memory.handoff), callable(claude_agent.test_connection))")
        self.assertEqual(out, "True True True True")

    def test_o_estado_e_o_mesmo_nos_dois_nomes(self):
        out = self.py("import autodev.agent as a, autodev.engines.base as b\na.kill_all.__module__\nprint(a._STOP is b._STOP)")
        self.assertEqual(out, "True")

    def test_remover_apaga_so_os_ponteiros(self):
        d = Path(tempfile.mkdtemp()) / "autodev"
        try:
            shutil.copytree(self.tmp / "autodev", d)
            (d / "meu_modulo.py").write_text("x = 1\n")
            gone = legacy.remove_shims(d)
            self.assertEqual(len(gone), len(legacy.LEGACY))
            self.assertTrue((d / "meu_modulo.py").exists())
            self.assertTrue((d / "cli.py").exists())
            self.assertFalse((d / "agent.py").exists())
        finally:
            shutil.rmtree(d.parent, ignore_errors=True)

    @unittest.skipUnless((PKG.parent / "COMANDOS.txt").exists(), "monta o pacote a partir da raiz do workspace (no repositório publicado esses arquivos ficam em docs/)")
    def test_o_repositorio_montado_nao_leva_ponteiros(self):
        out = Path(tempfile.mkdtemp()) / "out"
        try:
            src = self.tmp / "src"; shutil.copytree(self.tmp / "autodev", src / "autodev")
            shutil.copytree(PKG / "templates", src / "autodev" / "templates", dirs_exist_ok=True)
            shutil.copytree(PKG.parent / "bin", src / "bin")
            for n in ("COMANDOS.txt", "AGENTS.md", "ARCHITECTURE.md"):
                shutil.copy2(PKG.parent / n, src / n)
            release.build(out, src_root=src)
            sobras = [p.name for p in (out / "autodev").glob("*.py") if legacy.is_shim(p)]
            self.assertEqual(sobras, [])
            self.assertTrue((out / "autodev" / "cli.py").exists())
            self.assertFalse((out / "autodev" / "agent.py").exists())
        finally:
            shutil.rmtree(out.parent, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
