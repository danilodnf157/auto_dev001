"""Janelas: fecham clicando fora, o X fica no alto (sem rolar até o fim) e arrastar de dentro para fora não fecha.

Pedido do dono (30/11/2026): o botão Fechar ficava lá no final de cada janela.
"""
import unittest

from autodev.tests.test_ui_light import SKIP, Served


@unittest.skipIf(SKIP, f"Playwright indisponível: {SKIP}")
class ModalTest(Served):
    def test_fecha_clicando_fora_e_o_x_fica_no_alto(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.firefox.launch(); pg = b.new_page(viewport={"width": 1300, "height": 420}); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(self.url); pg.wait_for_selector("#kpis .kpi", state="attached", timeout=8000)

            pg.click("#bhelp"); pg.wait_for_timeout(400)                              # janela comprida: rola
            topo = pg.locator("#dlgclose").bounding_box(); caixa = pg.locator("#dlg").bounding_box()
            self.assertLess(topo["y"] - caixa["y"], 40); self.assertGreater(topo["x"], caixa["x"] + caixa["width"] - 70)
            pg.evaluate("document.getElementById('dlg').scrollTop = 9999"); pg.wait_for_timeout(100)
            self.assertAlmostEqual(pg.locator("#dlgclose").bounding_box()["y"], topo["y"], delta=14)      # acompanha a rolagem
            pg.mouse.click(caixa["x"] + 6, caixa["y"] + caixa["height"] / 2)           # margem de dentro: continua aberta
            self.assertTrue(pg.is_visible("#dlg"))
            pg.mouse.move(caixa["x"] + 100, caixa["y"] + 100); pg.mouse.down(); pg.mouse.move(8, 8); pg.mouse.up()
            self.assertTrue(pg.is_visible("#dlg"))
            pg.mouse.click(8, 8); self.assertTrue(pg.is_hidden("#dlg"))
            pg.click("#bhelp"); pg.click("#dlgclose"); self.assertTrue(pg.is_hidden("#dlg"))

            pg.click("#beng")
            pg.wait_for_selector("#prefs[open]"); pg.wait_for_timeout(400)
            pg.mouse.click(8, 8); self.assertTrue(pg.is_hidden("#prefs"))

            pg.evaluate("() => { window.resposta = 'aberta'; ask('Apagar?', 'teste', 'Apagar', true).then(v => { window.resposta = v; }); }")
            pg.wait_for_selector("#dlg2[open]"); pg.wait_for_timeout(400)
            pg.mouse.click(8, 8)
            pg.wait_for_function("window.resposta !== 'aberta'", timeout=3000)
            self.assertIs(pg.evaluate("window.resposta"), False)                        # fora = Cancelar, nunca confirma
            self.assertEqual(errs, []); b.close()


if __name__ == "__main__":
    unittest.main()
