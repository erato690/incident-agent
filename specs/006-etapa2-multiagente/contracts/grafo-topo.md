# Contrato: grafo do topo

## Montagem

`build_graph(use_checkpointer: bool = True, mode: "dummy" | "production" = "dummy", llm=None, ...)` em
`agent/multiagent/adapters/langgraph/graph.py` devolve o grafo compilado.

- `use_checkpointer=True`: `SqliteSaver` no modo dummy, `PostgresSaver` no modo produção.
- `use_checkpointer=False`: sem checkpointer, para o `langgraph dev`, que traz o próprio.
- Dependências (LLM, fonte de dados, memória, cliente A2A) entram por argumento; os testes passam falsos.

## Entrada de um turno

`graph.invoke({"messages": [HumanMessage(text)]}, config={"configurable": {"thread_id": session_id}})`

## Saída

Estado final (`MultiagentState`). Os campos que a interface usa: `fixed_response`, `analysis`, `findings`,
`consensus`, `tester_verdict`, `audit_review`, `final_answer`, `trajectory`.

## Pausa e retomada

Quando o grafo para num `interrupt`, o resultado traz `__interrupt__` com um `HumanPause`
(ver data-model). A retomada é:

`graph.invoke(Command(resume=HumanResponse), config={"configurable": {"thread_id": session_id}})`

Regras conferidas por teste:

- gravação: `approve` grava se o auditor der PASS; `edit` volta ao auditor com o texto novo; `reject`
  não grava.
- escalada: `hint` volta ao Supervisor uma única vez; `close` gera análise `inconclusive`; `confirm`
  só existe para `unverifiable` e gera análise `probable`.
- texto livre da resposta (`edit`, `hint`): depois que o `interrupt` retoma, o nó da pausa passa o texto pela
  moderação e pelo guardrail de entrada, com o histórico; texto barrado repete a pausa com "Não posso usar
  esse texto.", e falha da checagem repete com "Não consegui checar o texto agora. Tente de novo.". As
  opções fechadas não chamam a checagem. Cada execução do nó pausa uma vez: resposta inválida, texto
  barrado ou checagem fora do ar gravam o aviso em `pause_note` e a aresta condicional volta ao próprio
  nó, que pergunta de novo; por isso cada resposta passa pela checagem uma só vez.

## Nós e arestas

```text
START → mask → empty? → injection? → moderation → history → input_guardrail
input_guardrail → [allow] router | [neutral_refusal, escalate ou falha] fixed_response
router → fixed_response → END
router → investigate: enrich → dispatch ⇄ execute (→ memory após 1º achado da Observabilidade)
         execute → [new_fact e round_number < 8] dispatch | [senão] complete_votes → consensus
         consensus → tester_a2a
         tester_a2a → [approved] synthesize | [rejected, < 2] dispatch
                    | [2ª reprovação, unverifiable, round_number ≥ 8] escalation_pause
         escalation_pause → [aviso pendente] escalation_pause | [hint] dispatch | [close/confirm] synthesize
         synthesize → review → [approved ou 2ª tentativa] respond | [rejected, 1ª] synthesize
         respond → output_guardrail → END
router → record: record_draft → record_pause ⟲ [aviso pendente] record_pause
                                   → [approve/edit] fidelity_auditor → [PASS] recorder → END
                                              | [reject] END
                 fidelity_auditor → [FAIL] END
router → postmortem: writer → END
```
