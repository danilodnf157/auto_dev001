"""VIDA DO APP: instância única (porta e arquivo app.json), abrir o navegador, e REABRIR (o mesmo processo se relança na mesma porta e raiz)."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional, Tuple

from autodev.core.project import home
from autodev.app.common import PKG_PARENT, ROOT
from autodev.app.harness import Harness
from autodev.app.reopen import relaunch_argv
from autodev.app.routes import make_handler


DEFAULT_PORT = 47831          # incomum de propósito: portas como 3000/8000/8765 já são de outros programas


def port_file() -> Path:
    return home() / "app.json"


def _ping(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return bool(json.loads(r.read()).get("autodev"))
    except Exception:
        return False


def running_port() -> Optional[int]:
    """Porta de um app AutoDev que já esteja de pé (confirmada por ping, não só pelo arquivo)."""
    try:
        info = json.loads(port_file().read_text())
        if _ping(info["port"]):
            return info["port"]
    except Exception:
        pass
    return None


def _bind(h: Harness, port: int) -> Tuple[ThreadingHTTPServer, int]:
    """Tenta a porta pedida e, se estiver ocupada por outro programa, a próxima livre (nunca morre por isso)."""
    last: Optional[Exception] = None
    for cand in list(range(port, port + 40)) + [0]:        # 0 = o sistema escolhe
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", cand), make_handler(h))
            return srv, srv.server_address[1]
        except OSError as e:
            last = e
    raise RuntimeError(f"não achei nenhuma porta livre: {last}")


def _open(url: str) -> None:
    try:
        if webbrowser.open(url):
            return
    except Exception:
        pass
    try:
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        print(f"abra no navegador: {url}")


def serve(port: int = 0, open_browser: bool = True, auto: bool = True, root: Path = ROOT) -> None:
    q = "?auto=1" if auto else ""
    up = running_port()
    if up:                                       # instância única: o segundo clique só traz a janela de volta
        print(f"AutoDev já está rodando em http://127.0.0.1:{up}/")
        if open_browser:
            _open(f"http://127.0.0.1:{up}/{q}")
        return
    h = Harness(root)
    h.orch.start()
    h.pilot.start()
    h.pinger.start()
    srv, real = _bind(h, port or DEFAULT_PORT)
    srv.daemon_threads = True
    reopen: List[bool] = []

    def _on_reopen() -> None:
        reopen.append(True)
        threading.Timer(0.4, srv.shutdown).start()           # depois de responder ao clique; shutdown() não pode ser chamado de dentro do laço
    h.on_reopen = _on_reopen
    port_file().parent.mkdir(parents=True, exist_ok=True)
    port_file().write_text(json.dumps({"port": real, "pid": os.getpid(), "started": time.time()}))
    url = f"http://127.0.0.1:{real}/{q}"
    print(f"AutoDev app: {url}", flush=True)           # linha de "pronto" (o lançador espera por ela)
    if real != (port or DEFAULT_PORT):
        print(f"(a porta {port or DEFAULT_PORT} estava ocupada por outro programa; usei {real})", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: _open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        h.orch.stop()
        h.stop_all_products()
        srv.server_close()
        try:
            if json.loads(port_file().read_text()).get("pid") == os.getpid():
                port_file().unlink()
        except Exception:
            pass
    if reopen:                                   # exec: o MESMO processo vira o app novo (quem abriu o app continua dono dele; log e terminal seguem)
        os.chdir(PKG_PARENT)
        os.environ["PYTHONPATH"] = str(PKG_PARENT) + os.pathsep + os.environ.get("PYTHONPATH", "")
        argv = relaunch_argv(real, auto, root)
        print("AutoDev: reabrindo…", flush=True)
        os.execv(argv[0], argv)
