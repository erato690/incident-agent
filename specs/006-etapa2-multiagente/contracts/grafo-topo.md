# Contrato: grafo do topo

## Montagem

`montar_grafo(use_checkpointer: bool = True, modo: "dummy" | "producao" = "dummy", llm=None, ...)` em
`agente/multiagente/grafo.py` devolve o grafo compilado.

- `use_checkpointer=True`: `SqliteSaver` no modo dummy, `PostgresSaver` no modo produção.
- `use_checkpointer=False`: sem checkpointer, para o `langgraph dev`, que traz o próprio.
- Dependências (LLM, fonte de dados, memória, cliente A2A) entram por argumento; os testes passam falsos.

## Entrada de um turno

`grafo.invoke({"messages": [HumanMessage(texto)]}, config={"configurable": {"thread_id": session_id}})`

## Saída

Estado final (`EstadoMultiagente`). Os campos que a interface usa: `resposta_fixa`, `analise`, `achados`,
`consenso`, `veredito_testador`, `auditoria_revisao`, `resposta_final`, `trajetoria`.

## Pausa e retomada

Quando o grafo para num `interrupt`, o resultado traz `__interrupt__` com um `PausaHumana`
(ver data-model). A retomada é:

`grafo.invoke(Command(resume=RespostaHumana), config={"configurable": {"thread_id": session_id}})`

Regras conferidas por teste:

- gravação: `aprovar` grava se o auditor der PASS; `editar` volta ao auditor com o texto novo; `rejeitar`
  não grava.
- escalada: `pista` volta ao Supervisor uma única vez; `encerrar` gera análise `inconclusiva`; `confirmar`
  só existe para `nao_verificavel` e gera análise `provavel`.

## Nós e arestas

```text
START → mascara → vazia? → moderacao → nlu → router
router → resposta_fixa → END
router → investigar: enriquecer → despachar ⇄ executar (→ memoria após 1º achado da Observabilidade)
         executar → [fato_novo e rodada < 8] despachar | [senão] completar_votos → consenso
         consenso → testador_a2a
         testador_a2a → [aprovado] sintetizar | [reprovado, < 2] despachar
                      | [2ª reprovação, nao_verificavel, rodada ≥ 8] pausa_escalada
         pausa_escalada → [pista] despachar | [encerrar/confirmar] sintetizar
         sintetizar → revisar → [aprovada ou 2ª tentativa] END | [reprovada, 1ª] sintetizar
router → registrar: pausa_gravacao → auditor_fidelidade → [PASS] registrador | [FAIL] END
router → postmortem: redator → END
```
