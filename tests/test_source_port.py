"""Porta da fonte de dados: o `ShopSource` concreto satisfaz o contrato que o domínio usa."""

import inspect

import agent.multiagent as multiagent
from agent.multiagent.contracts import METRICS, LogSource, SourceError
from agent.shop import ShopError, ShopSource


def test_shop_error_is_the_source_error_of_the_contract() -> None:
    assert issubclass(ShopError, SourceError)


def test_shop_source_has_every_method_of_the_port_with_the_same_parameters() -> None:
    for name, member in inspect.getmembers(LogSource, inspect.isfunction):
        if name.startswith("_"):
            continue
        port = list(inspect.signature(member).parameters)
        concrete = list(inspect.signature(getattr(ShopSource, name)).parameters)
        assert concrete[: len(port)] == port, name


def test_recorded_source_answers_through_the_port() -> None:
    source: LogSource = ShopSource.recorded("pool_esgotado")
    assert isinstance(source.logs("pedidos-api"), dict)
    assert isinstance(source.metrics("pedidos-api"), list)
    assert set(METRICS)


def test_package_dir_lists_the_lazy_exports() -> None:
    assert set(multiagent.__all__) <= set(dir(multiagent))
