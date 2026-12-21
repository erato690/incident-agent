# Quickstart: validar a Etapa 2

## Pré-requisitos

- Python 3.12 com a `.venv`: `uv venv --python 3.12 .venv` e
  `uv pip install --python .venv/bin/python -r requirements.txt -r requirements-app.txt -r requirements-dev.txt`.
- Para os cenários com modelo real: `OPENAI_API_KEY` no `.env` (só segredos; provedor e limites ficam em `config.yml`, e qualquer chave aceita sobrescrita `GRUPO__CHAVE`, ex.: `HISTORY__MAX_TOKENS=6000`). Sem chave rodam os testes, a avaliação
  padrão (modelo falso), o servidor do Testador por A2A e o notebook (que pula as células com modelo).
- Modo produção: Docker e a CLI do Supabase (`supabase-bin`, AUR), com `supabase start`; os embeddings pedem `OPENAI_API_KEY` mesmo com o LLM DeepSeek (seção 6).

## 1. Testes e estilo

```bash
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Esperado: tudo verde. Os testes de `tests/test_multiagent_*.py` cobrem as regras de parada, consenso,
veredito do Testador, pausa humana, auditor de fidelidade e Revisor, sem chave.

## 2. Uma investigação pela CLI

```bash
.venv/bin/python scripts/converse.py --scenario gateway_fora
> a pedidos-api está devolvendo 500 desde as 15h
```

Precisa de `OPENAI_API_KEY` (ou da chave do provedor de `llm.provider`) no `.env`; sem chave o `converse.py`
para com o erro do cliente do modelo. Uma linha vazia ou `sair` encerra.

Esperado: eventos de delegação e achado dos três especialistas, consenso, veredito `approved`, análise com
`dependencia_externa` e ações sugeridas.

## 3. Retomar a conversa

Rode o passo 2 com `--session teste1`, saia, rode de novo com `--session teste1` e pergunte "e qual era o
serviço?". Esperado: a resposta usa o turno anterior.

## 4. Pausa humana

Na mesma sessão: "confirmo a causa: gateway PagaFácil fora". Esperado: pausa com a proposta e as opções
`aprovar`, `editar: <novo texto>` e `rejeitar` (internamente `approve`, `edit`, `reject`); responder `aprovar`
leva a PASS do auditor e à gravação com quem aprovou.

## 5. Testador por A2A

Por padrão o nó `tester_a2a` sobe o servidor em memória, sem porta. Para ver o servidor de verdade, suba o
`uvicorn` numa janela e aponte o grafo para ele em outra:

```bash
.venv/bin/uvicorn agent.multiagent.adapters.a2a.server:app --host 127.0.0.1 --port 8001
curl http://127.0.0.1:8001/.well-known/agent-card.json
TESTER__URL=http://127.0.0.1:8001 .venv/bin/python scripts/converse.py --scenario gateway_fora
```

Servidor e cliente leem o grupo `tester` do `config.yml` (ou `TESTER__CHAVE` no ambiente):

- `tester.url` é o endereço que o cliente usa; `null` mantém o servidor em memória.
- `tester.public_url` é o endereço que o servidor anuncia no cartão (`null` usa `http://host:port`). O
  a2a-sdk conecta no endereço do cartão, então ele precisa ser alcançável pelo cliente.
- `tester.host` e `tester.port` são os do `uvicorn` (`8001`).
- `tester.implementation` escolhe quem verifica: `langgraph` ou `adk`. Para o ADK, suba o servidor com
  `TESTER__IMPLEMENTATION=adk` ou mude o `config.yml`; o grafo em memória usa o mesmo valor.

Esperado: o cartão com a skill `verify_hypothesis`. Trocar a implementação para ADK não muda o cartão.
Com o servidor parado, a hipótese sai `unverifiable` com a lacuna "Testador indisponível".

## 6. Modo produção e servidor da LangGraph Platform

O modo vem de `mode` no `config.yml` (`dummy` ou `production`) e a variável `MODE` o sobrescreve. No
`production`, os documentos e a memória de longo prazo ficam no Supabase (PGVector) e o checkpoint no
Postgres dele; no `dummy`, ficam o índice FAISS, a memória em RAM e o SQLite. A consulta à documentação do
enriquecimento usa o índice do modo e fica desligada sem `OPENAI_API_KEY`.

```bash
yay -S supabase-bin
supabase start                # `supabase status` mostra a URL e a service_role key
```

No `.env`:

```
SUPABASE_URL=http://127.0.0.1:54321
SUPABASE_SERVICE_KEY=<service_role key>
SUPABASE_DB_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres   # opcional no Supabase local
OPENAI_API_KEY=...            # embeddings do PGVector, mesmo com LLM_PROVEDOR=deepseek
```

`SUPABASE_DB_URL` só tem padrão quando `SUPABASE_URL` aponta para `127.0.0.1` ou `localhost`; num
Supabase remoto ela é obrigatória. Sem `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` ou `OPENAI_API_KEY`, o modo
`production` para com uma mensagem que diz o que falta.

```bash
.venv/bin/python scripts/load_supabase.py --schema    # tabelas, funções e as do checkpointer
.venv/bin/python scripts/load_supabase.py             # documentos e memória (paths.memory_file)
.venv/bin/python scripts/converse.py --mode production --scenario gateway_fora
```

A carga só troca o conteúdo de uma tabela quando a origem tem dados; `--replace` apaga a tabela mesmo
com a origem vazia.

Esperado: a mesma análise do modo dummy, com a memória lida e gravada em `memory_documents` e o estado
da thread nas tabelas `checkpoints*`.

```bash
.venv/bin/langgraph dev                  # modo de config.yml
MODE=production .venv/bin/langgraph dev  # Supabase, com as variáveis do .env
```

Esperado: o assistant do grafo do topo aparece; um run numa thread devolve a mesma análise da CLI. Sem
chave do LLM o grafo sobe e a primeira mensagem recebe a resposta fixa de barreira indisponível.

## 7. Avaliação

```bash
.venv/bin/python scripts/evaluate_multiagent.py --limit 3            # padrão: modelo falso, sem rede
.venv/bin/python scripts/evaluate_multiagent.py --real               # local, modelo real e juiz real
ENVIAR_LANGSMITH=1 .venv/bin/python scripts/evaluate_multiagent.py --real --send
.venv/bin/python scripts/evaluate_multiagent.py --template           # planilha humana vazia
```

O padrão nunca chama modelo real: usa o grafo roteirizado de `tests/evaluation_fakes.py`, mostra `modo: falso`
na tabela e grava os arquivos com o sufixo `-fake`. Serve para ver o formato e conferir que os avaliadores
distinguem casos certos de errados, não para medir o modelo.

`--real` usa o modelo de `llm.provider` (também é o juiz de fidelidade, com viés de autoavaliação) e grava o
relatório em `saida/avaliacao/<AAAAMMDD-HHMMSS>.json` e a planilha de amostra humana em
`docs/avaliacao/amostra_humana-<AAAAMMDD-HHMMSS>.csv`, sem a nota do juiz. O modelo vazio versionado é
`docs/avaliacao/amostra_humana.csv`, que o `--template` regrava.

`--send` exige `--real`, `ENVIAR_LANGSMITH=1` e `LANGSMITH_API_KEY`, mostra a estimativa e pede confirmação
(ou `--yes`). Estimativa de traces: 1 por exemplo (os avaliadores rodam sem tracing), ou seja, 15 por experimento com o
dataset inteiro e menos com `--limit` ou `--scenarios`. O dataset `incident-agent-etapa2` sobe se faltar e os exemplos que mudaram
são atualizados.

Esperado: tabela por resposta, passo, trajetória e rota; o envio ao LangSmith só com a chave e a confirmação do
Rafael.

## 8. Notebook

```bash
.venv/bin/jupyter nbconvert --to notebook --execute --output-dir saida/notebook projeto.ipynb
```

A cópia executada vai para `saida/notebook/projeto.ipynb`. Sem `--inplace`, as saídas gravadas das rodadas
com modelo real em `projeto.ipynb` não são sobrescritas pela execução sem chave.

Esperado: roda até o fim sem chave; a seção 0 aponta uma célula para cada um dos 29 itens.
