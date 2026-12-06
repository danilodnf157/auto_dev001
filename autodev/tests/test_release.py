"""`autodev release`: monta a pasta-repositório do AutoDev (README, lançadores Linux/Windows, site para o Netlify, pacotes .tar.gz/.zip).
Prova que o que sai funciona sozinho numa pasta nova e que nenhuma chave ou caminho pessoal vai junto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from autodev import release

REAL = Path(__file__).resolve().parents[2]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Montagem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "autodev-repo"
        cls.info = release.build(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_arvore_tem_o_que_o_dono_pediu(self):
        for rel in ("README.md", ".gitignore", "VERSION", "netlify.toml", "bin/autodev", "bin/autodev-app", "autodev/cli.py", "autodev/keyvault.py", "autodev/play.py",
                    "launchers/Iniciar-AutoDev.sh", "launchers/Iniciar-AutoDev.bat", "launchers/Testar-Produtos.sh", "launchers/Testar-Produtos.bat",
                    "site/index.html", "site/downloads/autodev-linux.tar.gz", "site/downloads/autodev-windows.zip", "site/downloads/SHA256SUMS.txt"):
            self.assertTrue((self.out / rel).exists(), rel)

    def test_nada_de_lixo_nem_pessoal(self):
        achados = [str(p.relative_to(self.out)) for p in self.out.rglob("*") if "__pycache__" in p.parts or p.suffix == ".pyc" or ".autodev" in p.parts or "projetos" in p.parts]
        self.assertEqual(achados, [])
        for p in self.out.rglob("*"):
            if p.is_file() and p.suffix in (".py", ".md", ".html", ".sh", ".bat", ".toml", ".txt", ".jsonl", ".json"):
                t = p.read_text(errors="ignore")
                self.assertNotRegex(t, r"/home/" r"pedro|dilis" r"gs", str(p))
                self.assertNotRegex(t, r"gsk_[A-Za-z0-9]{20,}|sk-ant-[A-Za-z0-9_\-]{20,}", str(p))

    def test_scripts_sh_executaveis_e_com_sintaxe_valida(self):
        for rel in ("launchers/Iniciar-AutoDev.sh", "launchers/Testar-Produtos.sh", "bin/autodev", "bin/autodev-app"):
            p = self.out / rel
            self.assertTrue(os.access(p, os.X_OK), rel)
            r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_bat_usa_crlf_e_chama_o_wsl(self):
        b = (self.out / "launchers/Iniciar-AutoDev.bat").read_bytes()
        self.assertIn(b"\r\n", b); self.assertNotRegex(b.replace(b"\r\n", b""), rb"\n")     # só CRLF, para o cmd.exe do Windows
        self.assertIn(b"wsl", b.lower())

    def test_pacotes_sao_autocontidos_e_com_permissao(self):
        with tarfile.open(self.out / "site/downloads/autodev-linux.tar.gz") as t:
            nomes = t.getnames(); modo = {m.name: m.mode for m in t.getmembers()}
        for rel in ("autodev-launcher/Iniciar-AutoDev.sh", "autodev-launcher/autodev/cli.py", "autodev-launcher/README.md", "autodev-launcher/bin/autodev"):
            self.assertIn(rel, nomes)
        self.assertTrue(modo["autodev-launcher/Iniciar-AutoDev.sh"] & 0o111)
        self.assertFalse([n for n in nomes if "__pycache__" in n or ".autodev" in n or "projetos" in n])
        with zipfile.ZipFile(self.out / "site/downloads/autodev-windows.zip") as z:
            zn = z.namelist()
        for rel in ("autodev-launcher/Iniciar-AutoDev.bat", "autodev-launcher/Testar-Produtos.bat", "autodev-launcher/autodev/cli.py", "autodev-launcher/LEIA-ME-WINDOWS.txt"):
            self.assertIn(rel, zn)

    def test_site_mostra_o_hash_real_de_cada_arquivo(self):
        html = (self.out / "site/index.html").read_text()
        for f in ("autodev-linux.tar.gz", "autodev-windows.zip"):
            h = sha(self.out / "site/downloads" / f)
            self.assertIn(h, html); self.assertIn(f"{h}  {f}", (self.out / "site/downloads/SHA256SUMS.txt").read_text())
        self.assertIn("downloads/autodev-linux.tar.gz", html); self.assertIn("downloads/autodev-windows.zip", html)
        self.assertNotRegex(html, "[\U0001F300-\U0001FAFF☀-➿]")                    # a regra de "sem emojis" vale para o site também
        self.assertNotIn("{{", html)

    def test_netlify_toml_publica_a_pasta_site(self):
        t = (self.out / "netlify.toml").read_text()
        self.assertRegex(t, r'publish\s*=\s*"site"'); self.assertIn("/downloads/*", t)

    def test_readme_cobre_o_essencial(self):
        r = (self.out / "README.md").read_text()
        for txt in ("Como rodar", "Windows", "Linux", "Rodar produto", "autodev play", "Baixar todas as chaves", "Netlify", "WSL", "DeepSeek", "Groq", "SenseNova", "Claude"):
            self.assertIn(txt, r, txt)
        self.assertNotIn("100% concluído", r)

    def test_a_pasta_nova_roda_sozinha_e_passa_nos_testes_dela(self):
        env = {**os.environ, "AUTODEV_HOME": tempfile.mkdtemp(), "PYTHONPATH": str(self.out), "PYTHONDONTWRITEBYTECODE": "1"}   # a pasta gerada não pode ganhar __pycache__
        r = subprocess.run([sys.executable, "-m", "autodev.cli", "play", "--list"], cwd=self.out, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([sys.executable, "-m", "unittest", "autodev.tests.test_play", "autodev.tests.test_keyvault", "autodev.tests.test_product_run"],
                           cwd=self.out, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])

    def test_rodar_de_novo_nao_apaga_o_git_nem_mistura_versao_velha(self):
        subprocess.run(["git", "init", "-q"], cwd=self.out, check=True)
        (self.out / "autodev/lixo_velho.py").write_text("x = 1\n")
        release.build(self.out)
        self.assertTrue((self.out / ".git").is_dir())
        self.assertFalse((self.out / "autodev/lixo_velho.py").exists())


class Recusas(unittest.TestCase):
    def test_recusa_pasta_existente_que_nao_e_nossa(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "coisa-do-dono.txt").write_text("não mexa")
            with self.assertRaises(release.ReleaseError):
                release.build(Path(t))
            self.assertEqual((Path(t) / "coisa-do-dono.txt").read_text(), "não mexa")

    def test_recusa_montar_com_chave_dentro(self):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "src"; (src / "autodev").mkdir(parents=True)
            (src / "autodev" / "x.py").write_text('KEY = "' + "gsk_" + "a1B2c3D4" * 4 + '"\n')
            with self.assertRaises(release.ReleaseError) as cm:
                release.build(Path(t) / "out", src_root=src)
            self.assertIn("x.py", str(cm.exception))
            self.assertNotIn("a1B2c3D4", str(cm.exception))                                  # nem o erro repete o segredo


if __name__ == "__main__":
    unittest.main()
