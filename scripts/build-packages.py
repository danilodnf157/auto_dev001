#!/usr/bin/env python3
"""Gera os pacotes de download (Linux e Windows) a partir DESTE repositório: build/packages/.
O Netlify roda isto em cada push (veja netlify.toml); localmente: `python3 scripts/build-packages.py`.
Só biblioteca padrão; funciona em Python 3.8 ou mais novo."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from autodev.delivery import packaging  # noqa: E402

meta = packaging.build(ROOT, ROOT / "build" / "packages")
print("ok: pacotes da versão %s em build/packages/" % meta["version"])
for name, f in meta["files"].items():
    print("  %-24s %8s  sha256 %s..." % (name, f["size"], f["sha256"][:16]))
