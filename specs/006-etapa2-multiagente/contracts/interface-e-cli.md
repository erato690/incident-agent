# Contrato: interface web e CLI

As duas chamam `agent/multiagent/adapters/langgraph/execution.py`, que roda o grafo do topo numa thread por sessão.

## Execução

- `execute_turn(session_id, text) -> TurnResponse` e `stream_turn(session_id, text)`, que gera
  eventos.
- Uma mensagem na mesma sessão com outra em andamento espera a atual terminar (`asyncio.Lock` por
  `thread_id`).
- Se a sessão está numa pausa, a mensagem do engenheiro vira o `resume` (research R3, opção A); texto que
  não casa com as opções gera a pergunta de novo.

## Eventos do streaming (SSE)

`stream_turn` roda o grafo com `stream_mode=["updates", "messages"]` e `subgraphs=True`, e converte os chunks em eventos `{event, data}`. O modo `updates` entrega o resultado de um nó quando ele termina: o `stage` de um nó sai no fim dele, antes da `delegation` e dos `finding` que ele gerou.

| Evento | Quando | `data` |
|---|---|---|
| `stage` | um nó termina | `stage` (nome da etapa), `node` (nome do nó), `text` (texto em português) |
| `delegation` | o nó do Supervisor (`dispatch`) termina com uma chamada a especialista | `worker`, `tool`, `goal` |
| `finding` | `execute` ou `complete_votes` termina com achados | `worker`, `status`, `hypothesis`, `confidence`, `summary`, `error` |
| `progress` | o Sintetizador começa a escrever (uma vez por turno) | `stage` (`synthesize`), `text` |
| `pause` | o turno termina em `interrupt`, antes do `response` | `reason`, `proposal`, `options`, `text` (a pergunta com as opções) |
| `response` | fim do turno | `TurnResponse` serializado |

Regras:

- Só viram `stage` os nós do topo, os do subgrafo `investigate` e os do subgrafo `tester_a2a` (`plan_checks`, `execute_checks`). Os nós internos dos especialistas não saem.
- Os nós `evaluate`, `debate` e `complete_votes` saem todos com `stage: "consensus"`; o `node` traz o nome real.
- O nó `investigate` (o contêiner do subgrafo) não vira `stage`.
- Nenhum texto do modelo sai antes do guardrail de saída: o `progress` só avisa que a análise está sendo escrita. O texto da análise chega só no `response`.
- Todo texto que sai é mascarado (`mask`). `finding` leva só os campos da tabela; fatos e trajetória ficam no servidor.
- A análise só vai no `response` quando o guardrail de saída liberou o rascunho e nenhum campo dela traz trecho das instruções internas. Se não, o `response` é `route: "fixed"` com o texto `output_blocked`, sem análise, hipóteses nem evidências.
- A pergunta da pausa (`proposal` e `text`) passa por máscara e pela checagem determinística de vazamento, sem chamada a modelo. Com vazamento, a `proposal` sai vazia; o motivo e as opções ficam.

### Endpoint da interface web

`POST /api/sessoes/{id}/mensagens/stream` com `{"text": "..."}` devolve `text/event-stream` com os eventos `stage`, `delegation`, `finding`, `progress` e `pause`, cada um com o `data` da tabela. O último evento é:

- `response`: `data` é a mensagem do agente (a `TurnResponse` em `response`, mais `text`, `findings`, `delegations`, `pause`, `consensus`, `tester` e demais resumos que o front mostra);
- `error`: `data` é a mensagem do agente com `error` legível, quando o turno falha.

O turno corre até o fim e grava a mensagem do agente na conversa mesmo se o cliente fechar a conexão; uma pausa aparece ao reabrir a sessão. `POST /api/sessoes/{id}/mensagens` devolve a mesma mensagem do agente de uma vez, sem eventos.

Na pausa, a mensagem seguinte da sessão é a resposta; só a pergunta mais recente mostra botões ativos. O título do cartão depende do motivo: `record_cause` e `record_fact` pedem confirmação da gravação; os demais motivos pedem uma decisão.

## CLI

`python scripts/converse.py [--session ID] [--scenario NOME] [--mode dummy|production]`: lê do terminal,
imprime as etapas (`stage` e `progress`), as delegações, os achados e a resposta e, numa pausa, mostra as opções e lê a resposta.
