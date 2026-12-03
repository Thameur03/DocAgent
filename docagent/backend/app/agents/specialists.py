"""Compatibility imports; edit the owning agent modules instead of this file."""

from app.agents.copilot.correction import CorrectionAgent
from app.agents.copilot.interaction import InteractionAgent, InteractionRouter
from app.agents.copilot.research import ResearchAgent
from app.agents.copilot.summary import SummaryAgent
from app.agents.guardian.analysis import AnalysisAgent
from app.agents.guardian.coherence import CoherenceAgent
from app.agents.guardian.semantic import VerificationAgent
from app.agents.shared.base import SYSTEM, Specialist
from app.agents.shared.consolidated import ConsolidatedAgent

__all__ = [
    "AnalysisAgent",
    "CoherenceAgent",
    "ConsolidatedAgent",
    "CorrectionAgent",
    "InteractionAgent",
    "InteractionRouter",
    "ResearchAgent",
    "SYSTEM",
    "Specialist",
    "SummaryAgent",
    "VerificationAgent",
]
