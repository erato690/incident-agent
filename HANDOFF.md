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
- Decisões, com contexto, opções e motivo: `specs/006-etapa2-multiagente/research.md`, R1 a R17.
- Tarefas: `specs/006-etapa2-multiagente/tasks.md`.
- Erro real achado no trace (4.6 e 4.7), com antes e depois: `specs/006-etapa2-multiagente/task-log.md`.
- Desenho: `docs/desenho-etapa2/index.html` (fonte dos diagramas em `diagrams/`, SVGs gerados por `scripts/diagrams/`). Imagens em `docs/img/`.
- Avaliação: `docs/avaliacao/` (amostra humana em CSV e a rodada de Reflexion com `gpt-4o-mini`). Relatórios locais em `saida/avaliacao/`.
- Roteiro do vídeo: `docs/roteiro-video.md`.
- Relatório (fora do git): `docs/relatorio.md`.
- Glossário: `docs/glossario.md`.
- Etapa 1: branch `etapa-1-monolito` (commit `7a43911`), o agente único usado como V1 do item 5.5.

## Estado das tarefas (`tasks.md`)

Marcadas `[x]`: T001 a T066, T068, T069, T076, T078 e T081 a T098. Isso inclui o grafo do topo, a investigação, o consenso, o Testador por A2A em LangGraph e ADK, as pausas humanas, os guardrails, o streaming, o modo produção, a avaliação, o diagnóstico do monólito e o README.

Abertas:

- **T067**: completar `projeto.ipynb` (Setup, seção 0 com o índice dos 29 itens, uma seção por parte fechando com a tabela item da rubrica para célula).
- **T070**: escrever o relatório em `docs/relatorio.md` e gerar o PDF. O rascunho tem 565 linhas e ainda tem marcadores `PREENCHER`.
- **T071**: roteiro do vídeo. `docs/roteiro-video.md` existe (ainda não versionado), falta o Rafael revisar e a tarefa ser marcada.
- **T072**: atualizar `diagrams/` e `docs/desenho-etapa2/index.html` se a implementação mudou algum nó, e reembutir os SVGs com `scripts/diagrams/embed_svgs.py`.
- **T073**: este `HANDOFF.md`.
- **T074**: rodar o `quickstart.md` do passo 1 ao 8 e corrigir o que falhar.
- **T075**: conferir a seção 0 do notebook contra a rubrica, os 29 itens com célula e saída.
- **T077**: fazer o `task_id` do `MessageEnvelope` ligar pedido e resposta em `AgentTool.invoke_isolated`, com o envelope de ida e o de volta.
- **T079**: alinhar `ROLE_REGISTRY` e `MultiagentState` com `data-model.md` e `contracts/grafo-topo.md` (tirar `unreviewed` e `inconclusive`, acrescentar `pause`).
- **T080**: registrar em `data-model.md` os tipos `Table` e `Document` e a relação `usesTable` que `agent/multiagent/infra/topology.py` monta, ou tirá-los do código.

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
- Fazer o commit do que está solto (`tasks.md` e `docs/roteiro-video.md`) e o push da branch `etapa-2-multiagente`, que ainda não tem upstream. O README cita a branch `etapa-1-monolito`; ela precisa estar no remoto para o link valer.
- Merge da `etapa-2-multiagente` para a `main`, depois da revisão.
