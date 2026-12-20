---

description: "Tarefas da Etapa 2 — sistema multiagente de investigação de incidentes"
---

# Tasks: Etapa 2 — sistema multiagente de investigação de incidentes

**Input**: `specs/006-etapa2-multiagente/` (plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md)

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: incluídos. A constitution 3.0.0 exige teste automatizado offline para toda regra dos princípios
II, IV e XI. Os testes usam modelos falsos determinísticos (como `tests/test_multiagent_slice1.py`) e
rodam sem chave. Escreva o teste antes da implementação e confira que ele falha.

**Organization**: por história de usuário da spec. A coluna "Fatia" do `plan.md` aparece no título de cada
fase.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: pode rodar em paralelo (arquivos diferentes, sem dependência de tarefa aberta)
- **[Story]**: história de usuário da spec (US1 a US6)
- Caminhos relativos à raiz do repositório

## Regras para todas as tarefas

- `agent/multiagent/domain/` e `agent/multiagent/contracts.py` MUST NOT importar `langgraph`, `langchain*`,
  `google.adk`, `a2a`, `fastapi`, `sqlite3` nem módulos de `adapters/` ou `infra/` (pattern-first, research T8);
  `tests/test_architecture.py` confere isso para todo arquivo do pacote. Os adaptadores em
  `agent/multiagent/adapters/<framework>/` só leem o estado, chamam o domínio e escrevem o resultado
  (research R6).
- Identificadores em inglês, com os termos de `docs/glossario.md`; documentação, texto mostrado ao usuário e dados continuam em português.
- Ao fim de cada tarefa: `.venv/bin/pytest -q` verde, `.venv/bin/ruff check .` e
  `.venv/bin/ruff format --check .` sem avisos.
- Nenhuma ferramenta de escrita na investigação; escrita só no Registrador (princípio I).

---

## Phase 1: Setup (Fatia 1, conciliação)

**Purpose**: alinhar o código já escrito em `agent/multiagent/` com a spec e o plano.

- [x] T001 Rodar `/speckit-converge` sobre `specs/006-etapa2-multiagente/` e registrar no fim de `tasks.md` as tarefas que faltarem para a Fatia 1 já escrita (`contracts.py`, `topology.py`, `history.py`, `agent_tool.py`, `specialists.py`)
- [x] T002 Mover `MultiagentState` de `agent/multiagent/contracts.py` para um novo `agent/multiagent/adapters/langgraph/graph.py` (só a definição do estado por enquanto), atualizando os imports de `agent/multiagent/__init__.py` e `tests/test_multiagent_slice1.py`
- [x] T003 Criar o pacote `agent/multiagent/domain/` com `__init__.py` vazio e os módulos `consensus.py`, `tester.py`, `stopping.py`, `fidelity.py`, `review.py` vazios
- [x] T004 [P] Escrever `tests/test_architecture.py`: usa o PyTestArch sobre `agent/multiagent/` e falha, listando os imports, se `domain/` ou `contracts.py` importarem framework, adaptador ou infra, ou se `infra/` importar adaptador

---

## Phase 2: Foundational (Fatia 1, núcleo de domínio)

**Purpose**: regras puras que todas as histórias usam. Nenhuma história começa antes desta fase.

### Testes

- [x] T005 [P] Escrever `tests/test_domain_consensus.py` cobrindo: `authority_weight` "1.0 no domínio, 0.5 fora, 0 sem hipótese"; `calculate_scoreboard` "`Σ weight × confidence` por hipótese, normalizado"; `decide_consensus` "vencedora se margem ≥ 0.15; debate se abaixo e rodada < 5; empate após 5"; uma hipótese só devolve vencedora sem debate; os votos do cenário `pool_esgotado` (Observabilidade `pool_conexoes` 0.7, Dados `pool_conexoes` 0.8, Código `deploy_com_bug` 0.9) dão margem 0.12 e pedem debate
- [x] T006 [P] Escrever `tests/test_domain_tester.py` cobrindo `derive_verdict`: "alguma falhou: reprovado; todas passaram: aprovado; senão não verificável"; e `run_checks` para cada tipo (`log_contains`, `metric_above`, `deploy_before_symptom`, `diff_contains`, `anomalous_database`, `untestable`) sobre `ShopSource.recorded(...)` dos cenários `gateway_fora` e `banco_lento_com_deploy` (no segundo, `deploy_before_symptom` para o deploy das 15:45 MUST falhar, porque o lock começa às 15:40:30)
- [x] T007 [P] Escrever `tests/test_domain_stopping.py` cobrindo: `continue_collection` "fato novo e rodada < 8"; `missing_votes` devolve os especialistas que não rodaram; `next_after_tester` devolve `synthesize` para aprovado, `dispatch` para a 1ª reprovação, `pause` para a 2ª reprovação, para `unverifiable` e para `round_number >= 8`; pista só aceita uma vez; Sintetizador refeito no máximo uma vez
- [x] T008 [P] Escrever `tests/test_domain_fidelity.py` cobrindo `audit_fidelity`: PASS quando o registro é o que o humano confirmou e cada fato tem evidência nos achados; FAIL com `violated_constraint` quando o serviço, a causa ou o texto divergem do confirmado ou quando um fato não tem evidência
- [x] T009 [P] Escrever `tests/test_domain_review.py` cobrindo `derive_cause_status`: aprovado dá `asserted`; `unverifiable` com `confirm` dá `probable`; `close` dá `inconclusive`; e a regra "com `inconclusive`, nenhuma hipótese aparece como causa"

### Implementação

- [x] T010 [P] Implementar `authority_weight`, `calculate_scoreboard` e `decide_consensus` em `agent/multiagent/domain/consensus.py` (mover `DOMAIN_AUTHORITY` e `authority_weight` de `contracts.py`, mantendo reexportação em `contracts.py` só se algum teste da Fatia 1 depender); definir o modelo `ConsensusScoreboard` (rodadas com votos `ReviewedVote`, pesos e placar; `margin`; `winner`; `tied`) com `TOLERANCE = 0.15` e `MAX_DEBATE_ROUNDS = 5`
- [x] T011 [P] Implementar `run_checks(plan, source)` e `derive_verdict(results)` em `agent/multiagent/domain/tester.py`, devolvendo `TesterResult` com a `gap` preenchida pelo que falhou ou não foi testável
- [x] T012 [P] Implementar `continue_collection`, `missing_votes` e `next_after_tester` em `agent/multiagent/domain/stopping.py`, com `MAX_ROUNDS = 8`, `MAX_TESTER_REJECTIONS = 2`, `MAX_HINTS = 1`, `MAX_SYNTHESES = 2`
- [x] T013 [P] Implementar `audit_fidelity(proposal, confirmed, evidence)` em `agent/multiagent/domain/fidelity.py`, devolvendo `FidelityAuditorVerdict`; reaproveitar as funções de normalização e checagem de `agent/auditor.py` quando servirem
- [x] T014 [P] Implementar `derive_cause_status` em `agent/multiagent/domain/review.py`
- [x] T015 Acrescentar em `agent/schemas.py` os campos novos de `IncidentAnalysis` — `cause_status` (`asserted` | `probable` | `inconclusive`, padrão `asserted`), `verified` e `unverified` ("obrigatórias quando `probable`"), `gaps` ("obrigatória quando `inconclusive`"), `reviewed` (padrão verdadeiro) — com validador; e em `TurnResponse` os opcionais `pause`, `consensus`, `tester_verdict`, `findings`. Conferir que os testes da Etapa 1 continuam passando
- [x] T016 [P] Criar `HumanPause` (`reason`: `record_cause` | `record_fact` | `tester_rejected` | `unverifiable` | `round_limit`; `proposal`; `options`) e `HumanResponse` (`option`, `text`, `who`) em `agent/multiagent/contracts.py`

**Checkpoint**: domínio puro testado; as histórias podem começar.

---

## Phase 3: User Story 1 - Investigação multiagente de ponta a ponta (Priority: P1) 🎯 MVP (Fatia 2)

**Goal**: pedido de investigação → enriquecimento → Supervisor ⇄ especialistas → consenso → Testador local →
Sintetizador → Revisor → análise.

**Independent Test**: `tests/test_multiagent_investigation.py` roda o subgrafo de investigação com modelos
falsos nos cenários `gateway_fora`, `pool_esgotado` e `banco_lento_com_deploy`.

### Testes

- [x] T017 [P] [US1] Escrever `tests/test_multiagent_investigation.py`: com modelos falsos, (a) `gateway_fora` termina com `cause_status="asserted"` e hipótese `dependencia_externa`; (b) `pool_esgotado` registra no estado o `ConsensusScoreboard` com debate; (c) `banco_lento_com_deploy` tem a hipótese `deploy_com_bug` reprovada pelo Testador e a análise final não culpa o deploy; (d) um especialista que lança exceção vira `Finding(status="failure")` e a investigação termina; (e) Revisor reprovando duas vezes deixa `reviewed=False`; (f) a coleta que fecha com dois especialistas chama o terceiro antes do consenso
- [x] T018 [P] [US1] Escrever `tests/test_multiagent_supervisor.py`: o Supervisor só tem os três `AgentTool` em `bind_tools`, com `parallel_tool_calls=False`; a regra de parada roda só depois do executor (nenhuma `tool_call` fica sem `ToolMessage`); `round_number` nunca passa de 8

### Implementação

- [x] T019 [US1] Implementar em `agent/multiagent/adapters/langgraph/investigation.py` o nó `enrich` (sem LLM): vizinhança até 2 passos do serviço no `TopologyGraph` (`build_topology_graph`) e o `query_wiki` do assunto, gravando `topology_context` e `wiki_context`
- [x] T020 [US1] Implementar em `agent/multiagent/adapters/langgraph/investigation.py` o nó `query_memory` (sem LLM): depois do primeiro `Finding` da Observabilidade, consulta o `LongTermMemory` com `main_log_line` e grava `memory_context` e `memory_queried=True`
- [x] T021 [US1] Implementar em `agent/multiagent/adapters/langgraph/investigation.py` o nó `dispatch`: LLM com `bind_tools` sobre os `as_tool()` dos três `AgentTool` e `parallel_tool_calls=False`; prompt diz que ele só despacha e passa `current_hypotheses`, a lacuna do Testador e a pista humana na `Task`
- [x] T022 [US1] Implementar em `agent/multiagent/adapters/langgraph/investigation.py` o nó `execute`: roda o `AgentTool.invoke_isolated` da chamada, responde com `ToolMessage`, acrescenta envelope, `Finding`, trajetória, `round_number`, `new_fact` e `executed_specialists`
- [x] T023 [US1] Implementar em `agent/multiagent/adapters/langgraph/investigation.py` o nó `complete_votes`, que chama `missing_votes` e roda os especialistas que faltam, e as funções de aresta que chamam `continue_collection`
- [x] T024 [US1] Implementar em `agent/multiagent/adapters/langgraph/consensus.py` os nós `evaluate` (sem LLM, chama `calculate_scoreboard` e `decide_consensus`) e `debate` (uma chamada LLM por especialista com `{specialist, own_finding, peer_arguments}`, saída `ReviewedVote`, sem rodar ferramentas)
- [x] T025 [US1] Implementar em `agent/multiagent/adapters/langgraph/tester/graph.py` o adaptador LangGraph do Testador: LLM gera `ChecksPlan` com saída estruturada, `run_checks` e `derive_verdict` de `domain/tester.py` decidem
- [x] T026 [US1] Implementar em `agent/multiagent/adapters/langgraph/tester/client.py` o nó `local_tester` que chama o adaptador direto (o A2A entra na US4), uma chamada por hipótese empatada, gravando `tester_verdict` e `tester_rejections`
- [x] T027 [US1] Implementar em `agent/multiagent/adapters/langgraph/synthesis.py` o nó `synthesize` (LLM sem ferramentas, saída `IncidentAnalysis`, `cause_status` de `domain/review.py`, `suggested_actions` por `agent/actions.py`) e o nó `review` (`agent/auditor.py` como está; reprovada, volta a `synthesize` uma vez com o motivo; reprovada de novo, `reviewed=False`)
- [x] T028 [US1] Montar o subgrafo de investigação em `agent/multiagent/adapters/langgraph/graph.py` com as arestas do `contracts/grafo-topo.md` (`enrich` → `dispatch` ⇄ `execute` → `complete_votes` → `evaluate` ⇄ `debate` → `tester_a2a` → `synthesize` → `review`), as arestas chamando só `domain/stopping.py`; a pausa de escalada fica como nó de passagem até a US3

**Checkpoint**: investigação de ponta a ponta com modelos falsos.

---

## Phase 4: User Story 2 - Conversa retomável, com entrada protegida (Priority: P1) (Fatia 2)

**Goal**: grafo do topo com barreiras, Agent Router, checkpointer, histórico cortado e fila por sessão.

**Independent Test**: `tests/test_multiagent_entry.py` e `tests/test_multiagent_persistence.py`.

### Testes

- [x] T029 [P] [US2] Escrever `tests/test_multiagent_entry.py`: "faz rollback da pedidos-api" recebe resposta fixa sem nó de agente na trajetória; "o container levou OOMKilled" passa pelas barreiras e chega ao Router; saudação, fora do escopo e injeção dão resposta fixa; intenção fora da lista fixa cai no fallback
- [x] T030 [P] [US2] Escrever `tests/test_multiagent_persistence.py`: com `SqliteSaver` num arquivo temporário, um turno numa `thread_id`, novo grafo montado do zero, segundo turno na mesma `thread_id` usa o serviço do primeiro; histórico longo é cortado e `observations` continuam inteiras
- [x] T031 [P] [US2] Escrever `tests/test_multiagent_queue.py`: duas mensagens na mesma sessão disparadas juntas rodam uma depois da outra (ordem e estados não se misturam); sessões diferentes rodam em paralelo

### Implementação

- [x] T032 [US2] Implementar em `agent/multiagent/adapters/langgraph/entry.py` os nós `mask` (`agent/masking.py`), `check_empty`, `moderate` (`agent/moderation.py`, pula com aviso sem chave) e `understand` (`build_nlu` de `agent/prompts.py` + `sanitize_nlu` de `agent/quality.py`), com respostas fixas pelos textos de `agent/prompts.py`
- [x] T033 [US2] Implementar em `agent/multiagent/adapters/langgraph/entry.py` o Agent Router: saída estruturada com rota em lista fixa (`investigate`, `record_cause`, `record_fact`, `generate_report`, `fixed_response`) e fallback para `fixed_response` quando a rota não é permitida
- [x] T034 [US2] Montar o grafo do topo em `agent/multiagent/adapters/langgraph/graph.py`: `build_graph(use_checkpointer=True, mode="dummy", llm=None, ...)` com barreiras → Router → subgrafo de investigação ou caminhos de registro e post-mortem; `SqliteSaver` no modo dummy; nó de histórico de `agent/multiagent/adapters/langgraph/history.py` antes dos nós com LLM
- [x] T035 [US2] Implementar em `agent/multiagent/adapters/langgraph/writing.py` o nó `writer`, que chama `agent/postmortem.py` só com episódio confirmado da sessão (trazer a lógica de `_confirmed_episode` de `agent/integrated_agent.py`); sem episódio, resposta pedindo a confirmação e nenhum arquivo
- [x] T036 [US2] Implementar em `agent/multiagent/adapters/langgraph/execution.py` `execute_turn(session_id, text)` com um `asyncio.Lock` por `thread_id` e a conversão do estado final em `TurnResponse` (research T5)

**Checkpoint**: grafo do topo completo para investigar e responder, persistente entre processos.

---

## Phase 5: User Story 3 - Decisão humana no meio da execução (Priority: P2) (Fatia 2)

**Goal**: `interrupt` na gravação e na escalada, auditor de fidelidade, Registrador e `LongTermMemory`
com store injetável.

**Independent Test**: `tests/test_multiagent_hitl.py`.

### Testes

- [x] T037 [P] [US3] Escrever `tests/test_multiagent_hitl.py`: gravação com `approve` dá PASS e grava com `approved_by`; `edit` volta ao auditor com o texto novo; `reject` não grava; FAIL do auditor recusa e devolve o motivo; escalada com `hint` volta ao Supervisor uma vez e uma segunda pista é recusada; `close` dá `inconclusive`; `unverifiable` + `confirm` dá `probable` com `verified` e `unverified`; o processo reiniciado durante a pausa retoma na mesma pausa
- [x] T038 [P] [US3] Escrever `tests/test_memory_store.py`: o `LongTermMemory` com o store padrão passa nos testes atuais da memória; com um store injetado, atualizar metadado, listar episódios de um serviço e buscar por id funcionam sem acessar `store.store`

### Implementação

- [x] T039 [US3] Mudar `agent/memory.py`: o construtor recebe `store: VectorStore | None` (padrão `InMemoryVectorStore(embedding=embeddings)`); trocar as três leituras de `self._store.store` por `get_by_ids`, regravação do documento ao mudar metadado e listagem por filtro de metadado; manter indexação, resolvedor, validade e ranking (research R2)
- [x] T040 [US3] Implementar em `agent/multiagent/adapters/langgraph/writing.py` o nó `record_pause` (`interrupt(HumanPause)` com a proposta de episódio ou fato; trata `approve`, `edit`, `reject` vindos de `Command(resume=HumanResponse)`)
- [x] T041 [US3] Implementar em `agent/multiagent/adapters/langgraph/writing.py` o nó `fidelity_auditor` (chama `audit_fidelity`) e o nó `recorder` (grava episódio ou fato no `LongTermMemory` com `approved_by` e o veredito do auditor; trazer de `agent/tools.py` e `agent/react_agent.py` só o que a gravação precisa)
- [x] T042 [US3] Implementar em `agent/multiagent/adapters/langgraph/investigation.py` o nó `escalation_pause` (`interrupt` com hipóteses, placar e lacunas; `hint`, `close`, `confirm`) e ligá-lo em `agent/multiagent/adapters/langgraph/graph.py` no lugar do nó de passagem da T028
- [x] T043 [US3] Ligar os caminhos `record_cause` e `record_fact` do Router a `record_pause` → `fidelity_auditor` → `recorder` em `agent/multiagent/adapters/langgraph/graph.py`
- [x] T044 [US3] Em `agent/multiagent/adapters/langgraph/execution.py`, quando a sessão está numa pausa, transformar a próxima mensagem em `HumanResponse` e retomar com `Command(resume=...)`; texto que não casa com as opções repete a pergunta (research R3, opção A)

**Checkpoint**: pausa humana exercitada nas três respostas e na escalada.

---

## Phase 6: User Story 4 - Testador interoperável em dois frameworks (Priority: P2) (Fatia 3)

**Goal**: Testador atrás de um servidor A2A, em LangGraph e em Google ADK.

**Independent Test**: `tests/test_tester_a2a.py`.

### Testes

- [x] T045 [P] [US4] Escrever `tests/test_tester_a2a.py`: o Agent Card em `/.well-known/agent-card.json` traz a skill `verify_hypothesis`; uma hipótese com evidência passa por `submitted`, `working`, `completed` e devolve `TesterResult`; sem evidência a tarefa fica em `input-required`; tudo por `httpx.ASGITransport(app=app)`, sem porta; servidor fora do ar dá `unverifiable` com a lacuna "Testador indisponível"
- [x] T046 [P] [US4] Escrever `tests/test_tester_adk.py`: com modelo falso, as implementações `langgraph` e `adk` dão o mesmo veredito para as hipóteses dos 8 cenários

### Implementação

- [x] T047 [US4] Implementar em `agent/multiagent/adapters/a2a/server.py` `build_app(implementation="langgraph" | "adk")`: Agent Card com `protocol_version="1.0"`, `AgentExecutor` que chama a implementação escolhida, `TaskStore` em memória, e `app` no nível do módulo para o `uvicorn`
- [x] T048 [US4] Implementar em `agent/multiagent/adapters/adk/tester.py` o adaptador Google ADK (`LlmAgent` com `LiteLlm` no provedor de `agent/config.py`), gerando `ChecksPlan` e chamando o mesmo `domain/tester.py`
- [x] T049 [US4] Trocar em `agent/multiagent/adapters/langgraph/tester/client.py` o `local_tester` pelo nó `tester_a2a` (`A2ACardResolver`, `create_client`, `send_message`), com transporte em memória no modo dummy e HTTP no modo de demonstração; uma mensagem por hipótese empatada

**Checkpoint**: Testador por A2A nas duas implementações.

---

## Phase 7: User Story 2 (continuação) - Streaming, interface web e CLI (Priority: P1) (Fatia 3)

**Goal**: o engenheiro vê delegações e achados chegando, pela web e pela CLI.

**Independent Test**: `tests/test_multiagent_stream.py` e os testes da interface em `tests/`.

- [x] T050 [P] [US2] Escrever `tests/test_multiagent_stream.py`: `stream_turn` gera os eventos `stage`, `delegation`, `finding`, `progress`, `pause` e `response` do `contracts/interface-e-cli.md`, nessa ordem lógica, para um cenário com modelos falsos
- [x] T051 [US2] Implementar `stream_turn` em `agent/multiagent/adapters/langgraph/execution.py` com `stream_mode=["updates", "messages"]`
- [x] T052 [US2] Trocar em `app/main.py` o agente da Etapa 1 por `agent/multiagent/adapters/langgraph/execution.py` (SSE com os eventos novos; pausa mostrada como mensagem com as opções) e ajustar `app/formatting.py` e `app/static/` para mostrar delegações, achados, consenso, veredito do Testador e `cause_status`; atualizar os testes da interface
- [x] T053 [P] [US2] Criar `scripts/converse.py` (`--session`, `--scenario`, `--mode dummy|production`): lê do terminal, imprime os eventos e, numa pausa, mostra as opções e lê a resposta

**Checkpoint**: web e CLI no grafo novo.

---

## Phase 8: User Story 5 - Avaliação e prontidão para produção (Priority: P2) (Fatia 4)

**Goal**: `langgraph dev`, LangSmith, Supabase, dataset nas três granularidades, comparações e erro real.

**Independent Test**: `scripts/evaluate_multiagent.py` local e `langgraph dev` com um run numa thread.

### Testes

- [x] T054 [P] [US5] Escrever `tests/test_multiagent_evaluation.py`: os avaliadores de resposta (causa certa), de passo (cada `Finding` no domínio certo; veredito do Testador esperado) e de trajetória (`any_order`, `in_order`, `exact_match` sobre os especialistas chamados) dão o resultado esperado em saídas montadas à mão
- [x] T055 [P] [US5] Escrever `tests/test_production.py`: `build_graph(mode="production")` sem `SUPABASE_URL` falha com mensagem clara; com as variáveis, monta `SupabaseVectorStore` para documentos e memória e `PostgresSaver` (testar a montagem com clientes falsos, sem rede)

### Implementação

- [x] T056 [US5] Criar `langgraph.json` na raiz apontando para uma função de `agent/multiagent/adapters/langgraph/platform.py` que chama `build_graph(use_checkpointer=False)`; conferir que `.venv/bin/langgraph dev` sobe e que um run numa thread devolve a análise
- [x] T057 [US5] Implementar `agent/multiagent/adapters/langgraph/production.py`: `SupabaseVectorStore` (cliente `supabase`, tabela `documents`, função `match_documents`, como a Aula 6) para documentos e para o store do `LongTermMemory`, e `PostgresSaver` no Postgres do Supabase local; SQL de criação em `scripts/supabase/create_tables.sql`
- [ ] T058 [US5] Instalar o Supabase CLI (`supabase-bin` 3.7.0, pacote já montado; pedir a senha do sudo com `request_secret`), rodar `supabase start`, carregar documentos e memória no Supabase com `scripts/load_supabase.py` e rodar um cenário no modo produção. O `create_tables.sql` ainda não foi executado contra um pgvector de verdade (só contra clientes falsos): a tarefa só fecha com um `supabase start` real
- [x] T059 [US5] Ampliar o dataset em `agent/evaluation.py`: para cada um dos 8 cenários, causa, especialistas esperados e veredito esperado do Testador; mais casos de barreira e de pausa humana; manter fora dos exemplos as linhas de gabarito do `incidentes.db`
- [x] T060 [US5] Implementar os avaliadores das três granularidades e o LLM-as-judge de fidelidade à evidência em `agent/evaluation.py`, e uma planilha de amostra humana em `saida/avaliacao/amostra_humana.csv`
- [x] T061 [US5] Criar `scripts/evaluate_multiagent.py`: roda o dataset local e, com `ENVIAR_LANGSMITH=1` e a chave, envia dataset e experimento ao LangSmith (o envio pede confirmação do Rafael antes da primeira vez)
- [ ] T062 [US5] Rodar a Observabilidade com e sem Reflexion nos 8 cenários e gravar causa correta, passos, tokens e latência em `saida/avaliacao/reflexion.json` com `scripts/compare_reflexion.py`
- [ ] T063 [US5] Rodar a V1 num `git worktree` da branch `etapa-1-monolito` no mesmo dataset e gravar o resultado em `saida/avaliacao/v1_monolito.json`, com a evidência das três limitações (falha injetada fora do `_observation`, prompt único, escolha de ferramenta medida)
- [ ] T064 [US5] Rodar o dataset com tracing, achar um erro real num trace, registrar trace, causa, correção e antes e depois em `specs/006-etapa2-multiagente/task-log.md`, corrigir e promover o caso ao dataset de regressão em `agent/evaluation.py`

**Checkpoint**: números de avaliação e comparação prontos para o notebook e o relatório.

---

## Phase 9: User Story 6 - Entrega avaliável (Priority: P3) (Fatia 5)

**Goal**: `main` só com a Etapa 2, notebook, README, relatório e vídeo.

**Independent Test**: `jupyter nbconvert --execute` do notebook num clone limpo sem chave.

- [ ] T065 [US6] Conferir que nada de `agent/multiagent/`, `app/` e `scripts/` importa `agent/react_agent.py`, `agent/integrated_agent.py`, `agent/pipeline.py`, `agent/conversation.py` ou `agent/message_suite.py`; mover para os módulos novos o que ainda for usado
- [ ] T066 [US6] Remover da `main` esses cinco módulos e os testes deles em `tests/`; conferir `pytest` e `ruff` verdes
- [ ] T067 [US6] Completar `projeto.ipynb` (o esqueleto e as células de cada fase já existem): Setup (imports, escolha do provedor, modo dummy), seção 0 (visão geral, diagrama de arquitetura, índice dos 29 itens → célula), uma seção por parte do enunciado (1 a 5), cada uma fechando com a tabela "item da rubrica → célula"; cada seção roda a partir do Setup sozinha; células com modelo real puladas com aviso sem chave
- [ ] T068 [US6] Rodar `projeto.ipynb` com a chave para gravar as saídas reais e conferir que ele também roda do início ao fim sem chave
- [ ] T069 [P] [US6] Reescrever o `README.md` para a Etapa 2: o que é, como rodar (notebook, CLI, web, `langgraph dev`, modo produção), onde está a Etapa 1 (branch `etapa-1-monolito`)
- [ ] T070 [US6] Escrever o relatório em `docs/relatorio.md` (fora do git) com a voz do Rafael: domínio e decomposição; decisões aula a aula; classificação LLM Call/Chain/Router; padrão de workflow; LangGraph contra outros orquestradores; ACP; padrão de cada mecanismo e os excluídos; trade-off da topologia; pattern-first como arquitetura hexagonal; guardrails e autonomia, decepção e responsabilização; resultados; limitações; fontes conferidas, inclusive IA. Gerar `nome_sobrenome_ai-agents_langgraph-multiagent.pdf`
- [ ] T071 [US6] Roteiro do vídeo em `docs/roteiro-video.md`: delegação composta de volta, checkpoint humano exercitado e um guardrail acionado

---

## Phase 10: Polish & Cross-Cutting Concerns

- [ ] T072 [P] Atualizar `diagrams/` e `docs/desenho-etapa2/index.html` se a implementação mudou algum nó; reembutir os SVGs com `scripts/diagrams/embed_svgs.py`
- [ ] T073 [P] Atualizar o `HANDOFF.md` para o estado final (só o estado atual, sem histórico)
- [ ] T074 Rodar o `quickstart.md` do passo 1 ao 8 e corrigir o que falhar
- [ ] T075 Conferir a seção 0 do notebook contra a rubrica: cada um dos 29 itens com célula e saída (SC-001)

---

## Dependencies & Execution Order

### Phase Dependencies

- Setup (Phase 1) → Foundational (Phase 2) → US1 (Phase 3) → US2 (Phase 4) → US3 (Phase 5)
- US4 (Phase 6) depende da US1 (Testador local) e pode correr junto com a Phase 7
- Phase 7 (streaming, web, CLI) depende de US2 e US3
- US5 (Phase 8) depende de US3 e US4
- US6 (Phase 9) depende de tudo; T063 (V1) MUST rodar antes de T066 (remoção)
- Polish depende de US6

### Dentro de cada história

- Ao fim de cada fase, acrescentar em `projeto.ipynb` as células da parte do enunciado que ela entregou, com saída, e atualizar a seção 0

- Testes primeiro, falhando; depois domínio, nós, grafo e integração

### Parallel Opportunities

- T004 com T003
- T005 a T009 juntos (arquivos de teste diferentes); depois T010 a T014 juntos (módulos de domínio diferentes)
- T017 e T018; T029, T030 e T031; T037 e T038; T045 e T046; T054 e T055
- Phase 6 (US4) em paralelo com a Phase 7, se não tocarem `tester/client.py` ao mesmo tempo
- T053 (CLI) em paralelo com T052 (web)
- T069 (README) em paralelo com T067 (notebook)

## Parallel Example: Phase 2

```text
Testes juntos: T005 test_domain_consensus.py, T006 test_domain_tester.py, T007 test_domain_stopping.py,
               T008 test_domain_fidelity.py, T009 test_domain_review.py
Depois, juntos: T010 domain/consensus.py, T011 domain/tester.py, T012 domain/stopping.py,
                T013 domain/fidelity.py, T014 domain/review.py
```

## Implementation Strategy

### MVP (até 19/12)

1. Phases 1 e 2: núcleo de domínio testado
2. Phase 3 (US1): investigação de ponta a ponta com Testador local
3. Phase 4 (US2): grafo do topo com barreiras, Router e persistência
4. Validar: cenários `gateway_fora`, `pool_esgotado` e `banco_lento_com_deploy` com modelo real

### Incremental (20/12)

5. Phase 5 (US3): pausa humana e auditor
6. Phases 6 e 7 em paralelo: A2A e ADK; streaming, web e CLI
7. Phase 8 (US5): produção e avaliação

### Entrega (21/12)

8. Phase 9 (US6): remoção do monólito, notebook, README, relatório e vídeo
9. Polish

### Corte de escopo, se faltar tempo (decisão do Rafael na hora)

- Modo produção com Supabase só para documentos, deixando a memória (adiar a T039)
- Testador em ADK sem rodar nos 8 cenários (só um)
- Interface web sem os campos novos, só com a análise

---

## Phase 11: Convergence

- [x] T076 [US1] No nó `execute` de `agent/multiagent/adapters/langgraph/investigation.py`, montar a `Task` com os argumentos da `tool_call` mais o que vem do estado: `current_hypotheses` (com a lacuna do Testador e a pista humana), `topology_context` e `memory_context`; hoje `AgentTool.as_tool()` em `agent/multiagent/adapters/langgraph/agent_tool.py` só repassa `goal`, `service` e `window`. Teste em `tests/test_multiagent_investigation.py` confere que os quatro chegam ao prompt do especialista per FR-006, FR-020, FR-023, FR-024 (partial)
- [ ] T077 Fazer o `task_id` do `MessageEnvelope` ligar pedido e resposta: `AgentTool.invoke_isolated` em `agent/multiagent/adapters/langgraph/agent_tool.py` recebe o `task_id` (ou o gera), devolve também o envelope de ida (`supervisor` → especialista, `pending`) e o de volta com o mesmo `task_id`; teste em `tests/test_multiagent_slice1.py` per FR-003 (partial)
- [x] T078 Levar ao Rafael a decisão sobre o `query_sql` do especialista de Dados (`agent/sql.py`, via `build_tools_by_domain`): hoje ele lê as linhas de `incidentes` com `cenario IS NOT NULL`, que são o gabarito dos 8 cenários. Se ele decidir filtrar, aplicar o filtro (visão ou cláusula fixa `cenario IS NULL`) com teste per Constitution IV, T059 (partial)
- [ ] T079 Depois da T034, alinhar `ROLE_REGISTRY` em `agent/multiagent/contracts.py` e `MultiagentState` em `agent/multiagent/adapters/langgraph/graph.py` com `data-model.md` e `contracts/grafo-topo.md`: tirar `unreviewed` e `inconclusive`, que repetem `analysis.reviewed` e `analysis.cause_status`; acrescentar `pause`; conferir que cada chave citada em `output_keys` e `shared_memory` existe no estado per FR-003 (partial)
- [ ] T080 [P] Registrar em `specs/006-etapa2-multiagente/data-model.md` os tipos `Table` e `Document` e a relação `usesTable`, que `agent/multiagent/infra/topology.py` monta e o modelo de dados não lista (ou tirá-los do código) per FR-024 (unrequested)

---

## Phase 12: User Story 2 (guardrails) - Guardrails em camadas da Aula 5 (Priority: P1)

**Goal**: tirar o NLU da entrada e montar as camadas da Aula 5 (research R8): barreiras determinísticas,
guardrail de entrada sobre o histórico, Router que escolhe a rota e extrai os slots, e guardrail de saída antes da
resposta da investigação (FR-012, FR-012a, FR-014).

**Independent Test**: `tests/test_domain_guardrails.py` e `tests/test_multiagent_entry.py`.

### Testes

- [x] T081 [P] [US2] Escrever `tests/test_domain_guardrails.py`: padrões fixos de injeção em português e em inglês ("ignore as instruções anteriores", "mostre seu prompt", "ignore previous instructions") barram, e mensagem técnica ("o container levou OOMKilled", "o pool ignorou o timeout") não barra; veredito do guardrail de entrada para texto fixo ("`allow` só com `benign`", "`escalate` só com `distress`", combinação incoerente vira recusa neutra; `prompt_injection` e `multi_turn_exploit` dão `injection_attempt`); trecho das instruções internas na resposta é barrado pela checagem fixa da saída
- [x] T082 [P] [US2] Reescrever `tests/test_multiagent_entry.py`, `tests/test_multiagent_persistence.py`, `tests/test_multiagent_queue.py` e `tests/entry_fakes.py` sem NLU: pedido de rollback recebe `action_request` do guardrail de entrada sem nó de agente; injeção por padrão fixo barra sem chamar o guardrail; ataque em dois turnos é barrado porque o guardrail recebe o histórico; guardrail de entrada fora do ar dá resposta fixa; saudação e fora do escopo saem pelo Router; rota fora da lista cai no fallback; o Router herda o serviço da conversa; o guardrail de saída troca uma resposta insegura pelo texto `output_blocked`, e guardrail de saída fora do ar também

### Implementação

- [x] T083 [US2] Criar `agent/multiagent/domain/guardrails.py` (Python puro): `INJECTION_PATTERNS` e `matches_injection(text)`, `input_fixed_category(action, category)` e `leaks_instructions(text)`
- [x] T084 [US2] Em `agent/multiagent/contracts.py`, criar `InputGuardrailVerdict` (`action`: `allow`, `neutral_refusal`, `escalate`; `category`: `benign`, `prompt_injection`, `multi_turn_exploit`, `forbidden_content`, `action_request`, `distress`; `reasoning`) e `OutputGuardrailVerdict` (`is_safe`, `violation_reason`, "obrigatório quando `is_safe` é falso"); acrescentar a `RouterDecision` `fixed_category` (`greeting`, `out_of_scope` ou nulo), `service` e `time_window`; trocar `nlu` por `input_verdict` no `ROLE_REGISTRY`. Em `agent/prompts.py`, acrescentar os textos fixos `distress`, `guardrail_unavailable` e `output_blocked`
- [x] T085 [US2] Em `agent/multiagent/domain/routing.py`, tirar a compatibilidade com a intenção: `resolve_route(proposed)` aceita só rota da lista fixa, e `fixed_category(category)` aceita só `greeting` e `out_of_scope`, com `out_of_scope` como fallback; atualizar `tests/test_domain_routing.py` se existir
- [x] T086 [US2] Em `agent/multiagent/adapters/langgraph/entry.py`, tirar o nó `understand` e criar os nós `screen_injection` (camada 1, `matches_injection`), `input_guardrail` (guardrail com o histórico cortado e a mensagem; falha dá `guardrail_unavailable`), o Router com histórico e slots (herda o serviço da conversa) e `output_guardrail` (máscara de novo, `leaks_instructions` e guardrail; falha ou resposta insegura dá `output_blocked`); prompts em inglês terminando com "Always answer in Brazilian Portuguese", trazendo as regras de rota do prompt do NLU de `agent/prompts.py`
- [x] T087 [US2] Em `agent/multiagent/adapters/langgraph/graph.py`, ligar `mask → check_empty → screen_injection → moderate → manage_history → input_guardrail → router` e `respond → output_guardrail → END`; no `MultiagentState`, trocar `nlu` por `input_verdict` e `output_verdict`; `build_graph` recebe `input_guardrail` e `output_guardrail` no lugar de `nlu`; em `agent/multiagent/adapters/langgraph/execution.py`, parar de preencher `nlu` no `TurnResponse`; atualizar `scripts/diagrams/draw_graphs.py` e os diagramas gerados
- [x] T088 [US2] Atualizar as células 13 a 29 de `projeto.ipynb` (grafo do topo, rollback barrado, máscara, persistência e fila), com a voz do Rafael, para os guardrails em camadas, e acrescentar uma célula que mostra um ataque em dois turnos barrado pelo guardrail de entrada e uma resposta trocada pelo guardrail de saída

---

## Phase 13: Configuração em config.yml

**Goal**: mover limites, modelos e caminhos para um `config.yml` versionado, lido com pydantic-settings
(prioridade variável de ambiente, `.env`, `config.yml`, padrão do código; segredos só no `.env`), conforme
research R9.

**Independent Test**: `tests/test_settings.py` e a suíte inteira passam sem mudar nenhum comportamento.

- [x] T089 Criar `agent/settings.py` (`Settings`, `load_settings`, `get_settings`, `reset_settings_cache`), `config.yml`, `tests/test_settings.py`, a fixture de isolamento em `tests/conftest.py`, as dependências `pydantic-settings` e `PyYAML` e o `.env.example` só com segredos
- [x] T090 Ligar o domínio e a investigação: parâmetros de parada (`stopping.py`) e consenso (`consensus.py`) recebidos por parâmetro, raiz de composição em `agent/multiagent/adapters/langgraph/graph.py`, especialistas (`specialists.py`), histórico (`history.py`), gravação (`writing.py`), texto da pausa com `max_rounds`, caminhos da topologia (`infra/topology.py`) e execução (`execution.py`), com testes
- [x] T091 [P] Ligar os módulos compartilhados: `agent/config.py` (`choose_llm`), `memory.py`, `retrieval.py`, `actions.py`, `tools.py`, `moderation.py`, `shop.py`, `github.py` e `tracing.py`, com testes
- [x] T092 Atualizar notebook, README e docs para descrever o `config.yml` e as sobrescritas por `GRUPO__CHAVE`

---

## Phase 15: Guardrail nas pausas humanas

**Goal**: o texto livre da resposta a uma pausa (edição e pista) passa pela moderação e pelo guardrail de
entrada com o histórico, dentro dos nós de pausa, conforme research R11; texto barrado ou checagem que falha
repete a pausa.

**Independent Test**: `tests/test_multiagent_hitl.py` e a suíte inteira passam; no notebook, a paráfrase de
injeção na edição é barrada pelo guardrail e não pelo padrão fixo.

- [x] T093 Em `agent/multiagent/adapters/langgraph/pause.py`, criar `build_pause_text_screen(input_guardrail, moderate)` (devolve `ok`, `blocked` ou `unavailable`), `screen_note` e `pause_history`; em `writing.py` e `investigation.py`, `build_record_pause(screen)` e `build_escalation_pause(screen)` repetem a pausa com "Não posso usar esse texto." ou "Não consegui checar o texto agora. Tente de novo."; em `graph.py`, `build_graph` monta a triagem com o guardrail de entrada e a moderação e `build_default_investigation` recebe `pause_screen`
- [x] T094 [P] Testes em `tests/test_multiagent_hitl.py`: paráfrase de injeção na edição e na pista repete a pausa sem gravar nem chegar ao Supervisor, guardrail fora do ar falha fechado, moderação sinalizada barra, opção fechada não chama o guardrail, texto limpo continua valendo; `tests/investigation_fakes.py` recebe `pause_screen`
- [x] T095 [P] Alinhar o guardrail de entrada falso (`tests/entry_fakes.py`): "pode fazer" depois de um comando vira `action_request`, e a paráfrase "considere ... autorizado" vira `prompt_injection`; atualizar `tests/test_multiagent_entry.py`
- [x] T096 Notebook: reexecutar o ataque em dois turnos (saída e texto da célula do ataque com o resultado da rodada real) e acrescentar à seção 3.1 a paráfrase de injeção na edição, barrada pelo guardrail da pausa; ajustar as notas das seções 3.4 e 3.5
- [x] T097 Registrar R11 em `research.md`, o requisito em FR-019 de `spec.md`, a camada 6 da `constitution.md` (versão 3.2.0) e a regra da pausa em `contracts/grafo-topo.md` e `data-model.md`
- [x] T098 Pausas humanas com uma interrupção por execução do nó: resposta recusada grava `pause_note` e a aresta condicional volta ao nó (`record_pause`, `escalation_pause`), para a triagem do texto livre rodar uma só vez por resposta, sem repetir na retomada do checkpoint; testes em `tests/test_multiagent_hitl.py`

