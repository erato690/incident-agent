# incident-agent Constitution

Sistema multiagente que investiga erros de aplicações em produção por meio de uma conversa guiada pelas
perguntas do engenheiro de plantão. Projeto da disciplina "Agentes com LangGraph e Sistemas Multiagente"
(Infnet), continuação do agente de "Criação de Agentes Cognitivos com LangChain" no mesmo domínio.
Entrega: 2026-12-21 23:59.

## Core Principles

### I. Só leitura, nunca executa

- Nenhum agente MUST executar ações sobre o sistema investigado (reiniciar, fazer rollback, alterar
  configuração ou dados).
- As ferramentas dos agentes MUST ser só de leitura. As únicas escritas permitidas são na memória do próprio
  sistema (princípio IV) e o arquivo do post-mortem (princípio VIII).
- A correção MUST ser entregue como ação sugerida, com o comando para o humano executar.

Razão: a decisão e a ação ficam com a pessoa; um sistema que erra só ao sugerir não causa dano.

### II. Evidência antes de afirmação

- Todo achado de especialista MUST citar a evidência e a fonte de cada fato (ferramenta, documento ou
  linha de dado).
- Números de métricas MUST vir de uma chamada de ferramenta, nunca do modelo.
- Antes de atribuir a causa a um deploy, o sistema MUST verificar que o deploy aconteceu antes do início do
  sintoma.
- Uma causa só MUST ser afirmada depois de aprovada pelo Testador. Hipótese reprovada MUST NOT aparecer como
  causa; hipótese parcialmente testável MUST sair como "causa provável, verificada em parte", com o que foi
  e o que não foi checado; sem conclusão, a análise MUST sair como inconclusiva, com hipóteses e lacunas.
- A análise MUST passar pelo Revisor antes de chegar ao engenheiro; reprovada duas vezes, sai marcada como
  não revisada.

Razão: uma resposta sem lastro em produção leva a uma correção errada.

### III. Barreira de escopo

- Toda mensagem MUST passar, antes de qualquer agente, pelas barreiras determinísticas (máscara de segredos,
  mensagem vazia, padrões fixos de injeção e moderação) e pelo guardrail de entrada, um LLM que lê o histórico inteiro
  da conversa.
- Saudação, fora do escopo, conteúdo proibido, pedido de ação e tentativa de injeção, inclusive espalhada em
  vários turnos, MUST receber resposta fixa, sem chamar agente.
- O fluxo das demais mensagens MUST ser escolhido por um Agent Router com saída estruturada, lista fixa de
  rotas e rota de fallback.
- A resposta da investigação MUST passar pelo guardrail de saída antes da entrega.

Razão: economiza custo e impede que o sistema seja usado fora do propósito.

### IV. Memória só com fato confirmado e auditado

- Curto prazo: o estado do grafo do topo, persistido por checkpointer com `thread_id` igual ao `session_id`.
  O histórico enviado aos modelos MUST ser filtrado e cortado, preservando as observações das ferramentas.
- Longo prazo: o `LongTermMemory` existente MUST ser usado como componente pronto, sem reconstruir
  indexação nem recuperação; muda só o backend do vector store.
- Gravar causa ou fato MUST exigir aprovação humana com `interrupt` (aprovar, editar ou rejeitar) e PASS do
  auditor de fidelidade, que confere se o registro é o que o humano confirmou e o que a evidência sustenta.
  Cada gravação MUST registrar quem aprovou. A exceção é o fato tirado da documentação, gravado sem humano
  com fonte `documentation` e validade de 90 dias.
- O grafo de topologia dos sistemas MUST ser montado em memória, sem modelo de linguagem, e MUST NOT usar
  as linhas do histórico de incidentes que são o gabarito dos cenários (`cenario IS NOT NULL`).

Razão: memória contaminada por hipótese não confirmada propaga erros para incidentes futuros, e gabarito
na memória invalida a avaliação.

### V. Padrões das aulas

- O código MUST usar as peças ensinadas nas disciplinas de LangChain e de LangGraph e sistemas
  multiagente: `StateGraph`, checkpointers (`SqliteSaver`, `PostgresSaver`), `ToolNode` e
  `tools_condition`, `interrupt` e `Command(resume=...)`, `AgentTool`, A2A com `a2a-sdk`, LangGraph
  Platform, LangSmith, Supabase com PGVector e Google ADK, além do que já vinha da Etapa 1.
- Padrões de coordenação MUST seguir o material: Agent Router, Supervisor, Consenso ponderado,
  verificação cruzada TDG, Instruction Fidelity Auditing, Reflexion e Plan-and-Execute. Cada mecanismo
  MUST ter o padrão nomeado.
- Peça ou padrão fora do material MUST ir ao Rafael com as opções antes de entrar.

Razão: o professor avalia pelos padrões do curso e pela rubrica.

### VI. Modelos: escolha explícita entre DeepSeek e OpenAI

- Dois provedores de chat, numa tabela única em `agent/config.py`: `deepseek` e `openai`, temperatura 0.
  Embeddings: OpenAI `text-embedding-3-small`.
- A escolha MUST ser explícita e acontecer uma vez: argumento de `choose_llm(provider)`, senão a variável
  `LLM_PROVEDOR`, senão `openai`. Valor inválido ou chave ausente MUST gerar erro claro. Não há troca
  automática entre provedores.
- O Testador em Google ADK MUST usar o mesmo provedor, por meio do `LiteLlm`.

Razão: quem roda escolhe o provedor da chave que tem, e fica claro qual modelo produziu as saídas.

### VII. Reprodutível offline

- As fontes de dados MUST ser só as de `dados_dummy` (cenários, índice FAISS, `incidentes.db`).
- Modo dummy, o padrão: FAISS, vector store em memória, `SqliteSaver` e A2A em memória, sem porta de rede.
  Modo produção: Postgres com PGVector do Supabase local para a memória, os documentos e o `PostgresSaver`,
  e o servidor A2A por HTTP.
- O notebook MUST rodar do início ao fim em modo dummy, sem chave e sem serviço externo; células que exigem
  modelo real MUST ser puladas com aviso visível. Sem `OPENAI_API_KEY`, a moderação MUST ser pulada com
  aviso e o restante MUST continuar.
- Toda dependência MUST estar declarada nos arquivos de dependência do projeto.

Razão: o enunciado pede "alternativas dummy funcionais" e reprodução "sem dependências ocultas".

### VIII. JSON por dentro, post-mortem só no final

- As trocas internas MUST usar modelos Pydantic: tarefa e achado dentro do envelope de mensagem (remetente,
  destinatário, identificador da tarefa, status, horário), placar do consenso, veredito do Testador,
  análise do incidente, veredito do auditor e do Revisor, e dados do post-mortem.
- O post-mortem `.md` MUST ser gerado por template em código, só quando o engenheiro pedir e só com causa
  confirmada (episódio registrado). Sem causa confirmada, MUST NOT gerar arquivo.

Razão: JSON é verificável por código; o post-mortem é o registro final para leitura humana.

### IX. Escopo guiado pela rubrica

- Uma spec por etapa da disciplina; cada requisito MUST apontar o item da rubrica (29 itens binários) ou a
  decisão do desenho que atende.
- Funcionalidade que não atende item da rubrica nem decisão registrada no desenho (`docs/desenho-etapa2/index.html`) MUST NOT ser
  construída antes da entrega.

Razão: o prazo é curto e cada item é avaliado como demonstrou ou não demonstrou.

### X. Entrega e segredos

- Um notebook novo, com seção 0 (visão geral e índice dos 29 itens) e uma seção por parte do enunciado, cada
  uma fechando com a tabela "item da rubrica → célula".
- Relatório PDF `nome_sobrenome_ai-agents_langgraph-multiagent.pdf`, com as decisões aula a aula e todas as
  fontes citadas, inclusive ferramentas de IA. Vídeo com tela e webcam mostrando uma delegação composta de
  volta e uma evidência de confiabilidade.
- A interface web (FastAPI com front sem build, em `app/`) e a CLI chamam o mesmo grafo do topo.
- Na `main` só existe o sistema multiagente; o agente monolítico da Etapa 1 fica na branch
  `etapa-1-monolito`.
- Chaves e segredos MUST NOT ir para o git (`.env` no `.gitignore`).
- Ações públicas ou externas (push, publicar, link público, deploy hospedado, gasto) MUST ter confirmação
  explícita do Rafael.

Razão: entregáveis definidos pela disciplina e segurança das chaves.

### XI. Coordenação decidida em código

- O Supervisor MUST só despachar: não investiga, não decide parar e não escreve a análise.
- Parar, chamar o especialista que faltou antes do consenso, escolher a hipótese vencedora, voltar ao
  Supervisor após reprovação e pausar para o humano MUST ser decididos por arestas em código, com tetos
  fixos: 8 rodadas de investigação, 5 rodadas de debate, 2 reprovações do Testador, 1 pista do humano e 1
  nova síntese após o Revisor.
- A falha de um especialista MUST virar um achado com `status="failure"`, sem derrubar o fluxo.

Razão: um modelo que decide quando parar pode não parar; regras em código são testáveis e auditáveis.

## Guardrails

Camadas na ordem em que atuam.

| # | Camada | Protege contra | Como |
|---|--------|----------------|------|
| 1 | Máscara e moderação | Segredo vazando para terceiros; ódio, assédio, violência | Máscara local de segredos e dados pessoais antes de qualquer serviço externo; moderação com limiar por categoria (`THRESHOLDS` em `agent/moderation.py`), para jargão técnico como "OOMKilled" não gerar falso positivo |
| 2 | Barreiras fixas, guardrail de entrada e Agent Router | Injeção, inclusive em vários turnos; conteúdo proibido; pedido de ação; saudação e fora do escopo | Padrões fixos de injeção; guardrail de entrada com LLM sobre o histórico inteiro, com recusa neutra ou encaminhamento a uma pessoa; Router com rotas só da lista fixa e fallback; toda recusa é resposta fixa, sem chamar agente |
| 3 | Ferramentas por domínio | `DROP` ou `DELETE`; especialista fora do seu domínio | Só ferramentas de leitura, cada especialista só com as do seu domínio; SQL com filtro de comandos e `PRAGMA query_only = ON` |
| 4 | Dados que voltam | Log com texto malicioso | Saída de ferramenta é dado, nunca instrução |
| 5 | Coordenação | Laço sem fim, causa sem prova | Parada e tetos em código (princípio XI); Testador antes de afirmar causa; Revisor antes da resposta |
| 6 | Escrita | Memória contaminada | `interrupt` com aprovação humana e auditor de fidelidade antes de gravar; o texto livre da resposta à pausa (edição, pista) passa pela moderação e pelo guardrail de entrada, e texto barrado ou checagem que falha repete a pausa |
| 7 | Saída | Segredo ou instrução interna na resposta; ordem para executar ação | Máscara de novo na resposta; checagem fixa de trechos dos prompts; guardrail de saída com LLM que troca a resposta por texto seguro |
| 8 | Concorrência | Duas execuções no mesmo estado | Mensagem na mesma sessão espera a investigação em andamento (enfileirar) |

- Teste obrigatório: "o container levou OOMKilled" MUST passar pelas camadas 1 e 2.

## Restrições técnicas e fluxo de trabalho

- Linguagem: Python 3.12. Orquestração: LangGraph. Vetores: FAISS no modo dummy, PGVector no modo produção.
  Relacional: SQLite.
- Serviços do cenário: `pedidos-api`, `pagamentos-api`, `estoque-worker`, `auth-api`; gateway PagaFácil
  como dependência externa.
- Planejamento com spec-kit: constitution, spec, clarify, plan, tasks. Decisões ficam no `research.md` da
  feature, com contexto, opções, escolha e motivo.
- Detalhe trivial e reversível que não muda comportamento pode ser decidido pelo agente. Mudança de
  comportamento, schema, dependência, arquitetura, escopo ou prazo é decisão do Rafael.
- Documentação, commits e respostas em português.
- Código limpo: todo identificador em inglês (pacotes, módulos, classes, funções, variáveis, campos de
  modelo e chaves de estado), com snake_case para funções e variáveis, PascalCase para classes e MAIÚSCULAS
  para constantes. Os prompts são em inglês e terminam pedindo resposta em português. Continuam em
  português os dados (colunas do banco, chaves dos JSON de cenário, valores de modo de falha), o texto
  mostrado ao usuário e a documentação. O glossário de termos fica em `docs/glossario.md`. Funções curtas; comentário só quando explica o porquê. O código em `agent/`, `app/`, `scripts/`,
  `tests/` e o notebook MUST passar em `ruff check` e `ruff format --check` sem avisos.
- Toda regra dos princípios II, IV e XI MUST ter teste automatizado offline.
- Antes de declarar uma tarefa concluída, os testes MUST passar e a seção do notebook correspondente MUST
  rodar em modo dummy.
- Notebook: imports na célula de Setup, e cada seção roda a partir do Setup sozinha.

## Governance

- Esta constitution prevalece sobre outras práticas do projeto. Specs e planos MUST passar pelo
  Constitution Check do `/speckit-plan`.
- Emenda: proposta por escrito, aprovada pelo Rafael, com versão incrementada. MAJOR remove ou redefine
  princípio; MINOR adiciona princípio ou seção ou amplia regra; PATCH corrige redação.
- O documento descreve só as regras em vigor; o histórico das versões fica no git.

**Version**: 3.2.0 | **Ratified**: 2026-11-01 | **Last Amended**: 2026-12-19
