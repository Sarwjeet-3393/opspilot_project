"""Structured outputs for every model task. Fields are all required so the schemas work with strict JSON output."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(Strict):
    tool_call_id: str
    quote: str


class FactItem(Strict):
    key: Literal["service", "symptom", "time_window", "branch", "metric", "expected", "actual", "affected_users",
                 "problem", "current_cost", "success_metric", "requested_solution"]
    value: str


class Hypothesis(Strict):
    label: str
    statement: str
    probability: float


class CandidateQuestion(Strict):
    slot: str
    text: str
    options: list[str]
    splits: list[str]


class IntakeOut(Strict):
    facts: list[FactItem]
    request_kind: Literal["problem_report", "solution_request", "question", "other"]
    solution_bias: bool
    hypotheses: list[Hypothesis]
    candidate_questions: list[CandidateQuestion]


class ClassifyOut(Strict):
    label: Literal["bug", "new_feature", "enhancement", "config_or_ops", "compliance_restriction", "duplicate", "unclassified"]
    confidence: float
    rationale: str
    citations: list[Citation]
    alternative_label: Literal["bug", "new_feature", "enhancement", "config_or_ops", "compliance_restriction", "duplicate", "unclassified"]


class RcaHypothesis(Strict):
    statement: str
    confidence: float
    citations: list[Citation]


class RootCauseOut(Strict):
    summary: str
    expected_behavior: str
    actual_behavior: str
    hypotheses: list[RcaHypothesis]
    files: list[str]
    fix_kind: Literal["code", "config", "schema", "none"]


class Edit(Strict):
    path: str
    old: str
    new: str


class FixProposal(Strict):
    rationale: str
    repro_test_path: str
    repro_test_content: str
    edits: list[Edit]


class RevisedHypothesis(Strict):
    revised_hypothesis: str
    disproven_assumptions: list[str]
    recommended_next_step: str
    requires_protected_change: bool
    protected_paths: list[str]


class Alternative(Strict):
    name: str
    summary: str
    pros: list[str]
    cons: list[str]
    effort: str
    risks: list[str]


class Requirement(Strict):
    id: str
    text: str


class DecisionOut(Strict):
    subject: str
    attribute: str
    op: Literal["within", "equals", "at_most", "at_least"]
    value: str
    scope_accounts: str
    authority: Literal["regulatory", "policy", "preference"]
    text: str
    source: str


class TicketOut(Strict):
    title: str
    description: str
    acceptance_criteria: list[str]
    depends_on: list[str]


class PrdOut(Strict):
    title: str
    problem: str
    business_impact: str
    personas: list[str]
    workflows: list[str]
    alternatives: list[Alternative]
    recommendation: str
    requirements: list[Requirement]
    edge_cases: list[str]
    open_questions: list[str]
    acceptance_criteria: list[str]
    success_metrics: list[str]
    decisions: list[DecisionOut]
    tickets: list[TicketOut]


class ConstraintOut(Strict):
    subject: str
    attribute: str
    op: Literal["within", "equals", "at_most", "at_least"]
    value: str
    scope_accounts: str
    text: str


class ConstraintsOut(Strict):
    is_requirement_change: bool
    constraints: list[ConstraintOut]


class ComposeOut(Strict):
    text: str


class ReplyIntentOut(Strict):
    intent: Literal["confirm_resolved", "still_broken", "provide_info", "other"]


TASKS: dict[str, tuple[type[Strict], str]] = {
    # task: (output schema, tier)
    "intake": (IntakeOut, "fast"),
    "classify": (ClassifyOut, "reasoning"),
    "root_cause": (RootCauseOut, "reasoning"),
    "propose_fix": (FixProposal, "reasoning"),
    "revise_hypothesis": (RevisedHypothesis, "reasoning"),
    "draft_prd": (PrdOut, "reasoning"),
    "extract_constraints": (ConstraintsOut, "fast"),
    "compose": (ComposeOut, "fast"),
    "interpret_reply": (ReplyIntentOut, "fast"),
}


def strict_json_schema(model: type[BaseModel]) -> dict:
    """Inline $defs and mark every object closed, as structured outputs expect."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            out = {k: resolve(v) for k, v in node.items() if k not in ("title", "default")}
            if out.get("type") == "object":
                out["additionalProperties"] = False
                out["required"] = list(out.get("properties", {}))
            return out
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node
    return resolve(schema)
