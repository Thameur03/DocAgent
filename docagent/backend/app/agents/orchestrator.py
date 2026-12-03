import asyncio
import time
from contextlib import asynccontextmanager

from starlette.concurrency import run_in_threadpool

from app.agents.copilot.correction import CorrectionAgent
from app.agents.copilot.interaction import InteractionAgent
from app.agents.copilot.research import ResearchAgent
from app.agents.copilot.summary import SummaryAgent
from app.agents.guardian.analysis import AnalysisAgent
from app.agents.guardian.coherence import CoherenceAgent
from app.agents.guardian.deterministic import check_document
from app.agents.guardian.semantic import VerificationAgent
from app.agents.guardian.verification import EvidenceVerifier
from app.agents.shared.consolidated import ConsolidatedAgent
from app.core.database import uid
from app.core.errors import AppError, ProviderError
from app.models.schemas import AgentRun, AIOutput, Analysis, Finding, Suggestion


class Orchestrator:
    def __init__(self, provider, database, settings):
        self.provider, self.database, self.settings = provider, database, settings
        self.active = 0

    @asynccontextmanager
    async def capacity(self):
        # Single ASGI worker: bounded admission, no unbounded request backlog.
        if self.active >= self.settings.llm_max_parallel:
            raise AppError(429, "ai_busy", "Analysis capacity is busy; retry shortly")
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1

    async def execute(self, owner, document, mode="fast", task="analysis", request="", target=None):
        async with self.capacity():
            return await self._execute(owner, document, mode, task, request, target)

    async def _execute(self, owner, document, mode, task, request, target):
        if target and target not in {p.id for p in document.paragraphs}:
            raise AppError(404, "paragraph_not_found", "Target paragraph does not exist")
        await run_in_threadpool(self.database.check_ai_capacity, owner, document.id)
        runs, failures = [], []
        started = time.monotonic()
        query = request or " ".join(p.text for p in document.paragraphs)[:8000]
        refs = await run_in_threadpool(ResearchAgent(self.database).run, owner, document.id, query)
        runs.append(
            AgentRun(
                agent="research",
                status="completed",
                duration_ms=int((time.monotonic() - started) * 1000),
                details=f"Retrieved {len(refs)} local reference passages",
            )
        )
        payload = {
            "document": document.model_dump(),
            "reference_passages": refs,
            "request": request,
            "target_paragraph_id": target,
        }
        verifier = EvidenceVerifier(document, refs)

        async def invoke(agent, data=payload):
            start = time.monotonic()
            try:
                generation = await agent.run(data)
                runs.append(
                    AgentRun(
                        agent=agent.name,
                        status="completed",
                        duration_ms=int((time.monotonic() - start) * 1000),
                        usage=generation.usage,
                    )
                )
                return generation.data
            except ProviderError as exc:
                failures.append(exc)
                runs.append(
                    AgentRun(
                        agent=agent.name,
                        status="failed",
                        duration_ms=int((time.monotonic() - start) * 1000),
                        error_code=exc.code,
                        details=exc.message,
                    )
                )
                return None

        output = AIOutput()
        if task == "analysis" and mode == "advanced":
            analyzed = await invoke(AnalysisAgent(self.provider))
            if analyzed is not None:
                checked, rejected = verifier.filter(analyzed)
                if rejected:
                    runs.append(
                        AgentRun(
                            agent="fact_validation",
                            status="partial",
                            duration_ms=0,
                            details=", ".join(sorted(set(rejected))),
                        )
                    )
                payload["extracted_facts"] = [f.model_dump() for f in checked.facts]
                output.facts = checked.facts
                correction, coherence = await asyncio.gather(
                    invoke(CorrectionAgent(self.provider)), invoke(CoherenceAgent(self.provider))
                )
                if correction is not None:
                    output.suggestions = correction.suggestions
                if coherence is not None:
                    output.findings = coherence.findings
                safe, early_rejected = verifier.filter(output, target)
                if early_rejected:
                    runs.append(
                        AgentRun(
                            agent="candidate_validation",
                            status="partial",
                            duration_ms=0,
                            details=", ".join(sorted(set(early_rejected))),
                        )
                    )
                output.suggestions = safe.suggestions
                if safe.suggestions:
                    semantic = await invoke(
                        VerificationAgent(self.provider),
                        {
                            **payload,
                            "candidate_suggestions": [s.model_dump() for s in safe.suggestions],
                        },
                    )
                    if semantic is None:
                        # Advanced verification failure must not release unverified edits.
                        output.suggestions = []
                    else:
                        rejected_indexes = set(semantic.rejected_suggestion_indexes)
                        if any(i < 0 or i >= len(safe.suggestions) for i in rejected_indexes):
                            output.suggestions = []
                            runs.append(
                                AgentRun(
                                    agent="verification_indices",
                                    status="failed",
                                    duration_ms=0,
                                    error_code="invalid_provider_response",
                                )
                            )
                        else:
                            output.suggestions = [
                                s
                                for i, s in enumerate(safe.suggestions)
                                if i not in rejected_indexes
                            ]
                            if rejected_indexes:
                                runs.append(
                                    AgentRun(
                                        agent="semantic_filter",
                                        status="partial",
                                        duration_ms=0,
                                        details=f"Rejected {len(rejected_indexes)} unsafe edits",
                                    )
                                )
                summarized = await invoke(
                    SummaryAgent(self.provider),
                    {**payload, "findings": [f.model_dump() for f in safe.findings]},
                )
                if summarized is not None:
                    output.summary = summarized.summary
        else:
            agent_type = {
                "analysis": ConsolidatedAgent,
                "rewrite": CorrectionAgent,
                "summary": SummaryAgent,
                "interaction": InteractionAgent,
            }[task]
            generated = await invoke(agent_type(self.provider))
            if generated is not None:
                output = generated

        # Keep specialized endpoints within their scope even if the provider emits
        # other schema fields. Summarization cannot propose unsolicited edits.
        if task == "summary":
            output.suggestions = []
            output.findings = []
        elif task == "rewrite":
            output.findings = []

        started = time.monotonic()
        if task == "analysis":
            deterministic = check_document(document)
            output.findings = deterministic + output.findings
            runs.append(
                AgentRun(
                    agent="deterministic_checks",
                    status="completed",
                    duration_ms=int((time.monotonic() - started) * 1000),
                    details=f"Found {len(deterministic)} issues using Python rules",
                )
            )
        output, rejected = verifier.filter(output, target)
        runs.append(
            AgentRun(
                agent="evidence_verification",
                status="partial" if rejected else "completed",
                duration_ms=0,
                details=", ".join(sorted(set(rejected)))
                if rejected
                else "Exact source anchors and quotations validated",
            )
        )
        model_runs = [
            r
            for r in runs
            if r.agent
            in {
                "analysis",
                "consolidated_analysis",
                "correction",
                "coherence",
                "summary",
                "interaction",
            }
        ]
        any_success = any(r.status == "completed" for r in model_runs)
        if not any_success:
            status = "partial" if output.findings else "failed"
        else:
            status = "partial" if any(r.status != "completed" for r in runs) else "completed"
        result = Analysis(
            analysis_id=uid("analysis"),
            document_id=document.id,
            source_version=document.version,
            status=status,
            suggestions=[
                Suggestion(id=uid("s"), source_version=document.version, **s.model_dump())
                for s in output.suggestions
            ],
            findings=[Finding(id=uid("f"), **f.model_dump()) for f in output.findings],
            summary=output.summary,
            agent_runs=runs,
        )
        return result, output, failures
