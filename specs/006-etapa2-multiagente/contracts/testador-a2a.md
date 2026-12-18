# Contrato: Testador A2A

## Agent Card

Servido em `/.well-known/agent-card.json`, com `protocol_version="1.0"` no `AgentInterface`.

| Campo | Valor |
|---|---|
| nome | `incident-tester` |
| skill | `verify_hypothesis`: recebe uma hipótese com a evidência dos achados e devolve o veredito |
| modos | entrada e saída em JSON |

## Mensagem de entrada

JSON com `hypothesis` (`FailureMode`), `service`, `window`, `findings` (lista de `Finding`) e `scenario` (para a
fonte dummy). Em empate, o cliente manda uma mensagem por hipótese.

## Ciclo da tarefa

`submitted` → `working` → `completed` com `TesterResult`, ou `failed` com o erro.
`input-required` quando a hipótese chega sem nenhum fato que permita gerar checagem.

## Implementações

- `agent/multiagent/adapters/langgraph/tester/graph.py` (LangGraph) e
  `agent/multiagent/adapters/adk/tester.py` (Google ADK, modelo pelo `LiteLlm`) geram o `ChecksPlan`.
- As duas chamam o mesmo núcleo `domain/tester.py` (`run_checks` e `derive_verdict`), que
  decide o veredito em código.
- `agent/multiagent/adapters/a2a/server.py`: `build_app(implementation="langgraph" | "adk")` devolve a app Starlette.

## Transporte

- Padrão: `httpx.ASGITransport(app=app)`, sem porta.
- Demonstração: `uvicorn` servindo a mesma app por HTTP.
- Servidor fora do ar: o nó `tester_a2a` devolve um veredito `unverifiable` com a lacuna "Testador
  indisponível", e a análise sai marcada.
