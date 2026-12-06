"""A arquitetura é uma regra, não um desenho: camadas só dependem para baixo, sem ciclo, e cada pasta se explica.

Quando este teste falha, NÃO afrouxe a regra: mova o código para a camada certa (ARCHITECTURE.md explica o que mora onde).
`DIVIDA` lista os desvios que existem hoje, com motivo; ela só pode encolher (um item que deixou de existir também falha o teste).
"""
import ast
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]

# de baixo para cima: uma camada só importa as de índice menor (ou ela mesma)
CAMADAS = ["core", "engines", "knowledge", "quality", "workflow", "delivery", "app"]
FUNDACAO = {"paths"}                      # qualquer camada pode importar
TOPO = {"cli"}                            # o ponto de entrada importa de todas
LIMITE_LINHAS = 700                       # arquivo acima disso precisa ser dividido (ou estar em GRANDES, com motivo)
GRANDES = {                                # arquivo -> linhas máximas aceitas hoje (só pode diminuir)
}

# (módulo que importa, módulo importado): desvio conhecido e por que ele ainda existe
DIVIDA = {
}


def _modulos():
    out = {}
    for p in sorted(PKG.rglob("*.py")):
        rel = p.relative_to(PKG)
        if rel.parts[0] in {"tests", "templates"} or "__pycache__" in rel.parts or "AUTODEV-SHIM" in p.read_text()[:300]:
            continue
        name = ".".join(rel.with_suffix("").parts)
        out[name[: -len(".__init__")] if name.endswith(".__init__") else name] = p
    return out


def _imports(path):
    """Módulos autodev importados por um arquivo (inclui import preguiçoso dentro de função)."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "autodev":
            for a in node.names:
                found.add(f"{node.module}.{a.name}")
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("autodev"):
                    found.add(a.name)
    return {m[len("autodev."):] for m in found if m.startswith("autodev.")}


def _camada(mod):
    top = mod.split(".")[0]
    if top in CAMADAS:
        return CAMADAS.index(top)
    return len(CAMADAS) if top in TOPO else None      # cli está acima de tudo; paths é fundação


class Arquitetura(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mods = _modulos()
        cls.grafo = {}
        for name, path in cls.mods.items():
            deps = set()
            for imp in _imports(path):
                parts = imp.split(".")
                for i in range(len(parts), 0, -1):          # o maior prefixo que é módulo de verdade
                    cand = ".".join(parts[:i])
                    if cand in cls.mods:
                        deps.add(cand); break
            deps.discard(name)
            cls.grafo[name] = deps

    def test_toda_pasta_do_pacote_esta_numa_camada(self):
        pastas = {p.name for p in PKG.iterdir() if p.is_dir() and (p / "__init__.py").exists() and p.name not in {"tests"}}
        self.assertEqual(pastas - set(CAMADAS), set(), "pasta nova no pacote: coloque-a numa camada (CAMADAS) e explique no __init__.py e no ARCHITECTURE.md")

    def test_camadas_so_dependem_para_baixo(self):
        quebras = {}
        for mod, deps in self.grafo.items():
            c = _camada(mod)
            if c is None:
                continue
            for d in deps:
                cd = _camada(d)
                if cd is not None and cd > c:
                    quebras[(mod, d)] = f"{mod} (camada {CAMADAS[c] if c < len(CAMADAS) else 'topo'}) importa {d} (camada {CAMADAS[cd]})"
        novas = sorted(v for k, v in quebras.items() if k not in DIVIDA)
        self.assertEqual(novas, [], "dependência para cima: " + "; ".join(novas))
        resolvidas = sorted(k for k in DIVIDA if k not in quebras)
        self.assertEqual(resolvidas, [], f"a dívida {resolvidas} não existe mais: apague-a de DIVIDA")

    def test_sem_ciclo_de_importacao(self):
        estado, ciclo = {}, []

        def dfs(n, pilha):
            if estado.get(n) == 2 or ciclo:
                return
            if estado.get(n) == 1:
                ciclo.extend(pilha[pilha.index(n):] + [n]); return
            estado[n] = 1
            for d in sorted(self.grafo[n]):
                dfs(d, pilha + [n])
            estado[n] = 2
        for m in self.grafo:
            dfs(m, [])
        # ciclos dentro do mesmo pacote por causa de __init__ não contam; só módulos reais
        self.assertEqual(ciclo, [], "ciclo de importação: " + " -> ".join(ciclo))

    def test_core_nao_importa_ninguem_do_autodev(self):
        for mod, deps in self.grafo.items():
            if mod.split(".")[0] == "core":
                for d in deps:
                    ok = d.split(".")[0] in FUNDACAO or d.startswith("core") or (mod, d) in DIVIDA
                    self.assertTrue(ok, f"{mod} importa {d}")

    def test_cada_modulo_e_pasta_tem_docstring(self):
        sem = [m for m, p in self.mods.items() if not (ast.get_docstring(ast.parse(p.read_text())) or "").strip()]
        self.assertEqual(sem, [], "módulo sem docstring (a primeira linha explica o que ele é, para humano e agente): " + ", ".join(sem))

    def test_arquivo_gigante_precisa_ser_dividido(self):
        for mod, p in self.mods.items():
            n = len(p.read_text().split("\n"))
            teto = GRANDES.get(mod, LIMITE_LINHAS)
            self.assertLessEqual(n, teto, f"{mod} tem {n} linhas (teto {teto}): divida por responsabilidade")
        for mod, teto in GRANDES.items():
            self.assertIn(mod, self.mods)
            self.assertGreater(len(self.mods[mod].read_text().split("\n")), LIMITE_LINHAS, f"{mod} já cabe no limite: tire-o de GRANDES")

    def _doc(self):
        from autodev.paths import REPO_ROOT
        return next((d for d in (REPO_ROOT / "ARCHITECTURE.md", REPO_ROOT / "docs" / "ARCHITECTURE.md") if d.exists()), None)

    def test_o_mapa_do_architecture_md_esta_em_dia(self):
        from autodev.delivery import archmap
        doc = self._doc()
        self.assertIsNotNone(doc, "falta o ARCHITECTURE.md")
        self.assertEqual(archmap.check(doc), {}, "rode `autodev map --write`")

    def test_o_documento_explica_cada_camada(self):
        texto = self._doc().read_text()
        for camada in CAMADAS:
            self.assertIn(f"`{camada}/`", texto, f"ARCHITECTURE.md não explica a camada {camada}")
        for secao in ("## As camadas", "## O caminho de uma tarefa", "## Quero mexer em...", "## Regras para agentes", "## Dívidas conhecidas"):
            self.assertIn(secao, texto)

    def test_comando_map_imprime_o_mapa(self):
        import subprocess
        import sys
        r = subprocess.run([sys.executable, "-m", "autodev.cli", "map"], cwd=str(PKG.parent), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("`workflow/`", r.stdout)
        self.assertIn("runner.py", r.stdout)


if __name__ == "__main__":
    unittest.main()
