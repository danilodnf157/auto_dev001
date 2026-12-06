"""RODAR PRODUTO: sobe e derruba o servidor do produto de cada projeto (botão "Rodar produto")."""
from __future__ import annotations

from typing import Any, Dict

from autodev.quality import visual


class Products:
    # ---------- o PRODUTO que está sendo construído ----------
    def product_info(self, name: str) -> Dict[str, Any]:
        cur = self.products.get(name)
        if cur and cur[0].poll() is not None:
            self.products.pop(name, None)
            cur = None
        return {"running": bool(cur), "url": f"http://127.0.0.1:{cur[1]}/" if cur else None}

    def product_start(self, name: str) -> Dict[str, Any]:
        p = self.project(name)
        if not (p.cfg.get("product") or {}).get("serve_cmd"):
            return {"ok": False, "erro": "esta pasta não tem um produto web para abrir (use 'Abrir pasta no sistema')"}
        info = self.product_info(name)
        if info["running"]:
            return {"ok": True, **info}
        proc, port, err = visual.start_product(p)
        if not proc:
            return {"ok": False, "erro": err}
        self.products[name] = (proc, port)
        return {"ok": True, **self.product_info(name)}

    def product_stop(self, name: str) -> Dict[str, Any]:
        cur = self.products.pop(name, None)
        if cur:
            visual.stop(cur[0])
        return {"ok": True}

    def stop_all_products(self) -> None:
        for name in list(self.products):
            self.product_stop(name)
