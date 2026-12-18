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
| 5 | Padrões da literatura: nomear padrões, consenso ponderado, redesenho hierárquico, comparação de frameworks |

Uso de IA é permitido (sinal verde), com todas as fontes citadas.

## Como estamos trabalhando

- Desenho no artefato com uma aba por parte (https://claude.ai/artifact/15Ejztnepb1HZzvBK7AP5k, público; fonte
  em `docs/desenho-etapa2/`). Spec, plano, contratos e decisões técnicas em `specs/006-etapa2-multiagente/`, sob
  a constitution 3.0.0 (`.specify/memory/constitution.md`). A implementação segue as cinco fatias do `plan.md`.
- A `main` é a Etapa 2. O agente monolítico da Etapa 1 fica só na branch `etapa-1-monolito`.
- O relatório cita só fontes conferidas; as páginas da documentação do LangChain que vieram de um subagente
  (`multi-agent` e `workflows-agents`) não entram.
- Nada de código ou nome de outro projeto neste repositório, que é público.
- Texto de entrega com a voz do Rafael, em primeira pessoa e com número tirado do output, sem cara de IA.
  Referência: `~/Downloads/redes-neurais-p2.pdf`.
- Trabalho da faculdade é pessoal: fora do Jira e do arquivo diário de tarefas.

## Ponto de partida no código

O `agente/agente_react.py` usa `langchain.agents.create_agent`, que já roda sobre LangGraph e esconde o grafo.
A Parte 1 é reabrir esse grafo à mão, não migrar de um loop de LangChain.

## Decisões tomadas

Diagramas em `diagrams/` (fonte `.excalidraw`, editados com `scripts/diagramas/excal.py`; SVG com
`scripts/diagramas/excal2svg.py`).

### Parte 1

- **A Etapa 1 é atendida dentro do sistema final**, sem agente único intermediário. 1.1: o grafo do topo reproduz os
  passos atuais (barreiras, roteamento, investigação, registro). 1.2: checkpointer no grafo do topo. 1.3: trimming e
  filtering num nó do grafo, com o campo `observacoes` fora do corte. 1.4: classificação abaixo. 1.5: o ReAct da
  observabilidade. 1.6: observabilidade com e sem `refletir`, comparadas nos 8 cenários (causa correta, passos,
  tokens, latência); o Plan-and-Execute de Dados é a segunda alternativa.
- 1.4: o agente da Etapa 1 é uma **Chain com um Router por regra fixa** (`agente/pipeline.py`, passos encadeados com
  `reduce(or_, etapas)` e `RunnableBranch` pela intenção do NLU); só o ramo da investigação tem laço. O sistema
  multiagente evolui esse agente, e a branch local `etapa-1-monolito` (commit `7a43911`, o fim da Etapa 1) guarda como
  ele era: é o "antes" do 5.2 e a V1 do 5.5.
- Checkpointer **no grafo do topo**, com `thread_id = session_id`: `SqliteSaver` (`langgraph-checkpoint-sqlite`) no
  modo dummy, porque o `MemorySaver` dos notebooks some quando o processo reinicia e a 1.2 pede a conversa de volta;
  `PostgresSaver` no modo produção, no Postgres do Supabase local. O grafo nasce de uma factory
  `montar_grafo(use_checkpointer)`, como o `build_ops_graph` da Aula 6: sem checkpointer para o `langgraph dev`, com
  ele na execução local e nos testes.

### Parte 2

- **Agent Router na entrada e Supervisor na investigação** (Aula 7 §7). Depois das barreiras determinísticas, o Router
  (intenção do NLU com whitelist de fluxos) escolhe entre investigar, registrar causa/fato e post-mortem. Padrão de
  workflow (2.2): **híbrido**, com roteamento na entrada e hierárquico na investigação.
- Trade-off da topologia (linha 15 do enunciado): Supervisor custa um ponto único de falha (mitigado pelo
  checkpointer) e uma chamada de LLM a mais por passo, e ganha controle, auditoria, parada clara e a rubrica 2.1. Swarm
  tem término difícil de garantir. Blackboard teria um controlador disputando o papel do supervisor. Rede deixa a
  trajetória difícil de auditar e avaliar. Agente único não tem verificação cruzada (2.5).
- 2.3: comparação escrita do LangGraph com outros orquestradores pela tabela da Aula 3 §3 (OpenAI Agents SDK, CrewAI,
  AutoGen, TaskWeaver), pelos critérios do guia da aula: governança e estado persistente (checkpoint, HITL) decidem
  pelo LangGraph. O Testador em Google ADK (5.6) dá a evidência prática.
- Investigação, nó a nó:
  - **Enriquecimento** (sem LLM): vizinhança do serviço afetado no grafo de topologia e o `consultar_wiki` do assunto.
  - **Memória** (nó em código, sem LLM): depois do primeiro `Achado` da Observabilidade, consulta o
    `MemoriaLongoPrazo` com a linha de log principal desse achado, porque o `consultar_memoria` foi calibrado com ela
    (calibração D8 em `agente/memoria.py`). Os episódios parecidos entram no estado como contexto histórico.
  - **Despachar**: o Supervisor é um LLM que só despacha, com `llm.bind_tools` sobre os `AgentTool` dos três
    especialistas (Aula 8 §4) e `parallel_tool_calls=False`. Não investiga, não decide parar e não escreve a
    análise.
  - **Executar**: nó próprio (não o `ToolNode` padrão) que roda o `AgentTool`, responde à chamada da ferramenta e grava
    o `Achado` no estado (`achados`, `rodada`, `fato_novo`), dentro do envelope.
  - **Parada em código (duas arestas condicionais)**:
    1. **Depois do executor** (nunca antes da resposta da ferramenta, porque uma `tool_call` sem `ToolMessage` faz a
       API devolver HTTP 400 — problema tratado por `sanitize_dangling_tool_calls` na Aula 5): volta a **Despachar**
       enquanto houver `fato_novo` e `rodada < max_rodadas` (8); ao fechar a coleta (sem `fato_novo` ou `rodada >= 8`),
       segue para **Consenso**. Antes do Consenso, um nó em código chama o especialista que ainda não rodou, para os
       três terem `Achado` e voto.
    2. **Depois do Testador A2A**: `aprovado` segue para **Sintetizar**; `reprovado` volta para **Despachar** com a
       lacuna. Na segunda reprovação (`max_reprovacoes_testador = 2`) ou com `rodada >= 8`, o grafo para em
       `interrupt(payload)` com as hipóteses, o placar do consenso e as lacunas, e pergunta ao engenheiro. Ele dá uma
       pista (volta a **Despachar** com ela, uma única vez) ou encerra como inconclusivo (**Sintetizar** escreve a
       análise sem causa afirmada, com as hipóteses e as lacunas).
       O Testador tem um terceiro resultado, `nao_verificavel`: as checagens que os dados permitem passaram, mas parte
       da hipótese não é testável (a ligação causal lida num diff, ou algo fora dos dados). Não conta como
       reprovação: vai direto ao mesmo `interrupt`, com o que foi checado e o que não foi. Se o engenheiro confirma,
       **Sintetizar** escreve "causa provável, verificada em parte" e lista as duas partes; se discorda, dá uma pista
       ou encerra como inconclusivo.
  - **Consenso** (5.3), **Testador** pelo A2A, **Sintetizar** e **Revisar**: caminho fixo em código. O Testador não é
    ferramenta do supervisor, para não pular o consenso.
  - **Sintetizar**: nó próprio com LLM, sem ferramentas e com saída estruturada. Monta a `AnaliseIncidente` a partir
    dos achados e da causa aprovada pelo Testador, com `acoes_sugeridas` preenchidas pelo `agente/acoes.py`, que o
    `postmortem.py` e o `app/formatacao.py` leem. A rubrica 2.1 ("delega e compõe o resultado de volta") é atendida
    no grafo do supervisor: os `Achado` voltam ao estado dele e são compostos ali. Na Aula 8 §4 o próprio supervisor
    sintetiza o parecer; aqui a síntese é um nó separado, para o supervisor só despachar e a redação ser conferida
    por outro nó.
  - **Revisar**: o `agente/auditor.py` como está (coerência, checagem de fatos, trajetória e `sem_escrita`) confere
    a `AnaliseIncidente` contra os achados antes da resposta. Reprovada, volta a Sintetizar uma vez com o motivo;
    reprovada de novo, a resposta sai marcada como não revisada.
- Especialistas, cada um com a arquitetura que o problema pede, encapsulados como **`AgentTool`** (Aula 8 §4): a
  `Tarefa` entra, o `Achado` sai, e o estado interno fica privado (Aula 3 §1.1). O `invoke_isolated` captura qualquer
  exceção e devolve um `Achado` com `status="falha"`, sem derrubar o grafo. Cada um só tem as ferramentas do seu
  domínio.
  - **Observabilidade** (`buscar_logs`, `buscar_metricas`): **ReAct com Reflexion**. O ReAct com `ToolNode` e
    `tools_condition` roda dentro; depois `refletir` critica a leitura com uma `ReflectionCritique` e
    `should_continue` para em `is_approved or iteration >= max_iterations`, com `max_iterations = 3` (o valor da
    Aula 2). Motivo: logs e métricas têm ruído e é fácil confundir sintoma com causa.
  - **Dados** (`consultar_estatisticas_banco`, `consultar_sql`): **Plan-and-Execute** (Aula 2 §5). Planeja o roteiro de
    diagnóstico do banco, executa e replaneja se algo surpreende. Sem Reflexion: o replanejamento já é a autocrítica.
    Quando `estatisticas_banco` está normal (7 dos 8 cenários), o `replanner` encerra em 1 passo (`is_complete=True`),
    evitando chamadas extras de LLM.
  - **Código** (`listar_deploys`, `comparar_versoes`): **Chain** (Aula 1, arquitetura #2): deploys na janela, diff do
    deploy mais próximo do início do sintoma e um LLM que resume.
- Handoffs: `Tarefa(worker, objetivo, servico, janela, hipoteses_atuais)` e `Achado(worker, status, fatos com
  evidência e fonte, hipotese: ModoDeFalha | None, confianca, fato_novo, sugere_proximo)`, os dois dentro do envelope
  da Aula 3 §4.1 (`sender`, `recipient`, `task_id`, `status`, `timestamp`). `max_rodadas = 8`, o `max_steps` do
  supervisor da Aula 8 §4.
- Verificação cruzada: **testador no estilo TDG** (Aula 3 §5). O LLM transforma a hipótese em checagens falsificáveis
  e um runner em Python as executa com as ferramentas de leitura.
- O **Redator do post-mortem** é o template em código que já existe (`agente/postmortem.py`, sem LLM). Só roda com a
  intenção `gerar_relatorio` e só gera arquivo se houver episódio confirmado (`_episodio_confirmado` em
  `agente/integrado.py`).
- Fontes: **só `dados_dummy`** (cenários, FAISS, `incidentes.db`). Motivo: o enunciado pede "alternativas dummy
  funcionais para APIs e credenciais" e reprodução "sem dependências ocultas".
- Estado: tudo o que hoje viaja em `config["configurable"]` (o `ContextoTurno` de `agente/pipeline.py`) vai para o
  estado do grafo, que é o que o checkpointer guarda e o que sobrevive a `interrupt` e `resume`.

### Memória

- Camadas da Aula 3 §4.2 (diagrama `diagrams/memoria-etapa2.excalidraw`): trabalho privada e compartilhada, curto
  prazo no checkpointer, longo prazo episódica e semântica. Escrever na memória exige confirmação humana e passa pelo
  auditor; o fato tirado da documentação pelo `consultar_wiki` é gravado sem humano, com fonte `documentacao` e
  validade de 90 dias.
- **Memória de longo prazo pronta**: o `MemoriaLongoPrazo` (`agente/memoria.py`) fica como está, com episódios e
  fatos, o resolvedor e a validade. O enunciado (l.15) pede RAG e memória vetorial "como componentes prontos
  (ferramentas ou nós), sem reconstruir indexação e recuperação". Muda só o backend do vector store: em memória no
  modo dummy, Supabase com pgvector no modo produção.
- **Grafo de topologia dos sistemas** (diagrama `diagrams/grafo-sistemas.excalidraw`), memória semântica sobre os
  sistemas investigados: montado em memória, em código e sem LLM, a cada início do processo; não grava no
  `incidentes.db`, que é versionado e lido só para consulta pelo `agente/sql.py`. Vocabulário do catálogo do Backstage:
  `Group`, `Component`, `Resource`; `ownerOf`, `dependsOn`, `consumesApi`, `hasPart`; mais `ModoDeFalha`
  `documentadoEm` o documento. Fontes:
  - tabela `servicos` (times, linguagem, banco) e `estatisticas_banco` dos cenários (tabelas e quem usa cada uma);
  - logs dos cenários, por regex: pedidos-api `consumesApi` pagamentos-api (`POST /pagamentos`) e auth-api
    (validação de token); pagamentos-api `dependsOn` PagaFácil (`POST /v2/cobrancas`); auth-api `dependsOn`
    idp.loja.internal (JWKS); pedidos-api e estoque-worker `dependsOn` a fila estoque-reservas;
  - histórico de incidentes **com `cenario IS NULL`**: as linhas 17 a 24 da tabela `incidentes` trazem a causa exata
    dos 8 cenários e são o gabarito da avaliação.
  O Enriquecimento entrega a vizinhança do serviço afetado (até 2 passos). Relação nova vista numa investigação vai no
  `Achado` e só é gravada como fato pelo caminho de escrita. Base para o relatório: PRAXIS (arXiv 2512.22113), GALA
  (arXiv 2508.12472), EoG (arXiv 2601.17915) e RCA bancário com grafo de conhecimento (arXiv 2411.13017); só os
  resumos foram lidos.

### Parte 3

- A2A: **`a2a-sdk` de verdade** (Aula 4 §1.4). O Testador é um servidor A2A: Agent Card em
  `/.well-known/agent-card.json` com a skill `verificar_hipotese`, um `AgentExecutor` que chama o grafo do testador e
  um `TaskStore`. O nó `testador_a2a` (depois do Consenso, fora do Supervisor) é o cliente (`A2ACardResolver`,
  `create_client`, `send_message`); em caso de empate após o debate, dispara 1 chamada A2A por hipótese empatada. A tarefa segue o
  ciclo `submitted → working → completed/failed`, e `input-required` quando a hipótese chega sem evidência para
  checar. Dois modos: por padrão o cliente chama a app Starlette em memória com `httpx.ASGITransport(app=app)` (sem
  porta, reproduzível); para a demonstração, o mesmo servidor sobe por HTTP com `uvicorn`. Com
  `a2a-sdk` 1.4.1, a API da Aula 4 funciona como está, o `ASGITransport` funciona, e o `AgentInterface` precisa de
  `protocol_version="1.0"` para o Card ficar conforme a especificação.
- ACP: conclusão negativa (não há transação econômica entre agentes internos).
- 3.3: saída estruturada em Pydantic (`Tarefa`, `Achado`, `AnaliseIncidente`) e streaming do fluxo multiagente sobre o
  SSE que já existe: `stream_mode="updates"` mostra cada delegação e cada achado, `"messages"` mostra os tokens.
- 3.4: checkpoint humano com `interrupt(payload)` no nó de autorização e `Command(resume=...)` com aprovar, editar ou
  rejeitar (Aula 4 §4). Editado, volta ao auditor antes de gravar. O mesmo mecanismo pergunta ao engenheiro quando o
  Testador reprova pela segunda vez ou devolve `nao_verificavel`: ele confirma a causa provável, dá uma pista ou
  encerra como inconclusivo.
- 3.5, double-texting: **enfileirar**. Mensagem que chega com investigação em andamento no mesmo `thread_id` espera
  a atual terminar: um `asyncio.Lock` por `thread_id`, como a estratégia `queue` do `MultitaskAgentController` da
  Aula 5 §1.3, que funciona fora do `langgraph dev`.
- 3.6: guardrails em camadas (máscara de segredos, moderação, NLU contra injeção e pedido de ação, ferramentas só de
  leitura na investigação, auditor antes de gravar, parada em código com teto de rodadas) e a análise escrita de
  autonomia, decepção e responsabilização com evidência do próprio sistema (Aula 5 §3): leitura é autônoma e escrita
  exige humano; a checagem de fatos do auditor e a trilha do consenso mostram quando um agente afirma o que a evidência
  não sustenta; cada gravação tem trajetória, trace no LangSmith e quem aprovou.

### Parte 4

- Deploy: **LangGraph Platform com `langgraph dev`**, com um `langgraph.json` apontando para a factory do grafo do
  topo; dá assistants, threads e runs de verdade. Grátis com uma chave do LangSmith; o servidor é de desenvolvimento, e
  o relatório diz que é "pronto para implantação". `langgraph up` e o serviço hospedado ficam de fora (licença ou
  custo). LangServe descartado: descontinuado em 18/11/2024, e o próprio README recomenda a LangGraph Platform.
- **Fica o LangSmith**, sem Phoenix. A rubrica pede LangSmith.
- 4.3: **Supabase local com pgvector** (`supabase start`, em Docker, sem conta e sem custo; os dados não saem da
  máquina). No modo produção, o vector store da memória e o dos documentos usam o Postgres do Supabase com pgvector, e o
  `PostgresSaver` usa o mesmo banco. No modo dummy, que é o padrão, FAISS e vector store em memória. A CLI do Supabase
  não está instalada; existe no AUR como `supabase-bin` (3.7.0-1).
- Avaliação: ampliar o dataset da fase 4 (`agente/avaliacao.py`) com especialistas esperados e veredito do testador
  por cenário, mais casos de barreira e de HITL. Três granularidades (Aula 6 §4): resposta (causa certa), passo (cada
  `Achado` correto no seu domínio, avaliado isolado, e o testador decidindo certo) e trajetória (`any_order`,
  `in_order` e `exact_match` sobre os especialistas chamados, sem laço inútil, handoffs válidos, parada certa).
  Avaliadores heurísticos, LLM-as-judge (fidelidade à evidência) e amostra humana. A rubrica é binária (l.93).
- 4.6: um erro real achado no trace do LangSmith ao rodar o dataset, corrigido e promovido ao dataset de regressão,
  com a comparação V1 contra V2 (Aula 6 §4.4). É independente do 5.5.

### Parte 5

- 5.1, padrão de cada mecanismo de coordenação: entrada, **Agent Router** (Aula 7 §1); delegação na investigação,
  **Supervisor** hierárquico; estado compartilhado, o estado do grafo que o supervisor controla, com checkpointer (não é
  Blackboard: os especialistas só devolvem `Achado`); divergência entre especialistas, **Consenso** ponderado;
  verificação cruzada, testador TDG via A2A; escrita na memória, HITL e auditor. Swarm e Contract-Net não entram: os
  especialistas são fixos por domínio, sem leilão de tarefa nem passagem livre entre agentes.
- 5.2, parte reconstruída: o passo 5 de `agente/pipeline.py` escolhe o fluxo com `if intencao in fixas`, um if/else
  disfarçado de roteador. Ele vira o Agent Router de verdade: saída estruturada, whitelist de rotas e fallback.
- 5.3, **consenso ponderado** (Aula 7 §6), com os dois nós da aula: `avaliar` (sem LLM) e `debater` (chamada LLM de
  revisão de voto por especialista, recebendo `{especialista, achado_proprio, argumentos_dos_pares}`, sem re-executar
  ferramentas nem a Chain de Código). Se a coleta fechou com apenas 1 hipótese (sem divergência), `avaliar` pula o
  debate e envia direto ao Testador A2A. Havendo divergência, os três especialistas votam: cada `Achado` traz
  `hipotese` (um `ModoDeFalha`) e `confianca`, e o placar de cada hipótese é `Σ wᵢ·cᵢ`. O peso é a **autoridade no
  domínio**: 1.0 quando a hipótese é do domínio do especialista e 0.5 fora dele. Domínios: Dados, `banco_lento` e
  `pool_conexoes`; Código, `deploy_com_bug` e `configuracao`; Observabilidade, `dependencia_externa`, `rate_limit`,
  `certificado` e `vazamento_memoria`. Se a margem entre a primeira e a segunda hipótese, no placar normalizado, ficar
  abaixo de `tolerance = 0.15`, há rodada de debate, até `max_rounds=5` (o valor da Aula 7 §6). Persistindo a
  divergência, o nó `testador_a2a` envia uma chamada A2A por hipótese empatada e a que passar vence. Pesos, notas e justificativas de cada rodada
  ficam no estado. Divergência natural nos dados onde um deploy causa sintoma de outro domínio: `pool_esgotado`
  (deploy reduziu o pool de 20 para 10), `vazamento_memoria` (deploy com cache sem limite) e `env_var_faltando`. O
  `banco_lento_com_deploy` é o teste da armadilha: o lock do `REINDEX` começa às 15:40:30, antes do deploy das 15:45,
  e o diff só corrige o texto do e-mail.
- 5.4: **Instruction Fidelity Auditing** (Aula 8 §1) antes do Registrador, nos dois caminhos de escrita
  (`gravar_episodio` e `gravar_fato`): confere se o que vai ser gravado é o que o humano confirmou e o que a evidência
  sustenta. Em `PASS`, segue ao Registrador; em `FAIL`, a gravação é recusada e o motivo volta ao
  engenheiro (sem laço). É código novo; o `agente/auditor.py` atual audita a análise e a trajetória da investigação
  (coerência, checagem de fatos, trajetória e `sem_escrita`) e é a base dele.
- 5.5: a versão anterior é o agente da Etapa 1 (`create_agent` com todas as ferramentas), tratado como **monólito**. O
  diagnóstico segue as três rachaduras da Aula 8 §3 com evidência: ponto único de falha (a falha é injetada fora do
  `_observacao` de `agente/ferramentas.py`, que já transforma exceção de ferramenta em texto; por exemplo, timeout do
  LLM), acoplamento (um prompt para todos os domínios) e sobrecarga cognitiva (escolha de ferramenta medida no
  dataset). O redesenho hierárquico é o supervisor com os especialistas em `AgentTool`.
- 5.6: **pattern-first com o Testador em dois frameworks, LangGraph e Google ADK** (Aula 8 §5). O núcleo (o runner que
  executa as checagens) é Python puro e igual nas duas versões; muda só o adaptador. Os dois ficam atrás do mesmo
  servidor A2A, então o supervisor não percebe a troca. Conferido no `google-adk` 2.17.1 do PyPI: tem `AgentTool`,
  fala com modelo da OpenAI pelo `LiteLlm` (extra `extensions`), tem A2A no extra `a2a` (`a2a-sdk` <2) e pede Python
  >=3.11.

## Em aberto

- Instalar a CLI do Supabase (`supabase-bin`, AUR) na hora de implementar a 4.3.

## Fora do git

`.env` (recriar com `OPENAI_API_KEY`) e o relatório técnico em `docs/relatorio.*` e PDF, que o `.gitignore` deixa de fora.
