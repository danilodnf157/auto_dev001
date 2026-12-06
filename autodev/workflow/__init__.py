"""FLUXO DE TRABALHO — o laço autônomo: planejar, escolher a tarefa, construir, verificar, avaliar, repetir; e cuidar dele em pé.

  runner        o laço (uma tarefa por vez: tester → construtor → verificação por código → merge → avaliação)
  planner       transforma ideia em tarefas pequenas, avalia o produto, triagem de falhas
  priority      ordena a fila por valor (o código ordena, nunca à mão)
  requirements  requisitos R-xx e a prova de que foram atendidos
  suggestions   caixa de sugestões do dono vira requisito + tarefas
  feedback      botão de Feedback do produto vira tarefa
  supervisor    piloto automático: retoma, reinicia travado, recarrega código novo entre tarefas
  orchestrator  vários projetos ao mesmo tempo (vagas, fila de espera)
  handoff       HANDOFF.md e MOTORES.md gerados por código a partir do disco
  report        relatório honesto do estado
  blackbox      caixa-preta (.zip) para diagnóstico
  bench         A/B pareado: mede se uma mudança no harness realmente melhora o acerto (usa o runner)

Depende de `core`, `engines`, `knowledge` e `quality`.
"""
