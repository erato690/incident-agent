# Etapa 2: estado e como retomar

Nota para retomar o trabalho em outra máquina ou sessão. Branch de trabalho: `etapa-2-multiagente`.

## O que é a Etapa 2

Reimplementar o agente da Etapa 1 como grafo de estado com LangGraph e levá-lo a um sistema multiagente, em cinco partes. O entregável mora neste repositório (público), no domínio da loja `incident-shop` e com os dados de `dados_dummy/`.

| Parte | Tema |
|---|---|
| 1 | Agente como grafo: `StateGraph`, checkpointer, trimming, ReAct com `ToolNode`, Reflexion ou Plan-and-Execute |
| 2 | Multiagente: supervisor com subgraphs, padrão de workflow, memória compartilhada, verificação cruzada |
| 3 | Interoperabilidade e ética: A2A, ACP, saída estruturada, checkpoint humano, double-texting, guardrails |
| 4 | Produção: LangSmith, deploy, vector store, dataset de avaliação, um erro real diagnosticado |
| 5 | Padrões da literatura: nomear padrões, consenso ponderado, redesenho hierárquico, comparação de frameworks |

Uso de IA é permitido, com todas as fontes citadas. O relatório cita só fontes conferidas.

## Entrega e prazo

Segunda, 21/12/2026, 23:59. Três peças:

- `projeto.ipynb`, no repositório.
- Relatório em PDF, `nome_sobrenome_ai-agents_langgraph-multiagent.pdf`, entregue no Moodle e fora do repositório (o `.gitignore` deixa `docs/relatorio.*` de fora).
- Vídeo de demonstração, com o link do Google Drive na entrega.

Texto de entrega com a voz do Rafael, em primeira pessoa, com número tirado do output. Trabalho da faculdade é pessoal: fora do Jira. Nada de código ou nome de outro projeto neste repositório.

## Onde está cada coisa

- Código: `agent/multiagent/` (`contracts.py`, `domain/` com as regras puras, `infra/`, `adapters/langgraph`, `adapters/a2a`, `adapters/adk`), módulos compartilhados em `agent/`, interface web em `app/`, CLI e avaliação em `scripts/`, testes offline em `tests/`. Estrutura completa no `README.md`.
- Configuração: `config.yml`, com sobrescrita por variável `GRUPO__CHAVE`. Segredos só no `.env`.
- Spec, plano, contratos e modelo de dados: `specs/006-etapa2-multiagente/` (`spec.md`, `plan.md`, `data-model.md`, `contracts/`), sob a constituição em `.specify/memory/constitution.md`.
- Decisões, com contexto, opções e motivo: `specs/006-etapa2-multiagente/research.md`, R1 a R19.
- Tarefas: `specs/006-etapa2-multiagente/tasks.md`.
- Erro real achado no trace (4.6 e 4.7), com antes e depois: `specs/006-etapa2-multiagente/task-log.md`.
- Desenho: `docs/desenho-etapa2/index.html` (fonte dos diagramas em `diagrams/`, SVGs gerados por `scripts/diagrams/`). Imagens em `docs/img/`.
- Avaliação: `docs/avaliacao/` (amostras humanas em CSV, a da rodada do notebook é `amostra_humana-20261220-004215.csv`, e a rodada de Reflexion com `gpt-4o-mini`). Relatórios locais em `saida/avaliacao/`.
- Traces das células com modelo real: projeto `incident-agent` do LangSmith (região US). Dataset e experimentos: `incident-agent-etapa2`.
- Roteiro do vídeo: `docs/roteiro-video.md`.
- Relatório (fora do git): `docs/relatorio.md`.
- Glossário: `docs/glossario.md`.
- Etapa 1: branch `etapa-1-monolito` (commit `7a43911`), o agente único usado como V1 do item 5.5.

## Estado das tarefas (`tasks.md`)

Marcadas `[x]`: todas menos T070 e T071. Isso inclui o grafo do topo, a investigação, o consenso, o Testador por A2A em LangGraph e ADK, as pausas humanas, os guardrails, o streaming, o modo produção, a avaliação, o diagnóstico do monólito, o notebook, o README e as tarefas de convergência.

Abertas:

- **T070**: relatório em `docs/relatorio.md`, com marcadores `PREENCHER` para os prints, e o PDF.
- **T071**: roteiro do vídeo. `docs/roteiro-video.md` existe e não está versionado; falta o Rafael revisar e decidir se entra no repositório.

## Como rodar e verificar

- Instalação, notebook, CLI, interface web, `langgraph dev`, Testador A2A como servidor, modo produção, avaliação e comparação de Reflexion: `README.md`.
- Validação ponta a ponta em 8 passos: `specs/006-etapa2-multiagente/quickstart.md`.
- Verificação rápida, sem chave e sem rede: `pytest -q`, `ruff check .` e `ruff format --check .`.

## Dependências externas

- **Supabase local**, só no modo produção: `supabase start` para subir e `supabase stop` para parar. Precisa de Docker e da CLI (`supabase-bin`, AUR). A carga é feita por `scripts/load_supabase.py`.
- **LangSmith**, região US, plano gratuito com cerca de 5 mil traces por mês. O tracing fica desligado por padrão em todo o projeto. O envio de dataset e experimento exige `--real`, `ENVIAR_LANGSMITH=1`, `LANGSMITH_API_KEY` e confirmação.
- **Chaves**: só no `.env`, que não vai para o Git. Recriar a partir do `.env.example` (`OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `LANGSMITH_API_KEY`, `GITHUB_TOKEN` e as variáveis do Supabase). Sem chave, tudo roda em modo `dummy`, com modelos falsos nos testes.

## Pendências para o Rafael

- Revisar o notebook e o relatório.
- Colar no relatório os prints marcados `PREENCHER` (experimentos e traces do LangSmith, `langgraph dev` com o assistant `incident_agent`, interface web em streaming e com a resposta final). Os links do LangSmith são privados, por isso entram como print.
- Gerar o PDF do relatório e entregá-lo no Moodle.
- Gravar o vídeo seguindo `docs/roteiro-video.md` e subir no Google Drive.
- Decidir se `docs/roteiro-video.md` entra no repositório e fazer o push da branch `etapa-2-multiagente`, que ainda não tem upstream.
- Preencher a amostra humana `docs/avaliacao/amostra_humana-20261220-004215.csv` (item 4.4, o único parcial no índice do notebook).
- Merge da `etapa-2-multiagente` para a `main`, depois da revisão.
