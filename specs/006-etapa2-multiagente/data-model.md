# Data Model: Etapa 2 — sistema multiagente

Os contratos ficam em `agente/multiagente/contratos.py` (já existem) e em `agente/schemas.py`
(reaproveitados, com os campos novos marcados). Aqui está o que cada um guarda e as regras que os testes
conferem.

## Camadas (pattern-first)

| Camada | Onde | Pode importar |
|---|---|---|
| Contratos | `agente/multiagente/contratos.py`, `agente/schemas.py` | só Pydantic e a biblioteca padrão |
| Núcleo de domínio | `agente/multiagente/dominio/` | contratos e a biblioteca padrão |
| Orquestração | nós em `agente/multiagente/*.py`, `grafo.py`; adaptadores do Testador | LangGraph ou ADK, contratos e domínio |

Funções do núcleo, cada uma com teste próprio:

| Função | Módulo | Regra |
|---|---|---|
| `peso_autoridade(especialista, hipotese)` | `dominio/consenso.py` | 1.0 no domínio, 0.5 fora, 0 sem hipótese |
| `calcular_placar(votos)` | `dominio/consenso.py` | `Σ peso × confiança` por hipótese, normalizado |
| `decidir_consenso(placar, rodada)` | `dominio/consenso.py` | vencedora se margem ≥ 0.15; debate se abaixo e rodada < 5; empate após 5 |
| `executar_checagens(plano, fonte)` | `dominio/testador.py` | roda cada checagem sobre os dados |
| `derivar_veredito(resultados)` | `dominio/testador.py` | alguma falhou: reprovado; todas passaram: aprovado; senão não verificável |
| `continuar_coleta(estado)` | `dominio/parada.py` | fato novo e rodada < 8 |
| `faltam_votos(executados)` | `dominio/parada.py` | especialistas que ainda não rodaram |
| `proximo_apos_testador(veredito, reprovacoes, rodada)` | `dominio/parada.py` | sintetizar, voltar ao Supervisor ou pausar |
| `auditar_fidelidade(proposta, confirmado, evidencias)` | `dominio/fidelidade.py` | PASS ou FAIL com a restrição violada |
| `status_da_causa(veredito, resposta_humana)` | `dominio/revisao.py` | afirmada, provável ou inconclusiva |

O `EstadoMultiagente` não é contrato: é o estado do grafo, fica em `grafo.py` e usa os redutores do
LangGraph.

## Contratos entre agentes

### Tarefa

Supervisor (ou nó em código) para especialista.

| Campo | Tipo | Regra |
|---|---|---|
| `worker` | `observabilidade` \| `dados` \| `codigo` | obrigatório |
| `objetivo` | texto | obrigatório |
| `servico`, `janela` | texto ou nada | |
| `hipoteses_atuais` | lista de texto | hipóteses das rodadas anteriores e a lacuna do Testador |
| `contexto_topologia`, `contexto_memoria` | texto ou nada | vindos do Enriquecimento e do nó de memória, marcados como contexto |

### Achado

Especialista para o estado do Supervisor.

| Campo | Tipo | Regra |
|---|---|---|
| `worker` | especialista | |
| `status` | `ok` \| `falha` | exceção no especialista vira `falha` com `erro` preenchido |
| `fatos` | lista de `EvidenciaFato` (`fato`, `fonte`, `horario`) | cada fato MUST ter fonte |
| `hipotese` | `ModoDeFalha` ou nada | |
| `confianca` | 0 a 1 | |
| `fato_novo` | sim/não | decide se a coleta continua |
| `sugere_proximo` | especialista ou nada | só sugestão |
| `linha_log_principal` | texto ou nada | só Observabilidade; usada na consulta à memória |
| `resumo`, `trajetoria` | texto, lista de `PassoTrajetoria` | trajetória alimenta Revisor e post-mortem |

### EnvelopeMensagem

`sender`, `recipient`, `task_id`, `status` (`pending`, `running`, `done`, `error`), `payload`, `timestamp`
em volta de cada `Tarefa` e `Achado`.

### ModoDeFalha e autoridade

Oito valores fechados. Domínio (peso 1.0; fora dele 0.5):

| Especialista | Modos |
|---|---|
| dados | `banco_lento`, `pool_conexoes` |
| codigo | `deploy_com_bug`, `configuracao` |
| observabilidade | `dependencia_externa`, `rate_limit`, `certificado`, `vazamento_memoria` |

## Consenso

### PlacarConsenso (novo, em `consenso.py`)

| Campo | Regra |
|---|---|
| `rodadas` | lista de rodadas; cada uma com os votos (`VotoRevisado`: especialista, hipótese, confiança, justificativa), o peso de cada voto e o placar `Σ peso × confiança` por hipótese |
| `margem` | diferença normalizada entre a primeira e a segunda hipótese |
| `vencedora` | hipótese, ou nada se empatou após 5 rodadas |
| `empatadas` | hipóteses que vão ao Testador quando não há vencedora |

Regras: uma hipótese só, sem debate; margem ≥ 0.15, vence a primeira; abaixo, debate, até 5 rodadas.

## Testador

- `PlanoChecagens`: hipótese e de 1 a 5 `ChecagemFalsificavel` (`log_contem`, `metrica_acima`,
  `deploy_antes_sintoma`, `diff_contem`, `banco_anomalo`, `nao_testavel`).
- `ResultadoChecagem`: `passou`, `falhou` ou `nao_testavel`, com a evidência.
- `ResultadoTestador`: `veredito` derivado em código das checagens: alguma `falhou`, `reprovado`; todas
  `passou`, `aprovado`; nenhuma falhou e alguma `nao_testavel`, `nao_verificavel`. Mais a `lacuna`.

## Pausa humana

### PausaHumana (novo, payload do `interrupt`)

| Campo | Regra |
|---|---|
| `motivo` | `gravar_causa`, `gravar_fato`, `testador_reprovou`, `nao_verificavel`, `teto_rodadas` |
| `proposta` | o que vai ser gravado (gravação) ou hipóteses, placar e lacunas (escalada) |
| `opcoes` | gravação: `aprovar`, `editar`, `rejeitar`; escalada: `confirmar` (só `nao_verificavel`), `pista`, `encerrar` |

### RespostaHumana (valor do `Command(resume=...)`)

`opcao` e, quando for o caso, `texto` (versão editada ou pista) e `quem` (quem aprovou). A pista só é
aceita uma vez por investigação.

## Escrita

- `VereditoAuditorFidelidade`: `PASS` ou `FAIL`, restrição violada e motivo.
- Episódio e fato gravados no `MemoriaLongoPrazo` levam `aprovado_por` e o veredito do auditor.

## Análise (em `agente/schemas.py`)

`AnaliseIncidente` existente, com campos novos:

| Campo novo | Regra |
|---|---|
| `status_causa` | `afirmada` (Testador aprovou), `provavel` (não verificável confirmado pelo humano) ou `inconclusiva` |
| `verificado`, `nao_verificado` | listas de checagens; obrigatórias quando `provavel` |
| `lacunas` | obrigatória quando `inconclusiva` |
| `revisada` | falso quando o Revisor reprovou duas vezes |

Regra: com `inconclusiva`, nenhuma hipótese aparece como causa.

`RespostaTurno` ganha `pausa: PausaHumana | None`, `consenso`, `veredito_testador` e `achados`, todos
opcionais.

## Estado do grafo do topo

`EstadoMultiagente` em `grafo.py`. Contadores e tetos usados pelas arestas (que só chamam as funções de
`dominio/parada.py`): `rodada` (até 8),
`reprovacoes_testador` (até 2), `pista_usada` (no máximo uma), `tentativas_sintese` (no máximo duas),
`especialistas_executados` (os três antes do consenso).

## Grafo de topologia

Entidades `Group`, `Component`, `Resource` e `ModoDeFalha`; relações `ownerOf`, `dependsOn`, `consumesApi`,
`hasPart`, `documentadoEm`. Montado sem LLM a cada início; nunca lê `incidentes` com `cenario IS NOT NULL`.
