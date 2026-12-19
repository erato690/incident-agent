# Quickstart: validar a Etapa 2

## Pré-requisitos

- Python 3.12 com a `.venv`: `uv venv --python 3.12 .venv` e
  `uv pip install --python .venv/bin/python -r requirements.txt -r requirements-app.txt -r requirements-dev.txt`.
- Para os cenários com modelo real: `OPENAI_API_KEY` no `.env` (só segredos; provedor e limites ficam em `config.yml`, e qualquer chave aceita sobrescrita `GRUPO__CHAVE`, ex.: `HISTORY__MAX_TOKENS=6000`). Sem chave, só os testes e as células
  dummy rodam.
- Modo produção: Docker e a CLI do Supabase (`supabase-bin`, AUR), com `supabase start`.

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

Esperado: eventos de delegação e achado dos três especialistas, consenso, veredito `approved`, análise com
`dependencia_externa` e ações sugeridas.

## 3. Retomar a conversa

Rode o passo 2 com `--session teste1`, saia, rode de novo com `--session teste1` e pergunte "e qual era o
serviço?". Esperado: a resposta usa o turno anterior.

## 4. Pausa humana

Na mesma sessão: "confirmo a causa: gateway PagaFácil fora". Esperado: pausa com a proposta e as opções
`approve`, `edit`, `reject`; `approve` leva a PASS do auditor e à gravação com quem aprovou.

## 5. Testador por A2A

```bash
.venv/bin/uvicorn agent.multiagent.adapters.langgraph.tester.server:app --port 9999
curl http://127.0.0.1:9999/.well-known/agent-card.json
```

Esperado: o cartão com a skill `verify_hypothesis`. Trocar a implementação para ADK não muda o cartão.

## 6. Servidor da LangGraph Platform

```bash
.venv/bin/langgraph dev
```

Esperado: o assistant do grafo do topo aparece; um run numa thread devolve a mesma análise da CLI.

## 7. Avaliação

```bash
.venv/bin/python scripts/evaluate_multiagent.py            # local, sem envio
ENVIAR_LANGSMITH=1 .venv/bin/python scripts/evaluate_multiagent.py
```

Esperado: tabela por resposta, passo e trajetória; o envio ao LangSmith só com a chave e a confirmação do
Rafael.

## 8. Notebook

```bash
.venv/bin/jupyter nbconvert --to notebook --execute --inplace projeto.ipynb
```

Esperado: roda até o fim sem chave; a seção 0 aponta uma célula para cada um dos 29 itens.
