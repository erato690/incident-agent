"""Os prompts de sistema ficam em inglês e terminam pedindo resposta em português."""

from agente.agente_react import PEDIDO_JSON, SISTEMA_AGENTE, SISTEMA_REGISTRO
from agente.prompts import (
    SISTEMA_AVALIACAO,
    SISTEMA_INVESTIGACAO,
    SISTEMA_NLU,
    SISTEMA_RESOLUCAO,
    respostas_fixas,
)

FECHO = "Always answer in Brazilian Portuguese."


def test_cada_prompt_de_sistema_termina_pedindo_portugues():
    textos = [SISTEMA_NLU, SISTEMA_INVESTIGACAO, SISTEMA_AGENTE.rstrip()]
    textos += [PEDIDO_JSON]
    textos += [SISTEMA_RESOLUCAO, SISTEMA_AVALIACAO, SISTEMA_REGISTRO.rstrip()]
    for texto in textos:
        assert texto.rstrip().endswith(FECHO)


def test_respostas_fixas_seguem_em_portugues():
    for chave, modelo in respostas_fixas.items():
        texto = modelo.format()
        assert FECHO not in texto, chave
        assert any(letra in texto for letra in "ãçõéáíêó") or "Olá" in texto or "só" in texto


def test_nlu_trata_pergunta_de_historico_como_investigacao():
    assert "comparar_incidente, never fora_do_escopo" in SISTEMA_NLU


def test_nlu_post_mortem_e_gerar_relatorio_nao_pedido_de_acao():
    assert 'post-mortem desse incidente" -> gerar_relatorio' in SISTEMA_NLU
