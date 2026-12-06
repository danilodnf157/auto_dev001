"""APP — o painel ao vivo (servidor local + tela). Camada de apresentação: orquestra as outras, nenhuma delas o importa.

  server   API HTTP e o servidor (instância única, reabrir, produtos)
  ui/      a tela: index.html (marcação), ui.css e js/ (um arquivo por área: core, nav, chat, pending, status, dialogs, engines, orchestrator, boot)
"""
