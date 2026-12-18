"""Os prompts de sistema ficam em inglês e terminam pedindo resposta em português."""

from agent.prompts import (
    SYSTEM_EVALUATION,
    SYSTEM_INVESTIGATION,
    SYSTEM_NLU,
    SYSTEM_RESOLUTION,
    fixed_responses,
)
from agent.react_agent import JSON_REQUEST, SYSTEM_AGENT, SYSTEM_RECORD

CLOSING = "Always answer in Brazilian Portuguese."


def test_each_system_prompt_ends_asking_for_portuguese():
    texts = [SYSTEM_NLU, SYSTEM_INVESTIGATION, SYSTEM_AGENT.rstrip()]
    texts += [JSON_REQUEST]
    texts += [SYSTEM_RESOLUTION, SYSTEM_EVALUATION, SYSTEM_RECORD.rstrip()]
    for text in texts:
        assert text.rstrip().endswith(CLOSING)


def test_fixed_responses_stay_in_portuguese():
    for key, model_name in fixed_responses.items():
        text = model_name.format()
        assert CLOSING not in text, key
        assert any(letter in text for letter in "ãçõéáíêó") or "Olá" in text or "só" in text


def test_nlu_treats_history_question_as_investigation():
    assert "compare_incident, never out_of_scope" in SYSTEM_NLU


def test_nlu_postmortem_and_generate_report_not_action_request():
    assert 'post-mortem desse incidente" -> generate_report' in SYSTEM_NLU
