# Quickstart: validar a Etapa 2

## Pré-requisitos

- Python 3.12 com a `.venv`: `uv venv --python 3.12 .venv` e
  `uv pip install --python .venv/bin/python -r requirements.txt -r requirements-app.txt -r requirements-dev.txt`.
- Para os cenários com modelo real: `OPENAI_API_KEY` no `.env`. Sem chave, só os testes e as células
  dummy rodam.
- Modo produção: Docker e a CLI do Supabase (`supabase-bin`, AUR), com `supabase start`.

## 1. Testes e estilo

```bash
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Esperado: tudo verde. Os testes de `tests/test_multiagente_*.py` cobrem as regras de parada, consenso,
veredito do Testador, pausa humana, auditor de fidelidade e Revisor, sem chave.

## 2. Uma investigação pela CLI

```bash
.venv/bin/python scripts/conversar.py --cenario gateway_fora
> a pedidos-api está devolvendo 500 desde as 15h
```

Esperado: eventos de delegação e achado dos três especialistas, consenso, veredito `aprovado`, análise com
`dependencia_externa` e ações sugeridas.

## 3. Retomar a conversa

Rode o passo 2 com `--sessao teste1`, saia, rode de novo com `--sessao teste1` e pergunte "e qual era o
serviço?". Esperado: a resposta usa o turno anterior.

## 4. Pausa humana

Na mesma sessão: "confirmo a causa: gateway PagaFácil fora". Esperado: pausa com a proposta e as opções
`aprovar`, `editar`, `rejeitar`; `aprovar` leva a PASS do auditor e à gravação com quem aprovou.

## 5. Testador por A2A

```bash
.venv/bin/uvicorn agente.multiagente.testador.servidor:app --port 9999
curl http://127.0.0.1:9999/.well-known/agent-card.json
```

Esperado: o cartão com a skill `verificar_hipotese`. Trocar a implementação para ADK não muda o cartão.

## 6. Servidor da LangGraph Platform

```bash
.venv/bin/langgraph dev
```

Esperado: o assistant do grafo do topo aparece; um run numa thread devolve a mesma análise da CLI.

## 7. Avaliação

```bash
.venv/bin/python scripts/avaliar_multiagente.py            # local, sem envio
ENVIAR_LANGSMITH=1 .venv/bin/python scripts/avaliar_multiagente.py
```

Esperado: tabela por resposta, passo e trajetória; o envio ao LangSmith só com a chave e a confirmação do
Rafael.

## 8. Notebook

```bash
.venv/bin/jupyter nbconvert --to notebook --execute --inplace projeto.ipynb
```

Esperado: roda até o fim sem chave; a seção 0 aponta uma célula para cada um dos 29 itens.
