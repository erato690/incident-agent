# Registro de tarefas da feature 006

## T064: erro real achado num trace do LangSmith

### Como apareceu

Rodei o dataset `incident-agent-etapa2` (15 exemplos: 8 investigações, 5 barreiras, 2 pausas) com o modelo
real (`gpt-4o-mini`) e tracing, pelo `scripts/evaluate_multiagent.py --real --send`. No experimento
`incident-agent-etapa2-etapa2-ebc3d4b9`, as 8 investigações terminaram com veredito `unverifiable`, inclusive
as que esperam `approved`. No modo dummy o mesmo dataset dava 1.0 em `step_tester_verdict`.

### O trace

Abrindo o run de uma investigação, o nó `tester_a2a` devolvia a lacuna "Testador indisponível". O span do
servidor A2A mostrava a exceção:

```
Testador falhou: NotImplementedError: The SqliteSaver does not support async methods
```

### Causa

O grafo do topo roda com `SqliteSaver` (decisão D4 do desenho). O nó `tester_a2a` sobe o servidor A2A em memória,
e o servidor roda o grafo do Testador com `ainvoke`. O grafo do Testador era compilado sem dizer nada sobre
checkpointer e, chamado de dentro de um nó do grafo pai, herdava o `SqliteSaver` do pai pela configuração do
LangGraph. O `SqliteSaver` não tem métodos assíncronos, então toda verificação falhava e o cliente A2A tratava
a falha como servidor fora do ar.

O dataset dummy não pegava o erro porque os falsos da avaliação usavam `build_local_tester`, que chama o grafo
do Testador direto e de forma síncrona, sem passar pelo A2A.

### Correção

- `agent/multiagent/adapters/langgraph/tester/graph.py`: o grafo do Testador compila com
  `checkpointer=False`. O Testador é um agente separado atrás do A2A e não guarda estado do grafo que o chama.
- `tests/test_tester_a2a.py::test_node_inside_a_parent_graph_with_sqlite_checkpointer_still_verifies`: roda o
  nó `tester_a2a` dentro de um grafo pai com `SqliteSaver`. Falhava com o `NotImplementedError` antes da
  correção e passa depois.

### Caso promovido ao dataset de regressão

Os falsos da avaliação (`tests/evaluation_fakes.py::investigation_for`) rodam o Testador atrás do A2A em
memória, como o sistema real. Com isso, o próprio dataset dummy passa pelo caminho que quebrou. Conferi
desfazendo a correção: `test_graph_run_scores_six_scenarios_perfect_and_two_by_design` falha e, no
`scripts/evaluate_multiagent.py` sem `--real`, `step_tester_verdict` cai de 1.0 para 0.0 em
`banco_lento_com_deploy` e `certificado_expirado`. Com a correção, volta a 1.0.

### Antes e depois, com o modelo real

Mesmo dataset, mesmo modelo, juiz ligado. A rodada de depois roda o grafo do commit `f083a95`, que já tem a
correção do Testador e o `query_sql` dos Dados, e ainda não tem as ações sugeridas ligadas ao Sintetizador
(`fdc5e08`). Nenhum avaliador lê as ações sugeridas.

| Métrica | Antes (`ebc3d4b9`) | Depois (`dbbc2dd1`) |
|---|---|---|
| Vereditos do Testador nas 8 investigações | 8 `unverifiable` | 6 `approved`, 2 pausas `tester_rejected` |
| `step_tester_verdict` | 0.50 | 0.62 |
| `answer_mode` | 0.62 | 0.75 |
| `answer_cause_status` | 0.50 | 0.62 |
| `answer_cause_words` | 0.88 | 0.62 |
| `step_finding_hypothesis` | 0.88 | 1.00 |
| `evidence_fidelity` (juiz) | 0.89 | 0.97 |
| `trajectory_exact_match` | 0.25 | 0.12 |
| `trajectory_subset` | 1.00 | 0.75 |
| `barrier_fixed`, `pause_reason` | 1.00 | 1.00 |
| Tokens (15 runs) | 309 mil | 315 mil |
| Custo | US$ 0,055 | US$ 0,055 |
| Latência média por exemplo | 29,1 s | 31,1 s |

O ganho esperado aparece: o Testador volta a verificar, e seis investigações fecham com causa afirmada em vez de
provável. A rodada de depois mostra outros três pontos, que não vêm do erro corrigido:

- `certificado_expirado` e `env_var_faltando` terminam na pausa `tester_rejected`. O Testador recusou a hipótese
  até o teto de recusas, e a investigação escala ao engenheiro, como o desenho manda. O dataset espera
  `approved` nesses dois. As duas investigações também chamaram o especialista de Dados, o que explica a queda
  em `trajectory_subset` e `trajectory_exact_match`.
- `deploy_com_bug` fecha com `approved`. O Testador não recebe diffs (R13) e o dataset espera `unverifiable`.
  Com o modelo real, o Testador aprovou pela reprodução na loja, sem olhar o código.
- Nas outras investigações o Supervisor chamou só a Observabilidade, como na rodada de antes.

Links dos experimentos (LangSmith, região US, Datasets & Experiments, `incident-agent-etapa2`):

- Antes: https://aws.smith.langchain.com/o/aea3d32e-4aa0-4a48-a191-e632557af9fe/datasets/52f2bfba-9b07-4f39-8df6-e2c3c8c70114/compare?selectedSessions=a27dee13-4d12-473d-bead-5e582de28a62
- Depois: https://aws.smith.langchain.com/o/aea3d32e-4aa0-4a48-a191-e632557af9fe/datasets/52f2bfba-9b07-4f39-8df6-e2c3c8c70114/compare?selectedSessions=f2797085-151f-478e-9a17-1154f89fcb5d

### Outro erro achado na mesma rodada

O mesmo trace mostrou que o especialista de Dados recebia só `query_database_stats` no grafo padrão, sem o
`query_sql` que o desenho lista para ele (`docs/desenho-etapa2/index.html`, tabela dos especialistas). A
correção passa `SqlDatabase(cfg.paths.database)` em `build_default_investigation`, com o teste
`tests/test_multiagent_settings.py::test_default_investigation_gives_the_data_specialist_query_sql`.

## T079: `pause` fora do estado

A T079 pedia "acrescentar `pause`". Nenhum papel do `ROLE_REGISTRY` cita `pause` e nenhum nó gravaria a chave:
o `HumanPause` vai no payload do `interrupt` e sai em `TurnResponse.pause` (`data-model.md`). Uma chave
`pause` no `MultiagentState` ficaria sempre vazia, então ela não entrou, e o teste
`test_role_registry_keys_exist_in_multiagent_state` confere que a chave não existe. O resto da tarefa
(tirar `unreviewed` e `inconclusive`, `output_keys` dos especialistas como `findings`) está feito.

## Testador reprovando por limiar igual ao pico

### Como apareceu

No experimento de depois da T064, `env_var_faltando` termina na pausa `tester_rejected` com causa inconclusiva.
Os logs do `estoque-worker` mostram o `KeyError` de `ESTOQUE_QUEUE_URL` a partir das 16:21:13, depois do deploy
v1.6.0. A causa certa é `configuracao`.

### O trace

Run raiz `01a29123-95aa-7bfd-b839-8d4f0778fd1e`, no experimento de depois. Observabilidade e Código votam
`configuracao`, e Dados vota `banco_lento` com estatísticas saudáveis. O consenso fica em `configuracao` com 0,64.
O plano do Testador tem quatro checagens. Três passam: a linha com `ESTOQUE_QUEUE_URL` no log, `reinicios` acima
de 0,4 e o deploy antes do sintoma. A quarta é `fila_mensagens > 2405.0`, e o máximo da série é exatamente 2405.0. Ela falha, e uma
checagem falha basta para reprovar. O Supervisor chama Dados de novo, `banco_lento` também é reprovado, e a
investigação escala.

### Causa

`metric_above` passa só com o máximo estritamente acima do limiar. O Testador vê o pico nas observações e copiou
o valor como limiar. Uma checagem assim nunca passa, qualquer que seja a hipótese. O defeito está no plano, e os
dados não dizem nada contra a hipótese.

### Correção

`prune_plan` descarta, antes de rodar, a checagem `metric_above` cujo limiar é igual ao máximo observado da
métrica no mesmo serviço e na mesma fonte (`_threshold_not_at_peak` em `agent/multiagent/domain/tester.py`).
O valor vem dos dados, e não há número fixo. Um limiar acima do pico continua valendo: é uma previsão que os
dados refutam, e a hipótese continua reprovada. Se todas as checagens caírem, o resultado é `unverifiable`,
como já era.

Testes em `tests/test_domain_tester.py`: empate descartado, limiar acima do pico mantido e reprovando, limiar
logo abaixo mantido, plano só com empates não verificável, e
`test_trace_plan_for_env_var_faltando_approves_configuracao`, que roda o plano do trace sobre a gravação do
cenário. Sem o descarte o resultado é `rejected`. Com o descarte, ele é `approved`, com três checagens
aprovadas.

### Rodada com o modelo real

Rodei só `env_var_faltando` de novo, com o modelo real e trace no projeto `incident-agent`. O resultado foi
`configuracao` afirmada, sem pausa, com três checagens aprovadas. Nessa rodada o Testador escolheu limiar 2404,
abaixo do pico, então o descarte não precisou agir. A prova da correção é o teste com o plano do trace. A
rodada mostra que o caminho certo fecha quando o plano não copia o pico.

### Dataset inteiro depois da correção

Experimento `incident-agent-etapa2-6d713ff2`, com os 15 exemplos, o modelo real e o LLM-as-judge:
https://aws.smith.langchain.com/o/aea3d32e-4aa0-4a48-a191-e632557af9fe/datasets/52f2bfba-9b07-4f39-8df6-e2c3c8c70114/compare?selectedSessions=b8429cda-64bd-4500-b778-6efebe7fc7f4

As oito investigações fecharam com o Testador `approved` e causa afirmada, sem pausa `tester_rejected`.
Contra a `dbbc2dd1`: `answer_mode` 0,88 (0,75), `answer_cause_status` e `answer_cause_words` 0,88 (0,62),
`step_tester_verdict` 0,88 (0,62), `trajectory_subset` 1,0 (0,75), `trajectory_exact_match` 0,25 (0,12),
`evidence_fidelity` 0,95 (0,97). `barrier_fixed` e `pause_reason` ficaram em 1,0.

O que falta para 1,0:

- `deploy_com_bug` aprovado, e o dataset espera `unverifiable` porque o Testador não recebe diffs (R13).
- `pool_esgotado` com `answer_mode` 0: a causa saiu em texto livre ("Esgotamento do pool de conexões do banco
  de dados") e a categoria foi `desempenho`, então o avaliador não acha o rótulo `pool_conexoes`.
- Em todas as investigações o Supervisor chamou só a Observabilidade, e Dados e Código rodaram em
  `complete_votes`. Por isso `trajectory_exact_match` fica em 0,25.
- `evidence_overlap` deu 0,5, e foi 0 em `env_var_faltando` e `rate_limit`.
