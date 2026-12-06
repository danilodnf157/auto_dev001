"""Painel lateral: o que está aberto aparece primeiro, em palavras; histórico atrás de filtros; botões de início e fim.

Pedido do dono (30/11/2026): "muita coisa, não dá pra ver nada, faltam botões de ir pro final e voltar pro início".
"""
import re
import unittest
from pathlib import Path

from autodev.tests.test_ui_light import SKIP, Served

HTML = (Path(__file__).resolve().parents[1] / "app" / "ui.html").read_text(encoding="utf-8")


class PanelMarkupTest(unittest.TestCase):
    def test_nenhuma_funcao_global_definida_duas_vezes(self):   # uma segunda `showPane` calava o clique nos números do Resumo
        names = re.findall(r"^(?:async )?function (\w+)\s*\(", HTML[HTML.index("<script"):], re.M)
        self.assertEqual(sorted({n for n in names if names.count(n) > 1}), [])

    def test_nenhum_id_repetido_na_pagina(self):          # o fechar do painel já colidiu com o fechar de Motores
        ids = re.findall(r'\bid="([\w-]+)"', HTML.split("<script")[0])
        self.assertEqual(sorted({i for i in ids if ids.count(i) > 1}), [])

    def test_situacoes_em_portugues(self):
        for word in ("Fazendo agora", "Na fila", "Falhou", "Feita", "Removida", "Pela metade", "Sem prova ainda", "Ir ao início", "Ir ao fim"):
            self.assertIn(word, HTML)


@unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
class PanelBrowserTest(Served):
    def test_filtros_busca_e_botoes_de_inicio_e_fim(self):
        from playwright.sync_api import sync_playwright
        for n in range(10, 50):
            self.s.add({"id": f"T-{n:03d}", "title": f"Tarefa antiga numero {n}"}); self.s.update(f"T-{n:03d}", status="done")
        self.s.add({"id": "T-090", "title": "Inimigo voador atira de longe"})
        self.s.add({"id": "T-091", "title": "Coisa que quebrou"}); self.s.update("T-091", status="failed", error="linha um do erro\nlinha dois")
        with sync_playwright() as pw:
            b = pw.firefox.launch(); pg = b.new_page(viewport={"width": 1300, "height": 700}); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(self.url); pg.wait_for_selector("#kpis .kpi", state="attached", timeout=8000)
            pg.click("#btasks"); pg.click('.tab[data-pane="pt"]')
            lista = pg.inner_text("#tasks")
            self.assertIn("Inimigo voador", lista); self.assertNotIn("antiga numero", lista)        # concluídas não poluem a lista
            self.assertNotRegex(lista, r"\b(pending|done|failed|dropped)\b")
            pg.click('#ftask .pn-chip:has-text("Feitas")')
            self.assertIn("antiga numero 49", pg.inner_text("#tasks").split("\n")[0])               # o mais novo primeiro
            self.assertTrue(pg.is_disabled("#ptop"))
            pg.click("#pend"); pg.wait_for_function("document.getElementById('pend').disabled", timeout=5000)
            self.assertGreater(pg.evaluate("document.getElementById('panes').scrollTop"), 300)
            pg.click("#ptop"); pg.wait_for_function("document.getElementById('panes').scrollTop === 0", timeout=5000)
            pg.fill("#qtask", "voador")
            self.assertIn("1 tarefa encontrada", pg.inner_text("#tasks"))                           # busca acha em qualquer situação
            pg.click('.tab[data-pane="pv"]')
            numeros = pg.locator("#kpis .kpi b").all_inner_texts()
            pg.click('#kpis .kpi:has-text("falharam")')                                             # número do Resumo leva à lista
            self.assertEqual(pg.locator("#tasks .pn-row").count(), int(numeros[2]))
            falhas = pg.inner_text("#tasks")                                                        # motivo em português, sem despejar o log
            self.assertIn("Falhou por um motivo", falhas); self.assertNotIn("linha dois", falhas)
            pg.click("#rclose"); self.assertTrue(pg.is_hidden("#right"))
            self.assertEqual(errs, []); b.close()


if __name__ == "__main__":
    unittest.main()
