"""O navegador automatizado (Playwright) que a sonda e as auditorias usam: existe ou não existe nesta máquina. Mora sozinho para que `probe`,
`uiquality`, `uxaudit` e `uxtasks` perguntem a mesma coisa sem importar uns aos outros."""
from typing import Optional


def available() -> Optional[str]:
    """None se o Playwright serve; senão o motivo."""
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
        return None
    except Exception as e:
        return f"playwright indisponível ({e})"
