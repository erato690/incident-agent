# Enunciado: Projeto de Disciplina — Agentes com LangGraph e Sistemas Multiagente

Continuação direta do projeto de "Criação de Agentes Cognitivos com LangChain" (este repositório, agente de investigação de incidentes). O domínio é o mesmo: o agente atual é reescrito como grafo e composto com outros agentes.

- **Prazo:** segunda, 21/12/2026, 23:59.
- **Tentativas:** 2.
- **Uso de IA:** sinal verde 🟢. Toda fonte, inclusive ferramentas de IA, deve ser citada. A precisão do que vem da IA é responsabilidade do aluno.

## Introdução

Um AgentExecutor do LangChain esconde o ciclo de raciocínio dentro de um loop fixo da biblioteca. O LangGraph dá controle explícito: um grafo de estado com nós e arestas condicionais permite pausar, inspecionar, retomar e compor várias unidades de raciocínio sob a mesma linguagem de orquestração.

Use múltiplos agentes quando a tarefa se decompõe em papéis distintos (um pesquisa e outro redige, um propõe e outro audita) ou quando o problema se beneficia de checagem cruzada entre agentes independentes. Adicionar agentes sem que a tarefa exija divisão de responsabilidade produz complexidade sem ganho.

Papel do aluno: arquiteto que leva o agente existente a um sistema multiagente avaliável e pronto para produção, no mesmo domínio, justificando cada decisão de topologia (supervisor, rede, hierárquico etc.) pelo problema, não por preferência por sofisticação. RAG e memória vetorial, se já usados, entram como componentes prontos (ferramentas ou nós), sem reconstruir indexação e recuperação.

## Etapa 1 — Do agente ao grafo: raciocínio como StateGraph

- Reescrever o agente como `StateGraph` com nós e arestas que reproduzam os passos de raciocínio atuais.
- Persistência real entre execuções com checkpointer e threads: uma conversa pode ser retomada depois de interrompida.
- Gerenciar o histórico de mensagens com trimming, filtering ou merging, para não estourar a janela de contexto.
- Classificar a arquitetura do grafo no espectro LLM Call, Chain ou Router, justificando a posição atual do agente.
- Reconstruir o ciclo ReAct com `ToolNode` e `tools_condition` (arestas condicionais no lugar do loop do AgentExecutor).
- Se o número de ferramentas crescer: fixar a ordem de chamada quando isso reduzir latência de forma mensurável, ou pré-selecionar ferramentas por busca semântica.
- Implementar pelo menos uma arquitetura alternativa ao ReAct (Reflexion ou Plan-and-Execute), comparar com o ReAct reconstruído e justificar qual se encaixa melhor no domínio.

**Evidência:** agente como StateGraph funcional, com persistência entre execuções, ReAct via ToolNode/tools_condition e pelo menos uma arquitetura alternativa implementada e comparada com justificativa escrita.

## Etapa 2 — Composição multiagente: supervisor, workflows e coordenação

- Identificar pelo menos um papel especializado que se beneficia de separação (pesquisa, redação, validação ou outra divisão real) e compor um segundo agente para ele, coordenado pelo primeiro.
- Arquitetura supervisor com subgraphs: o agente principal delega a pelo menos um agente especializado e compõe o resultado de volta.
- Implementar pelo menos um dos cinco padrões de workflow multiagente: rede, reflexão, sequencial, hierárquico ou híbrido.
- Comparar o LangGraph com pelo menos um outro orquestrador (AutoGen, TaskWeaver ou OpenAI Agents SDK) por critérios objetivos e justificar a permanência no LangGraph.
- Protocolo de cooperação explícito: o que é memória compartilhada e o que é privado a cada agente.
- Mecanismo que comprove que a coordenação muda o resultado: ciclo de verificação cruzada entre dois agentes (um gera, outro testa) ou avaliação de roteamento supervisionado de ponta a ponta no domínio.

**Evidência:** supervisor delegando a pelo menos um agente especializado e compondo o resultado; escolha do orquestrador justificada por critérios objetivos; cooperação ou verificação cruzada demonstrada em execução real.

## Etapa 3 — Interoperabilidade, confiabilidade e governança ética

- Pelo menos uma troca de mensagens entre agentes seguindo o protocolo A2A (cartões de agente, negociação assíncrona de tarefas), mesmo que só entre agentes do próprio sistema.
- Avaliar por escrito se um protocolo de transação econômica como o ACP se aplica a alguma interação entre agentes (conclusão positiva ou negativa, justificada).
- Saída estruturada e, quando fizer sentido para o usuário, em streaming ao longo do fluxo multiagente.
- Pelo menos um checkpoint humano com interrupt, authorize e resume: uma pessoa aprova, rejeita ou edita uma decisão no meio da execução.
- Estratégia explícita para requisições concorrentes (double-texting): rejeitar, enfileirar, interromper ou reverter a execução em andamento.
- Guardrails éticos e de segurança concretos: restrições preemptivas de design, monitores em tempo real, fallback humano.
- Análise escrita, ligada ao comportamento real do sistema, sobre autonomia versus controle humano, decepção entre agentes ou com o usuário, e responsabilização quando um agente age de forma inesperada.

**Evidência:** pelo menos um checkpoint humano exercitado em execução real; avaliação de riscos e guardrails específica para os pontos de falha do próprio sistema.

## Etapa 4 — Infraestrutura de produção, testes e monitoramento

- Deployment do sistema (ou de uma fatia representativa) com LangServe ou LangGraph Platform, usando assistants, threads e runs quando aplicável.
- Se houver recuperação de conhecimento: vector store de produção com Supabase e PGVector, no lugar de índice local em memória.
- Observabilidade com LangSmith em todo o sistema.
- Datasets e avaliadores próprios de sistema multiagente (humanos, heurísticos ou LLM-as-judge, conforme o critério).
- Avaliar em mais de uma granularidade: resposta final, passo individual e trajetória completa (falhas na transição entre agentes).
- Monitorar em produção com tracing e diagnosticar e corrigir pelo menos um erro real encontrado assim.

**Evidência:** sistema implantado ou pronto para implantação, instrumentado com LangSmith; dataset de avaliação com resultados em mais de uma granularidade; pelo menos um erro real diagnosticado e corrigido com evidência de tracing.

## Etapa 5 — Síntese pattern-first: redesenho fundamentado na literatura

- Para cada decisão de coordenação (roteamento, delegação, estado compartilhado, resolução de divergência), nomear o padrão correspondente: Agent Router, Supervisor, Swarm, Blackboard, Contract-Net ou Consenso.
- Onde houver descompasso real (por exemplo, roteamento que é um if/else disfarçado, estado compartilhado que nunca funcionou como Blackboard), reconstruir a parte para implementar o padrão de fato.
- Mecanismo de consenso ponderado em pelo menos um ponto onde dois ou mais agentes podem divergir, com critério documentado de resolução.
- Camada de resiliência ou auditoria: agente auditor com Instruction Fidelity Auditing, ou Watchdog Timeout com retry adaptativo.
- Tratar a versão anterior ao redesenho como agente monolítico: diagnosticar limitações (sobrecarga cognitiva concentrada, ponto único de falha) e redesenhar como sistema hierárquico, com os agentes especializados encapsulados como AgentTool.
- Comparar pelo menos um componente representativo implementado em dois frameworks (por exemplo, LangGraph e CrewAI), amarrando a escolha à maturidade de design alcançada.

**Evidência:** auditoria escrita nomeando o padrão de cada mecanismo de coordenação; pelo menos uma parte reconstruída para corresponder ao padrão; redesenho hierárquico com AgentTool concluído; comparação de frameworks para pelo menos um componente, justificada por escrito.

## Entregáveis

1. **Código / notebook completo:** funcional, organizado, reprodutível; todos os notebooks ou scripts para reproduzir cada resultado, do StateGraph ao redesenho pattern-first, sem dependências ocultas; alternativas dummy funcionais para APIs e credenciais.
2. **Relatório técnico (PDF)**, com nome `nome_sobrenome_ai-agents_langgraph-multiagent.pdf`, cobrindo:
   - caracterização do domínio e da decomposição multiagente;
   - decisões técnicas e justificativas, aula a aula, da reconstrução do grafo ao redesenho pattern-first;
   - resultados da avaliação (LangSmith em múltiplas granularidades, erro de produção diagnosticado) e análise comparativa;
   - limitações e melhorias possíveis;
   - evidência de execução (screenshots, logs, saídas do LangSmith).
3. **Registro de avaliação e monitoramento no LangSmith:** dataset, avaliadores e relatório de performance em mais de uma granularidade (resposta, passo, trajetória), mais a evidência de tracing do erro de produção corrigido.
4. **Vídeo de demonstração** (CLI ou interface web), com tela e webcam, mostrando coordenação real entre agentes:
   - pelo menos um momento em que supervisor ou router delega a um agente especializado e o resultado é composto de volta;
   - pelo menos uma evidência de produção ou confiabilidade (checkpoint humano exercitado, guardrail acionado, watchdog/retry recuperando uma chamada ou auditor sinalizando problema).
   - Gravação: Loom ou OBS, ambiente silencioso, webcam ligada e bem iluminada, revisar áudio e vídeo. Upload no Google Drive de aluno Infnet com compartilhamento "qualquer pessoa com o link" e envio do link na atividade.

Código funcional sozinho não basta: a avaliação considera a qualidade da análise, a coerência das decisões técnicas e a capacidade de justificar escolhas.

## Rubrica

Cada item é avaliado como "demonstrou" ou "não demonstrou".

### 1. Construir agentes individuais como grafos de estado com LangGraph

- [ ] 1.1 Grafo com estado (StateGraph, nodes e edges) reproduzindo o raciocínio do agente de "Criação de Agentes Cognitivos com LangChain".
- [ ] 1.2 Estado persistido entre execuções com checkpointer e threads.
- [ ] 1.3 Histórico de mensagens gerenciado com trimming, filtering ou merging.
- [ ] 1.4 Arquitetura classificada entre LLM Call, Chain e Router, com justificativa da posição do agente.
- [ ] 1.5 Ciclo ReAct reconstruído com ToolNode e tools_condition.
- [ ] 1.6 Arquitetura alternativa (Reflexion ou Plan-and-Execute) implementada e comparada com o ReAct, com justificativa para o domínio.

### 2. Implementar arquiteturas de coordenação multiagente com LangGraph

- [ ] 2.1 Supervisor com subgraphs, compondo pelo menos um agente especializado adicional.
- [ ] 2.2 Pelo menos um dos cinco padrões de workflow (rede, reflexão, sequencial, hierárquico ou híbrido) com StateGraph.
- [ ] 2.3 LangGraph comparado com outro orquestrador, com escolha justificada.
- [ ] 2.4 Protocolo de cooperação com memória compartilhada entre os agentes.
- [ ] 2.5 Verificação cruzada entre agentes ou roteamento supervisionado avaliado de ponta a ponta, com evidência de que a coordenação mudou o resultado.

### 3. Avaliar protocolos de interoperabilidade, confiabilidade e governança ética

- [ ] 3.1 Comunicação entre agentes seguindo as convenções do A2A.
- [ ] 3.2 Avaliação escrita da aplicabilidade do ACP ao sistema.
- [ ] 3.3 Saída estruturada e, quando pertinente, em streaming ao longo do fluxo multiagente.
- [ ] 3.4 Checkpoint humano com interrupt, authorize e resume, exercitado em execução real.
- [ ] 3.5 Estratégia explícita para double-texting ou multitarefa.
- [ ] 3.6 Guardrails éticos e de segurança, com avaliação de autonomia, decepção e responsabilização baseada em evidência do próprio sistema.

### 4. Configurar a infraestrutura de produção e o ciclo de testes

- [ ] 4.1 Deployment com LangServe ou LangGraph Platform.
- [ ] 4.2 Observabilidade via LangSmith.
- [ ] 4.3 Vector store de produção com Supabase e PGVector, quando o domínio exige recuperação de conhecimento.
- [ ] 4.4 Dataset e avaliadores adequados a sistema multiagente.
- [ ] 4.5 Performance avaliada em mais de uma granularidade (resposta, passo e trajetória).
- [ ] 4.6 Monitoramento em produção com tracing e pelo menos um erro real diagnosticado e corrigido.

### 5. Aplicar padrões arquiteturais na composição de sistemas multiagentes

- [ ] 5.1 Padrão nomeado para cada mecanismo de coordenação (Agent Router, Supervisor, Swarm, Blackboard, Contract-Net ou Consenso).
- [ ] 5.2 Pelo menos uma parte reconstruída para corresponder de fato ao padrão nomeado.
- [ ] 5.3 Consenso ponderado em pelo menos um ponto de divergência real entre agentes.
- [ ] 5.4 Agente auditor com Instruction Fidelity Auditing ou resiliência com Watchdog Timeout e retry adaptativo.
- [ ] 5.5 Limitações da versão anterior diagnosticadas e sistema redesenhado como hierárquico com AgentTool.
- [ ] 5.6 Arquitetura pattern-first com pelo menos um componente comparado em dois frameworks, com justificativa escrita.
