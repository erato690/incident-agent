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

`stream_mode=["updates", "messages"]` convertido em eventos:

| Evento | Quando |
|---|---|
| `stage` | cada nó começa (barreiras, `input_guardrail`, `router`, `output_guardrail`, `enrich`, `consensus`, `tester_a2a`, `synthesize`, `review`) |
| `delegation` | o Supervisor chama um especialista |
| `finding` | um especialista devolve o `Finding` |
| `token` | tokens do Sintetizador |
| `pause` | `interrupt` com o `HumanPause` |
| `response` | `TurnResponse` final |

## CLI

`python scripts/converse.py [--session ID] [--scenario NOME] [--mode dummy|production]`: lê do terminal,
imprime os eventos e, numa pausa, mostra as opções e lê a resposta.
