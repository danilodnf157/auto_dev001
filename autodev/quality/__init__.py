"""QUALIDADE DO PRODUTO — medir o produto rodando e garantir, por CÓDIGO, o que nenhum modelo pode esquecer.

  invariants regras imutáveis (feedback, erros visíveis, base de UI): instala por código e vira tarefa se faltar
  visual     sobe o produto, tira prints, mede com navegador
  playwright_check  o navegador automatizado existe nesta máquina? (a pergunta que todos fazem, sem se importarem)
  probe      sonda de uso real (Firefox + Chromium) que alimenta o avaliador e as tarefas
  uiquality  layout em 390/768/1280 px + as diretrizes (GUIDE) e a dica de teste (TEST_HINT) de UX
  uxaudit    experiência por COMPORTAMENTO: espera, animação, hover, foco, formulário, navegação
  uxtasks    transforma achados em tarefas com teste de contrato escrito por código

Depende de `core`, `engines` e `knowledge`. Nunca de `workflow`: quem cria tarefa a partir daqui é o `workflow`.
"""
