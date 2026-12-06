"""`autodev release` + o pipeline do site: a pasta-repositório (README, licença, guias da comunidade, lançadores, site) e o link de download
"vivo": pacotes, versão e hashes saem do código do repositório a CADA build (Netlify a cada push), nunca de arquivo guardado.
Prova que a pasta gerada roda sozinha e que nenhuma chave ou caminho pessoal vai junto."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from autodev.delivery import release

REAL = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pipeline(root: Path, **env):
    """Exatamente o que o Netlify roda (netlify.toml): pacotes + site."""
    e = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "AUTODEV_HOME": tempfile.mkdtemp(), **env}
    for k in ("REPO_URL", "ISSUES_URL", "RELEASES_URL", "DISCUSSIONS_URL", "CHAT_URL", "DONATE_URL", "SITE_URL", "SITE_TITLE"):
        if k not in env:
            e.pop(k, None)
    a = subprocess.run([sys.executable, "scripts/build-packages.py"], cwd=root, env=e, capture_output=True, text=True, timeout=120)
    if a.returncode:
        return a
    return subprocess.run(["node", "scripts/build-site.mjs"], cwd=root, env=e, capture_output=True, text=True, timeout=120)


class Montagem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "autodev-repo"
        cls.info = release.build(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def copia(self) -> Path:
        d = Path(tempfile.mkdtemp()) / "repo"
        shutil.copytree(self.out, d)
        self.addCleanup(shutil.rmtree, d.parent, True)
        return d

    def test_arvore_tem_tudo_para_uma_comunidade_open_source(self):
        for rel in ("README.md", "LICENSE", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md", ".env.example", ".gitignore", "netlify.toml",
                    ".github/PULL_REQUEST_TEMPLATE.md", ".github/ISSUE_TEMPLATE/problema.md", ".github/ISSUE_TEMPLATE/ideia.md",
                    ".github/workflows/tests.yml", ".github/workflows/release.yml",
                    "docs/ARCHITECTURE.md", "bin/autodev", "bin/autodev-app", "autodev/cli.py", "autodev/engines/keyvault.py", "autodev/delivery/play.py", "autodev/delivery/packaging.py",
                    "autodev/quality/uiquality.py", "autodev/quality/uxaudit.py", "autodev/quality/uxtasks.py", "autodev/templates/design/autodev-ui.css", "autodev/templates/design/autodev-ui.js",
                    "launchers/Iniciar-AutoDev.sh", "launchers/Iniciar-AutoDev.bat", "launchers/Testar-Produtos.sh", "launchers/Testar-Produtos.bat",
                    "site/index.html", "site/manual.html", "site/comunidade.html", "site/404.html", "site/assets/style.css", "site/partials/nav.html",
                    "scripts/build-site.mjs", "scripts/build-packages.py"):
            self.assertTrue((self.out / rel).exists(), rel)
        self.assertIn("MIT License", (self.out / "LICENSE").read_text())

    def test_nenhum_pacote_pronto_fica_guardado_no_git(self):
        """O link vivo depende disso: pacote guardado fica velho na próxima mudança."""
        achados = [str(p.relative_to(self.out)) for p in self.out.rglob("*") if p.suffix in (".zip", ".gz") or p.name in ("VERSION", "SHA256SUMS.txt") or "downloads" in p.parts]
        self.assertEqual(achados, [])

    def test_nada_de_lixo_nem_pessoal(self):
        achados = [str(p.relative_to(self.out)) for p in self.out.rglob("*") if "__pycache__" in p.parts or p.suffix == ".pyc" or ".autodev" in p.parts or "projetos" in p.parts]
        self.assertEqual(achados, [])
        for p in self.out.rglob("*"):
            if p.is_file() and p.suffix in (".py", ".md", ".html", ".sh", ".bat", ".toml", ".txt", ".jsonl", ".json", ".mjs", ".yml", ".example", ""):
                t = p.read_text(errors="ignore")
                self.assertNotRegex(t, r"/home/" r"pedro|dilis" r"gs", str(p))
                self.assertNotRegex(t, r"gsk_[A-Za-z0-9]{20,}|sk-ant-[A-Za-z0-9_\-]{20,}", str(p))

    def test_scripts_executaveis_e_com_sintaxe_valida(self):
        for rel in ("launchers/Iniciar-AutoDev.sh", "launchers/Testar-Produtos.sh", "bin/autodev", "bin/autodev-app"):
            p = self.out / rel
            self.assertTrue(os.access(p, os.X_OK), rel)
            self.assertEqual(subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True).returncode, 0, rel)

    def test_o_build_dos_pacotes_roda_em_python_3_8(self):
        """A imagem de build do Netlify pode ter Python mais velho que o seu: nada de sintaxe nova nesses dois arquivos."""
        for rel in ("autodev/delivery/packaging.py", "scripts/build-packages.py"):
            ast.parse((self.out / rel).read_text(), feature_version=(3, 8))

    def test_bat_usa_crlf_e_chama_o_wsl(self):
        b = (self.out / "launchers/Iniciar-AutoDev.bat").read_bytes()
        self.assertIn(b"\r\n", b); self.assertNotRegex(b.replace(b"\r\n", b""), rb"\n")
        self.assertIn(b"wsl", b.lower())

    def test_netlify_toml_gera_pacotes_e_site_a_cada_build(self):
        t = (self.out / "netlify.toml").read_text()
        self.assertIn('command = "python3 scripts/build-packages.py && node scripts/build-site.mjs"', t)
        self.assertRegex(t, r'publish\s*=\s*"dist"'); self.assertIn("/downloads/*", t)
        self.assertIn("Content-Security-Policy", t)

    def test_env_example_documenta_toda_variavel_que_o_site_le(self):
        usadas = set(re.findall(r'url\("([A-Z_]+)"\)', (self.out / "scripts/build-site.mjs").read_text())) | {"SITE_TITLE"}
        ex = (self.out / ".env.example").read_text()
        self.assertTrue(usadas >= {"REPO_URL", "DISCUSSIONS_URL", "CHAT_URL", "DONATE_URL", "SITE_URL"})
        for v in usadas:
            self.assertIn(v, ex, v)

    def test_readme_cobre_o_essencial(self):
        r = (self.out / "README.md").read_text()
        for txt in ("Como rodar", "Windows", "Linux", "Rodar produto", "autodev play", "Baixar todas as chaves", "Netlify", "WSL", "DeepSeek", "Groq", "SenseNova",
                    "Claude", "REPO_URL", "CONTRIBUTING.md", "LICENSE", "organismo vivo"):
            self.assertIn(txt, r, txt)
        self.assertNotIn("100% concluído", r)

    def test_a_pasta_nova_roda_sozinha_e_passa_nos_testes_dela(self):
        env = {**os.environ, "AUTODEV_HOME": tempfile.mkdtemp(), "PYTHONPATH": str(self.out), "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run([sys.executable, "-m", "autodev.cli", "play", "--list"], cwd=self.out, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([sys.executable, "-m", "unittest", "autodev.tests.test_play", "autodev.tests.test_keyvault", "autodev.tests.test_product_run"],
                           cwd=self.out, env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])

    def test_rodar_de_novo_nao_apaga_o_git_nem_mistura_versao_velha(self):
        d = self.copia()
        subprocess.run(["git", "init", "-q"], cwd=d, check=True)
        (d / "autodev/lixo_velho.py").write_text("x = 1\n")
        release.build(d)
        self.assertTrue((d / ".git").is_dir())
        self.assertFalse((d / "autodev/lixo_velho.py").exists())


@unittest.skipUnless(NODE, "precisa do Node (o Netlify tem)")
class LinkVivo(unittest.TestCase):
    """O que o Netlify faz a cada push, de ponta a ponta, na pasta gerada."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.src = Path(cls.tmp.name) / "base"
        release.build(cls.src)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def novo(self) -> Path:
        d = Path(tempfile.mkdtemp()) / "repo"
        shutil.copytree(self.src, d)
        self.addCleanup(shutil.rmtree, d.parent, True)
        return d

    def test_site_com_pacotes_e_hashes_reais(self):
        d = self.novo(); r = pipeline(d)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        html = (d / "dist/index.html").read_text(); dl = d / "dist/downloads"
        for f in ("autodev-linux.tar.gz", "autodev-windows.zip"):
            h = sha(dl / f)                                           # hash calculado aqui, de fora, sobre o arquivo que será baixado
            self.assertIn(h, html); self.assertIn(f"{h}  {f}", (dl / "SHA256SUMS.txt").read_text())
        latest = json.loads((dl / "latest.json").read_text())
        self.assertIn(latest["version"], html)
        self.assertEqual(latest["files"]["autodev-linux.tar.gz"]["sha256"], sha(dl / "autodev-linux.tar.gz"))
        self.assertNotIn("%%", html); self.assertNotIn("{{", html)
        for page in ("manual.html", "comunidade.html", "404.html"):
            self.assertTrue((d / "dist" / page).exists(), page)
            self.assertNotIn("%%", (d / "dist" / page).read_text(), page)

    def test_pacotes_sao_autocontidos_e_com_permissao(self):
        d = self.novo(); self.assertEqual(pipeline(d).returncode, 0)
        with tarfile.open(d / "dist/downloads/autodev-linux.tar.gz") as t:
            nomes = t.getnames(); modo = {m.name: m.mode for m in t.getmembers()}
        for rel in ("Iniciar-AutoDev.sh", "autodev/cli.py", "README.md", "LICENSE", "VERSION", "bin/autodev"):
            self.assertIn("autodev-launcher/" + rel, nomes)
        self.assertTrue(modo["autodev-launcher/Iniciar-AutoDev.sh"] & 0o111)
        self.assertFalse([n for n in nomes if "__pycache__" in n or ".autodev" in n or "projetos" in n or "build/" in n or "dist/" in n])
        with zipfile.ZipFile(d / "dist/downloads/autodev-windows.zip") as z:
            zn = z.namelist()
        for rel in ("Iniciar-AutoDev.bat", "Testar-Produtos.bat", "autodev/cli.py", "LEIA-ME-WINDOWS.txt", "VERSION"):
            self.assertIn("autodev-launcher/" + rel, zn)

    def test_organismo_vivo_mudou_o_repositorio_o_link_muda_sozinho(self):
        d = self.novo(); self.assertEqual(pipeline(d).returncode, 0)
        v1 = json.loads((d / "dist/downloads/latest.json").read_text()); h1 = v1["files"]["autodev-linux.tar.gz"]["sha256"]
        # "atualizamos o programa": um módulo novo e uma linha no README, como num commit de verdade
        (d / "autodev/modulo_novo_da_comunidade.py").write_text('"""contribuição nova"""\nVALOR = 42\n')
        (d / "README.md").write_text((d / "README.md").read_text() + "\nlinha nova\n")
        shutil.rmtree(d / "dist"); shutil.rmtree(d / "build")
        self.assertEqual(pipeline(d).returncode, 0)
        v2 = json.loads((d / "dist/downloads/latest.json").read_text()); h2 = v2["files"]["autodev-linux.tar.gz"]["sha256"]
        self.assertNotEqual(v1["version"], v2["version"]); self.assertNotEqual(h1, h2)
        with tarfile.open(d / "dist/downloads/autodev-linux.tar.gz") as t:
            self.assertIn("autodev-launcher/autodev/modulo_novo_da_comunidade.py", t.getnames())
            self.assertEqual(t.extractfile("autodev-launcher/VERSION").read().decode().strip(), v2["version"])
        html = (d / "dist/index.html").read_text()
        self.assertIn(h2, html); self.assertNotIn(h1, html); self.assertIn(v2["version"], html)

    def test_sem_mudanca_o_resultado_e_identico(self):
        d1, d2 = self.novo(), self.novo()
        self.assertEqual(pipeline(d1).returncode, 0); self.assertEqual(pipeline(d2).returncode, 0)
        for f in ("autodev-linux.tar.gz", "autodev-windows.zip"):
            self.assertEqual(sha(d1 / "dist/downloads" / f), sha(d2 / "dist/downloads" / f), f)

    def test_variaveis_de_ambiente_ligam_e_desligam_os_botoes(self):
        d = self.novo()
        self.assertEqual(pipeline(d).returncode, 0)
        sem = (d / "dist/index.html").read_text(); com_c = (d / "dist/comunidade.html").read_text()
        self.assertIn("será publicado aqui", sem); self.assertNotIn("github.com", sem); self.assertNotIn("Ver issues abertas", sem)
        self.assertNotIn("Entrar no chat", sem); self.assertNotIn("Apoiar", (d / "dist/manual.html").read_text())
        self.assertIn("será publicado aqui", com_c)
        r = pipeline(d, REPO_URL="https://github.com/exemplo/autodev/", CHAT_URL="https://chat.example.org/convite", DONATE_URL="https://sponsor.example.org/x",
                     DISCUSSIONS_URL="https://github.com/exemplo/autodev/discussions", SITE_TITLE="AutoDev Livre", SITE_URL="https://autodev.example.org")
        self.assertEqual(r.returncode, 0, r.stderr)
        idx = (d / "dist/index.html").read_text()
        for txt in ('href="https://github.com/exemplo/autodev"', 'href="https://github.com/exemplo/autodev/issues"', 'href="https://github.com/exemplo/autodev/releases"',
                    'href="https://chat.example.org/convite"', 'href="https://github.com/exemplo/autodev/discussions"', "AutoDev Livre"):
            self.assertIn(txt, idx, txt)
        self.assertNotIn("será publicado aqui", idx)
        self.assertIn("https://sponsor.example.org/x", (d / "dist/manual.html").read_text())      # rodapé em toda página
        self.assertIn("Sitemap: https://autodev.example.org/sitemap.xml", (d / "dist/robots.txt").read_text())
        self.assertIn("<loc>https://autodev.example.org/manual.html</loc>", (d / "dist/sitemap.xml").read_text())

    def test_variavel_malformada_derruba_o_build_com_mensagem_clara(self):
        d = self.novo()
        for ruim in ("javascript:alert(1)", "http://sem-https.example.org", 'https://x.org/"onmouseover="alert(1)', "https://a b.org"):
            r = pipeline(d, REPO_URL=ruim)
            self.assertNotEqual(r.returncode, 0, ruim)
            self.assertIn("REPO_URL", r.stderr)

    def test_titulo_do_site_nao_injeta_html(self):
        d = self.novo(); self.assertEqual(pipeline(d, SITE_TITLE='<script>alert(1)</script>"').returncode, 0)
        idx = (d / "dist/index.html").read_text()
        self.assertNotIn("<script", idx); self.assertIn("&lt;script&gt;", idx)

    def test_paginas_cumprem_a_politica_de_seguranca_do_netlify(self):
        """O netlify.toml proíbe script e estilo embutidos (CSP 'self'): nenhuma página pode depender deles."""
        d = self.novo(); self.assertEqual(pipeline(d).returncode, 0)
        for f in (d / "dist").glob("*.html"):
            t = f.read_text()
            self.assertNotRegex(t, r"<script|<style|\sstyle=|\sonclick=", f.name)
            self.assertNotRegex(t, "[\U0001F300-\U0001FAFF☀-➿]", f.name)          # sem emojis, como no app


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
            self.assertNotIn("a1B2c3D4", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
