"""NÚCLEO — as peças que todo o resto usa e que não conhecem nenhuma outra camada.

  project   o que é um projeto (autodev.json, pastas, produto detectado, trava do repositório)
  store     tarefas e eventos de um projeto (tasks.json atômico, events.jsonl) — a "verdade" do que aconteceu
  verify    roda os testes de verdade, lê o runner e devolve contagem + saída enxuta (nunca confia no que o modelo diz)
  editing   edição de arquivo tolerante a espaços e que recusa o que quebra a sintaxe
  testcheck barra teste frágil e aceita o vermelho certo (o teste nasce falhando pelo motivo certo)
  toolchain troca o Node velho do PATH pelo do nvm
  assets    acha imagens/arquivos de apoio de um projeto

Regra de dependência: `core` não importa nenhum outro pacote do AutoDev (veja ARCHITECTURE.md e tests/test_architecture.py).
"""
