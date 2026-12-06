"""MOTORES — quem responde: modelos de IA, chaves, cotas, custo. Nada aqui decide O QUE fazer, só COMO obter uma resposta.

  agent      a porta única: monta a cadeia de motores e chama (cache, escada de modelos, fallback, classificação de falha de infra)
  runopts    opções de execução do dono (Gemini ligado/desligado, Groq, piloto)
  credits    estado de cada motor em palavra + cor para a tela
  keyvault   chaves inteiras só para a tela do próprio app (Mostrar/Copiar/Baixar)
  pings      confere por chamada real o que está marcado como sem cota
  usage      tokens e dinheiro gastos (teto diário)
  modelmem   memória de acertos por modelo/tarefa para reordenar a escada pelo custo esperado

Um motor = uma pasta (`groq/`, `deepseek/`, `sense/`, `claude/`), cada uma com suas chaves (`*keys`/`claudemotor`) e seu agente
(`*_agent`: o laço de ferramentas). Para acrescentar um motor, crie a pasta e ligue-o em `agent.py` (veja ARCHITECTURE.md, "Como acrescentar um motor").

Depende só de `core`.
"""
