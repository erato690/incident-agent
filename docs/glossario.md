# Glossário de termos

O código usa identificadores em inglês; a documentação, o texto para o usuário e os dados ficam em
português. Esta tabela fixa a tradução de cada termo do domínio, para que o mesmo conceito tenha sempre o
mesmo nome no código.

| Português | Inglês no código |
|---|---|
| agente | agent |
| incidente | incident |
| serviço | service |
| cenário | scenario |
| sessão | session |
| turno | turn |
| mensagem | message |
| resposta | response (do agente), answer (texto final) |
| conversa | conversation |
| ferramenta | tool |
| nome da ferramenta | tool_name |
| observação | observation |
| trajetória | trajectory |
| passo | step |
| registro (dos turnos) | turn_log |
| registrar, gravar | record |
| registrador | recorder |
| memória de longo prazo | long_term_memory |
| episódio | episode |
| fato | fact |
| confirmado | confirmed |
| arquivado | archived |
| recuperação | retrieval |
| documento | document |
| índice | index |
| consulta | query |
| loja (fonte de dados) | shop |
| fonte | source |
| logs, métricas | logs, metrics |
| deploy | deploy |
| versão | version |
| diff, comparação | diff, comparison |
| banco | database |
| estatísticas | stats |
| máscara, mascarar | masking, mask |
| moderação | moderation |
| barreira | barrier |
| pré-processamento | preprocessing |
| intenção | intent |
| rota | route |
| roteador | router |
| resposta fixa | fixed_response |
| fora do escopo | out_of_scope |
| qualidade (travas) | quality |
| sanear | sanitize |
| análise | analysis |
| hipótese | hypothesis |
| evidência | evidence |
| causa | cause |
| confiança | confidence |
| ação sugerida | suggested_action |
| auditor, auditoria | auditor, audit |
| veredito | verdict |
| aprovado, reprovado | approved, rejected |
| não verificável | unverifiable |
| post-mortem | postmortem |
| avaliação | evaluation |
| bateria de mensagens | message_suite |
| rastreamento | tracing |
| especialista | specialist |
| supervisor | supervisor |
| tarefa | task |
| achado | finding |
| envelope de mensagem | message_envelope |
| remetente, destinatário | sender, recipient |
| contrato | contract |
| papel | role |
| topologia | topology |
| vizinhança | neighborhood |
| enriquecimento | enrichment |
| despachar | dispatch |
| executar | execute |
| rodada | round (em nomes compostos, como `rounds` e `max_rounds`), round_number (variável do estado) |
| fato novo | new_fact |
| consenso | consensus |
| placar | scoreboard |
| peso | weight |
| margem | margin |
| debate | debate |
| voto | vote |
| testador | tester |
| checagem | check |
| lacuna | gap |
| plano | plan |
| replanejamento | replan |
| sintetizador, síntese | synthesizer, synthesis |
| revisor, revisão | reviewer, review |
| pausa humana | human_pause |
| pista | hint |
| encerrar | close |
| inconclusiva, provável, afirmada | inconclusive, probable, asserted |
| fidelidade | fidelity |
| parada | stopping |
| domínio | domain |
| grafo | graph |
| estado | state |
| histórico | history |
| janela | window |
| montar | build |
| construir | build |
| formatação | formatting |
| modo de falha | failure_mode |
| rótulo de exibição | label |
| evento (do streaming) | event |
| etapa (evento de progresso) | stage |
| delegação | delegation |
| coleta | collection |
| autoridade | authority |
| votos, vencedora, empatadas | votes, winner, tied |
| reprovação | rejection |
| teto | limit |
| motivo (da pausa) | reason |
| proposta | proposal |
| opção (da pausa) | option |
| aprovar, editar, rejeitar | approve, edit, reject |
| confirmar | confirm |
| texto (da resposta humana) | text |
| quem aprovou | who (resposta humana), approved_by (gravação) |
| verificado, não verificado | verified, unverified |
| revisada, não revisada | reviewed, unreviewed |
| checagem passou, falhou, não testável | passed, failed, untestable |
| apoia, refuta, neutra | supports, refutes, neutral |
| status da causa | cause_status |
| contexto | context |
| horário | time_of_day |
| linha de log principal | main_log_line |
| memória compartilhada | shared_memory |
| entrada (barreiras e router) | entry |
| escrita (gravação protegida) | writing |
| execução | execution |
| produção (modo) | production |
| modo | mode |
| provedor | provider |
| implementação | implementation |
| servidor, cliente | server, client |
| documentação (fonte do fato) | documentation |

Os valores de modo de falha (`pool_conexoes`, `banco_lento` e os outros seis) são dados: vêm da coluna
`categoria` do banco e continuam em português. O mesmo vale para as tabelas e colunas do banco, as chaves
dos JSON de cenário, as severidades, os nomes das variáveis de ambiente (`LLM_PROVEDOR`, `LOJA_URL`,
`CENARIO`) e os caminhos da API HTTP (`/api/sessoes`).

Os rótulos em português dos valores internos (por exemplo `low` mostrado como `baixo`) ficam em
`agent/labels.py`, só para exibição.
