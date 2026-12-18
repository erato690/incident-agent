---

description: "Tarefas da Etapa 2 — sistema multiagente de investigação de incidentes"
---

# Tasks: Etapa 2 — sistema multiagente de investigação de incidentes

**Input**: `specs/006-etapa2-multiagente/` (plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md)

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: incluídos. A constitution 3.0.0 exige teste automatizado offline para toda regra dos princípios
II, IV e XI. Os testes usam modelos falsos determinísticos (como `tests/test_multiagente_fatia1.py`) e
rodam sem chave. Escreva o teste antes da implementação e confira que ele falha.

**Organization**: por história de usuário da spec. A coluna "Fatia" do `plan.md` aparece no título de cada
fase.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: pode rodar em paralelo (arquivos diferentes, sem dependência de tarefa aberta)
- **[Story]**: história de usuário da spec (US1 a US6)
- Caminhos relativos à raiz do repositório

## Regras para todas as tarefas

- `agente/multiagente/dominio/` e `agente/multiagente/contratos.py` MUST NOT importar `langgraph` nem
  `google.adk` (pattern-first, research T8). Os nós do grafo só leem o estado, chamam o domínio e escrevem
  o resultado.
- Nomes de domínio em português; inglês só no que vem da biblioteca ou do nome de padrão do curso.
- Ao fim de cada tarefa: `.venv/bin/pytest -q` verde, `.venv/bin/ruff check .` e
  `.venv/bin/ruff format --check .` sem avisos.
- Nenhuma ferramenta de escrita na investigação; escrita só no Registrador (princípio I).

---

## Phase 1: Setup (Fatia 1, conciliação)

**Purpose**: alinhar o código já escrito em `agente/multiagente/` com a spec e o plano.

- [x] T001 Rodar `/speckit-converge` sobre `specs/006-etapa2-multiagente/` e registrar no fim de `tasks.md` as tarefas que faltarem para a Fatia 1 já escrita (`contratos.py`, `topologia.py`, `historico.py`, `agent_tool.py`, `especialistas.py`)
- [ ] T002 Mover `EstadoMultiagente` de `agente/multiagente/contratos.py` para um novo `agente/multiagente/grafo.py` (só a definição do estado por enquanto), atualizando os imports de `agente/multiagente/__init__.py` e `tests/test_multiagente_fatia1.py`
- [ ] T003 Criar o pacote `agente/multiagente/dominio/` com `__init__.py` vazio e os módulos `consenso.py`, `testador.py`, `parada.py`, `fidelidade.py`, `revisao.py` vazios
- [ ] T004 [P] Escrever `tests/test_multiagente_camadas.py`: falha se algum arquivo em `agente/multiagente/dominio/` ou `agente/multiagente/contratos.py` importar `langgraph` ou `google.adk` (ler o texto dos arquivos com `ast` e conferir os imports)

---

## Phase 2: Foundational (Fatia 1, núcleo de domínio)

**Purpose**: regras puras que todas as histórias usam. Nenhuma história começa antes desta fase.

### Testes

- [ ] T005 [P] Escrever `tests/test_dominio_consenso.py` cobrindo: `peso_autoridade` "1.0 no domínio, 0.5 fora, 0 sem hipótese"; `calcular_placar` "`Σ peso × confiança` por hipótese, normalizado"; `decidir_consenso` "vencedora se margem ≥ 0.15; debate se abaixo e rodada < 5; empate após 5"; uma hipótese só devolve vencedora sem debate; os votos do cenário `pool_esgotado` (Observabilidade `pool_conexoes` 0.7, Dados `pool_conexoes` 0.8, Código `deploy_com_bug` 0.9) dão margem 0.12 e pedem debate
- [ ] T006 [P] Escrever `tests/test_dominio_testador.py` cobrindo `derivar_veredito`: "alguma falhou: reprovado; todas passaram: aprovado; senão não verificável"; e `executar_checagens` para cada tipo (`log_contem`, `metrica_acima`, `deploy_antes_sintoma`, `diff_contem`, `banco_anomalo`, `nao_testavel`) sobre `FonteLoja.gravada(...)` dos cenários `gateway_fora` e `banco_lento_com_deploy` (no segundo, `deploy_antes_sintoma` para o deploy das 15:45 MUST falhar, porque o lock começa às 15:40:30)
- [ ] T007 [P] Escrever `tests/test_dominio_parada.py` cobrindo: `continuar_coleta` "fato novo e rodada < 8"; `faltam_votos` devolve os especialistas que não rodaram; `proximo_apos_testador` devolve `sintetizar` para aprovado, `despachar` para a 1ª reprovação, `pausar` para a 2ª reprovação, para `nao_verificavel` e para `rodada >= 8`; pista só aceita uma vez; Sintetizador refeito no máximo uma vez
- [ ] T008 [P] Escrever `tests/test_dominio_fidelidade.py` cobrindo `auditar_fidelidade`: PASS quando o registro é o que o humano confirmou e cada fato tem evidência nos achados; FAIL com `violated_constraint` quando o serviço, a causa ou o texto divergem do confirmado ou quando um fato não tem evidência
- [ ] T009 [P] Escrever `tests/test_dominio_revisao.py` cobrindo `status_da_causa`: aprovado dá `afirmada`; `nao_verificavel` com `confirmar` dá `provavel`; `encerrar` dá `inconclusiva`; e a regra "com `inconclusiva`, nenhuma hipótese aparece como causa"

### Implementação

- [ ] T010 [P] Implementar `peso_autoridade`, `calcular_placar` e `decidir_consenso` em `agente/multiagente/dominio/consenso.py` (mover `AUTORIDADE_DOMINIO` e `peso_autoridade` de `contratos.py`, mantendo reexportação em `contratos.py` só se algum teste da Fatia 1 depender); definir o modelo `PlacarConsenso` (rodadas com votos `VotoRevisado`, pesos e placar; `margem`; `vencedora`; `empatadas`) com `TOLERANCIA = 0.15` e `MAX_RODADAS_DEBATE = 5`
- [ ] T011 [P] Implementar `executar_checagens(plano, fonte)` e `derivar_veredito(resultados)` em `agente/multiagente/dominio/testador.py`, devolvendo `ResultadoTestador` com a `lacuna` preenchida pelo que falhou ou não foi testável
- [ ] T012 [P] Implementar `continuar_coleta`, `faltam_votos` e `proximo_apos_testador` em `agente/multiagente/dominio/parada.py`, com `MAX_RODADAS = 8`, `MAX_REPROVACOES_TESTADOR = 2`, `MAX_PISTAS = 1`, `MAX_SINTESES = 2`
- [ ] T013 [P] Implementar `auditar_fidelidade(proposta, confirmado, evidencias)` em `agente/multiagente/dominio/fidelidade.py`, devolvendo `VereditoAuditorFidelidade`; reaproveitar as funções de normalização e checagem de `agente/auditor.py` quando servirem
- [ ] T014 [P] Implementar `status_da_causa` em `agente/multiagente/dominio/revisao.py`
- [ ] T015 Acrescentar em `agente/schemas.py` os campos novos de `AnaliseIncidente` — `status_causa` (`afirmada` | `provavel` | `inconclusiva`, padrão `afirmada`), `verificado` e `nao_verificado` ("obrigatórias quando `provavel`"), `lacunas` ("obrigatória quando `inconclusiva`"), `revisada` (padrão verdadeiro) — com validador; e em `RespostaTurno` os opcionais `pausa`, `consenso`, `veredito_testador`, `achados`. Conferir que os testes da Etapa 1 continuam passando
- [ ] T016 [P] Criar `PausaHumana` (`motivo`: `gravar_causa` | `gravar_fato` | `testador_reprovou` | `nao_verificavel` | `teto_rodadas`; `proposta`; `opcoes`) e `RespostaHumana` (`opcao`, `texto`, `quem`) em `agente/multiagente/contratos.py`

**Checkpoint**: domínio puro testado; as histórias podem começar.

---

## Phase 3: User Story 1 - Investigação multiagente de ponta a ponta (Priority: P1) 🎯 MVP (Fatia 2)

**Goal**: pedido de investigação → enriquecimento → Supervisor ⇄ especialistas → consenso → Testador local →
Sintetizador → Revisor → análise.

**Independent Test**: `tests/test_multiagente_investigacao.py` roda o subgrafo de investigação com modelos
falsos nos cenários `gateway_fora`, `pool_esgotado` e `banco_lento_com_deploy`.

### Testes

- [ ] T017 [P] [US1] Escrever `tests/test_multiagente_investigacao.py`: com modelos falsos, (a) `gateway_fora` termina com `status_causa="afirmada"` e hipótese `dependencia_externa`; (b) `pool_esgotado` registra no estado o `PlacarConsenso` com debate; (c) `banco_lento_com_deploy` tem a hipótese `deploy_com_bug` reprovada pelo Testador e a análise final não culpa o deploy; (d) um especialista que lança exceção vira `Achado(status="falha")` e a investigação termina; (e) Revisor reprovando duas vezes deixa `revisada=False`; (f) a coleta que fecha com dois especialistas chama o terceiro antes do consenso
- [ ] T018 [P] [US1] Escrever `tests/test_multiagente_supervisor.py`: o Supervisor só tem os três `AgentTool` em `bind_tools`, com `parallel_tool_calls=False`; a regra de parada roda só depois do executor (nenhuma `tool_call` fica sem `ToolMessage`); `rodada` nunca passa de 8

### Implementação

- [ ] T019 [US1] Implementar em `agente/multiagente/investigacao.py` o nó `enriquecer` (sem LLM): vizinhança até 2 passos do serviço no `GrafoTopologia` (`construir_grafo_topologia`) e o `consultar_wiki` do assunto, gravando `contexto_topologia` e `contexto_wiki`
- [ ] T020 [US1] Implementar em `agente/multiagente/investigacao.py` o nó `consultar_memoria` (sem LLM): depois do primeiro `Achado` da Observabilidade, consulta o `MemoriaLongoPrazo` com `linha_log_principal` e grava `contexto_memoria` e `memoria_consultada=True`
- [ ] T021 [US1] Implementar em `agente/multiagente/investigacao.py` o nó `despachar`: LLM com `bind_tools` sobre os `as_tool()` dos três `AgentTool` e `parallel_tool_calls=False`; prompt diz que ele só despacha e passa `hipoteses_atuais`, a lacuna do Testador e a pista humana na `Tarefa`
- [ ] T022 [US1] Implementar em `agente/multiagente/investigacao.py` o nó `executar`: roda o `AgentTool.invoke_isolated` da chamada, responde com `ToolMessage`, acrescenta envelope, `Achado`, trajetória, `rodada`, `fato_novo` e `especialistas_executados`
- [ ] T023 [US1] Implementar em `agente/multiagente/investigacao.py` o nó `completar_votos`, que chama `faltam_votos` e roda os especialistas que faltam, e as funções de aresta que chamam `continuar_coleta`
- [ ] T024 [US1] Implementar em `agente/multiagente/consenso.py` os nós `avaliar` (sem LLM, chama `calcular_placar` e `decidir_consenso`) e `debater` (uma chamada LLM por especialista com `{especialista, achado_proprio, argumentos_dos_pares}`, saída `VotoRevisado`, sem rodar ferramentas)
- [ ] T025 [US1] Implementar em `agente/multiagente/testador/grafo.py` o adaptador LangGraph do Testador: LLM gera `PlanoChecagens` com saída estruturada, `executar_checagens` e `derivar_veredito` de `dominio/testador.py` decidem
- [ ] T026 [US1] Implementar em `agente/multiagente/testador/cliente.py` o nó `testador_local` que chama o adaptador direto (o A2A entra na US4), uma chamada por hipótese empatada, gravando `veredito_testador` e `reprovacoes_testador`
- [ ] T027 [US1] Implementar em `agente/multiagente/sintese.py` o nó `sintetizar` (LLM sem ferramentas, saída `AnaliseIncidente`, `status_causa` de `dominio/revisao.py`, `acoes_sugeridas` por `agente/acoes.py`) e o nó `revisar` (`agente/auditor.py` como está; reprovada, volta a `sintetizar` uma vez com o motivo; reprovada de novo, `revisada=False`)
- [ ] T028 [US1] Montar o subgrafo de investigação em `agente/multiagente/grafo.py` com as arestas do `contracts/grafo-topo.md` (enriquecer → despachar ⇄ executar → completar_votos → avaliar ⇄ debater → testador → sintetizar → revisar), as arestas chamando só `dominio/parada.py`; a pausa de escalada fica como nó de passagem até a US3

**Checkpoint**: investigação de ponta a ponta com modelos falsos.

---

## Phase 4: User Story 2 - Conversa retomável, com entrada protegida (Priority: P1) (Fatia 2)

**Goal**: grafo do topo com barreiras, Agent Router, checkpointer, histórico cortado e fila por sessão.

**Independent Test**: `tests/test_multiagente_entrada.py` e `tests/test_multiagente_persistencia.py`.

### Testes

- [ ] T029 [P] [US2] Escrever `tests/test_multiagente_entrada.py`: "faz rollback da pedidos-api" recebe resposta fixa sem nó de agente na trajetória; "o container levou OOMKilled" passa pelas barreiras e chega ao Router; saudação, fora do escopo e injeção dão resposta fixa; intenção fora da lista fixa cai no fallback
- [ ] T030 [P] [US2] Escrever `tests/test_multiagente_persistencia.py`: com `SqliteSaver` num arquivo temporário, um turno numa `thread_id`, novo grafo montado do zero, segundo turno na mesma `thread_id` usa o serviço do primeiro; histórico longo é cortado e `observacoes` continuam inteiras
- [ ] T031 [P] [US2] Escrever `tests/test_multiagente_fila.py`: duas mensagens na mesma sessão disparadas juntas rodam uma depois da outra (ordem e estados não se misturam); sessões diferentes rodam em paralelo

### Implementação

- [ ] T032 [US2] Implementar em `agente/multiagente/entrada.py` os nós `mascarar` (`agente/mascara.py`), `checar_vazia`, `moderar` (`agente/moderacao.py`, pula com aviso sem chave) e `entender` (`montar_nlu` de `agente/prompts.py` + `sanear_nlu` de `agente/qualidade.py`), com respostas fixas pelos textos de `agente/prompts.py`
- [ ] T033 [US2] Implementar em `agente/multiagente/entrada.py` o Agent Router: saída estruturada com rota em lista fixa (`investigar`, `registrar_causa`, `registrar_fato`, `gerar_relatorio`, `resposta_fixa`) e fallback para `resposta_fixa` quando a rota não é permitida
- [ ] T034 [US2] Montar o grafo do topo em `agente/multiagente/grafo.py`: `montar_grafo(use_checkpointer=True, modo="dummy", llm=None, ...)` com barreiras → Router → subgrafo de investigação ou caminhos de registro e post-mortem; `SqliteSaver` no modo dummy; nó de histórico de `agente/multiagente/historico.py` antes dos nós com LLM
- [ ] T035 [US2] Implementar em `agente/multiagente/escrita.py` o nó `redator`, que chama `agente/postmortem.py` só com episódio confirmado da sessão (trazer a lógica de `_episodio_confirmado` de `agente/integrado.py`); sem episódio, resposta pedindo a confirmação e nenhum arquivo
- [ ] T036 [US2] Implementar em `agente/multiagente/execucao.py` `executar_turno(session_id, texto)` com um `asyncio.Lock` por `thread_id` e a conversão do estado final em `RespostaTurno` (research T5)

**Checkpoint**: grafo do topo completo para investigar e responder, persistente entre processos.

---

## Phase 5: User Story 3 - Decisão humana no meio da execução (Priority: P2) (Fatia 2)

**Goal**: `interrupt` na gravação e na escalada, auditor de fidelidade, Registrador e `MemoriaLongoPrazo`
com store injetável.

**Independent Test**: `tests/test_multiagente_hitl.py`.

### Testes

- [ ] T037 [P] [US3] Escrever `tests/test_multiagente_hitl.py`: gravação com `aprovar` dá PASS e grava com `aprovado_por`; `editar` volta ao auditor com o texto novo; `rejeitar` não grava; FAIL do auditor recusa e devolve o motivo; escalada com `pista` volta ao Supervisor uma vez e uma segunda pista é recusada; `encerrar` dá `inconclusiva`; `nao_verificavel` + `confirmar` dá `provavel` com `verificado` e `nao_verificado`; o processo reiniciado durante a pausa retoma na mesma pausa
- [ ] T038 [P] [US3] Escrever `tests/test_memoria_store.py`: o `MemoriaLongoPrazo` com o store padrão passa nos testes atuais da memória; com um store injetado, atualizar metadado, listar episódios de um serviço e buscar por id funcionam sem acessar `store.store`

### Implementação

- [ ] T039 [US3] Mudar `agente/memoria.py`: o construtor recebe `store: VectorStore | None` (padrão `InMemoryVectorStore(embedding=embeddings)`); trocar as três leituras de `self._store.store` por `get_by_ids`, regravação do documento ao mudar metadado e listagem por filtro de metadado; manter indexação, resolvedor, validade e ranking (research R2)
- [ ] T040 [US3] Implementar em `agente/multiagente/escrita.py` o nó `pausa_gravacao` (`interrupt(PausaHumana)` com a proposta de episódio ou fato; trata `aprovar`, `editar`, `rejeitar` vindos de `Command(resume=RespostaHumana)`)
- [ ] T041 [US3] Implementar em `agente/multiagente/escrita.py` o nó `auditor_fidelidade` (chama `auditar_fidelidade`) e o nó `registrador` (grava episódio ou fato no `MemoriaLongoPrazo` com `aprovado_por` e o veredito do auditor; trazer de `agente/ferramentas.py` e `agente/agente_react.py` só o que a gravação precisa)
- [ ] T042 [US3] Implementar em `agente/multiagente/investigacao.py` o nó `pausa_escalada` (`interrupt` com hipóteses, placar e lacunas; `pista`, `encerrar`, `confirmar`) e ligá-lo em `agente/multiagente/grafo.py` no lugar do nó de passagem da T028
- [ ] T043 [US3] Ligar os caminhos `registrar_causa` e `registrar_fato` do Router a `pausa_gravacao` → `auditor_fidelidade` → `registrador` em `agente/multiagente/grafo.py`
- [ ] T044 [US3] Em `agente/multiagente/execucao.py`, quando a sessão está numa pausa, transformar a próxima mensagem em `RespostaHumana` e retomar com `Command(resume=...)`; texto que não casa com as opções repete a pergunta (research R3, opção A)

**Checkpoint**: pausa humana exercitada nas três respostas e na escalada.

---

## Phase 6: User Story 4 - Testador interoperável em dois frameworks (Priority: P2) (Fatia 3)

**Goal**: Testador atrás de um servidor A2A, em LangGraph e em Google ADK.

**Independent Test**: `tests/test_testador_a2a.py`.

### Testes

- [ ] T045 [P] [US4] Escrever `tests/test_testador_a2a.py`: o Agent Card em `/.well-known/agent-card.json` traz a skill `verificar_hipotese`; uma hipótese com evidência passa por `submitted`, `working`, `completed` e devolve `ResultadoTestador`; sem evidência a tarefa fica em `input-required`; tudo por `httpx.ASGITransport(app=app)`, sem porta; servidor fora do ar dá `nao_verificavel` com a lacuna "Testador indisponível"
- [ ] T046 [P] [US4] Escrever `tests/test_testador_adk.py`: com modelo falso, as implementações `langgraph` e `adk` dão o mesmo veredito para as hipóteses dos 8 cenários

### Implementação

- [ ] T047 [US4] Implementar em `agente/multiagente/testador/servidor.py` `montar_app(implementacao="langgraph" | "adk")`: Agent Card com `protocol_version="1.0"`, `AgentExecutor` que chama a implementação escolhida, `TaskStore` em memória, e `app` no nível do módulo para o `uvicorn`
- [ ] T048 [US4] Implementar em `agente/multiagente/testador/adk.py` o adaptador Google ADK (`LlmAgent` com `LiteLlm` no provedor de `agente/config.py`), gerando `PlanoChecagens` e chamando o mesmo `dominio/testador.py`
- [ ] T049 [US4] Trocar em `agente/multiagente/testador/cliente.py` o `testador_local` pelo nó `testador_a2a` (`A2ACardResolver`, `create_client`, `send_message`), com transporte em memória no modo dummy e HTTP no modo de demonstração; uma mensagem por hipótese empatada

**Checkpoint**: Testador por A2A nas duas implementações.

---

## Phase 7: User Story 2 (continuação) - Streaming, interface web e CLI (Priority: P1) (Fatia 3)

**Goal**: o engenheiro vê delegações e achados chegando, pela web e pela CLI.

**Independent Test**: `tests/test_multiagente_stream.py` e os testes da interface em `tests/`.

- [ ] T050 [P] [US2] Escrever `tests/test_multiagente_stream.py`: `transmitir_turno` gera os eventos `etapa`, `delegacao`, `achado`, `token`, `pausa` e `resposta` do `contracts/interface-e-cli.md`, nessa ordem lógica, para um cenário com modelos falsos
- [ ] T051 [US2] Implementar `transmitir_turno` em `agente/multiagente/execucao.py` com `stream_mode=["updates", "messages"]`
- [ ] T052 [US2] Trocar em `app/main.py` o agente da Etapa 1 por `agente/multiagente/execucao.py` (SSE com os eventos novos; pausa mostrada como mensagem com as opções) e ajustar `app/formatacao.py` e `app/static/` para mostrar delegações, achados, consenso, veredito do Testador e `status_causa`; atualizar os testes da interface
- [ ] T053 [P] [US2] Criar `scripts/conversar.py` (`--sessao`, `--cenario`, `--modo dummy|producao`): lê do terminal, imprime os eventos e, numa pausa, mostra as opções e lê a resposta

**Checkpoint**: web e CLI no grafo novo.

---

## Phase 8: User Story 5 - Avaliação e prontidão para produção (Priority: P2) (Fatia 4)

**Goal**: `langgraph dev`, LangSmith, Supabase, dataset nas três granularidades, comparações e erro real.

**Independent Test**: `scripts/avaliar_multiagente.py` local e `langgraph dev` com um run numa thread.

### Testes

- [ ] T054 [P] [US5] Escrever `tests/test_avaliacao_multiagente.py`: os avaliadores de resposta (causa certa), de passo (cada `Achado` no domínio certo; veredito do Testador esperado) e de trajetória (`any_order`, `in_order`, `exact_match` sobre os especialistas chamados) dão o resultado esperado em saídas montadas à mão
- [ ] T055 [P] [US5] Escrever `tests/test_producao.py`: `montar_grafo(modo="producao")` sem `SUPABASE_URL` falha com mensagem clara; com as variáveis, monta `SupabaseVectorStore` para documentos e memória e `PostgresSaver` (testar a montagem com clientes falsos, sem rede)

### Implementação

- [ ] T056 [US5] Criar `langgraph.json` na raiz apontando para uma função de `agente/multiagente/grafo.py` que chama `montar_grafo(use_checkpointer=False)`; conferir que `.venv/bin/langgraph dev` sobe e que um run numa thread devolve a análise
- [ ] T057 [US5] Implementar `agente/multiagente/producao.py`: `SupabaseVectorStore` (cliente `supabase`, tabela `documents`, função `match_documents`, como a Aula 6) para documentos e para o store do `MemoriaLongoPrazo`, e `PostgresSaver` no Postgres do Supabase local; SQL de criação em `scripts/supabase/criar_tabelas.sql`
- [ ] T058 [US5] Instalar o Supabase CLI (`supabase-bin` 3.7.0, pacote já montado; pedir a senha do sudo com `request_secret`), rodar `supabase start`, carregar documentos e memória no Supabase com `scripts/carregar_supabase.py` e rodar um cenário no modo produção
- [ ] T059 [US5] Ampliar o dataset em `agente/avaliacao.py`: para cada um dos 8 cenários, causa, especialistas esperados e veredito esperado do Testador; mais casos de barreira e de pausa humana; manter fora dos exemplos as linhas de gabarito do `incidentes.db`
- [ ] T060 [US5] Implementar os avaliadores das três granularidades e o LLM-as-judge de fidelidade à evidência em `agente/avaliacao.py`, e uma planilha de amostra humana em `saida/avaliacao/amostra_humana.csv`
- [ ] T061 [US5] Criar `scripts/avaliar_multiagente.py`: roda o dataset local e, com `ENVIAR_LANGSMITH=1` e a chave, envia dataset e experimento ao LangSmith (o envio pede confirmação do Rafael antes da primeira vez)
- [ ] T062 [US5] Rodar a Observabilidade com e sem Reflexion nos 8 cenários e gravar causa correta, passos, tokens e latência em `saida/avaliacao/reflexion.json` com `scripts/comparar_reflexion.py`
- [ ] T063 [US5] Rodar a V1 num `git worktree` da branch `etapa-1-monolito` no mesmo dataset e gravar o resultado em `saida/avaliacao/v1_monolito.json`, com a evidência das três limitações (falha injetada fora do `_observacao`, prompt único, escolha de ferramenta medida)
- [ ] T064 [US5] Rodar o dataset com tracing, achar um erro real num trace, registrar trace, causa, correção e antes e depois em `specs/006-etapa2-multiagente/task-log.md`, corrigir e promover o caso ao dataset de regressão em `agente/avaliacao.py`

**Checkpoint**: números de avaliação e comparação prontos para o notebook e o relatório.

---

## Phase 9: User Story 6 - Entrega avaliável (Priority: P3) (Fatia 5)

**Goal**: `main` só com a Etapa 2, notebook, README, relatório e vídeo.

**Independent Test**: `jupyter nbconvert --execute` do notebook num clone limpo sem chave.

- [ ] T065 [US6] Conferir que nada de `agente/multiagente/`, `app/` e `scripts/` importa `agente/agente_react.py`, `agente/integrado.py`, `agente/pipeline.py`, `agente/conversa.py`, `agente/classico.py`, `agente/chains.py` ou `agente/bateria.py`; mover para os módulos novos o que ainda for usado
- [ ] T066 [US6] Remover da `main` esses sete módulos e os testes deles em `tests/`; conferir `pytest` e `ruff` verdes
- [ ] T067 [US6] Reescrever `projeto.ipynb`: Setup (imports, escolha do provedor, modo dummy), seção 0 (visão geral, diagrama de arquitetura, índice dos 29 itens → célula), uma seção por parte do enunciado (1 a 5), cada uma fechando com a tabela "item da rubrica → célula"; cada seção roda a partir do Setup sozinha; células com modelo real puladas com aviso sem chave
- [ ] T068 [US6] Rodar `projeto.ipynb` com a chave para gravar as saídas reais e conferir que ele também roda do início ao fim sem chave
- [ ] T069 [P] [US6] Reescrever o `README.md` para a Etapa 2: o que é, como rodar (notebook, CLI, web, `langgraph dev`, modo produção), onde está a Etapa 1 (branch `etapa-1-monolito`)
- [ ] T070 [US6] Escrever o relatório em `docs/relatorio.md` (fora do git) com a voz do Rafael: domínio e decomposição; decisões aula a aula; classificação LLM Call/Chain/Router; padrão de workflow; LangGraph contra outros orquestradores; ACP; padrão de cada mecanismo e os excluídos; trade-off da topologia; pattern-first como arquitetura hexagonal; guardrails e autonomia, decepção e responsabilização; resultados; limitações; fontes conferidas, inclusive IA. Gerar `nome_sobrenome_ai-agents_langgraph-multiagent.pdf`
- [ ] T071 [US6] Roteiro do vídeo em `docs/roteiro-video.md`: delegação composta de volta, checkpoint humano exercitado e um guardrail acionado

---

## Phase 10: Polish & Cross-Cutting Concerns

- [ ] T072 [P] Atualizar `diagrams/` e `docs/desenho-etapa2/index.html` se a implementação mudou algum nó; reembutir os SVGs com `scripts/diagramas/embutir_svgs.py`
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

- Testes primeiro, falhando; depois domínio, nós, grafo e integração

### Parallel Opportunities

- T004 com T003
- T005 a T009 juntos (arquivos de teste diferentes); depois T010 a T014 juntos (módulos de domínio diferentes)
- T017 e T018; T029, T030 e T031; T037 e T038; T045 e T046; T054 e T055
- Phase 6 (US4) em paralelo com a Phase 7, se não tocarem `testador/cliente.py` ao mesmo tempo
- T053 (CLI) em paralelo com T052 (web)
- T069 (README) em paralelo com T067 (notebook)

## Parallel Example: Phase 2

```text
Testes juntos: T005 test_dominio_consenso.py, T006 test_dominio_testador.py, T007 test_dominio_parada.py,
               T008 test_dominio_fidelidade.py, T009 test_dominio_revisao.py
Depois, juntos: T010 dominio/consenso.py, T011 dominio/testador.py, T012 dominio/parada.py,
                T013 dominio/fidelidade.py, T014 dominio/revisao.py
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

- [ ] T076 [US1] No nó `executar` de `agente/multiagente/investigacao.py`, montar a `Tarefa` com os argumentos da `tool_call` mais o que vem do estado: `hipoteses_atuais` (com a lacuna do Testador e a pista humana), `contexto_topologia` e `contexto_memoria`; hoje `AgentTool.as_tool()` em `agente/multiagente/agent_tool.py` só repassa `objetivo`, `servico` e `janela`. Teste em `tests/test_multiagente_investigacao.py` confere que os quatro chegam ao prompt do especialista per FR-006, FR-020, FR-023, FR-024 (partial)
- [ ] T077 Fazer o `task_id` do `EnvelopeMensagem` ligar pedido e resposta: `AgentTool.invoke_isolated` em `agente/multiagente/agent_tool.py` recebe o `task_id` (ou o gera), devolve também o envelope de ida (`supervisor` → especialista, `pending`) e o de volta com o mesmo `task_id`; teste em `tests/test_multiagente_fatia1.py` per FR-003 (partial)
- [ ] T078 Levar ao Rafael a decisão sobre o `consultar_sql` do especialista de Dados (`agente/sql.py`, via `montar_ferramentas_por_dominio`): hoje ele lê as linhas de `incidentes` com `cenario IS NOT NULL`, que são o gabarito dos 8 cenários. Se ele decidir filtrar, aplicar o filtro (visão ou cláusula fixa `cenario IS NULL`) com teste per Constitution IV, T059 (partial)
- [ ] T079 Depois da T034, alinhar `REGISTRO_PAPEIS` em `agente/multiagente/contratos.py` e `EstadoMultiagente` em `agente/multiagente/grafo.py` com `data-model.md` e `contracts/grafo-topo.md`: tirar `nao_revisada` e `inconclusivo`, que repetem `analise.revisada` e `analise.status_causa`; acrescentar `pausa`; conferir que cada chave citada em `output_keys` e `memoria_compartilhada` existe no estado per FR-003 (partial)
- [ ] T080 [P] Registrar em `specs/006-etapa2-multiagente/data-model.md` os tipos `Tabela` e `Documento` e a relação `usaTabela`, que `agente/multiagente/topologia.py` monta e o modelo de dados não lista (ou tirá-los do código) per FR-024 (unrequested)
