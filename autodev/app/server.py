"""O APP (painel ao vivo): ponto de entrada estável. A lógica mora nos módulos ao lado:

  common     constantes e utilitários        harness   o objeto central (projetos, pastas)
  runs       controle do trabalhador         views     o que a tela lê
  products   Rodar produto                   engines_api  tela de Motores e consumo
  intake     sugestões, memória, feedback    routes    URLs -> métodos
  lifecycle  porta, instância única, reabrir

Tudo que o resto do AutoDev e os testes usavam de `autodev.app.server` continua aqui (reexportado)."""
from autodev.app.common import PKG_PARENT, ROOT, UI, UI_DIR, WIDGET, _alive, _read_from  # noqa: F401
from autodev.app.harness import Harness  # noqa: F401
from autodev.app.lifecycle import DEFAULT_PORT, _bind, _open, _ping, port_file, running_port, serve  # noqa: F401
from autodev.app.reopen import REOPEN_INTENT, STARTED, relaunch_argv, reopen_allowed  # noqa: F401
from autodev.app.routes import make_handler  # noqa: F401
