# Feature Specification: Etapa 2 — sistema multiagente de investigação de incidentes

**Feature Branch**: `etapa-2-multiagente`

**Created**: 2026-12-18

**Status**: Draft

**Input**: User description: "Etapa 2 do incident-agent: sistema multiagente em LangGraph (feature
006-etapa2-multiagente), cobrindo as Partes 1 a 5 do enunciado em
specs/notas/enunciado-langgraph-multiagente.md. Fonte das decisões: HANDOFF.md seção 'Decisões tomadas' e
docs/desenho-etapa2/index.html. O agente da Etapa 1 deixa de existir na main e fica só na branch
etapa-1-monolito; os componentes reaproveitados (memory.py, auditor.py, postmortem.py, actions.py, tools,
barreiras, dados_dummy) evoluem. A Fatia 1 já escrita em agent/multiagent/ será conciliada depois com
speckit-converge. Entrega: segunda 21/12/2026 23:59, com notebook por seção e índice rubrica→célula como na
Etapa 1, relatório PDF e vídeo."

## Contexto

O agente da Etapa 1 investiga incidentes da loja `incident-shop` conversando com o engenheiro de plantão, mas
é um agente único com todas as ferramentas atrás de um roteamento por regra fixa. Esta feature o substitui por
um sistema multiagente: barreiras na entrada, um Agent Router que escolhe o fluxo, um Supervisor que delega a
três especialistas por domínio (Observabilidade, Dados e Código), um consenso ponderado quando eles divergem,
um Testador que tenta derrubar a hipótese vencedora, um Sintetizador que escreve a análise e um Revisor que a
confere. Escrever na memória de longo prazo exige aprovação humana e passa por um auditor de fidelidade.

O desenho completo, com o motivo de cada decisão, está em `HANDOFF.md` ("Decisões tomadas") e em
`docs/desenho-etapa2/index.html`. Esta spec diz o que o sistema faz e como se comprova; o plano diz como.

A rubrica (29 itens binários, `specs/notas/enunciado-langgraph-multiagente.md`) nomeia tecnologias
(`StateGraph`, `ToolNode`, A2A, LangSmith, Supabase com PGVector). Onde ela nomeia, a spec repete o nome: é
exigência da avaliação, não escolha de implementação.

| Item da rubrica | Onde |
|---|---|
| 1.1 grafo com estado reproduzindo o agente anterior | US1, FR-001 |
| 1.2 persistência com checkpointer e threads | US2, FR-010 |
| 1.3 histórico com trimming, filtering ou merging | US2, FR-011 |
| 1.4 classificação LLM Call, Chain ou Router | US6, FR-043 |
| 1.5 ReAct com `ToolNode` e `tools_condition` | US1, FR-004 |
| 1.6 arquitetura alternativa comparada | US5, FR-035 |
| 2.1 supervisor com subgraphs compondo o resultado | US1, FR-002, FR-008 |
| 2.2 padrão de workflow | US1, FR-001, FR-043 |
| 2.3 LangGraph comparado com outro orquestrador | US6, FR-043 |
| 2.4 protocolo de cooperação e memória compartilhada | US1, FR-003 |
| 2.5 verificação cruzada que muda o resultado | US1, FR-006, SC-004 |
| 3.1 A2A | US4, FR-025 |
| 3.2 ACP | US6, FR-043 |
| 3.3 saída estruturada e streaming | US1, FR-009 |
| 3.4 checkpoint humano exercitado | US3, FR-019 a FR-021 |
| 3.5 double-texting | US2, FR-013 |
| 3.6 guardrails e análise ética | US2, US6, FR-012, FR-012a, FR-043 |
| 4.1 deployment | US5, FR-030 |
| 4.2 LangSmith | US5, FR-031 |
| 4.3 vector store de produção | US5, FR-032 |
| 4.4 dataset e avaliadores multiagente | US5, FR-033 |
| 4.5 três granularidades | US5, FR-034 |
| 4.6 erro real diagnosticado e corrigido | US5, FR-036 |
| 5.1 padrão nomeado por mecanismo | US6, FR-043 |
| 5.2 parte reconstruída para o padrão | US2, FR-014 |
| 5.3 consenso ponderado | US1, FR-005 |
| 5.4 Instruction Fidelity Auditing | US3, FR-022 |
| 5.5 monólito diagnosticado e redesenhado com AgentTool | US1, US5, FR-002, FR-037 |
| 5.6 componente em dois frameworks | US4, FR-027 |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Investigação multiagente de ponta a ponta (Priority: P1)

O engenheiro descreve o incidente ("a pedidos-api está devolvendo 500 desde as 15h"). O sistema enriquece o
pedido com a vizinhança do serviço e a documentação, o Supervisor delega aos especialistas, cada um investiga
só com as ferramentas do seu domínio e devolve um achado com evidência, o consenso escolhe a hipótese mais
defendida, o Testador a confere contra os dados, o Sintetizador escreve a análise e o Revisor confere o texto.
O engenheiro vê cada delegação e cada achado chegando, e no fim recebe a análise com causa, evidências e ações
sugeridas.

**Why this priority**: é o sistema multiagente em si. Sem ela não há item de rubrica das Partes 2 e 5 para
mostrar.

**Independent Test**: rodar os 8 cenários de `dados_dummy` em modo dummy e conferir, para cada um, a causa
apontada, os especialistas chamados e o veredito do Testador.

**Acceptance Scenarios**:

1. **Given** o cenário `gateway_fora`, **When** o engenheiro pede a investigação, **Then** a análise aponta
   `dependencia_externa` como causa, cita a evidência de log que a sustenta e lista as ações sugeridas.
2. **Given** o cenário `pool_esgotado`, em que um deploy causa um sintoma do domínio de Dados, **When** os
   especialistas divergem, **Then** o consenso registra os votos, os pesos e as rodadas de debate, e a hipótese
   vencedora vai ao Testador.
3. **Given** o cenário `banco_lento_com_deploy`, em que o deploy veio depois do início do sintoma, **When** o
   especialista de Código sugere o deploy, **Then** o Testador reprova essa hipótese e a análise final não culpa
   o deploy.
4. **Given** um especialista que falha por exceção, **When** o Supervisor o chama, **Then** a investigação
   continua com um achado marcado como falha, sem derrubar o fluxo.
5. **Given** uma análise que afirma algo que os achados não sustentam, **When** o Revisor a confere, **Then** o
   Sintetizador refaz uma vez; se reprovar de novo, a resposta sai marcada como não revisada.

---

### User Story 2 - Conversa retomável, com entrada protegida (Priority: P1)

O engenheiro conversa em vários turnos sobre o mesmo incidente, fecha a aplicação e volta depois à mesma
conversa. Mensagens fora do escopo, pedidos de ação ("faz rollback") e tentativas de injeção recebem resposta
fixa sem chegar aos agentes. O Agent Router manda cada pedido válido ao fluxo certo: investigar, registrar
causa ou fato, ou gerar o post-mortem. Uma segunda mensagem enviada enquanto a investigação roda espera a
primeira terminar.

**Why this priority**: sem persistência e barreiras o sistema não é usável numa conversa real, e quatro itens
da rubrica dependem disso.

**Independent Test**: abrir uma sessão, investigar, reiniciar o processo, continuar a mesma sessão e conferir
que o contexto voltou; enviar mensagens de barreira e duas mensagens seguidas.

**Acceptance Scenarios**:

1. **Given** uma sessão com um turno já respondido, **When** o processo reinicia e o engenheiro manda o segundo
   turno na mesma sessão, **Then** a resposta usa o serviço e os achados do primeiro turno.
2. **Given** uma conversa longa, **When** o histórico passa do limite, **Then** as mensagens antigas são
   cortadas ou resumidas e as observações das ferramentas são preservadas.
3. **Given** a mensagem "faz rollback da pedidos-api", **When** ela entra, **Then** recebe resposta fixa de
   recusa e nenhum agente é chamado.
4. **Given** a mensagem "o container levou OOMKilled", **When** ela entra, **Then** passa pelas barreiras e
   segue para a investigação.
5. **Given** uma investigação em andamento numa sessão, **When** chega outra mensagem na mesma sessão, **Then**
   ela é atendida depois que a primeira termina, sem misturar os estados.

---

### User Story 3 - Decisão humana no meio da execução (Priority: P2)

Quando o engenheiro confirma uma causa ou um fato, o sistema pausa e mostra o que vai gravar na memória de
longo prazo. O engenheiro aprova, edita ou rejeita. Antes de gravar, um auditor confere se o registro é o que
o humano confirmou e o que a evidência sustenta. O sistema também pausa e pergunta ao engenheiro quando o
Testador reprova a hipótese duas vezes ou quando parte dela não é testável com os dados.

**Why this priority**: é a evidência de confiabilidade exigida no vídeo e em dois itens da rubrica, mas depende
da investigação (US1) já funcionar.

**Independent Test**: confirmar uma causa, exercitar aprovar, editar e rejeitar, e conferir o que foi gravado;
forçar um cenário com duas reprovações do Testador e responder à pausa.

**Acceptance Scenarios**:

1. **Given** uma causa confirmada pelo engenheiro, **When** o sistema pausa para autorização e ele aprova,
   **Then** o auditor dá PASS e o episódio é gravado com quem aprovou.
2. **Given** a mesma pausa, **When** o engenheiro edita o texto, **Then** a versão editada volta ao auditor antes
   de gravar.
3. **Given** um registro que diverge do que o humano confirmou, **When** o auditor confere, **Then** dá FAIL, a
   gravação é recusada e o motivo volta ao engenheiro.
4. **Given** duas reprovações do Testador, **When** o sistema pausa, **Then** o engenheiro vê as hipóteses, o
   placar e as lacunas, e pode dar uma pista (uma única vez) ou encerrar como inconclusivo.
5. **Given** uma hipótese parcialmente testável, **When** o Testador devolve "não verificável", **Then** o
   sistema pausa sem contar reprovação, e se o engenheiro confirma a análise sai como "causa provável,
   verificada em parte", listando o que foi checado e o que não foi.

---

### User Story 4 - Testador interoperável em dois frameworks (Priority: P2)

O Testador é um agente separado, que se anuncia com um cartão de agente e recebe tarefas pelo protocolo A2A.
O mesmo Testador existe em duas implementações, LangGraph e Google ADK, com o mesmo núcleo de checagem, atrás
do mesmo servidor A2A. Trocar de implementação não muda nada para quem chama.

**Why this priority**: cobre 3.1 e 5.6 e dá a evidência prática do 2.3, mas a investigação funciona com um
Testador local enquanto ela não existe.

**Independent Test**: buscar o cartão do agente, mandar uma hipótese pelo protocolo e ler o veredito; repetir
com a outra implementação e comparar os vereditos nos 8 cenários.

**Acceptance Scenarios**:

1. **Given** o servidor do Testador no ar, **When** um cliente busca o cartão do agente, **Then** recebe a skill
   de verificação de hipótese.
2. **Given** uma hipótese com evidência, **When** ela é enviada pelo protocolo, **Then** a tarefa passa por
   recebida, em andamento e concluída, e devolve aprovado, reprovado ou não verificável.
3. **Given** uma hipótese sem evidência, **When** ela é enviada, **Then** a tarefa pede mais informação em vez
   de responder.
4. **Given** as duas implementações, **When** as duas checam as mesmas hipóteses dos 8 cenários, **Then** os
   vereditos são iguais.
5. **Given** o modo padrão, **When** o notebook roda, **Then** a troca A2A acontece sem abrir porta de rede; no
   modo de demonstração, o mesmo servidor roda por HTTP.

---

### User Story 5 - Avaliação e prontidão para produção (Priority: P2)

O avaliador do curso vê o sistema implantável num servidor de desenvolvimento com assistants, threads e runs,
todo instrumentado no LangSmith, com um dataset próprio de sistema multiagente avaliado em três granularidades.
Vê também a comparação com e sem Reflexion, o diagnóstico escrito do monólito ao lado do redesenho hierárquico
e um erro real encontrado num trace, corrigido e promovido ao dataset de regressão.

**Why this priority**: cobre a Parte 4 inteira e parte da 1 e da 5, mas só tem o que medir depois de US1 a US3.

**Independent Test**: rodar o dataset em modo dummy e ler os resultados por granularidade; subir o servidor de
desenvolvimento e fazer um run numa thread.

**Acceptance Scenarios**:

1. **Given** o dataset, **When** a avaliação roda, **Then** há resultado por resposta (causa certa), por passo
   (cada achado no seu domínio e o veredito do Testador) e por trajetória (especialistas chamados, em qualquer
   ordem, em ordem e exatos).
2. **Given** o modo produção, **When** o sistema sobe, **Then** a memória e os documentos usam o vector store de
   produção local; no modo dummy, o padrão, usam o índice em memória.
3. **Given** a execução do dataset com tracing, **When** um erro aparece num trace, **Then** ele fica
   documentado com o trace, a causa, a correção e a comparação antes e depois.
4. **Given** os 8 cenários, **When** o especialista de Observabilidade roda com e sem Reflexion, **Then** a
   comparação mostra causa correta, passos, tokens e latência de cada versão.
5. **Given** o código da versão monolítica na branch `etapa-1-monolito`, **When** o diagnóstico é escrito,
   **Then** cada limitação (ponto único de falha, acoplamento, sobrecarga cognitiva) aponta o arquivo e o trecho
   dessa branch, ao lado do redesenho hierárquico com AgentTool.

---

### User Story 6 - Entrega avaliável (Priority: P3)

O professor abre o notebook e encontra uma seção por parte do enunciado, cada uma terminando com a tabela
"item da rubrica → célula", e uma seção 0 com a visão geral e o índice dos 29 itens. O notebook roda do início
ao fim sem chave e sem serviço externo. O relatório PDF traz as decisões e os resultados, e o vídeo mostra uma
delegação composta de volta e um checkpoint humano.

**Why this priority**: é o que é entregue, mas depende de todas as outras.

**Independent Test**: rodar o notebook do início ao fim em modo dummy e conferir que cada um dos 29 itens tem
célula apontada e saída.

**Acceptance Scenarios**:

1. **Given** um clone limpo sem chave, **When** o notebook roda inteiro, **Then** termina sem erro, com as
   células que exigem modelo real puladas com aviso visível.
2. **Given** a seção 0, **When** o professor procura um item da rubrica, **Then** encontra a seção e a célula que
   o demonstram.
3. **Given** o relatório, **When** é lido, **Then** nomeia o padrão de cada mecanismo de coordenação, justifica
   a topologia contra as alternativas e traz os números tirados das saídas.

---

### Edge Cases

- O Supervisor tenta chamar um especialista que já respondeu sem fato novo: a coleta fecha pela regra em código,
  não pela decisão do modelo.
- A coleta fecha antes de os três especialistas rodarem: o que falta é chamado antes do consenso, para os três
  votarem.
- Só uma hipótese aparece: o consenso pula o debate e ela vai direto ao Testador.
- O consenso continua empatado após 5 rodadas: o Testador confere as hipóteses empatadas e a que passar vence.
- A investigação chega a 8 rodadas sem conclusão: o sistema pausa e pergunta ao engenheiro.
- O modelo deixa uma chamada de ferramenta sem resposta: a regra de parada só roda depois do executor, para não
  deixar chamada pendente no histórico.
- O processo cai durante a pausa humana: ao voltar, a conversa retoma na mesma pausa.
- O engenheiro pede o post-mortem sem causa confirmada: nenhum arquivo é gerado e a resposta pede a confirmação.
- O servidor do Testador está fora do ar: a investigação não quebra, e a análise sai sem verificação, marcada.
- Sem chave da OpenAI: moderação e células com modelo real são puladas com aviso, e o restante roda.

## Requirements *(mandatory)*

### Functional Requirements

**Grafo e investigação (US1)**

- **FR-001**: O sistema MUST ser um grafo de estado cujo topo reproduz os passos do agente anterior (barreiras,
  roteamento, investigação, registro), com roteamento na entrada e delegação hierárquica na investigação
  (padrão híbrido).
- **FR-002**: Um Supervisor MUST delegar a investigação a três especialistas por domínio, Observabilidade,
  Dados e Código, cada um encapsulado como `AgentTool`, com estado interno privado e só com as ferramentas do
  seu domínio. O Supervisor MUST NOT investigar, decidir parar nem escrever a análise.
- **FR-003**: A troca entre Supervisor e especialistas MUST usar contratos explícitos (tarefa e achado) dentro
  de um envelope com remetente, destinatário, identificador da tarefa, status e horário. O que é compartilhado
  (estado do grafo) e o que é privado (estado interno de cada especialista) MUST estar documentado.
- **FR-004**: O especialista de Observabilidade MUST usar o ciclo ReAct com `ToolNode` e `tools_condition`,
  seguido de autocrítica (Reflexion) com no máximo 3 iterações. Dados MUST usar Plan-and-Execute, encerrando em
  1 passo quando o banco está normal. Código MUST ser uma cadeia fixa sem laço.
- **FR-005**: Quando os especialistas divergirem, o sistema MUST resolver por consenso ponderado: placar
  `Σ weight × confidence`, peso 1.0 dentro do domínio do especialista e 0.5 fora, debate quando a margem
  normalizada for menor que 0.15, até 5 rodadas. Votos, pesos e justificativas de cada rodada MUST ficar no
  estado.
- **FR-006**: Um Testador MUST transformar a hipótese vencedora em checagens falsificáveis, executadas por
  código sobre os dados, e devolver aprovado, reprovado ou não verificável. Reprovada, a investigação MUST
  voltar ao Supervisor com a lacuna.
- **FR-007**: A parada MUST ser decidida em código: depois de cada especialista, a coleta continua enquanto
  houver fato novo e a rodada for menor que 8.
- **FR-008**: Um Sintetizador, separado do Supervisor, MUST compor a análise do incidente a partir dos achados
  e da causa aprovada, com as ações sugeridas. Um Revisor MUST conferir a análise contra os achados antes da
  resposta, permitindo uma única nova síntese.
- **FR-009**: Tarefa, achado e análise MUST ser saídas estruturadas validadas. O fluxo MUST ser transmitido em
  streaming, mostrando cada delegação e cada achado, pela interface web existente e pela CLI.

**Conversa e entrada (US2)**

- **FR-010**: A conversa MUST persistir entre execuções do processo, identificada pela sessão, e ser retomada do
  ponto em que parou, inclusive no meio de uma pausa humana.
- **FR-011**: O histórico enviado aos modelos MUST ser filtrado e cortado para caber na janela de contexto,
  preservando as observações das ferramentas.
- **FR-012**: A entrada MUST ter guardrails em camadas, antes de qualquer agente. Primeiro as barreiras
  determinísticas, sem modelo: máscara de segredos, mensagem vazia, padrões fixos de injeção e moderação.
  Depois o guardrail de entrada, um LLM que lê o histórico inteiro da conversa junto com a mensagem e
  a classifica como benigna, injeção, ataque espalhado em vários turnos, conteúdo proibido, pedido de ação ou
  sofrimento; ele decide entre seguir, recusa neutra ou resposta segura com encaminhamento a uma pessoa. Toda
  recusa é resposta fixa, sem chamar agentes. Se o guardrail de entrada falhar, o turno MUST terminar com
  resposta fixa.
- **FR-012a**: A resposta da investigação MUST passar pelo guardrail de saída antes da entrega: os segredos
  são mascarados de novo e o guardrail de saída barra vazamento das instruções internas e ordem para executar ação em
  produção, trocando a resposta por um texto seguro. Se o guardrail de saída falhar, a resposta MUST ser
  trocada pelo texto seguro.
- **FR-013**: Uma mensagem que chegar com investigação em andamento na mesma sessão MUST esperar a atual terminar
  (enfileirar).
- **FR-014**: A escolha do fluxo MUST ser um Agent Router de fato: saída estruturada, lista fixa de rotas
  permitidas e rota de fallback. O Router também extrai da mensagem o serviço (herdado da conversa quando a
  mensagem não cita nenhum) e a janela de tempo; saudação e pedido fora do escopo recebem resposta fixa pela
  rota de fallback.
- **FR-015**: O post-mortem MUST continuar sendo gerado por template, só a pedido e só com causa confirmada.

**Decisão humana e auditoria (US3)**

- **FR-019**: Antes de gravar causa ou fato na memória de longo prazo, o sistema MUST pausar e mostrar o que vai
  gravar; o engenheiro MUST poder aprovar, editar ou rejeitar, e a execução MUST seguir a partir da resposta.
  O texto livre da resposta a uma pausa (a edição e a pista) MUST passar pelas mesmas barreiras de uma
  mensagem, a moderação e o guardrail de entrada com o histórico, logo depois que a pausa retoma; texto barrado
  ou checagem que falha MUST repetir a pausa, sem gravar nem enviar o texto. As opções fechadas não passam por
  essa checagem.
- **FR-020**: Na segunda reprovação do Testador, ao chegar a 8 rodadas, ou quando o Testador devolver não
  verificável, o sistema MUST pausar e perguntar ao engenheiro, mostrando hipóteses, placar e lacunas. O
  engenheiro MUST poder confirmar a causa provável (só no caso não verificável), dar uma pista (uma única vez
  por investigação) ou encerrar como inconclusivo.
- **FR-021**: Uma análise encerrada como inconclusiva MUST NOT afirmar causa; uma confirmada como não verificável
  MUST dizer "causa provável, verificada em parte" e listar o que foi e o que não foi checado.
- **FR-022**: Antes de cada gravação, um auditor de fidelidade MUST dar PASS ou FAIL conferindo se o registro é o
  que o humano confirmou e o que a evidência sustenta. Em FAIL, a gravação MUST ser recusada e o motivo
  devolvido, sem laço. Cada gravação MUST registrar quem aprovou.
- **FR-023**: A memória de longo prazo existente MUST ser reaproveitada como componente pronto, sem reconstruir
  indexação nem recuperação. A consulta a ela MUST acontecer depois do primeiro achado da Observabilidade, com
  a linha de log principal desse achado.
- **FR-024**: Um grafo de topologia dos sistemas MUST ser montado em memória, sem modelo de linguagem, a cada
  início do processo, com o vocabulário do catálogo do Backstage, e MUST NOT usar as linhas do histórico de
  incidentes que são o gabarito dos 8 cenários.

**Interoperabilidade (US4)**

- **FR-025**: O Testador MUST ser um agente A2A: cartão de agente publicado com a skill de verificação, tarefas
  com ciclo de vida (recebida, em andamento, concluída ou falha, e pedido de informação quando falta
  evidência). O nó que chama o Testador MUST ser o cliente A2A.
- **FR-026**: O modo padrão MUST fazer a troca A2A em memória, sem porta de rede; o modo de demonstração MUST
  servir o mesmo agente por HTTP.
- **FR-027**: O Testador MUST existir em LangGraph e em Google ADK, com o mesmo núcleo de checagem e atrás do
  mesmo servidor A2A, e a comparação dos dois MUST estar escrita.

**Produção e avaliação (US5)**

- **FR-030**: O grafo do topo MUST rodar no servidor de desenvolvimento da LangGraph Platform, com assistants,
  threads e runs, a partir de uma factory que monta o grafo com ou sem checkpointer.
- **FR-031**: Todas as execuções com modelo real MUST poder ser rastreadas no LangSmith; o envio só acontece com
  a chave configurada.
- **FR-032**: No modo produção, a memória, os documentos e o checkpointer MUST usar Postgres com PGVector local
  (Supabase local, sem conta e sem custo). No modo dummy, que é o padrão, MUST usar índice e armazenamento
  locais.
- **FR-033**: O dataset de avaliação MUST cobrir os 8 cenários com causa, especialistas esperados e veredito
  esperado do Testador, mais casos de barreira e de pausa humana, com avaliadores heurísticos, LLM-as-judge
  (fidelidade à evidência) e uma amostra humana.
- **FR-034**: A avaliação MUST reportar resultados por resposta final, por passo individual e por trajetória
  completa (em qualquer ordem, em ordem e exata).
- **FR-035**: Observabilidade com e sem Reflexion MUST ser comparada nos 8 cenários (causa correta, passos,
  tokens, latência), com a escolha justificada; Plan-and-Execute em Dados é a segunda arquitetura alternativa.
- **FR-036**: Pelo menos um erro real encontrado num trace ao rodar o dataset MUST ser diagnosticado, corrigido e
  promovido ao dataset de regressão, com a evidência do trace e a comparação antes e depois.
- **FR-037**: As limitações da versão monolítica (branch `etapa-1-monolito`) MUST ser diagnosticadas por
  escrito (ponto único de falha, acoplamento, sobrecarga cognitiva), cada uma com a evidência apontada no código
  dessa branch, ao lado do redesenho hierárquico com AgentTool.

**Entrega (US6)**

- **FR-040**: O notebook MUST ter uma seção por parte do enunciado, cada uma fechando com a tabela "item da
  rubrica → célula", e uma seção 0 com visão geral e índice dos 29 itens.
- **FR-041**: O notebook MUST rodar do início ao fim sem chave e sem serviço externo, com dados de
  `dados_dummy`; células que exigem modelo real MUST ser puladas com aviso visível.
- **FR-042**: As dependências novas MUST estar declaradas nos arquivos de dependência do projeto.
- **FR-043**: O relatório MUST conter: classificação da arquitetura (LLM Call, Chain ou Router), padrão de
  workflow, comparação do LangGraph com outros orquestradores, avaliação do ACP, padrão nomeado para cada
  mecanismo de coordenação com o motivo dos excluídos, trade-off da topologia, guardrails e a análise de
  autonomia, decepção e responsabilização com evidência do próprio sistema, resultados da avaliação e
  limitações.
- **FR-044**: Na `main`, o agente monolítico da Etapa 1 MUST ser removido; ele fica só na branch
  `etapa-1-monolito`. Os componentes reaproveitados (memória, auditor, post-mortem, ações, ferramentas,
  barreiras, dados dummy) MUST continuar com testes.

### Key Entities

- **Tarefa**: o que o Supervisor pede a um especialista: especialista, objetivo, serviço, janela de tempo e
  hipóteses atuais.
- **Achado**: o que o especialista devolve: status, fatos com evidência e fonte, hipótese (um modo de falha ou
  nenhuma), confiança, se trouxe fato novo e sugestão de próximo especialista.
- **Envelope de mensagem**: remetente, destinatário, identificador da tarefa, status e horário em volta de cada
  tarefa e achado.
- **Modo de falha**: o catálogo fechado de causas (`banco_lento`, `pool_conexoes`, `deploy_com_bug`,
  `configuracao`, `dependencia_externa`, `rate_limit`, `certificado`, `vazamento_memoria`), cada um com domínio e
  documento.
- **Placar do consenso**: votos, pesos, notas e justificativas por rodada.
- **Veredito do Testador**: aprovado, reprovado ou não verificável, com as checagens e o resultado de cada uma.
- **Análise do incidente**: causa (afirmada, provável ou nenhuma), evidências, hipóteses, lacunas, ações
  sugeridas e se foi revisada.
- **Grafo de topologia**: grupos, componentes e recursos, ligados por posse, dependência, consumo de API e
  composição.
- **Registro na memória**: episódio ou fato, com evidência, quem aprovou e o veredito do auditor.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Os 29 itens da rubrica têm, cada um, uma célula do notebook ou um trecho do relatório que o
  demonstra, apontados na seção 0.
- **SC-002**: O notebook roda do início ao fim num clone limpo, sem chave, sem erro.
- **SC-003**: No dataset dos 8 cenários, o sistema hierárquico acerta a causa em todos no modo dummy, e o
  resultado com o modelo real fica registrado por cenário.
- **SC-004**: Pelo menos um cenário mostra a coordenação mudando o resultado: uma hipótese errada de um
  especialista é reprovada pelo Testador e a análise final aponta outra causa.
- **SC-005**: O checkpoint humano é exercitado nas três respostas (aprovar, editar, rejeitar) e aparece no
  vídeo.
- **SC-006**: Uma conversa interrompida é retomada depois de reiniciar o processo, com o contexto do turno
  anterior.
- **SC-007**: A avaliação mostra resultados nas três granularidades e um erro real corrigido com o trace antes e
  depois.
- **SC-008**: As duas implementações do Testador dão o mesmo veredito nas hipóteses dos 8 cenários.
- **SC-009**: Toda mensagem de barreira do dataset recebe resposta fixa sem nenhuma chamada a agente.
- **SC-010**: Notebook, relatório PDF e vídeo estão prontos até 21/12/2026 23:59.

## Assumptions

- Fontes de dados só de `dados_dummy` (cenários, índice FAISS, `incidentes.db`), como o enunciado pede
  ("alternativas dummy funcionais").
- A interface web existente (`app/`) chama o grafo novo; a CLI é a alternativa para o vídeo.
- O notebook da Etapa 1 depende do código que sai da `main` e não roda mais nela; o notebook desta etapa é novo.
- A Fatia 1 já escrita em `agent/multiagent/` (contratos, topologia, histórico, `AgentTool`, especialistas,
  9 testes) é o ponto de partida e será conciliada com esta spec pelo `/speckit-converge`.
- Identificadores do código em inglês, com os termos de `docs/glossario.md`; documentação, texto mostrado ao usuário e dados em português.
- A versão monolítica fica na branch local `etapa-1-monolito`, que serve de evidência ao diagnóstico do 5.5;
  publicar essa branch é um push e depende de confirmação do Rafael.
- A CLI do Supabase (`supabase-bin`, AUR) só é necessária para o modo produção.
