import asyncio
import time
from contextlib import asynccontextmanager

from starlette.concurrency import run_in_threadpool

from app.agents.copilot.correction import CorrectionAgent, NoteCorrectionAgent
from app.agents.copilot.interaction import InteractionAgent
from app.agents.copilot.research import ResearchAgent
from app.agents.copilot.summary import SummaryAgent
from app.agents.copilot.verified_questions import is_read_only_question, verified_question
from app.agents.guardian.analysis import AnalysisAgent
from app.agents.guardian.batch_review import BatchSemanticReviewer, ReviewBatch
from app.agents.guardian.coherence import CoherenceAgent
from app.agents.guardian.semantic import VerificationAgent
from app.agents.guardian.verification import EvidenceVerifier
from app.agents.shared.consolidated import ConsolidatedAgent
from app.core.database import uid
from app.core.errors import AppError, ProviderError
from app.models.schemas import AgentRun, AIOutput, Analysis, Finding, Suggestion, Summary
from app.services.llm import generation_budget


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

    async def execute(self, owner, document, mode="fast", task="analysis", request="", target=None, *, transient=False):
        async with self.capacity():
            return await self._execute(owner, document, mode, task, request, target, transient=transient)

    async def _execute(self, owner, document, mode, task, request, target, *, transient=False):
        total_budget = (
            self.settings.guardian_advanced_timeout_seconds
            if mode == "advanced"
            else self.settings.guardian_fast_timeout_seconds
        )
        deadline = time.monotonic() + total_budget
        strict = self.settings.guardian_semantic_review
        reserve = (
            min(self.settings.guardian_review_timeout_seconds, total_budget / 3) if strict else 0
        )
        if target and target not in {p.id for p in document.paragraphs}:
            raise AppError(404, "paragraph_not_found", "Target paragraph does not exist")
        if transient and (task != "rewrite" or not target):
            raise ValueError("Transient execution is limited to targeted rewrites")
        if not transient:
            await run_in_threadpool(self.database.check_ai_capacity, owner, document.id)
        # Direct source-only answers bypass both generation and semantic review:
        # the proof engine, not another model, establishes their arithmetic.
        if task == "interaction":
            local = verified_question(document, request, target)
            if local is not None:
                return Analysis(
                    analysis_id=uid("analysis"), document_id=document.id,
                    source_version=document.version, status="completed", suggestions=[],
                    findings=[], summary=Summary(), agent_runs=[AgentRun(
                        agent="verified_arithmetic", status="completed", duration_ms=0,
                        details="Source-only calculation or explicit abstention; no provider call",
                    )],
                ), local, []
        runs, failures = [], []
        started = time.monotonic()
        query = request or " ".join(p.text for p in document.paragraphs)[:8000]
        refs = [] if transient else await run_in_threadpool(ResearchAgent(self.database).run, owner, document.id, query)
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
            "strict_review": strict,
        }
        verifier = EvidenceVerifier(document, refs)
        if task == "interaction":
            payload["trusted_calculations"] = [f.model_dump() for f in verifier.calculations if f.category == "numerical"]

        async def invoke(agent, data=payload):
            start = time.monotonic()
            review = isinstance(agent, BatchSemanticReviewer)
            stage_deadline = min(
                deadline if review else deadline - reserve,
                start + self.settings.guardian_review_timeout_seconds if review else deadline,
            )
            with generation_budget(stage_deadline) as diagnostics:
                diagnostics["budget_ms"] = max(0, int((stage_deadline - start) * 1000))
                try:
                    # Quota/auth/config failures cannot improve within this analysis.
                    terminal = next(
                        (
                            f
                            for f in failures
                            if f.code
                            in {
                                "provider_quota",
                                "provider_auth",
                                "provider_not_configured",
                                "model_unavailable",
                                "provider_request_rejected",
                            }
                        ),
                        None,
                    )
                    if terminal:
                        diagnostics["skipped"] = 1
                        raise terminal
                    if start >= stage_deadline:
                        diagnostics["skipped"] = 1
                        raise TimeoutError
                    async with asyncio.timeout_at(stage_deadline):
                        generation = await agent.run(data)
                    runs.append(
                        AgentRun(
                            agent=agent.name,
                            status="completed",
                            duration_ms=int((time.monotonic() - start) * 1000),
                            usage=generation.usage,
                            details=", ".join(f"{k}={v}" for k, v in diagnostics.items()),
                        )
                    )
                    return generation.data
                except (ProviderError, TimeoutError) as error:
                    exc = (
                        error
                        if isinstance(error, ProviderError)
                        else ProviderError(
                            504, "orchestration_timeout", "Guardian stage deadline exhausted"
                        )
                    )
                    failures.append(exc)
                    runs.append(
                        AgentRun(
                            agent=agent.name,
                            status="failed",
                            duration_ms=int((time.monotonic() - start) * 1000),
                            error_code=exc.code,
                            details=exc.message
                            + "; "
                            + ", ".join(f"{k}={v}" for k, v in diagnostics.items()),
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
                safe, early_rejected = verifier.filter(output, target, semantic_candidates=strict)
                if early_rejected:
                    runs.append(
                        AgentRun(
                            agent="candidate_validation",
                            status="partial"
                            if any(not r.startswith("deferred_") for r in early_rejected)
                            else "completed",
                            duration_ms=0,
                            details=", ".join(sorted(set(early_rejected))),
                        )
                    )
                output.suggestions = safe.suggestions
                if safe.suggestions and not self.settings.guardian_semantic_review:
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
                    {
                        **payload,
                        "findings": [
                            f.model_dump()
                            for f in verifier.calculations
                            + [f for f in safe.findings if f not in verifier.calculations]
                        ],
                    },
                )
                if summarized is not None:
                    output.summary = summarized.summary
        else:
            agent_type = {
                "analysis": ConsolidatedAgent,
                "rewrite": NoteCorrectionAgent if transient else CorrectionAgent,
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
        elif task == "interaction" and is_read_only_question(request):
            output.suggestions = []
            output.findings = []

        started = time.monotonic()
        deterministic = []
        if task == "analysis":
            deterministic = verifier.calculations
            output.findings = deterministic + output.findings
            runs.append(
                AgentRun(
                    agent="deterministic_checks",
                    status="completed",
                    duration_ms=int((time.monotonic() - started) * 1000),
                    details=f"Found {len(deterministic)} issues using Python rules",
                )
            )
        output, rejected = verifier.filter(output, target, semantic_candidates=strict)
        runs.append(
            AgentRun(
                agent="evidence_verification",
                status="partial"
                if any(not r.startswith("deferred_") for r in rejected)
                else "completed",
                duration_ms=0,
                details=", ".join(sorted(set(rejected)))
                if rejected
                else "Exact source anchors and quotations validated",
            )
        )
        if self.settings.guardian_semantic_review:
            batch = ReviewBatch(output, deterministic)
            if batch.items:
                verdict = await invoke(
                    BatchSemanticReviewer(self.provider),
                    {
                        "document": document.model_dump(),
                        "reference_passages": refs,
                        "request": request,
                        "target_paragraph_id": target,
                        "review_items": batch.submitted,
                        "trusted_calculations": [f.model_dump() for f in verifier.calculations],
                    },
                )
                output, withheld = batch.apply(verdict)
                counts = {key: 0 for key in ("supported", "unsupported", "uncertain")}
                if verdict:
                    for item in verdict.verdicts:
                        counts[item.verdict] += 1
                runs.append(
                    AgentRun(
                        agent="guardian_review_verdicts",
                        status="partial" if withheld else "completed",
                        duration_ms=0,
                        details=", ".join(f"{k}={v}" for k, v in counts.items())
                        + f", unreviewed={len(batch.items) - sum(counts.values())}",
                    )
                )
                if withheld:
                    runs.append(
                        AgentRun(
                            agent="guardian_semantic_filter",
                            status="partial",
                            duration_ms=0,
                            details=f"Withheld {withheld} unsupported, uncertain or unreviewed items",
                        )
                    )
        # Mandatory final validation: only exact supported candidates can cross
        # lexical deferrals; structural and deterministic invariants always run again.
        approved = (
            frozenset(s.model_dump_json() for s in output.suggestions) if strict else frozenset()
        )
        reviewed_claims = (
            frozenset(
                [
                    output.summary.overview,
                    *output.summary.key_points,
                    *output.summary.unresolved_issues,
                ]
            )
            if strict
            else frozenset()
        )
        output, final_rejected = verifier.filter(
            output,
            target,
            approved_suggestions=approved,
            reviewed_claims=reviewed_claims,
            rebuild_summary=False,
        )
        runs.append(
            AgentRun(
                agent="guardian_final_validation",
                status="partial" if final_rejected else "completed",
                duration_ms=0,
                details=", ".join(sorted(set(final_rejected)))
                if final_rejected
                else "Final invariants validated",
            )
        )
        if (
            deterministic
            and not (
                output.summary.overview
                or output.summary.key_points
                or output.summary.unresolved_issues
            )
            and any(r.status != "completed" for r in runs)
        ):
            # Construct only from local rules. This is deliberately not an AI document summary.
            issues, citations = [], []
            for finding in deterministic:
                extra = [e for e in finding.evidence if e not in citations]
                if len(issues) >= 30 or len(citations) + len(extra) > 50:
                    break
                issues.append(f"{finding.title}: {finding.explanation}")
                citations.extend(e for e in extra if e not in citations)
            output.summary = Summary(
                overview="Local validation results (Python rules; not a document summary).",
                unresolved_issues=issues,
                citations=citations,
            )
            runs.append(
                AgentRun(
                    agent="deterministic_summary",
                    status="partial",
                    duration_ms=0,
                    details="Fallback contains only locally established findings; AI document summary unavailable",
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
