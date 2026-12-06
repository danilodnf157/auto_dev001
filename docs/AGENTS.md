# AutoDev — instruções do workspace

Este workspace usa o **AutoDev** (`autodev/`, comando `./bin/autodev`): um laço autônomo onde o **código** escolhe a tarefa, monta o contexto, roda os testes e faz o merge; o modelo só edita arquivos num worktree descartável.

## Regras para qualquer agente que trabalhe aqui
1. **Nada está "pronto" sem prova física.** Só vale o que o AutoDev mediu: teste rodado, exit code 0, contagem de testes lida do runner, evidência em `.autodev/<projeto>/evidence/`. Nunca escreva "100% concluído" em documentos.
2. **Teste primeiro.** O teste nasce vermelho (falha sem a implementação) e só então o código é escrito. Valores esperados são escritos à mão, nunca recalculados com o código testado. Não edite testes para fazê-los passar.
3. **Tarefas pequenas** (≤3 arquivos, ~150 linhas), com contrato exato e critérios concretos.
4. **Ligado ou não existe.** Módulo que ninguém usa no fluxo do produto é lixo, mesmo com teste verde.
5. Se faltar conhecimento ou material, estude/baixe (tarefa `research`, licenças livres, relatório com fontes) em vez de inventar.
6. **Regra imutável (código, não prompt):** todo produto web tem o botão de Feedback em todas as páginas + servidor que guarda (veja `autodev check`). Nunca edite `*autodev_feedback*`.
6b. **Regra imutável #2 — erros visíveis:** todo produto web carrega `autodev-errors.js` (painel vermelho com o erro real de JS/rede/API; `autodev check --apply` instala). Nunca edite `*autodev-errors*`. Erro tratado pelo produto: mostre a mensagem real e chame `window.AutodevErrors.report(...)`.
6c. **"Pronto" = requisitos (R-xx) core atendidos com evidência + sonda de uso real limpa** (`.autodev/<projeto>/requirements.json`). Toda tarefa cita o requisito que avança; nunca crie painel com o estado do AutoDev dentro do produto; integração com chave de API exige tela de configuração + "Testar conexão" + erro visível; modo manual e modo por IA são requisitos separados.
7. Cada projeto fica em `projetos/<nome>/` com `autodev.json` (comandos de teste) e `CONTEXT.md` (resumo honesto, ≤1 página).

**Sugestões do dono:** a caixa do app (`autodev/suggestions.py`) vira requisito core + tarefas na fila entre uma tarefa e outra; trate `origin: sugestao:S-xx` como pedido direto do dono (vale mais que o seu gosto).

**Memória:** antes de agir leia `.autodev/<projeto>/HANDOFF.md` e `autodev memory show`. Decisões fixadas (📌) são do dono: não as contrarie; se discordar, registre `supersede` com motivo. Aprendizado geral vai para a memória global (`autodev memory add --global`), padrões de arquitetura incluídos.

**Vários projetos ao mesmo tempo:** tela Orquestrador do app (`autodev/orchestrator.py`): vagas (padrão 2), fila de espera que avança sozinha, git serializado por trava (`project.repo_lock`), cota compartilhada. A interface não usa emojis (ícones SVG) e `autodev/tests/test_ui.py` guarda isso.

**Chaves Groq / sem parar:** botão Motores do app (`autodev/groqkeys.py`, `groq_agent.py`, `runopts.py`): chaves em `~/.autodev/groq.json` (600, fora do git; nunca copie chave para repositório, log ou relatório); o limite do Groq é por organização, não por chave. Com o Groq ligado, `groqbrain.py` mede os limites por modelo (cabeçalhos x-ratelimit), fatia pedido e pacote para caber, escala para os modelos fortes depois das primeiras tentativas e aprende com os vereditos reais em `routing.json`.

`autodev app` (ou o ícone AutoDev) abre o painel ao vivo; `autodev bundle` gera a caixa-preta (.zip) para diagnóstico — veja `COMANDOS.txt`.

## Comandos
`autodev do "ideia"` (planeja + executa + avalia) · `autodev run` · `autodev status` · `autodev dashboard` · `autodev study "tema"` · `autodev verify` — veja `COMANDOS.txt`.

**Aprender com erros:** `autodev/learning.py` — falha de ambiente (cota/modelo/rede) nunca vira triagem nem lição; classes de erro repetidas geram UMA dica curta só na fase certa, e o livro mede se ela ajudou (senão é aposentada). Não adicione lições em prosa para compensar: mude a abordagem via triagem.

**Prioridade:** `autodev/priority.py` ordena a fila por valor (core>extra, falhou>parcial, destrava, fecha requisito, anti-acúmulo), faz checkpoint de avaliação a cada 12 tarefas e planeja requisito core sem tarefa. Não ordene tarefas à mão: se a ordem estiver errada, corrija o status do requisito ou a decisão.

**Prova de requisitos:** `requirements.verification_slice` + `planner.assess` provam poucos requisitos por avaliação (o avaliador executa o cenário no navegador e declara `executado`); sem execução não é `atendido` e "pronto" exige todos provados. Não marque requisito como atendido por leitura de código.

**Claude opcional:** `autodev/claudemotor.py` + `claude_agent.py` (Motores > Claude): quem responde é o Claude Code desta máquina (`claude -p`), pela assinatura logada ou por chave `sk-ant-` (em `~/.autodev/anthropic.json`, 600; nunca copie para repositório, log ou relatório). Não use o Claude do `agy`. Desligado = zero Claude; ligado avalia/tria e escala o código só depois do motor barato falhar, com teto diário medido. Nunca fixe modelo Claude em tarefa à mão; testes nunca chamam o `claude` real.

**Tela de Motores:** janela de ajustes estilo macOS (barra lateral, uma página por motor); sem interruptor ou texto de Gemini (assinatura cancelada). **Node:** `autodev/toolchain.py` troca o Node velho do PATH pelo do nvm; falha de `node --test` é ambiente, não culpa da tarefa.

**Card da lateral:** estado de motor sempre em palavra + cor (`credits.py`: `estado`, `rotulo`, `resumo` curto); cor de motor só pelas variáveis `--e-*` (verde/âmbar/vermelho são de status). **Gemini desligado:** `agent._without_gemini` é a porta única; não devolva cadeia com `gemini-*` "porque não sobrou ninguém".

**Painel lateral:** mostra primeiro o que falta, em palavra + cor; histórico atrás de filtro e busca; nada de texto técnico solto (fica recolhido). Id e nome de função são globais na `ui.html`: não repita (`test_ui_panel.py`).

**SenseNova e Groq:** `autodev/sensekeys.py` + `sense_agent.py` (mesmo laço de ferramentas do Groq, `groq_agent.run_loop`): chaves coladas numa caixa só (prefixo `sk-`/`gsk_`), ordem de reserva Gemini, SenseNova, Groq, pools geral/lite por chave, cota MEDIDA (a API não informa) e aprendizado por veredito. Nunca copie chave para repositório, log ou relatório. A tela mostra o modelo ao vivo e os tokens (`active.model_live`, `tok_task`).

**DeepSeek (motor principal):** `autodev/deepseekkeys.py` + `deepseek_agent.py` (mesmo laço de ferramentas, `groq_agent.run_loop`): pago por token, não por cota; o saldo real vem de `/user/balance` (grátis). Gemini desligado (`runopts.gemini_on`), flash executa e pro planeja/avalia/tria. Mantenha prefixo estável (sistema/ferramentas fixos, histórico sem reescrita) para o cache de prefixo; nunca copie a chave para repositório, log ou relatório. `autodev/modelmem.py` é a memória de acertos por modelo/tarefa/classe: não escolha modelo à mão, o código reordena a escada pelo custo esperado até acertar.

**Economia de tokens:** cascata com verificador de código (grátis primeiro em trabalho pequeno, DeepSeek Flash antes do Pro, escala só se recusar), mascaramento de observações em lote, orçamento em US$ por chamada, leitura de arquivo limitada e trava contra tarefa duplicada (`planner.enqueue(dedupe=True)`). Antes de gastar mais dinheiro, olhe "Onde o dinheiro foi hoje" em Motores; não aumente contexto nem troque para o Pro "por garantia".

**Pings de cota:** `autodev/pings.py` confere por chamada real o que está marcado como esgotado (modelos do agy e chaves Groq/SenseNova); um ping ok vale mais que erro antigo no log. Nunca declare um modelo "sem cota" sem ping recente.

**Autonomia:** `autodev/supervisor.py` (piloto automático, Motores): retoma, reinicia travado e recarrega código novo entre tarefas sozinho; só pede o dono quando 5 reinícios seguidos não trouxeram progresso. Não escreva mensagem que peça "clique em Continuar"; o botão Parar pausa o piloto, Reiniciar/Iniciar o religa.

**Acerto do executor (não desfaça):** o modelo recebe só os testes que FALHARAM, com esperado/obtido (`verify.trim_failure`, e `verify.runner_digest` para o que ele mesmo roda); saída de teste nunca vira "rede/cota" (`diagnose._infra_text`); chamada cortada com mudanças é testada; suíte vermelha roda 2x antes de culpar (`suite_instavel`); sobra de suíte e pasta de mkdtemp não entram no commit; laço = mesmos argumentos E mesma saída; comando em segundo plano não segura a chamada; leitura de arquivo é contígua. Testes: `autodev/tests/test_acerto.py`.

**Harness para modelo fraco (não desfaça):** o "terminei" é conferido por código na MESMA conversa (`groq_agent` + `gate` do runner, até 3 voltas, sem gastar o tempo do modelo); `editing.py` faz a troca tolerante a espaços, mostra o trecho mais parecido e recusa edição que quebra a sintaxe; `testcheck.py` aceita vermelho por export que a tarefa vai criar e barra teste frágil (git, runner dentro do teste, linha de import congelada); o raciocínio do SenseNova volta na conversa; prazo da chamada esgotado é "timeout", nunca "rede" (como rede, a chamada recomeçava do zero por horas). Ganho de acerto se mede com `autodev/bench.py` (A/B pareado, mesmo modelo), não se presume. Testes: `autodev/tests/test_harness.py`.

**Rodar produto em todo projeto (não desfaça):** `project.detect_product` descobre sozinho, a cada carga do projeto e sem escrever no disco, se há algo para abrir (node = `web`; python ou só `.html` = `web-lite`; `"product": false` desliga; o que o dono escreveu em `autodev.json` vale mais). Antes só o `init` detectava e só entendia node, por isso só o gamecraft tinha o botão. `autodev play [nome]` (`autodev/play.py`) sobe o produto de todos; `visual.start_product` também exporta `PORT`. Testes: `test_product_run.py`, `test_play.py`.

**Chaves à vista do dono:** `autodev/keyvault.py` + `POST /api/keys/export` (cabeçalho `x-autodev-intent`, `Host` local, sem cache, nunca em log): Mostrar/Copiar por chave e Baixar todas (.txt/.json) em Motores; o .txt volta inteiro pela caixa "Adicionar chaves". A visão normal continua mascarada. Teste: `test_keyvault.py`.

**Montar o repositório:** `autodev release [--out PASTA]` (`autodev/release.py`, modelos em `templates/release/`) gera README, LICENSE MIT, guias da comunidade, `.github/`, lançadores Linux/Windows(WSL), `site/` (início, manual, comunidade) e `scripts/`; recusa montar com chave/caminho pessoal e nunca apaga pasta que não é sua. **Nenhum pacote fica no git**: `scripts/build-packages.py` (`autodev/packaging.py`, Python 3.8+) gera tar.gz/zip, versão e SHA-256 do código do repositório a cada build e `scripts/build-site.mjs` monta `dist/` com links vindos de variáveis de ambiente (`REPO_URL` etc., ver `.env.example`); o Netlify roda os dois a cada push, por isso o link de download se atualiza sozinho. Publicar é passo do dono. Testes: `test_release.py` (inclui "mudou o repositório, mudou o link").

**Interface medida, não presumida (não desfaça):** todo produto com páginas (node, python ou HTML estático) recebe POR CÓDIGO a base `autodev-ui.css` (`autodev/templates/design/`, regra imutável `ui` em `invariants.py`; especificidade zero, o CSS do produto sempre vence; nunca edite `*autodev-ui*`). Ela só é linkada se o servidor realmente a serve (senão vira tarefa); `invariants.ensure` e o fim de cada tarefa que mexe em tela aplicam sozinhos. `autodev/uiquality.py` mede num navegador real em 390/768/1280 px (controle cru, rolagem horizontal, alvo pequeno, texto quebrado palavra por palavra, "Carregando..." preso, contraste, rótulo/título/lang/viewport); os achados entram na sonda (`probe.run`): `overflow_horizontal` e `controle_cru` são graves e rebaixam o requisito da tela. O construtor recebe `uiquality.GUIDE` só quando a tarefa mexe em HTML/CSS; `planner.RULES/POLICY` deixam corrigir defeito de interface MEDIDO (antes proibiam "polir"). `autodev ui [--apply]` mede um projeto sem gastar modelo. Não afrouxe a medição para fazer produto passar: corrija o produto. Testes: `test_uiquality.py`.
