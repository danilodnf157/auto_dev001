# Segurança

## Relatar uma vulnerabilidade

**Não abra issue pública.** Use o relato privado do GitHub: na aba **Security** do repositório, clique em **Report a vulnerability** (quem mantém o projeto precisa ter ligado *Private vulnerability reporting* em Settings > Code security). Conte o que acontece, como reproduzir e o impacto. Responderemos o quanto antes e daremos o crédito, se você quiser.

## O que o AutoDev promete (e testa)

- O painel escuta **só em `127.0.0.1`** e recusa clientes que não sejam locais.
- As chaves de API ficam em `~/.autodev/*.json` com permissão 600, fora de qualquer repositório. A visão normal mostra só a máscara. A chave inteira só sai por pedido explícito da própria tela (cabeçalho `x-autodev-intent` e `Host` local), sem cache e sem log.
- A montagem do repositório (`autodev release`) recusa terminar se achar chave de API ou caminho pessoal.
- O site de download é estático e não coleta dados.

## O que fica por sua conta

- Os motores de IA recebem o código das tarefas que você manda trabalhar. Escolha os motores de acordo com o que pode sair da sua máquina.
- O arquivo "Baixar todas as chaves" contém segredos: guarde com cuidado.
- A caixa-preta (`autodev bundle`) guarda tarefas e conversas do projeto: revise antes de compartilhar.

## Se você publicou uma chave sem querer

Revogue-a **imediatamente** no painel do provedor (DeepSeek, Groq, SenseNova, Anthropic) e crie outra. Apagar o commit não basta: o histórico do git e cópias continuam existindo.
