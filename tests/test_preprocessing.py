from agent.preprocessing import preprocess

TRACE = "\n".join(
    ['java.lang.NullPointerException: Cannot invoke "Cupom.getDesconto()" because "cupom" is null']
    + [
        "\tat java.base/java.util.HashMap.get(HashMap.java:100)",
        "\tat sun.reflect.NativeMethodAccessorImpl.invoke0(Native Method)",
    ]
    * 30
    + ["\tat org.springframework.web.servlet.FrameworkServlet.service(FrameworkServlet.java:1)"]
    * 30
    + [
        "\tat br.loja.pagamentos.PagamentoService.confirmar(PagamentoService.java:88)",
        "\tat br.loja.pagamentos.PagamentoController.post(PagamentoController.java:41)",
        "Caused by: java.sql.SQLException: conexao perdida",
        "\tat java.base/java.net.Socket.read(Socket.java:5)",
    ]
)


def test_removes_library_frames_and_keeps_essential():
    error = preprocess(TRACE)
    clean_text = error.clean_text
    assert "java.lang.NullPointerException" in clean_text
    assert "PagamentoService.confirmar(PagamentoService.java:88)" in clean_text
    assert "PagamentoController.post" not in clean_text  # só o primeiro frame da aplicação
    assert "Caused by: java.sql.SQLException" in clean_text
    assert (
        "HashMap" not in clean_text
        and "springframework" not in clean_text
        and "NativeMethod" not in clean_text
    )


def test_truncates_at_4000_characters():
    error = preprocess("erro " + "x" * 10_000)
    assert len(error.clean_text) == 4000


def test_fingerprint():
    error = preprocess("NullPointerException em PagamentoService.java:88 no pagamentos-api")
    assert error.printout.exception_value == "NullPointerException"
    assert error.printout.service == "pagamentos-api"


def test_trace_fingerprint():
    printout = preprocess(TRACE).printout
    assert printout.exception_value == "NullPointerException"
    assert "PagamentoService.java:88" in printout.first_frame


def test_parameter_service_has_priority():
    assert preprocess("auth-api caiu", service="pedidos-api").printout.service == "pedidos-api"


def test_service_detected_in_text():
    for service in ("pedidos-api", "pagamentos-api", "estoque-worker", "auth-api"):
        assert preprocess(f"problema no {service} agora").printout.service == service


def test_text_without_error_keeps_fields_empty():
    printout = preprocess("clientes não conseguem pagar").printout
    assert (
        printout.exception_value is None
        and printout.first_frame is None
        and printout.service is None
    )


def test_python_traceback_without_site_packages():
    clean_text = (
        "Traceback (most recent call last):\n"
        '  File "/usr/lib/site-packages/x.py", line 1, in f\n    lib()\n'
        '  File "/app/worker/config.py", line 12, in <module>\n    QUEUE = os.environ["Q"]\n'
        "KeyError: 'Q'"
    )
    error = preprocess(clean_text)
    assert "site-packages" not in error.clean_text and "lib()" not in error.clean_text
    assert error.printout.exception_value == "KeyError"
    assert "/app/worker/config.py" in error.printout.first_frame
