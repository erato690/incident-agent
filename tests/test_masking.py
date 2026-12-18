import pytest

from agent.masking import mask

SECRETS = [
    ("senha: hunter2abc", "hunter2abc"),
    ("password=Sup3rS3cret", "Sup3rS3cret"),
    ("token: abc123def456", "abc123def456"),
    ("api_key=zzTOPsecret99", "zzTOPsecret99"),
    ("Authorization: Bearer xyz.abc-123", "xyz.abc-123"),
    ("chave sk-abcdefghijklmnopqrstuvwx", "sk-abcdefghijklmnopqrstuvwx"),
    ("gh ghp_abcdefghijklmnopqrstuvwxyz0123456789", "ghp_abcdefghijklmnopqrstuvwxyz0123456789"),
    ("aws AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
    ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.abcDEF123_-", "eyJhbGciOiJIUzI1NiJ9"),
]


@pytest.mark.parametrize("input_data, value", SECRETS)
def test_secrets_become_marker(input_data, value):
    output_value = mask(input_data)
    assert value not in output_value
    assert "[SEGREDO]" in output_value


def test_email():
    output_value = mask("fale com ana.souza@loja.com.br agora")
    assert "ana.souza" not in output_value and "[EMAIL]" in output_value


@pytest.mark.parametrize("cpf", ["123.456.789-09", "12345678909"])
def test_cpf(cpf):
    output_value = mask(f"cpf {cpf} ok")
    assert cpf not in output_value and "[CPF]" in output_value


@pytest.mark.parametrize("card", ["4111111111111111", "4111 1111 1111 1111", "4111-1111-1111-1111"])
def test_card(card):
    output_value = mask(f"cartao {card} fim")
    assert "4111" not in output_value and "[CARTAO]" in output_value


@pytest.mark.parametrize(
    "text",
    [
        "container levou OOMKilled",
        "HikariPool-1 - Connection is not available",
        "at PagamentoService.java:88",
        "deploy v2.14.0 do pagamentos-api",
        "KeyError: 'ESTOQUE_QUEUE_URL'",
    ],
)
def test_technical_text_intact(text):
    assert mask(text) == text


def test_idempotent():
    text = "senha=abc12345 e ana@x.com cpf 123.456.789-09 cartao 4111 1111 1111 1111"
    assert mask(mask(text)) == mask(text)


def test_epoch_ms_does_not_become_card():
    assert mask("ts 1730419200000 no log") == "ts 1730419200000 no log"


def test_card_only_with_valid_luhn():
    assert "[CARTAO]" in mask("4111 1111 1111 1111")
    assert "[CARTAO]" not in mask("4111 1111 1111 1112")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("(config: senha=abc123). A status", "(config: senha=[SEGREDO]). A status"),
        ("token=xyz, depois", "token=[SEGREDO], depois"),
        ('password="s3cr3t" no env', 'password="[SEGREDO]" no env'),
        ("senha=abc123.", "senha=[SEGREDO]."),
        ("api_key: k-1.2.3 fim", "api_key: [SEGREDO] fim"),
    ],
)
def test_secret_value_stops_at_punctuation(text, expected):
    assert mask(text) == expected
