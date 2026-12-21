"""Compara o especialista de Observabilidade com e sem Reflexion nos 8 cenários (T062, FR-035).

Uso:
    .venv/bin/python scripts/compare_reflexion.py                # falso: sem modelo, sem rede
    .venv/bin/python scripts/compare_reflexion.py --scenarios pool_esgotado,rate_limit
    .venv/bin/python scripts/compare_reflexion.py --real         # modelo real (16 execuções)

Roda só a Observabilidade (`build_observability_graph`, `use_reflexion` verdadeiro e falso) em cada
cenário gravado, com a `Task` que a investigação montaria (serviço do cenário, mensagem do dataset
no objetivo; topologia e wiki vazias). Por cenário e variante grava a causa correta, os passos, os
tokens e a latência em `saida/avaliacao/reflexion.json`, e imprime a tabela de comparação.

A causa é correta quando a hipótese do `Finding` é o modo de falha esperado do cenário
(`SCENARIO_MODES`). O gabarito só serve para julgar depois: nunca entra num prompt (research R4).

Padrão (falso): modelo roteirizado e determinístico. Os números mostram o formato e provam que a
contagem funciona; não medem modelo nenhum. `--real` usa `choose_llm()` (o mesmo provedor do
sistema); o notebook pode passar o seu `llm` em `main(argv, llm=...)`.
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from langchain_core.callbacks import BaseCallbackHandler  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from pydantic import Field  # noqa: E402

from agent.evaluation_multiagent import (  # noqa: E402
    SCENARIO_MODES,
    multiagent_examples,
    select_examples,
)
from agent.multiagent.adapters.langgraph.specialists import (  # noqa: E402
    build_observability_graph,
    build_tools_by_domain,
)
from agent.multiagent.contracts import Task  # noqa: E402
from agent.settings import get_settings  # noqa: E402
from agent.shop import ShopSource  # noqa: E402

REPORT_PATH = ROOT / "saida" / "avaliacao" / "reflexion.json"
VARIANTS = {"with_reflexion": True, "without_reflexion": False}
FAKE_MODEL_NAME = "fake-scripted"

# --- modelo falso ----------------------------------------------------------------------------
# Roteiro: dois cenários começam com a hipótese errada (a primeira passada do achado). A crítica
# do Reflexion rejeita essa passada e a segunda acerta; sem Reflexion o erro fica. É só roteiro:
# mostra a mecânica, não é resultado.
FIRST_PASS_WRONG: dict[str, str] = {
    "banco_lento_com_deploy": "deploy_com_bug",
    "rate_limit": "dependencia_externa",
}


def _estimate_tokens(text: str) -> int:
    return len(text) // 4 + 1


def _text_of(messages: Sequence[BaseMessage]) -> str:
    return "\n".join(str(m.content) for m in messages)


class ScriptedObservabilityModel(BaseChatModel):
    """Modelo falso do especialista: ReAct em duas ferramentas, achado e crítica roteirizados.

    `bind_tools` e `with_structured_output` funcionam como nos modelos reais, então os callbacks
    e o `usage_metadata` passam pelo mesmo caminho. `seen` guarda os prompts recebidos.
    """

    scenario: str
    service: str
    forced: str | None = None
    seen: list[str] = Field(default_factory=list)
    counters: dict[str, int] = Field(default_factory=dict)

    @property
    def _llm_type(self) -> str:
        return "scripted-observability"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedObservabilityModel":  # noqa: ARG002
        schemas = [t for t in tools if isinstance(t, type)]
        return self.model_copy(update={"forced": schemas[0].__name__ if schemas else None})

    def _next(self, key: str) -> int:
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key] - 1

    def _reply(self, messages: list[BaseMessage]) -> AIMessage:
        if self.forced == "Finding":
            return self._finding_call(self._next("finding"))
        if self.forced == "ReflectionCritique":
            return self._critique_call(self._next("critique"))
        done = sum(isinstance(m, ToolMessage) for m in messages)
        if done == 0:
            return self._tool_call("search_logs", {"service": self.service, "level_name": "ERROR"})
        if done == 1:
            return self._tool_call("search_metrics", {"service": self.service})
        return AIMessage(content="Logs e métricas coletados; evidências suficientes.")

    @staticmethod
    def _tool_call(name: str, args: dict) -> AIMessage:
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c-{name}"}])

    def _finding_call(self, index: int) -> AIMessage:
        mode = SCENARIO_MODES[self.scenario]
        if index == 0 and self.scenario in FIRST_PASS_WRONG:
            mode = FIRST_PASS_WRONG[self.scenario]
        args = {
            "worker": "observability",
            "hypothesis": mode,
            "confidence": 0.6,
            "summary": "Evidência dos logs e métricas apontam este modo de falha.",
            "facts": [{"fact": "erro repetido nos logs", "source": "search_logs"}],
        }
        return AIMessage(content="", tool_calls=[{"name": "Finding", "args": args, "id": "f"}])

    def _critique_call(self, index: int) -> AIMessage:
        reject = index == 0 and self.scenario in FIRST_PASS_WRONG
        args = {
            "clarity_and_depth_score": 2 if reject else 5,
            "missing_elements": ["causa distinta do sintoma"] if reject else [],
            "actionable_feedback": "Separe o sintoma da causa." if reject else "",
            "is_approved": not reject,
        }
        call = {"name": "ReflectionCritique", "args": args, "id": "r"}
        return AIMessage(content="", tool_calls=[call])

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN003, ARG002
        self.seen.append(_text_of(messages))
        reply = self._reply(messages)
        output = reply.content + json.dumps([c["args"] for c in reply.tool_calls])
        reply.usage_metadata = {
            "input_tokens": _estimate_tokens(self.seen[-1]),
            "output_tokens": _estimate_tokens(output),
            "total_tokens": _estimate_tokens(self.seen[-1]) + _estimate_tokens(output),
        }
        return ChatResult(generations=[ChatGeneration(message=reply)])


# --- contagem --------------------------------------------------------------------------------


class UsageCounter(BaseCallbackHandler):
    """Soma o `usage_metadata` das AIMessages de toda chamada ao modelo (ReAct, achado, crítica)."""

    def __init__(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:  # noqa: ARG002
        for generations in response.generations:
            for generation in generations:
                usage = getattr(getattr(generation, "message", None), "usage_metadata", None) or {}
                self.input_tokens += usage.get("input_tokens", 0)
                self.output_tokens += usage.get("output_tokens", 0)


def count_steps(state: dict, use_reflexion: bool) -> dict[str, int]:
    """Passos do subgrafo: chamadas de ferramenta, passos ReAct e críticas do Reflexion.

    `steps` é a soma dos três. Sem Reflexion não há crítica, então `reflexion_iterations` é 0.
    """
    tool_calls = sum(isinstance(m, ToolMessage) for m in state.get("messages") or [])
    react_steps = int(state.get("react_steps", 0))
    reflexions = int(state.get("iteration", 0)) if use_reflexion else 0
    return {
        "tool_calls": tool_calls,
        "react_steps": react_steps,
        "reflexion_iterations": reflexions,
        "steps": tool_calls + react_steps + reflexions,
    }


# --- uma execução ----------------------------------------------------------------------------


def build_task(example: dict, service: str) -> Task:
    """`Task` como a investigação monta: serviço, janela nula (do roteador) e contexto vazio."""
    goal = (
        f"Investigue logs e métricas de {service} e identifique o modo de falha do incidente: "
        f"{example['inputs']['message']}"
    )
    return Task(worker="observability", goal=goal, service=service)


def _service_of(scenario: str) -> str:
    return ShopSource.recorded(scenario)._data["cenario"]["servico"]


def run_variant(llm: Any, example: dict, use_reflexion: bool) -> dict[str, Any]:
    """Roda a Observabilidade num cenário e devolve a linha de resultado."""
    scenario = example["inputs"]["scenario"]
    source = ShopSource.recorded(scenario)
    tools = build_tools_by_domain(source)["observability"]
    spec = get_settings().specialists
    graph = build_observability_graph(
        llm,
        tools,
        use_reflexion=use_reflexion,
        max_iterations=spec.observability_max_iterations,
        max_react_steps=spec.observability_max_react_steps,
    )
    task = build_task(example, _service_of(scenario))
    usage = UsageCounter()
    row: dict[str, Any] = {
        "scenario": scenario,
        "variant": "with_reflexion" if use_reflexion else "without_reflexion",
        "expected_mode": SCENARIO_MODES[scenario],
        "error": None,
    }
    started = time.perf_counter()
    try:
        state = graph.invoke(
            {
                "task": task.model_dump(mode="json"),
                "max_iterations": spec.observability_max_iterations,
            },
            {"callbacks": [usage]},
        )
    except Exception as error:  # noqa: BLE001 - uma falha do modelo não derruba a comparação
        state, row["error"] = {}, f"{type(error).__name__}: {error}"
    row["latency_s"] = round(time.perf_counter() - started, 3)
    finding = state.get("finding") or {}
    row["hypothesis"] = finding.get("hypothesis")
    row["confidence"] = finding.get("confidence")
    row["correct"] = row["hypothesis"] == row["expected_mode"]
    row.update(count_steps(state, use_reflexion))
    row.update(_token_fields(usage))
    return row


def _token_fields(usage: UsageCounter) -> dict[str, int]:
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "tokens": usage.input_tokens + usage.output_tokens,
    }


# --- relatório -------------------------------------------------------------------------------


def summarize(runs: list[dict]) -> dict[str, dict[str, float | int]]:
    """Por variante: acurácia, média de passos, de tokens e de latência."""
    summary: dict[str, dict[str, float | int]] = {}
    for variant in VARIANTS:
        rows = [r for r in runs if r["variant"] == variant]
        if not rows:
            continue
        n = len(rows)
        summary[variant] = {
            "runs": n,
            "accuracy": round(sum(r["correct"] for r in rows) / n, 3),
            "mean_steps": round(sum(r["steps"] for r in rows) / n, 2),
            "mean_tokens": round(sum(r["tokens"] for r in rows) / n, 1),
            "mean_latency_s": round(sum(r["latency_s"] for r in rows) / n, 3),
        }
    return summary


def build_report(runs: list[dict], mode: str, model: str, scenarios: list[str]) -> dict[str, Any]:
    meta = {
        "model": model,
        "mode": mode,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "scenarios": scenarios,
        "variants": list(VARIANTS),
    }
    return {"meta": meta, "summary": summarize(runs), "runs": runs}


def render_table(report: dict) -> str:
    """Tabela de texto: resumo por variante e uma linha por cenário e variante."""
    meta = report["meta"]
    lines = [f"modo: {meta['mode']} | modelo: {meta['model']} | {meta['timestamp']}", ""]
    lines.append(f"{'variante':18} {'acerto':>7} {'passos':>7} {'tokens':>9} {'latência(s)':>12}")
    for variant, s in report["summary"].items():
        lines.append(
            f"{variant:18} {s['accuracy']:>7.0%} {s['mean_steps']:>7} "
            f"{s['mean_tokens']:>9} {s['mean_latency_s']:>12}"
        )
    lines += [
        "",
        f"{'cenário':24} {'variante':18} {'certa':>5} {'passos':>6} {'tokens':>7} {'lat(s)':>7}",
    ]
    for r in report["runs"]:
        lines.append(
            f"{r['scenario']:24} {r['variant']:18} {'sim' if r['correct'] else 'não':>5} "
            f"{r['steps']:>6} {r['tokens']:>7} {r['latency_s']:>7}"
        )
    return "\n".join(lines)


def load_report(path: Path | str = REPORT_PATH) -> dict:
    """Lê o JSON gravado (para o notebook)."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def show_report(path: Path | str = REPORT_PATH) -> str:
    """Tabela do JSON gravado, pronta para `print` no notebook."""
    return render_table(load_report(path))


# --- linha de comando ------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--real", action="store_true", help="usa o modelo real (padrão: falso)")
    parser.add_argument("--scenarios", help="cenários separados por vírgula")
    parser.add_argument("--output", type=Path, default=REPORT_PATH, help="arquivo JSON de saída")
    return parser.parse_args(argv)


def _investigation_examples(scenarios: list[str] | None) -> list[dict]:
    examples = select_examples(multiagent_examples(), scenarios)
    return [e for e in examples if e["outputs"]["kind"] == "investigation"]


def _model_name(llm: Any) -> str:
    return str(
        getattr(llm, "model_name", None) or getattr(llm, "model", None) or type(llm).__name__
    )


def fake_model_for(scenario: str) -> ScriptedObservabilityModel:
    return ScriptedObservabilityModel(scenario=scenario, service=_service_of(scenario))


def run_all(examples: list[dict], real_llm: Any = None) -> list[dict]:
    """Cada cenário nas duas variantes. Sem `real_llm`, um modelo falso novo por execução."""
    runs = []
    for example in examples:
        scenario = example["inputs"]["scenario"]
        for use_reflexion in VARIANTS.values():
            llm = real_llm if real_llm is not None else fake_model_for(scenario)
            runs.append(run_variant(llm, example, use_reflexion))
    return runs


def _resolve_real_llm(llm: Any) -> Any:
    if llm is not None:
        return llm
    from agent.config import choose_llm

    return choose_llm()


def main(argv: Sequence[str] | None = None, llm: Any = None) -> int:
    """`llm` opcional: o notebook passa o seu; com `--real` e sem `llm`, `choose_llm()` roda."""
    args = parse_args(argv)
    os.environ.setdefault("LANGSMITH_TRACING", "false")
    scenarios = [s.strip() for s in args.scenarios.split(",")] if args.scenarios else None
    examples = _investigation_examples(scenarios)
    if not examples:
        print("Nenhum cenário para o filtro dado.")
        return 2
    real_llm = None
    if args.real:
        print(f"Estimativa: {len(examples) * len(VARIANTS)} execuções do especialista.")
        try:
            real_llm = _resolve_real_llm(llm)
        except (RuntimeError, ValueError) as error:
            print(f"Modelo real indisponível: {error}")
            return 2
    runs = run_all(examples, real_llm)
    model = _model_name(real_llm) if real_llm is not None else FAKE_MODEL_NAME
    names = [e["inputs"]["scenario"] for e in examples]
    report = build_report(runs, "real" if args.real else "falso", model, names)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(render_table(report))
    print(f"\nRelatório: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
