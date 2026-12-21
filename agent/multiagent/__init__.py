"""Pacote da Etapa 2: sistema multiagente.

Os nomes públicos carregam sob demanda (PEP 562): o kernel da raiz de `agent/` importa o domínio
(`agent.multiagent.domain.text`) sem puxar os adaptadores, o que fecharia um ciclo de imports.
"""

from importlib import import_module
from typing import Any

_EXPORTS = {
    "AgentTool": "agent.multiagent.adapters.langgraph.agent_tool",
    "AgentToolInput": "agent.multiagent.adapters.langgraph.agent_tool",
    "MultiagentState": "agent.multiagent.adapters.langgraph.graph",
    "build_manage_history_node": "agent.multiagent.adapters.langgraph.history",
    "count_approximate_tokens": "agent.multiagent.adapters.langgraph.history",
    "prepare_history": "agent.multiagent.adapters.langgraph.history",
    "build_code_graph": "agent.multiagent.adapters.langgraph.specialists",
    "build_data_graph": "agent.multiagent.adapters.langgraph.specialists",
    "build_observability_graph": "agent.multiagent.adapters.langgraph.specialists",
    "build_specialists_agent_tools": "agent.multiagent.adapters.langgraph.specialists",
    "build_tools_by_domain": "agent.multiagent.adapters.langgraph.specialists",
    "FAILURE_MODES": "agent.multiagent.contracts",
    "ROLE_REGISTRY": "agent.multiagent.contracts",
    "SPECIALISTS": "agent.multiagent.contracts",
    "CheckResult": "agent.multiagent.contracts",
    "ChecksPlan": "agent.multiagent.contracts",
    "DataPlan": "agent.multiagent.contracts",
    "FactEvidence": "agent.multiagent.contracts",
    "FailureMode": "agent.multiagent.contracts",
    "FalsifiableCheck": "agent.multiagent.contracts",
    "FidelityAuditorVerdict": "agent.multiagent.contracts",
    "Finding": "agent.multiagent.contracts",
    "MessageEnvelope": "agent.multiagent.contracts",
    "ReflectionCritique": "agent.multiagent.contracts",
    "ReplanDecision": "agent.multiagent.contracts",
    "ReviewedVote": "agent.multiagent.contracts",
    "SpecialistName": "agent.multiagent.contracts",
    "Task": "agent.multiagent.contracts",
    "TesterResult": "agent.multiagent.contracts",
    "DOMAIN_AUTHORITY": "agent.multiagent.domain.consensus",
    "authority_weight": "agent.multiagent.domain.consensus",
    "TopologyGraph": "agent.multiagent.infra.topology",
    "build_topology_graph": "agent.multiagent.infra.topology",
}

__all__ = [
    "DOMAIN_AUTHORITY",
    "SPECIALISTS",
    "FAILURE_MODES",
    "ROLE_REGISTRY",
    "Finding",
    "MessageEnvelope",
    "AgentTool",
    "FalsifiableCheck",
    "ReplanDecision",
    "AgentToolInput",
    "MultiagentState",
    "FactEvidence",
    "TopologyGraph",
    "FailureMode",
    "SpecialistName",
    "ChecksPlan",
    "DataPlan",
    "ReflectionCritique",
    "CheckResult",
    "TesterResult",
    "Task",
    "FidelityAuditorVerdict",
    "ReviewedVote",
    "build_topology_graph",
    "count_approximate_tokens",
    "build_specialists_agent_tools",
    "build_tools_by_domain",
    "build_code_graph",
    "build_data_graph",
    "build_observability_graph",
    "build_manage_history_node",
    "authority_weight",
    "prepare_history",
]


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(_EXPORTS[name]), name)


def __dir__() -> list[str]:
    return sorted([*globals(), *_EXPORTS])
