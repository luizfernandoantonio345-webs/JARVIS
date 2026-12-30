"""
Multi-Agent System — Phases 4.5 / 5 / 6
"""

try:
    from agents.dev_agent import DevAgent
    from agents.architect_agent import ArchitectAgent
    from agents.security_agent import SecurityAgent
    from agents.debugger_agent import DebuggerAgent
    from agents.planner_agent import PlannerAgent
    from agents.reviewer_agent import ReviewerAgent
    from agents.executor_agent import ExecutorAgent
    from agents.system_agent import SystemAgent
    __all__ = [
        "DevAgent", "ArchitectAgent", "SecurityAgent", "DebuggerAgent",
        "PlannerAgent", "ReviewerAgent", "ExecutorAgent", "SystemAgent",
    ]
except ImportError:
    __all__ = []
