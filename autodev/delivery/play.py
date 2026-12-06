"""`autodev play`: sobe o PRODUTO de cada projeto (gamecraft, markting, entregadores... e os que vierem) e mostra o endereço.

É o mesmo "Rodar produto" do painel, só que num comando: serve para testar tudo de uma vez numa máquina nova, sem abrir o painel.
  autodev play --list       quem tem o que abrir
  autodev play              sobe todos os que têm produto
  autodev play gamecraft    sobe só esse
Ctrl+C desliga tudo."""
from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from typing import Callable, Dict, List, Optional

from autodev.core.project import known_projects, Project, ProjectError
from autodev.quality import visual

from autodev.paths import REPO_ROOT as ROOT


def products(root: Optional[Path] = None) -> List[Dict]:
    out = []
    for name, d in sorted(known_projects(root or ROOT).items()):
        try:
            prod = Project(d).cfg.get("product") or {}
        except ProjectError as e:
            out.append({"name": name, "dir": str(d), "runnable": False, "cmd": "", "erro": str(e)})
            continue
        out.append({"name": name, "dir": str(d), "runnable": bool(prod.get("serve_cmd")), "cmd": prod.get("serve_cmd", ""),
                    "runtime": prod.get("runtime") or ("node" if prod.get("serve_cmd", "").startswith("node") else "")})
    return out


def play(names: Optional[List[str]], root: Optional[Path] = None, open_browser: bool = True, stop: Optional[threading.Event] = None,
         out: Callable[[str], None] = print, wait_s: float = 1.0) -> int:
    """0 = subiu e foi desligado; 1 = nada para abrir; 2 = nome desconhecido."""
    stop = stop or threading.Event()
    lista = products(root)
    by_name = {x["name"]: x for x in lista}
    if names:
        miss = [n for n in names if n not in by_name]
        for n in miss:
            out(f"✗ {n}: projeto não encontrado (veja `autodev play --list`)")
        if miss:
            return 2
        alvo = [by_name[n] for n in names]
    else:
        alvo = lista
    running = []
    try:
        for x in alvo:
            if not x["runnable"]:
                out(f"- {x['name']}: sem produto para abrir" + (f" ({x['erro']})" if x.get("erro") else ""))
                continue
            proc, port, err = visual.start_product(Project(Path(x["dir"])))
            if not proc:
                out(f"✗ {x['name']}: não subiu — {err}")
                continue
            running.append(proc)
            url = f"http://127.0.0.1:{port}/"
            out(f"✓ {x['name']}: {url}  ({x['cmd']})")
            if open_browser:
                webbrowser.open(url)
        if not running:
            out("nada subiu.")
            return 1
        out(f"\n{len(running)} produto(s) no ar. Ctrl+C desliga tudo.")
        while not stop.wait(wait_s):
            if all(p.poll() is not None for p in running):
                out("todos os produtos saíram.")
                break
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        for p in running:
            visual.stop(p)
