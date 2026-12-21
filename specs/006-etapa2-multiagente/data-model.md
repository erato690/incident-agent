# Data Model: Etapa 2 — sistema multiagente

Os contratos ficam em `agent/multiagent/contracts.py` (já existem) e em `agent/schemas.py`
(reaproveitados). Aqui está o que cada um guarda e as regras que os testes
conferem.

## Camadas (pattern-first)

| Camada | Onde | Pode importar |
|---|---|---|
| Contratos | `agent/multiagent/contracts.py`, `agent/schemas.py` | só Pydantic e a biblioteca padrão |
| Núcleo de domínio | `agent/multiagent/domain/` | contratos, a biblioteca padrão e os módulos de `agent/` que ele já usa (`auditor.py`, `shop.py`) |
| Acesso a dados | `agent/multiagent/infra/` | contratos, domínio e a biblioteca padrão (sqlite, arquivos) |
| Orquestração | `agent/multiagent/adapters/<framework>/` (nós do grafo, adaptadores do Testador) | LangGraph ou ADK, contratos e domínio |

Funções do núcleo, cada uma com teste próprio:

| Função | Módulo | Regra |
|---|---|---|
| `authority_weight(specialist, hypothesis)` | `domain/consensus.py` | 1.0 no domínio, 0.5 fora, 0 sem hipótese |
| `calculate_scoreboard(votes)` | `domain/consensus.py` | `Σ weight × confidence` por hipótese, normalizado |
| `decide_consensus(scoreboard, round_number)` | `domain/consensus.py` | vencedora se margem ≥ 0.15; debate se abaixo e rodada < 5; empate após 5 |
| `run_checks(plan, source)` | `domain/tester.py` | roda cada checagem sobre os dados |
| `derive_verdict(results)` | `domain/tester.py` | alguma falhou: reprovado; todas passaram: aprovado; senão não verificável |
| `has_evidence(findings)` | `domain/tester.py` | há fato (`facts`), resumo (`summary`) ou linha de log (`main_log_line`) em algum achado |
| `no_evidence_result(hypothesis)` | `domain/tester.py` | `unverifiable` com a lacuna "sem fato", sem chamar o LLM |
| `evidence_gate(hypothesis, findings)` | `domain/tester.py` | porta única do Testador: sem evidência, o resultado pronto; senão nada |
| `run_pruned_checks(plan, source, diff_source)` | `domain/tester.py` | descarta as checagens que os dados não respondem e roda o resto; sem checagem, `unverifiable` |
| `continue_collection(state)` | `domain/stopping.py` | fato novo e rodada < 8 |
| `missing_votes(executed)` | `domain/stopping.py` | especialistas que ainda não rodaram |
| `next_after_tester(verdict, rejections, round_number)` | `domain/stopping.py` | sintetizar, voltar ao Supervisor ou pausar |
| `audit_fidelity(proposal, confirmed, evidence)` | `domain/fidelity.py` | PASS ou FAIL com a restrição violada |
| `derive_cause_status(verdict, human_response)` | `domain/review.py` | afirmada, provável ou inconclusiva |

O `MultiagentState` não é contrato: é o estado do grafo, fica em `graph.py` e usa os redutores do
LangGraph.

## Contratos entre agentes

### Task

Supervisor (ou nó em código) para especialista.

| Campo | Tipo | Regra |
|---|---|---|
| `worker` | `observability` \| `data` \| `code` | obrigatório |
| `goal` | texto | obrigatório |
| `service`, `window` | texto ou nada | |
| `current_hypotheses` | lista de texto | hipóteses das rodadas anteriores e a lacuna do Testador |
| `topology_context`, `memory_context` | texto ou nada | vindos do Enriquecimento e do nó de memória, marcados como contexto |

### Finding

Especialista para o estado do Supervisor.

| Campo | Tipo | Regra |
|---|---|---|
| `worker` | especialista | |
| `status` | `ok` \| `failure` | exceção no especialista vira `failure` com `error` preenchido |
| `facts` | lista de `FactEvidence` (`fact`, `source`, `time_of_day`) | cada fato MUST ter fonte |
| `hypothesis` | `FailureMode` ou nada | |
| `confidence` | 0 a 1 | |
| `new_fact` | sim/não | decide se a coleta continua |
| `suggests_next` | especialista ou nada | só sugestão |
| `main_log_line` | texto ou nada | só Observabilidade; usada na consulta à memória |
| `summary`, `trajectory` | texto, lista de `TrajectoryStep` | trajetória alimenta Revisor e post-mortem |

### MessageEnvelope

`sender`, `recipient`, `task_id`, `status` (`pending`, `running`, `done`, `error`), `payload`, `timestamp`
em volta de cada `Task` e `Finding`.

### FailureMode e autoridade

Oito valores fechados. Domínio (peso 1.0; fora dele 0.5):

| Especialista | Modos |
|---|---|
| `data` | `banco_lento`, `pool_conexoes` |
| `code` | `deploy_com_bug`, `configuracao` |
| `observability` | `dependencia_externa`, `rate_limit`, `certificado`, `vazamento_memoria` |

## Consenso

### ConsensusScoreboard (em `consensus.py`)

| Campo | Regra |
|---|---|
| `rounds` | lista de rodadas; cada uma com os votos (`ReviewedVote`: especialista, hipótese, confiança, justificativa), o peso de cada voto e o placar `Σ weight × confidence` por hipótese |
| `margin` | diferença normalizada entre a primeira e a segunda hipótese |
| `winner` | hipótese, ou nada se empatou após 5 rodadas |
| `tied` | hipóteses que vão ao Testador quando não há vencedora |

Regras: uma hipótese só, sem debate; margem ≥ 0.15, vence a primeira; abaixo, debate, até 5 rodadas.

## Testador

- `ChecksPlan`: hipótese e de 1 a 5 `FalsifiableCheck` (`log_contains`, `metric_above`,
  `deploy_before_symptom`, `diff_contains`, `anomalous_database`, `untestable`).
- `CheckResult`: `passed`, `failed` ou `untestable`, com a evidência.
- `TesterResult`: `verdict` derivado em código das checagens: alguma `failed`, `rejected`; todas
  `passed`, `approved`; nenhuma falhou e alguma `untestable`, `unverifiable`. Mais a `gap`.

- `TesterRequest` (contrato): `hypothesis`, `service`, `window`, `findings` (lista de dicionários, os
  achados já serializados), `scenario` (nome do cenário gravado, só `[a-z0-9_]`). É a mensagem do A2A e
  a entrada de qualquer implementação.
- `Tester` (`Protocol`): `async verify(request) -> TesterResult`. Implementam o adaptador LangGraph, o
  adaptador Google ADK e o cliente A2A.
- Evidência é ao menos um fato, um resumo ou uma linha de log principal nos achados. Sem ela a hipótese
  é `unverifiable`, sem chamada ao LLM, com o mesmo resultado no servidor A2A (`input-required`) e na
  chamada direta.
- O Testador não recebe o diff do GitHub no grafo padrão: o elo causal que só aparece num diff não é
  testável e fica `unverifiable` (leva à pausa).

## Pausa humana

### HumanPause (payload do `interrupt`)

| Campo | Regra |
|---|---|
| `reason` | `record_cause`, `record_fact`, `tester_rejected`, `unverifiable`, `round_limit` |
| `proposal` | o que vai ser gravado (gravação) ou hipóteses, placar e lacunas (escalada) |
| `options` | gravação: `approve`, `edit`, `reject`; escalada: `confirm` (só `unverifiable`), `hint`, `close` |

### HumanResponse (valor do `Command(resume=...)`)

`option` e, quando for o caso, `text` (versão editada ou pista) e `who` (quem aprovou). A pista só é
aceita uma vez por investigação.
O `text` de `edit` e de `hint` passa pela moderação e pelo guardrail de entrada antes de valer; se for
barrado, a pausa se repete com um aviso em `proposal.note`.

## Escrita

- `FidelityAuditorVerdict`: `PASS` ou `FAIL`, restrição violada e motivo.
- Episódio e fato gravados no `LongTermMemory` levam `approved_by` e o veredito do auditor.

## Análise (em `agent/schemas.py`)

`IncidentAnalysis`, com os campos de causa:

| Campo | Regra |
|---|---|
| `cause_status` | `asserted` (Testador aprovou), `probable` (não verificável confirmado pelo humano) ou `inconclusive` |
| `verified`, `unverified` | listas de checagens; obrigatórias quando `probable` |
| `gaps` | obrigatória quando `inconclusive` |
| `reviewed` | falso quando o Revisor reprovou duas vezes |

Regra: com `inconclusive`, nenhuma hipótese aparece como causa.

`TurnResponse` tem os campos opcionais `pause: HumanPause | None`, `consensus`, `tester_verdict` e
`findings`.

## Guardrails (em `contracts.py`, regras em `domain/guardrails.py`)

### InputGuardrailVerdict (guardrail de entrada)

| Campo | Tipo | Regra |
|---|---|---|
| `action` | `allow`, `neutral_refusal`, `escalate` | `escalate` só com `distress` |
| `category` | `benign`, `prompt_injection`, `multi_turn_exploit`, `forbidden_content`, `action_request`, `distress` | `allow` só com `benign` |
| `reasoning` | texto | motivo curto |

Categoria e ação viram o texto fixo: injeção e ataque em vários turnos dão `injection_attempt`; conteúdo
proibido, `forbidden_content`; pedido de ação, `action_request`; sofrimento, `distress` (resposta segura que
indica procurar uma pessoa). Combinação incoerente, como `allow` com categoria diferente de `benign`, vira
recusa neutra.

### RouterDecision

| Campo | Tipo | Regra |
|---|---|---|
| `route` | texto | vale só se estiver na lista fixa; senão `fixed_response` |
| `fixed_category` | `greeting`, `out_of_scope` ou nulo | texto fixo quando a rota é `fixed_response`; nulo dá `out_of_scope` |
| `service` | texto ou nulo | sem serviço na mensagem, herda o da conversa |
| `time_window` | texto ou nulo | janela citada |
| `reason` | texto ou nulo | motivo curto |

### OutputGuardrailVerdict (guardrail de saída)

| Campo | Tipo | Regra |
|---|---|---|
| `is_safe` | booleano | falso troca a resposta pelo texto seguro `output_blocked` |
| `violation_reason` | texto ou nulo | obrigatório quando `is_safe` é falso |

Antes do LLM do guardrail, a resposta passa de novo pela máscara de segredos, e uma checagem fixa barra trechos das
instruções internas dos prompts.

## Estado do grafo do topo

`MultiagentState` em `graph.py`. Contadores e tetos usados pelas arestas (que só chamam as funções de
`domain/stopping.py`): `round_number` (até 8),
`tester_rejections` (até 2), `used_hint` (no máximo uma), `synthesis_attempts` (no máximo duas),
`executed_specialists` (os três antes do consenso). `pause_note` guarda o aviso da pausa humana que
repete (resposta inválida, texto barrado ou checagem fora do ar); `None` quando não há aviso. O `HumanPause` em curso não fica no estado: vai no payload do
`interrupt` e sai em `TurnResponse.pause`. Se a análise não passou na revisão, `analysis.reviewed` é falso; a causa afirmada,
provável ou inconclusiva fica em `analysis.cause_status`.

## Grafo de topologia

Entidades `Group`, `Component`, `Resource`, `Table`, `FailureMode` e `Document`; relações `ownerOf`, `dependsOn`,
`consumesApi`, `hasPart`, `documentedIn` e `usesTable`. Montado sem LLM a cada início; nunca lê `incidentes` com
`cenario IS NOT NULL`.

| Tipo ou relação | Significado | Quem cria |
|---|---|---|
| `Table` | tabela de um banco, com o atributo `database` (nome do banco) | `_load_scenarios`, a partir de `estatisticas_banco.tabelas[].tabela` de cada JSON de cenário |
| `Document` | arquivo de runbook em `dados/documentos/`, com o nome do arquivo como `id` e `name` | `_load_failure_modes`, um por `FailureMode` cujo arquivo existe (sem a pasta `dados/documentos/`, um por `FailureMode`) |
| `hasPart` | `Resource` (banco) contém a `Table` | `_load_scenarios` |
| `usesTable` | o serviço (um `Component` vindo do SQLite) usa a `Table`, com `source="estatisticas_banco"`; só vale para serviços já catalogados, vindos de `estatisticas_banco.tabelas[].servicos` | `_load_scenarios` |
| `documentedIn` | `FailureMode` documentado pelo `Document` | `_load_failure_modes` |
