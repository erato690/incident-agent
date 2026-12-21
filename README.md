# incident-agent

Assistente que investiga incidentes de aplicações em produção. O engenheiro de plantão descreve o sintoma em uma conversa e o sistema levanta hipóteses com evidência citada, testa a mais forte e devolve uma análise com ações sugeridas. Ele só lê e sugere: nunca executa correções.

O sistema é multiagente, feito em LangGraph:

- **Defesas de entrada**: máscara de dados sensíveis, moderação e guardrail de entrada antes de qualquer agente.
- **Agent Router**: escolhe o fluxo do turno: investigar, gravar causa, gravar fato, gerar relatório ou dar uma resposta fixa (recusa ou fora do escopo).
- **Supervisor**: delega a três especialistas por domínio, Observabilidade, Dados e Código, expostos como `AgentTool`.
- **Consenso ponderado**: resolve a divergência entre os especialistas, com limite de rodadas de debate.
- **Testador por A2A**: tenta derrubar a hipótese vencedora. Roda em LangGraph ou em Google ADK, atrás de um servidor A2A.
- **Sintetizador e Revisor**: escrevem a análise e conferem cada afirmação contra as evidências.
- **Pausas humanas**: gravar causa ou fato na memória exige aprovação do engenheiro (aprovar, editar ou rejeitar). Testador que rejeita, hipótese não verificável e limite de rodadas também pausam, e o engenheiro pode dar uma pista ou encerrar.
- **Memória de longo prazo**: episódios e fatos confirmados, gravados só depois da aprovação e do auditor de fidelidade.
- **Defesas de saída**: o texto só sai depois do guardrail de saída, mascarado e sem trechos das instruções internas.

![Grafo do topo](docs/img/grafo-topo.png)

## Instalação

Requisitos: Python 3.12.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-app.txt -r requirements-dev.txt
```

`requirements.txt` traz o agente, `requirements-app.txt` acrescenta a interface web e `requirements-dev.txt` acrescenta `ruff`, o teste de arquitetura e as ferramentas de documentação.

## Como rodar

Sem nenhuma chave o sistema roda em modo `dummy`: cenários gravados em `dados_dummy/cenarios/` (e, à parte, o `disco_cheio` em `dados_dummy/cenarios_extra/`, uma falha fora do catálogo que o notebook usa nos casos fora do dataset), índice FAISS em `dados/indice_faiss/`, memória em RAM e SQLite. Investigações com modelo real pedem `OPENAI_API_KEY` ou `DEEPSEEK_API_KEY` no `.env`, conforme `llm.provider`.

### Notebook

`projeto.ipynb` tem uma seção por parte do enunciado e um índice da rubrica na seção 0. Roda até o fim sem chave, em modo dummy, e pula só as células que chamam o modelo. Abra na raiz do repositório, no VS Code ou no Jupyter, ou execute pela linha de comando:

```bash
jupyter nbconvert --to notebook --execute --output-dir saida/notebook projeto.ipynb
```

No Colab, a célula de bootstrap clona o repositório público; instale as dependências com `pip install -r requirements.txt` antes de rodar as demais.

### CLI

```bash
python scripts/converse.py --scenario gateway_fora
```

Opções: `--session ID` retoma uma conversa, `--scenario NOME` escolhe o cenário gravado e `--mode dummy|production` escolhe o modo. A CLI imprime etapas, delegações, achados e resposta; numa pausa humana, mostra as opções e lê a resposta.

Cenários: `banco_lento_com_deploy`, `certificado_expirado`, `deploy_com_bug`, `env_var_faltando`, `gateway_fora`, `pool_esgotado`, `rate_limit`, `vazamento_memoria`.

### Interface web

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8501
```

Abre em http://127.0.0.1:8501. Cada sessão é uma thread do grafo; as etapas, delegações, achados e pausas chegam ao navegador por SSE.

Com Docker, a mesma interface sobe com `docker compose up --build`, no mesmo endereço. O `docker-compose.yml` lê o `.env` quando ele existe.

### LangGraph dev

```bash
langgraph dev
```

Lê `langgraph.json`, que expõe o grafo do topo como `incident_agent`. Com `MODE=production langgraph dev`, usa o Supabase.

### Testador A2A como servidor HTTP

Por padrão o nó do Testador sobe o servidor A2A em memória, sem porta. Para ver o servidor de verdade (modo de demonstração), suba o `uvicorn` em um terminal e aponte o grafo para ele em outro:

```bash
uvicorn agent.multiagent.adapters.a2a.server:app --host 127.0.0.1 --port 8001
curl http://127.0.0.1:8001/.well-known/agent-card.json
TESTER__URL=http://127.0.0.1:8001 python scripts/converse.py --scenario gateway_fora
```

O grupo `tester` do `config.yml` define `implementation` (`langgraph` ou `adk`), `url`, `public_url`, `host` e `port`. Com o servidor parado, a hipótese sai `unverifiable`, com a lacuna "Testador indisponível".

### Modo produção (Supabase local)

No modo `production`, documentos e memória de longo prazo ficam no Supabase com PGVector e o checkpoint no Postgres dele. Precisa de Docker e da CLI do Supabase.

```bash
supabase start
```

`supabase status` mostra a URL e a chave de serviço. No `.env`:

```
SUPABASE_URL=http://127.0.0.1:54321
SUPABASE_SERVICE_KEY=<service_role key>
SUPABASE_DB_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres
OPENAI_API_KEY=...
```

`SUPABASE_DB_URL` só tem padrão quando `SUPABASE_URL` aponta para `127.0.0.1` ou `localhost`. `OPENAI_API_KEY` é necessária para os embeddings, mesmo com o provedor DeepSeek. Carga e execução:

```bash
python scripts/load_supabase.py --schema    # tabelas, funções e as do checkpointer
python scripts/load_supabase.py             # documentos e memória
python scripts/converse.py --mode production --scenario gateway_fora
```

`--only documents|memory` carrega só um dos dois. A carga só troca o conteúdo de uma tabela quando a origem tem dados; `--replace` apaga a tabela mesmo com a origem vazia. O SQL das tabelas está em `scripts/supabase/create_tables.sql`.

## Avaliação

```bash
python scripts/evaluate_multiagent.py --limit 3     # padrão: modelo falso, sem rede
python scripts/evaluate_multiagent.py --real        # modelo real e juiz real, local
python scripts/evaluate_multiagent.py --template    # só grava a planilha humana vazia
```

O padrão usa um grafo roteirizado, sem modelo e sem rede. Serve para ver o formato e conferir que os avaliadores distinguem casos certos de errados, não para medir o modelo. Os relatórios saem em `saida/avaliacao/` (os de modelo falso com o sufixo `-fake`) e a amostra humana em `docs/avaliacao/`.

O LangSmith fica desligado em todo o projeto. O envio exige `--real`, `ENVIAR_LANGSMITH=1` e `LANGSMITH_API_KEY`, mostra a estimativa de traces e pede confirmação (ou `--yes`):

```bash
ENVIAR_LANGSMITH=1 python scripts/evaluate_multiagent.py --real --send
```

O plano gratuito do LangSmith tem cerca de 5 mil traces por mês; cada experimento usa um trace por exemplo. Outras opções: `--scenarios`, `--no-judge`, `--prefix`, `--max-concurrency`, `--output`, `--sample-dir`.

### Comparação de Reflexion

```bash
python scripts/compare_reflexion.py                 # modelo falso
python scripts/compare_reflexion.py --real          # modelo real
```

Compara o especialista de Observabilidade com e sem Reflexion nos 8 cenários e grava `saida/avaliacao/reflexion.json` (`--output` troca o arquivo, `--scenarios` limita os cenários). Uma rodada com `gpt-4o-mini` está em `docs/avaliacao/reflexion-gpt-4o-mini.json`.

## Testes e estilo

```bash
pytest -q
ruff check .
ruff format --check .
```

Os testes rodam sem chave e sem rede, com modelos falsos.

## Configuração

Tudo fica em `config.yml`: modo, provedor e modelos, histórico, limites da investigação e do consenso, especialistas, memória, busca, moderação, Testador e Supabase. Prioridade: variável de ambiente, depois `.env`, depois `config.yml`, depois o padrão do código.

Qualquer chave do `config.yml` aceita sobrescrita por variável de ambiente no formato `GRUPO__CHAVE`, por exemplo `HISTORY__MAX_TOKENS=6000`, `LLM__PROVIDER=deepseek` ou `TESTER__IMPLEMENTATION=adk`. `MODE` sobrescreve `mode`.

Segredos ficam só no `.env`, que não vai para o Git. Use `.env.example` como modelo: `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `LANGSMITH_API_KEY`, `GITHUB_TOKEN` e as três variáveis do Supabase. Cada provedor exige a sua chave, sem troca automática. Sem `OPENAI_API_KEY`, a moderação é pulada com aviso.

Para reconstruir os dados locais: `python scripts/build_sqlite.py` (sem chave) gera `dados/incidentes.db` e `python scripts/build_index.py` (com `OPENAI_API_KEY`) gera o índice FAISS.

## Estrutura

```
agent/
  multiagent/
    contracts.py        contratos em Pydantic, sem framework
    domain/             regras puras: parada, consenso, roteamento, Testador, Revisor, fidelidade, guardrails
    infra/              topologia de serviços
    adapters/
      langgraph/        grafo do topo, subgrafos, nós, execução e streaming
      a2a/              servidor e cliente A2A do Testador
      adk/              Testador em Google ADK
  memory.py, auditor.py, postmortem.py, actions.py, tools.py, ...   componentes compartilhados
app/                    interface web (FastAPI e front estático)
scripts/                CLI, avaliação, carga do Supabase, diagramas
dados_dummy/            cenários gravados e memória de exemplo
dados/                  banco SQLite, runbooks e índice FAISS
supabase/               configuração local do Supabase
tests/                  testes offline
specs/006-etapa2-multiagente/   spec, plano, contratos, pesquisa e registro de tarefas
docs/                   desenho, glossário, imagens e avaliação
```

O teste de arquitetura (`tests/test_architecture.py`) cobre `agent/multiagent/`: o domínio importa só stdlib, pydantic, contratos e outros módulos do domínio (a fonte de dados entra pela porta `LogSource`), a infra não importa adaptadores e um framework não importa outro. Os módulos da raiz de `agent/` são o kernel compartilhado com a Etapa 1 (memória, auditor, post-mortem, ações, ferramentas, SQL, recuperação, loja), fora das camadas e do teste.

## Documentos

- Desenho do sistema: `docs/desenho-etapa2/index.html`.
- Spec, plano, contratos e quickstart: `specs/006-etapa2-multiagente/`.
- Registro de decisões: `specs/006-etapa2-multiagente/research.md`.
- Registro das tarefas e do erro real diagnosticado: `specs/006-etapa2-multiagente/task-log.md`.
- Glossário (termos em português e nomes no código): `docs/glossario.md`.
- A versão de agente único está na branch `etapa-1-monolito`.
- O relatório em PDF não fica no repositório.

## Uso de IA

Usei o Claude Code (Anthropic) como assistente de programação e de documentação: implementou código e testes, revisou diffs, montou as opções de cada decisão técnica e escreveu textos, sob a minha direção. O Google Gemini (Antigravity) serviu de revisor independente. Eu defini o escopo, a arquitetura e os critérios de aceite, escolhi entre as opções e revisei os resultados; a responsabilidade pelo conteúdo é minha. Os modelos usados pelo próprio sistema (OpenAI e Google ADK) e o detalhe do que conferi estão na seção "Uso de IA" do relatório.
