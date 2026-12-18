"""Pacote da Etapa 2: sistema multiagente."""

from agent.multiagent.adapters.langgraph.agent_tool import AgentTool, AgentToolInput
from agent.multiagent.adapters.langgraph.graph import MultiagentState
from agent.multiagent.adapters.langgraph.history import (
    build_manage_history_node,
    count_approximate_tokens,
    prepare_history,
)
from agent.multiagent.adapters.langgraph.specialists import (
    build_code_graph,
    build_data_graph,
    build_observability_graph,
    build_specialists_agent_tools,
    build_tools_by_domain,
)
from agent.multiagent.contracts import (
    FAILURE_MODES,
    ROLE_REGISTRY,
    SPECIALISTS,
    CheckResult,
    ChecksPlan,
    DataPlan,
    FactEvidence,
    FailureMode,
    FalsifiableCheck,
    FidelityAuditorVerdict,
    Finding,
    MessageEnvelope,
    ReflectionCritique,
    ReplanDecision,
    ReviewedVote,
    SpecialistName,
    Task,
    TesterResult,
)
from agent.multiagent.domain.consensus import DOMAIN_AUTHORITY, authority_weight
from agent.multiagent.infra.topology import (
    TopologyGraph,
    build_topology_graph,
)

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
