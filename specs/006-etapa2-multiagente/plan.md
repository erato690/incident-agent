# Implementation Plan: Etapa 2 — sistema multiagente de investigação de incidentes

**Branch**: `etapa-2-multiagente` | **Date**: 2026-12-18 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/006-etapa2-multiagente/spec.md`

## Summary

Trocar o agente único da Etapa 1 por um grafo de estado em LangGraph: guardrails em camadas como nós (Aula 5),
Agent Router na entrada, Supervisor que só despacha para três especialistas em `AgentTool`, consenso ponderado, Testador
TDG atrás de um servidor A2A (em LangGraph e em Google ADK), Sintetizador, Revisor e um caminho de escrita
com `interrupt` e auditor de fidelidade. A organização é pattern-first: as regras de domínio ficam num
núcleo em Python puro, os contratos em Pydantic sem framework, e o LangGraph (ou o ADK, no Testador) é só a
camada de orquestração. O trabalho vai em cinco fatias testáveis; a primeira já está escrita em
`agent/multiagent/` e entra conciliada.

## Technical Context

**Language/Version**: Python 3.12 (`.venv`; o Dockerfile usa `python:3.12-slim`)

**Primary Dependencies**: `langgraph`, `langgraph-checkpoint-sqlite`, `langgraph-checkpoint-postgres`,
`pydantic-settings` e `PyYAML` (`config.yml`, research R9), `langgraph-cli[inmem]`, `langsmith`, `a2a-sdk[http-server]`, `google-adk[extensions,a2a]`, mais o que já
existia (`langchain`, `langchain-openai`, `langchain-deepseek`, `langchain-community`, `faiss-cpu`,
FastAPI) e `supabase` (cliente do `SupabaseVectorStore`, research R1).

**Storage**: estado do grafo em `SqliteSaver` (dummy) ou `PostgresSaver` (produção); documentos em FAISS
(dummy) ou Supabase com PGVector (produção); memória de longo prazo no `LongTermMemory`, em memória com
JSON (dummy) ou no Supabase (produção, research R2); `dados/incidentes.db` só leitura.

**Testing**: `pytest` offline com modelos falsos; `ruff check` e `ruff format --check`.

**Target Platform**: Linux local; interface web em Docker; servidor de desenvolvimento `langgraph dev`.

**Project Type**: biblioteca Python (`agent/`) com interface web (`app/`), CLI (`scripts/`) e notebook.

**Performance Goals**: uma investigação completa nos 8 cenários com no máximo 8 rodadas de especialista; a
latência e os tokens por cenário são medidos e reportados, sem meta fixa.

**Constraints**: notebook roda inteiro sem chave e sem rede; nenhuma ferramenta de escrita na
investigação; prazo 2026-12-21 23:59.

**Scale/Scope**: 8 cenários, 3 especialistas, 1 Testador em 2 frameworks, 1 usuário por sessão.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Princípio | Como o plano atende | Status |
|---|---|---|
| I Só leitura | Especialistas e Testador só com ferramentas de leitura; escrita só no nó Registrador | OK |
| II Evidência | `Finding` com fato e fonte; Testador antes de afirmar; Revisor antes da resposta; `cause_status` na análise | OK |
| III Barreira | Barreiras determinísticas, guardrail de entrada e Router como nós antes de qualquer agente; guardrail de saída antes da resposta | OK |
| IV Memória | `interrupt` + auditor de fidelidade antes de gravar; `LongTermMemory` sem reconstruir; topologia sem gabarito | OK |
| V Padrões das aulas | Todas as peças da lista da constitution; R1 escolhe a forma da Aula 6 | OK |
| VI Modelos | `choose_llm` existente para todos os nós; `LiteLlm` no ADK com o mesmo provedor | OK |
| VII Offline | Modo dummy padrão; A2A em memória; dependências declaradas | OK |
| VIII JSON | Contratos Pydantic em `contracts.py`; post-mortem pelo template existente | OK |
| IX Rubrica | Cada tarefa aponta item da rubrica (tabela da spec) | OK |
| X Entrega | Notebook reescrito com seção 0; Etapa 1 só na branch (research T1, T2) | OK |
| XI Coordenação em código | Regras de parada e tetos no núcleo `domain/`; as arestas só chamam essas funções; falha vira `Finding` | OK |

Sem violações. Reavaliado depois da Fase 1: continua sem violações.

## Project Structure

### Documentation (this feature)

```text
specs/006-etapa2-multiagente/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── grafo-topo.md
│   ├── testador-a2a.md
│   └── interface-e-cli.md
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
agent/
├── multiagent/
│   ├── contracts.py        # Task, Finding, MessageEnvelope, ROLE_REGISTRY (só Pydantic)
│   ├── domain/             # núcleo pattern-first, Python puro, sem import de framework
│   │   ├── consensus.py    # peso de autoridade, placar, margem, vencedora ou empate, has_votes
│   │   ├── tester.py       # runner das checagens (run_pruned_checks), veredito em código, evidence_gate, pick_result
│   │   ├── tester_prompt.py # texto do Testador para o LLM, igual nas duas implementações; recebe o objeto da fonte de dados (ShopSource, permitido em DOMAIN_ALLOWED)
│   │   ├── stopping.py     # continuar coleta, completar votos, escalar, tetos
│   │   ├── fidelity.py     # checagens do auditor de fidelidade
│   │   ├── review.py       # status da causa e regras da análise final
│   │   └── guardrails.py   # padrões fixos de injeção, veredito do guardrail de entrada para texto fixo, checagem da saída
│   ├── infra/              # acesso a dados, sem framework de agente
│   │   └── topology.py     # grafo de topologia (Backstage), lê sqlite e arquivos
│   └── adapters/
│       ├── langgraph/      # nós e subgrafos LangGraph/LangChain, finos, chamando domain/
│       │   ├── history.py      # filtro e corte do histórico
│       │   ├── agent_tool.py   # AgentTool com invoke_isolated e as_tool
│       │   ├── specialists.py  # Observabilidade, Dados, Código
│       │   ├── entry.py        # guardrails de entrada e saída e Agent Router como nós
│       │   ├── investigation.py # enriquecimento, memória, dispatch, execute, complete_votes, parada
│       │   ├── consensus.py    # nós evaluate e debate, chamando domain/consensus.py
│       │   ├── tester/
│       │   │   ├── graph.py    # adaptador LangGraph do Testador (LangGraphTester), chamando domain/tester.py
│       │   │   └── client.py   # nós tester_a2a (cliente A2A) e local_tester (chamada direta)
│       │   ├── synthesis.py    # Sintetizador e Revisor
│       │   ├── writing.py      # pausa humana, auditor de fidelidade, Registrador, Redator
│       │   ├── graph.py        # MultiagentState, build_graph(use_checkpointer, mode) e subgrafo de investigação
│       │   ├── execution.py    # stream, fila por thread, conversão para TurnResponse
│       │   ├── wiki.py         # query_wiki sobre o índice do modo (FAISS local ou documentos do Supabase)
│       │   ├── platform.py     # platform_graph (langgraph.json) e UnconfiguredChatModel
│       │   └── production.py   # ProductionBackends, SupabaseStore, DistanceIndex e PostgresSaver
│       ├── adk/            # adaptador Google ADK do Testador (tester.py: AdkTester)
│       └── a2a/            # servidor (server.py: Agent Card, AgentExecutor, TaskStore) e cliente (client.py) A2A do Testador
├── memory.py, auditor.py, postmortem.py, actions.py, tools.py, moderation.py,
│   masking.py, sql.py, retrieval.py, evaluation.py, shop.py, github.py, schemas.py   # reaproveitados
app/main.py                 # chama agent/multiagent/adapters/langgraph/execution.py
scripts/converse.py         # CLI
scripts/evaluate_multiagent.py
langgraph.json
projeto.ipynb               # reescrito para a Etapa 2
tests/test_multiagent_*.py
```

**Structure Decision**: o sistema novo fica no pacote `agent/multiagent/`, reaproveitando os módulos de
`agent/` que o desenho mantém. Pattern-first (research T8, R6): `domain/` e `contracts.py` não importam
framework, adaptador nem infra, e `tests/test_architecture.py` confere isso; cada framework tem a sua pasta
em `adapters/`, com nós finos que leem o estado, chamam o domínio e escrevem o resultado. Os módulos do monólito saem na fatia 5 (research T2).

## Fatias

Cada fatia termina com os testes passando e o `ruff` limpo.

| Fatia | Entrega | Itens da rubrica | Depende de |
|---|---|---|---|
| 1. Base | Contratos, topologia, histórico, `AgentTool`, especialistas: já escritos; conciliar com a spec (`/speckit-converge`); tirar o `MultiagentState` de `contracts.py`; criar `domain/` com as regras e os testes delas | 1.3, 1.5, 2.4, 5.5 (parte), 5.6 (núcleo) | — |
| 2. Grafo e investigação | Guardrails de entrada e saída e Router como nós; enriquecimento e memória; Supervisor, executor, completar votos e parada; consenso; Testador local (núcleo + LangGraph); Sintetizador e Revisor; escrita com `interrupt` e auditor; Redator; `build_graph` com `SqliteSaver` | 1.1, 1.2, 1.4, 2.1, 2.2, 2.5, 3.4, 5.2, 5.3, 5.4 | 1 |
| 3. Interoperabilidade e uso | Servidor e cliente A2A; Testador em ADK; streaming; fila por thread; interface web e CLI no grafo novo | 3.1, 3.3, 3.5, 5.6 | 2 |
| 4. Produção e avaliação | `langgraph.json` e `langgraph dev`; LangSmith; modo produção com Supabase (`SupabaseVectorStore` para documentos e memória; `LongTermMemory` recebendo o store pelo construtor, research R2); dataset e avaliadores nas três granularidades; Reflexion com e sem; V1 contra V2; erro real corrigido | 1.6, 4.1 a 4.6, 5.5 | 3 |
| 5. Entrega | Remover o monólito da `main`; notebook com seção 0; README; relatório PDF; vídeo | todos, 2.3, 3.2, 3.6, 5.1 | 4 |

Fatias 3 e 4 podem andar em paralelo depois da 2, se não tocarem os mesmos arquivos.

## Complexity Tracking

Sem violações da constitution.
