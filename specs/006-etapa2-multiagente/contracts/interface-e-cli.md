# Contrato: interface web e CLI

As duas chamam `agente/multiagente/execucao.py`, que roda o grafo do topo numa thread por sessão.

## Execução

- `executar_turno(session_id, texto) -> RespostaTurno` e `transmitir_turno(session_id, texto)`, que gera
  eventos.
- Uma mensagem na mesma sessão com outra em andamento espera a atual terminar (`asyncio.Lock` por
  `thread_id`).
- Se a sessão está numa pausa, a mensagem do engenheiro vira o `resume` (research R3, opção A); texto que
  não casa com as opções gera a pergunta de novo.

## Eventos do streaming (SSE)

`stream_mode=["updates", "messages"]` convertido em eventos:

| Evento | Quando |
|---|---|
| `etapa` | cada nó começa (barreiras, router, enriquecer, consenso, testador, sintetizar, revisar) |
| `delegacao` | o Supervisor chama um especialista |
| `achado` | um especialista devolve o `Achado` |
| `token` | tokens do Sintetizador |
| `pausa` | `interrupt` com o `PausaHumana` |
| `resposta` | `RespostaTurno` final |

## CLI

`python scripts/conversar.py [--sessao ID] [--cenario NOME] [--modo dummy|producao]`: lê do terminal,
imprime os eventos e, numa pausa, mostra as opções e lê a resposta.
