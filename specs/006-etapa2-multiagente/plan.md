# Implementation Plan: Etapa 2 — sistema multiagente de investigação de incidentes

**Branch**: `etapa-2-multiagente` | **Date**: 2026-12-18 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/006-etapa2-multiagente/spec.md`

## Summary

Trocar o agente único da Etapa 1 por um grafo de estado em LangGraph: barreiras como nós, Agent Router na
entrada, Supervisor que só despacha para três especialistas em `AgentTool`, consenso ponderado, Testador
TDG atrás de um servidor A2A (em LangGraph e em Google ADK), Sintetizador, Revisor e um caminho de escrita
com `interrupt` e auditor de fidelidade. A organização é pattern-first: as regras de domínio ficam num
núcleo em Python puro, os contratos em Pydantic sem framework, e o LangGraph (ou o ADK, no Testador) é só a
camada de orquestração. O trabalho vai em cinco fatias testáveis; a primeira já está escrita em
`agente/multiagente/` e entra conciliada.

## Technical Context

**Language/Version**: Python 3.12 (`.venv`; o Dockerfile usa `python:3.12-slim`)

**Primary Dependencies**: `langgraph`, `langgraph-checkpoint-sqlite`, `langgraph-checkpoint-postgres`,
`langgraph-cli[inmem]`, `langsmith`, `a2a-sdk[http-server]`, `google-adk[extensions,a2a]`, mais o que já
existia (`langchain`, `langchain-openai`, `langchain-deepseek`, `langchain-community`, `faiss-cpu`,
FastAPI) e `supabase` (cliente do `SupabaseVectorStore`, research R1).

**Storage**: estado do grafo em `SqliteSaver` (dummy) ou `PostgresSaver` (produção); documentos em FAISS
(dummy) ou Supabase com PGVector (produção); memória de longo prazo no `MemoriaLongoPrazo`, em memória com
JSON (dummy) ou no Supabase (produção, research R2); `dados/incidentes.db` só leitura.

**Testing**: `pytest` offline com modelos falsos; `ruff check` e `ruff format --check`.

**Target Platform**: Linux local; interface web em Docker; servidor de desenvolvimento `langgraph dev`.

**Project Type**: biblioteca Python (`agente/`) com interface web (`app/`), CLI (`scripts/`) e notebook.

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
| II Evidência | `Achado` com fato e fonte; Testador antes de afirmar; Revisor antes da resposta; `status_causa` na análise | OK |
| III Barreira | Barreiras e Router como nós antes de qualquer agente | OK |
| IV Memória | `interrupt` + auditor de fidelidade antes de gravar; `MemoriaLongoPrazo` sem reconstruir; topologia sem gabarito | OK |
| V Padrões das aulas | Todas as peças da lista da constitution; R1 escolhe a forma da Aula 6 | OK |
| VI Modelos | `escolher_llm` existente para todos os nós; `LiteLlm` no ADK com o mesmo provedor | OK |
| VII Offline | Modo dummy padrão; A2A em memória; dependências declaradas | OK |
| VIII JSON | Contratos Pydantic em `contratos.py`; post-mortem pelo template existente | OK |
| IX Rubrica | Cada tarefa aponta item da rubrica (tabela da spec) | OK |
| X Entrega | Notebook reescrito com seção 0; Etapa 1 só na branch (research T1, T2) | OK |
| XI Coordenação em código | Regras de parada e tetos no núcleo `dominio/`; as arestas só chamam essas funções; falha vira `Achado` | OK |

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
agente/
├── multiagente/
│   ├── contratos.py        # existe: Tarefa, Achado, EnvelopeMensagem, REGISTRO_PAPEIS (só Pydantic)
│   ├── dominio/            # núcleo pattern-first, Python puro, sem import de LangGraph nem ADK
│   │   ├── consenso.py     # peso de autoridade, placar, margem, vencedora ou empate
│   │   ├── testador.py     # runner das checagens e veredito derivado em código
│   │   ├── parada.py       # continuar coleta, completar votos, escalar, tetos
│   │   ├── fidelidade.py   # checagens do auditor de fidelidade
│   │   └── revisao.py      # status da causa e regras da análise final
│   ├── topologia.py        # existe: grafo de topologia (Backstage)
│   ├── historico.py        # existe: filtro e corte do histórico
│   ├── agent_tool.py       # existe: AgentTool com invoke_isolated e as_tool
│   ├── especialistas.py    # existe: Observabilidade, Dados, Código
│   ├── entrada.py          # barreiras e Agent Router como nós
│   ├── investigacao.py     # enriquecimento, memória, despachar, executar, completar votos, parada
│   ├── consenso.py         # nós avaliar e debater, chamando dominio/consenso.py
│   ├── testador/
│   │   ├── grafo.py        # adaptador LangGraph, chamando dominio/testador.py
│   │   ├── adk.py          # adaptador Google ADK
│   │   ├── servidor.py     # servidor A2A (Agent Card, AgentExecutor, TaskStore)
│   │   └── cliente.py      # nó testador_a2a, cliente A2A
│   ├── sintese.py          # Sintetizador e Revisor
│   ├── escrita.py          # pausa humana, auditor de fidelidade, Registrador, Redator
│   ├── grafo.py            # EstadoMultiagente, montar_grafo(use_checkpointer) e grafo da plataforma
│   ├── execucao.py         # stream, fila por thread, conversão para RespostaTurno
│   └── producao.py         # Supabase e PostgresSaver no modo produção
├── memoria.py, auditor.py, postmortem.py, acoes.py, ferramentas.py, moderacao.py,
│   mascara.py, sql.py, recuperacao.py, avaliacao.py, loja.py, github.py, schemas.py   # reaproveitados
app/main.py                 # passa a chamar agente/multiagente/execucao.py
scripts/conversar.py        # CLI
scripts/avaliar_multiagente.py
langgraph.json
projeto.ipynb               # reescrito para a Etapa 2
tests/test_multiagente_*.py
```

**Structure Decision**: o sistema novo fica no pacote `agente/multiagente/`, reaproveitando os módulos de
`agente/` que o desenho mantém. Pattern-first (research T8): `dominio/` e `contratos.py` não importam
LangGraph nem ADK, e um teste confere isso; os nós do grafo são adaptadores finos que leem o estado, chamam
o domínio e escrevem o resultado. Os módulos do monólito saem na fatia 5 (research T2).

## Fatias

Cada fatia termina com os testes passando e o `ruff` limpo.

| Fatia | Entrega | Itens da rubrica | Depende de |
|---|---|---|---|
| 1. Base | Contratos, topologia, histórico, `AgentTool`, especialistas: já escritos; conciliar com a spec (`/speckit-converge`); tirar o `EstadoMultiagente` de `contratos.py`; criar `dominio/` com as regras e os testes delas | 1.3, 1.5, 2.4, 5.5 (parte), 5.6 (núcleo) | — |
| 2. Grafo e investigação | Barreiras e Router como nós; enriquecimento e memória; Supervisor, executor, completar votos e parada; consenso; Testador local (núcleo + LangGraph); Sintetizador e Revisor; escrita com `interrupt` e auditor; Redator; `montar_grafo` com `SqliteSaver` | 1.1, 1.2, 1.4, 2.1, 2.2, 2.5, 3.4, 5.2, 5.3, 5.4 | 1 |
| 3. Interoperabilidade e uso | Servidor e cliente A2A; Testador em ADK; streaming; fila por thread; interface web e CLI no grafo novo | 3.1, 3.3, 3.5, 5.6 | 2 |
| 4. Produção e avaliação | `langgraph.json` e `langgraph dev`; LangSmith; modo produção com Supabase (`SupabaseVectorStore` para documentos e memória; `MemoriaLongoPrazo` recebendo o store pelo construtor, research R2); dataset e avaliadores nas três granularidades; Reflexion com e sem; V1 contra V2; erro real corrigido | 1.6, 4.1 a 4.6, 5.5 | 3 |
| 5. Entrega | Remover o monólito da `main`; notebook com seção 0; README; relatório PDF; vídeo | todos, 2.3, 3.2, 3.6, 5.1 | 4 |

Fatias 3 e 4 podem andar em paralelo depois da 2, se não tocarem os mesmos arquivos.

## Complexity Tracking

Sem violações da constitution.
