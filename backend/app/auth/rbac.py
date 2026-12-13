"""Server-side authorization. Chat content can never grant a permission; only the authenticated role can."""
from __future__ import annotations

from ..models import Role

R = Role
PERMISSIONS: dict[str, set[Role]] = {
    "submit_case": set(Role),
    "comment": set(Role),
    "view_full_trace": {R.ENG_LEAD, R.COMPLIANCE, R.ADMIN},
    "approve_pr": {R.ENG_LEAD, R.ADMIN},
    "request_revision": {R.ENG_LEAD, R.ADMIN},
    "merge_pr": {R.ENG_LEAD, R.ADMIN},
    "approve_prd": {R.PM, R.ADMIN},
    "resolve_conflict:preference": {R.PM, R.ADMIN},
    "resolve_conflict:policy": {R.COMPLIANCE, R.ADMIN},
    "resolve_conflict:regulatory": {R.COMPLIANCE, R.ADMIN},
    "update_ticket": {R.ENG_LEAD, R.PM, R.ADMIN},
    "take_ownership": {R.ENG_LEAD, R.ADMIN},
    "correct_agent": {R.PM, R.ENG_LEAD, R.COMPLIANCE, R.ADMIN},
    "run_evals": {R.ENG_LEAD, R.ADMIN},
    "chaos": {R.ENG_LEAD, R.ADMIN},
    "advance_clock": {R.ENG_LEAD, R.ADMIN, R.PM},
    "run_watchdog": set(Role),
    "reset": {R.ADMIN},
}


class AuthorizationError(PermissionError):
    def __init__(self, role: str, action: str):
        super().__init__(f"{role} cannot perform {action}")
        self.role = role
        self.action = action


def allowed(role: str, action: str) -> bool:
    try:
        return Role(role) in PERMISSIONS[action]
    except ValueError:
        return False


def require(role: str, action: str) -> None:
    if not allowed(role, action):
        raise AuthorizationError(role, action)


def roles_for(action: str) -> list[str]:
    return sorted(r.value for r in PERMISSIONS[action])
