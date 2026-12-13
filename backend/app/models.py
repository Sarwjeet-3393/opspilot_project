"""Domain vocabulary and the workflow transition table."""
from __future__ import annotations

from enum import Enum


class Role(str, Enum):
    OPS_REP = "ops_rep"
    PM = "pm"
    ENG_LEAD = "eng_lead"
    COMPLIANCE = "compliance"
    ADMIN = "admin"


class Label(str, Enum):
    BUG = "bug"
    NEW_FEATURE = "new_feature"
    ENHANCEMENT = "enhancement"
    CONFIG_OR_OPS = "config_or_ops"
    COMPLIANCE_RESTRICTION = "compliance_restriction"
    DUPLICATE = "duplicate"
    UNCLASSIFIED = "unclassified"


class Status(str, Enum):
    GATHERING_CONTEXT = "gathering_context"
    INVESTIGATING = "investigating"
    AWAITING_PR_APPROVAL = "awaiting_pr_approval"
    PR_OPEN = "pr_open"
    AWAITING_VALIDATION = "awaiting_validation"
    DRAFTING_PRD = "drafting_prd"
    AWAITING_PRD_APPROVAL = "awaiting_prd_approval"
    CONFLICT_BLOCKED = "conflict_blocked"
    IN_DELIVERY = "in_delivery"
    ESCALATED = "escalated"
    CLOSED = "closed"
    REOPENED = "reopened"


S = Status
# (from_status, trigger) -> to_status. Every status change in the system goes through this table.
# To add a workflow step, add a row here and emit the trigger from the engine that owns it.
TRANSITIONS: dict[tuple[Status, str], Status] = {
    (S.GATHERING_CONTEXT, "investigate"): S.INVESTIGATING,
    (S.REOPENED, "investigate"): S.INVESTIGATING,
    (S.GATHERING_CONTEXT, "draft_prd"): S.DRAFTING_PRD,
    (S.GATHERING_CONTEXT, "close"): S.CLOSED,
    (S.INVESTIGATING, "close"): S.CLOSED,
    (S.INVESTIGATING, "need_context"): S.GATHERING_CONTEXT,
    (S.INVESTIGATING, "draft_prd"): S.DRAFTING_PRD,
    (S.INVESTIGATING, "fix_verified"): S.AWAITING_PR_APPROVAL,
    (S.INVESTIGATING, "escalate"): S.ESCALATED,
    (S.AWAITING_PR_APPROVAL, "pr_approved"): S.PR_OPEN,
    (S.AWAITING_PR_APPROVAL, "pr_rejected"): S.ESCALATED,
    (S.AWAITING_PR_APPROVAL, "revision_requested"): S.INVESTIGATING,
    (S.PR_OPEN, "merged"): S.AWAITING_VALIDATION,
    (S.AWAITING_VALIDATION, "validated"): S.CLOSED,
    (S.AWAITING_VALIDATION, "reopen"): S.REOPENED,
    (S.DRAFTING_PRD, "prd_ready"): S.AWAITING_PRD_APPROVAL,
    (S.AWAITING_PRD_APPROVAL, "prd_approved"): S.IN_DELIVERY,
    (S.AWAITING_PRD_APPROVAL, "conflict"): S.CONFLICT_BLOCKED,
    (S.AWAITING_PRD_APPROVAL, "prd_revised"): S.AWAITING_PRD_APPROVAL,
    (S.IN_DELIVERY, "conflict"): S.CONFLICT_BLOCKED,
    (S.IN_DELIVERY, "prd_revised"): S.AWAITING_PRD_APPROVAL,
    (S.CONFLICT_BLOCKED, "conflict_resolved"): S.IN_DELIVERY,
    (S.CONFLICT_BLOCKED, "conflict_resolved_unapproved"): S.AWAITING_PRD_APPROVAL,
    (S.IN_DELIVERY, "close"): S.CLOSED,
    (S.ESCALATED, "close"): S.CLOSED,
    (S.ESCALATED, "investigate"): S.INVESTIGATING,
    (S.CLOSED, "reopen"): S.REOPENED,
    (S.REOPENED, "draft_prd"): S.DRAFTING_PRD,
}


class IllegalTransition(RuntimeError):
    pass


def next_status(current: Status, trigger: str) -> Status:
    try:
        return TRANSITIONS[(Status(current), trigger)]
    except KeyError as exc:
        raise IllegalTransition(f"'{trigger}' is not allowed from '{current}'") from exc


WAITING_ON_HUMAN = {S.AWAITING_PR_APPROVAL, S.PR_OPEN, S.AWAITING_PRD_APPROVAL, S.CONFLICT_BLOCKED, S.AWAITING_VALIDATION, S.ESCALATED}
