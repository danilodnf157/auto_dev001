"""A saída do comando de teste chega inteira (autodev/core/verify.py). Caso real: por pipe o Node cortava em 64 KB ao sair, o resumo se perdia ("0/0 testes")."""
import sys
import tempfile
import unittest
from pathlib import Path

from autodev.core import verify

# imita o corte: só escreve o resumo se a saída for um arquivo (num pipe, quem chama process.exit perde o fim)
RUNNER = '''import os, stat, sys
if stat.S_ISREG(os.fstat(1).st_mode):
    sys.stdout.write("ok - x\\n" * 20000 + "# tests 3\\n# pass 3\\n# fail 0\\n")
else:
    sys.stdout.write("ok - x\\n")
sys.stderr.write("aviso no stderr\\n")
'''


class CaptureTest(unittest.TestCase):
    def test_saida_grande_chega_inteira_com_o_resumo_e_o_stderr(self):
        with tempfile.TemporaryDirectory() as t:
            Path(t, "runner.py").write_text(RUNNER)
            s = verify.run_cmd(f'"{sys.executable}" runner.py', Path(t))
            self.assertEqual((s.ok, s.total, s.passed, s.failed), (True, 3, 3, 0))
            self.assertIn("aviso no stderr", s.output)
            self.assertEqual(sorted(p.name for p in Path(t).iterdir()), ["runner.py"])      # nada sobra no worktree

    def test_tempo_esgotado_guarda_o_que_ja_saiu(self):
        with tempfile.TemporaryDirectory() as t:
            s = verify.run_cmd("echo comecou; sleep 5", Path(t), timeout=1)
            self.assertEqual((s.ok, s.exit_code), (False, 124))
            self.assertIn("TIMEOUT após 1s", s.output); self.assertIn("comecou", s.output)


if __name__ == "__main__":
    unittest.main()
