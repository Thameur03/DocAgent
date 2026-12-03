"""Regression checks for ownership boundaries and legacy imports."""

from app.agents import deterministic, specialists, verification
from app.agents.copilot import correction, interaction, research, summary
from app.agents.guardian import analysis, coherence, semantic
from app.agents.guardian import deterministic as guardian_deterministic
from app.agents.guardian import verification as guardian_verification
from app.agents.shared import base, consolidated


def test_specialists_compatibility_exports():
    expected = {
        "SYSTEM": base.SYSTEM,
        "Specialist": base.Specialist,
        "AnalysisAgent": analysis.AnalysisAgent,
        "CoherenceAgent": coherence.CoherenceAgent,
        "VerificationAgent": semantic.VerificationAgent,
        "CorrectionAgent": correction.CorrectionAgent,
        "InteractionAgent": interaction.InteractionAgent,
        "InteractionRouter": interaction.InteractionRouter,
        "ResearchAgent": research.ResearchAgent,
        "SummaryAgent": summary.SummaryAgent,
        "ConsolidatedAgent": consolidated.ConsolidatedAgent,
    }
    for name, implementation in expected.items():
        assert getattr(specialists, name) is implementation


def test_guardian_compatibility_exports():
    assert deterministic.check_document is guardian_deterministic.check_document
    assert verification.EvidenceVerifier is guardian_verification.EvidenceVerifier
    assert verification.numbers is guardian_verification.numbers
