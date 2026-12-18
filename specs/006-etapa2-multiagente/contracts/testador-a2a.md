# Contrato: Testador A2A

## Agent Card

Servido em `/.well-known/agent-card.json`, com `protocol_version="1.0"` no `AgentInterface`.

| Campo | Valor |
|---|---|
| nome | `testador-incidentes` |
| skill | `verificar_hipotese`: recebe uma hipótese com a evidência dos achados e devolve o veredito |
| modos | entrada e saída em JSON |

## Mensagem de entrada

JSON com `hipotese` (`ModoDeFalha`), `servico`, `janela`, `achados` (lista de `Achado`) e `cenario` (para a
fonte dummy). Em empate, o cliente manda uma mensagem por hipótese.

## Ciclo da tarefa

`submitted` → `working` → `completed` com `ResultadoTestador`, ou `failed` com o erro.
`input-required` quando a hipótese chega sem nenhum fato que permita gerar checagem.

## Implementações

- `agente/multiagente/testador/grafo.py` (LangGraph) e `agente/multiagente/testador/adk.py` (Google ADK,
  modelo pelo `LiteLlm`) geram o `PlanoChecagens`.
- As duas chamam o mesmo núcleo `dominio/testador.py` (`executar_checagens` e `derivar_veredito`), que
  decide o veredito em código.
- `servidor.montar_app(implementacao="langgraph" | "adk")` devolve a app Starlette.

## Transporte

- Padrão: `httpx.ASGITransport(app=app)`, sem porta.
- Demonstração: `uvicorn` servindo a mesma app por HTTP.
- Servidor fora do ar: o nó `testador_a2a` devolve um veredito `nao_verificavel` com a lacuna "Testador
  indisponível", e a análise sai marcada.
