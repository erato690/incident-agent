# Contrato: Testador A2A

## Agent Card

Servido em `/.well-known/agent-card.json`, com `protocol_version="1.0"` no `AgentInterface`.

| Campo | Valor |
|---|---|
| nome | `incident-tester` |
| skill | `verify_hypothesis`: recebe uma hipótese com a evidência dos achados e devolve o veredito |
| modos | entrada e saída em JSON |

## Mensagem de entrada

JSON do `TesterRequest` (`agent/multiagent/contracts.py`): `hypothesis` (`FailureMode`), `service`, `window`,
`findings` (lista de dicionários, os `Finding` serializados) e `scenario` (nome do cenário gravado, só
`[a-z0-9_]` e um arquivo que existe; para a fonte dummy). Em empate, o cliente manda uma mensagem por hipótese.

## Ciclo da tarefa

`submitted` → `working` → `completed` com `TesterResult`, ou `failed` com o erro.
`input-required` quando a hipótese chega sem evidência (`has_evidence`): nenhum achado com fato (`facts`),
resumo (`summary`) ou linha de log principal (`main_log_line`). Pedido inválido ou cenário desconhecido: `failed`.

A regra de evidência vale também na chamada direta (`build_local_tester`, `LangGraphTester.verify`,
`AdkTester.verify`): sem evidência, o resultado é o mesmo `unverifiable` com a lacuna, sem chamar o LLM.
Ela mora numa função só, `evidence_gate` em `domain/tester.py`, usada pelo servidor e pelas duas
implementações. O cliente traduz `input-required` no mesmo resultado (`no_evidence_result`).

## Implementações

- `Tester` (`Protocol` em `contracts.py`): `async verify(TesterRequest) -> TesterResult`. Implementam essa
  interface `LangGraphTester` (`adapters/langgraph/tester/graph.py`), `AdkTester`
  (`adapters/adk/tester.py`, modelo pelo `LiteLlm`, temperatura de `llm.temperature`) e o cliente A2A.
- As duas implementações com LLM montam o pedido com `domain/tester_prompt.py` (catálogo dos dados e
  achados enxutos), recebem do LLM um `ChecksPlan` e chamam o mesmo núcleo `domain/tester.py`
  (`run_pruned_checks`: descarta as checagens que os dados não respondem, `run_checks` e `derive_verdict`),
  que decide o veredito em código.
- O grafo padrão não passa o diff do GitHub ao Testador: `diff_contains` fica fora de uso e o elo causal
  que só aparece num diff dá `unverifiable`.
- `agent/multiagent/adapters/a2a/server.py`: `build_app(implementation=None)` devolve a app Starlette; sem
  argumento, a implementação vem de `tester.implementation`. Implementação desconhecida falha na
  montagem da app. O servidor guarda no máximo 16 Testadores (um por cenário).

## Configuração

Grupo `tester` do `config.yml` (variável `TESTER__CHAVE`; `TESTER_A2A_URL` e `TESTER_IMPLEMENTATION` ainda
valem como nomes antigos):

| Chave | Padrão | Quem usa |
|---|---|---|
| `implementation` | `langgraph` | servidor e nó `tester_a2a`: `langgraph` ou `adk` |
| `url` | `null` | cliente: endereço do servidor; `null` sobe o servidor em memória, sem porta |
| `public_url` | `null` | servidor: endereço anunciado no Agent Card; `null` usa `http://host:port` |
| `host`, `port` | `127.0.0.1`, `8001` | `uvicorn` que serve a app |

O a2a-sdk conecta no endereço do `supported_interfaces` do cartão, não no que o cliente digitou: o
`public_url` precisa ser alcançável pelo cliente.

## Transporte

- Padrão: `httpx.ASGITransport(app=app)`, sem porta.
- Demonstração: `uvicorn` servindo a mesma app por HTTP.
- Servidor fora do ar: o nó `tester_a2a` devolve um veredito `unverifiable` com a lacuna "Testador
  indisponível", e a análise sai marcada.
