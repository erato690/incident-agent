# Etapa 2: continuação (multiagente)

Nota para retomar o trabalho em outro computador. Escrita em 16/12/2026 a partir da sessão de 12 a 15/12.

## O que é a etapa 2

Reimplementar o agente da etapa 1 como grafo de estado com LangGraph e levá-lo a um sistema
multiagente, em cinco partes. O entregável mora neste repositório, no domínio da loja
`incident-shop` e com os dados de `dados_dummy/`.

| Parte | Tema |
|---|---|
| 1 | Agente como grafo: `StateGraph`, checkpointer, trimming, ReAct com `ToolNode`, Reflexion ou Plan-and-Execute |
| 2 | Multiagente: supervisor com subgraphs, padrão de workflow, memória compartilhada, verificação cruzada |
| 3 | Interoperabilidade e ética: A2A, ACP, saída estruturada, checkpoint humano, double-texting, guardrails |
| 4 | Produção: LangSmith, deploy, vector store, dataset de avaliação, um erro real diagnosticado |
| 5 | Padrões da literatura: nomear padrões, consenso ponderado, redesenho hierárquico, comparação com CrewAI |

Uso de IA é permitido (sinal verde), com todas as fontes citadas.

## Como estamos trabalhando

- Sem spec por enquanto. O desenho vem primeiro, em um artefato com uma aba por parte
  (https://claude.ai/artifact/7ExnHzGwFYn3NpY6N2ZJCf, privado). A spec só nasce depois que cada parte for aprovada e entendida.
- Parte por parte: a seguinte só é desenhada depois que a anterior for aprovada.
- Nada de código ou nome de outro projeto neste repositório, que é público.
- Texto de entrega com a voz do Rafael, em primeira pessoa e com número tirado do output, sem cara de IA.
  Referência: `~/Downloads/redes-neurais-p2.pdf`.
- Trabalho da faculdade é pessoal: fora do Jira e do arquivo diário de tarefas.

## Ponto de partida no código

O `agente/agente_react.py` usa `langchain.agents.create_agent`, que já roda sobre LangGraph e esconde o grafo.
A Parte 1 é reabrir esse grafo à mão, não migrar de um loop de LangChain.

## Decisões tomadas

- Arquitetura da Parte 2: **supervisor**. Motivo: a investigação se divide em fontes independentes (logs e métricas,
  deploys e versões, banco e documentação), o que pede paralelismo. É escolha com motivo, não resultado medido.
- Parte 4: **fica o LangSmith**, sem Phoenix. A rubrica pede LangSmith.
- Parte 1, decisão 1 (aprovada): o Reflexion para quando não aparece fato novo, em vez de 2 rodadas fixas.
- Parte 1, decisão 2 (aprovada): campo `observacoes` no estado, fora do corte do trimming.

## Em aberto

- **Parte 1, decisão 3 (classificação LLM Call, Chain ou Router):** proposta ainda sem resposta. O sistema é uma Chain
  com um Router (`agente/pipeline.py`, `RunnableBranch`), e só o ramo da investigação vira agente com laço. Falta
  ajustar a figura com uma faixa "pipeline existente" antes do `START`. Falta conferir se o ramo de investigação pode
  ser trocado pelo grafo sem mexer no resto (tarefa T1).
- **Parte 2:** três especialistas ou dois, e o testador de verificação cruzada.
- Em 12/12 as propostas da Parte 1 eram checkpointer em SQLite e Plan-and-Execute como alternativa ao ReAct.
  Mensagens de 15/12 já falam em Reflexion na Parte 1. Confirmar qual ficou.
- Citações de documentação do LangChain (páginas `multi-agent` e `workflows-agents`) vieram de um subagente: conferir
  antes de usar no relatório.

## Fora do git

`.env` (recriar com `OPENAI_API_KEY`) e o relatório técnico em `docs/relatorio.*` e PDF, que o `.gitignore` deixa de fora.
