"""Wires the store, clock, knowledge base, tools, workspace and model gateway together."""
from __future__ import annotations

import threading
from collections import defaultdict
from pathlib import Path
from typing import Optional

from .clock import Clock
from .config import Settings
from .events import GLOBAL, Event, EventStore
from .kb import KnowledgeBase
from .llm.gateway import LLMGateway
from .models import Status, next_status
from .sandbox_setup import build_target
from .state import CaseView, fold
from .tools.registry import ToolBus
from .tools.workspace import Workspace


class Runtime:
    def __init__(self, settings: Optional[Settings] = None, template_cache: Optional[Path] = None, claude=None):
        self.settings = settings or Settings()
        self.settings.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.clock = Clock(self.settings.scenario_start)
        self.store = EventStore(self.settings.store_path, self.clock.iso)
        self._restore_global_state()
        self.kb = KnowledgeBase(self.store)
        self.kb.seed_if_empty()
        build_target(self.settings, template_cache)
        self.workspace = Workspace(self.settings)
        self.llm = LLMGateway(
            self.settings.llm_mode,
            record_event=lambda case_id, payload: self.emit(case_id, "llm_called", payload),
            spent=lambda case_id: self.view(case_id).cost_usd,
            budget_usd=self.settings.case_budget_usd,
            claude=claude,
            fallback=self.settings.fallback,
        )
        self._locks: dict[str, threading.RLock] = defaultdict(threading.RLock)

    # ---- global state (clock offset, chaos switches) are events too -------------
    def _restore_global_state(self) -> None:
        self.chaos: dict = {}
        offset = 0.0
        for event in self.store.events(GLOBAL):
            if event.type == "clock_advanced":
                offset += event.payload["hours"]
            elif event.type == "chaos_set":
                self.chaos = dict(event.payload["chaos"])
        self.clock.set_offset_hours(offset)

    def advance_clock(self, hours: float, actor_id: str, actor_role: str) -> str:
        self.clock.advance(hours)
        self.store.append(GLOBAL, "clock_advanced", {"hours": hours, "now": self.clock.iso()}, actor_id, actor_role)
        return self.clock.iso()

    def set_chaos(self, chaos: dict, actor_id: str, actor_role: str) -> None:
        self.chaos.clear()
        self.chaos.update({k: v for k, v in chaos.items() if v})
        self.store.append(GLOBAL, "chaos_set", {"chaos": dict(self.chaos)}, actor_id, actor_role)

    # ---- case helpers --------------------------------------------------------------
    def lock(self, case_id: str) -> threading.RLock:
        return self._locks[case_id]

    def emit(self, case_id: str, type: str, payload: Optional[dict] = None, actor_id: str = "opspilot",
             actor_role: str = "system") -> Event:
        return self.store.append(case_id, type, payload or {}, actor_id, actor_role)

    def view(self, case_id: str) -> CaseView:
        return fold(case_id, self.store.events(case_id))

    def views(self) -> list[CaseView]:
        return [self.view(case_id) for case_id in self.store.case_ids()]

    def transition(self, case_id: str, trigger: str, actor_id: str = "opspilot", actor_role: str = "system") -> str:
        current = self.view(case_id).status
        target = next_status(Status(current), trigger)
        self.emit(case_id, "status_changed", {"from": current, "to": target.value, "trigger": trigger}, actor_id, actor_role)
        return target.value

    def say(self, case_id: str, text: str, kind: str = "message", chips: Optional[list] = None, **extra) -> None:
        self.emit(case_id, "agent_message", {"text": text, "kind": kind, "chips": chips or [], **extra})

    def notify(self, case_id: str, recipient_role: str, text: str, kind: str, ref: Optional[str] = None,
               recipient_id: Optional[str] = None) -> None:
        self.emit(case_id, "notification", {"recipient_role": recipient_role, "recipient_id": recipient_id, "text": text,
                                            "kind": kind, "ref": ref})

    def tools(self, case_id: str) -> ToolBus:
        def next_id() -> str:
            return f"tc_{len(self.view(case_id).tool_calls) + 1:02d}"
        return ToolBus(self.settings.target_repo, lambda payload: self.emit(case_id, "tool_called", payload), next_id,
                       timeout_s=self.settings.tool_timeout_s, chaos=self.chaos)
