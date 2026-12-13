"""Authorized, read-only investigation tools. Every call is recorded as a tool_called event.

There is deliberately no generic SQL, shell, or write tool. Patching happens only through
tools/workspace.py inside an isolated git worktree, behind the diff policy guard.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

MAX_OUTPUT_CHARS = 6000
READ_ROOT_DENY = (".git", "data/")


class ToolError(RuntimeError):
    pass


class ToolTimeout(ToolError):
    pass


@dataclass
class ToolResult:
    call_id: str
    tool: str
    ok: bool
    output: str
    summary: str


NAMED_QUERIES: dict[str, tuple[str, str, list[str]]] = {
    "branch_totals_ist": (
        "Captured payments per branch for one IST business day, straight from the payments ledger.",
        "SELECT b.name AS branch, SUM(p.amount_paise) / 100 AS total_inr, COUNT(*) AS payments "
        "FROM payments p JOIN branches b ON b.id = p.branch_id "
        "WHERE date(p.paid_at, '+5 hours', '+30 minutes') = :day AND p.status = 'captured' GROUP BY b.name ORDER BY b.name",
        ["day"],
    ),
    "payment_status_breakdown": (
        "Count and value of payments by status for one IST business day.",
        "SELECT status, COUNT(*) AS payments, SUM(amount_paise) / 100 AS total_inr FROM payments "
        "WHERE date(paid_at, '+5 hours', '+30 minutes') = :day GROUP BY status",
        ["day"],
    ),
    "split_payments": (
        "Payments on an IST business day that are allocated to more than one installment.",
        "SELECT COUNT(*) AS split_payments, SUM(p.amount_paise) / 100 AS split_value_inr FROM payments p "
        "WHERE date(p.paid_at, '+5 hours', '+30 minutes') = :day "
        "AND (SELECT COUNT(*) FROM payment_allocations a WHERE a.payment_id = p.id) > 1",
        ["day"],
    ),
    "payments_crossing_utc_midnight": (
        "Payments whose UTC calendar date differs from their IST business day.",
        "SELECT COUNT(*) AS payments, SUM(amount_paise) / 100 AS total_inr FROM payments "
        "WHERE date(paid_at, '+5 hours', '+30 minutes') = :day AND date(paid_at) != :day",
        ["day"],
    ),
    "ledger_postings_per_installment": (
        "Installments with more than one ledger posting.",
        "SELECT installment_id, COUNT(*) AS postings, SUM(amount_paise) AS total_paise FROM emi_postings "
        "GROUP BY installment_id HAVING COUNT(*) > 1 LIMIT 20",
        [],
    ),
}


class ToolBus:
    def __init__(self, repo: Path, record: Callable[[dict], None], next_call_id: Callable[[], str],
                 timeout_s: float = 5.0, chaos: Optional[dict] = None):
        self.repo = Path(repo).resolve()
        self._record = record
        self._next_id = next_call_id
        self.timeout_s = timeout_s
        self.chaos = chaos if chaos is not None else {}

    # ---- recording wrapper ----------------------------------------------------
    def _call(self, tool: str, args: dict, fn: Callable[[], Any], summarize: Callable[[str], str]) -> ToolResult:
        call_id = self._next_id()
        started = time.monotonic()
        attempts = 0
        while True:
            attempts += 1
            try:
                if self.chaos.get("tool_timeout") == tool and attempts == 1:
                    raise ToolTimeout(f"{tool} exceeded {self.timeout_s}s (injected fault)")
                raw = fn()
                output = raw if isinstance(raw, str) else json.dumps(raw, indent=1, default=str)
                truncated = output[:MAX_OUTPUT_CHARS]
                result = ToolResult(call_id, tool, True, truncated, summarize(output))
                break
            except ToolTimeout as exc:
                if attempts < 2:
                    continue  # one retry for transient timeouts
                result = ToolResult(call_id, tool, False, "", f"error: {exc}")
                break
            except (ToolError, OSError, sqlite3.Error, ValueError) as exc:
                result = ToolResult(call_id, tool, False, "", f"error: {exc}")
                break
        self._record({
            "call_id": call_id, "tool": tool, "args": args, "ok": result.ok, "output": result.output,
            "summary": result.summary, "attempts": attempts, "latency_ms": int((time.monotonic() - started) * 1000),
        })
        return result

    # ---- files -----------------------------------------------------------------
    def _resolve(self, rel: str) -> Path:
        candidate = (self.repo / rel).resolve()
        if self.repo not in candidate.parents or any(rel.startswith(d) for d in READ_ROOT_DENY):
            raise ToolError(f"{rel} is outside the authorized read scope")
        if not candidate.is_file():
            raise ToolError(f"{rel} does not exist")
        return candidate

    def read_file(self, path: str) -> ToolResult:
        def run():
            return self._resolve(path).read_text(encoding="utf-8")
        return self._call("read_file", {"path": path}, run, lambda out: f"read {path} ({out.count(chr(10)) + 1} lines)")

    def grep(self, pattern: str, under: str = "app") -> ToolResult:
        regex = re.compile(pattern, re.IGNORECASE)

        def run():
            base = (self.repo / under).resolve()
            if self.repo not in base.parents and base != self.repo:
                raise ToolError("grep scope outside repository")
            hits = []
            for file in sorted(base.rglob("*")):
                rel = file.relative_to(self.repo).as_posix()
                if not file.is_file() or file.suffix not in (".py", ".yaml", ".yml", ".sql", ".md") or rel.startswith(READ_ROOT_DENY):
                    continue
                for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
                    if regex.search(line):
                        hits.append(f"{rel}:{number}: {line.strip()}")
            return "\n".join(hits[:80])
        return self._call("grep", {"pattern": pattern, "under": under}, run, lambda out: f"{len(out.splitlines())} matches for /{pattern}/")

    # ---- logs ------------------------------------------------------------------
    def search_logs(self, service: Optional[str] = None, level: Optional[str] = None, contains: Optional[str] = None,
                    limit: int = 40) -> ToolResult:
        levels = {"info": 0, "warn": 1, "error": 2}

        def run():
            lines = (self.repo / "logs" / "collections_app.jsonl").read_text(encoding="utf-8").splitlines()
            matched = []
            for line in lines:
                record = json.loads(line)
                if service and record.get("service") != service:
                    continue
                if level and levels.get(record.get("level"), 0) < levels[level]:
                    continue
                if contains and contains.lower() not in line.lower():
                    continue
                matched.append(line)
            counts: dict[str, int] = {}
            for line in matched:
                event = json.loads(line).get("event", "?")
                counts[event] = counts.get(event, 0) + 1
            header = f"{len(matched)} matching log lines; events: {json.dumps(counts)}"
            return header + "\n" + "\n".join(matched[-limit:])
        args = {k: v for k, v in {"service": service, "level": level, "contains": contains, "limit": limit}.items() if v}
        return self._call("search_logs", args, run, lambda out: out.splitlines()[0] if out else "no lines")

    # ---- database (allowlisted, read-only) ---------------------------------------
    def run_query(self, name: str, params: Optional[dict] = None) -> ToolResult:
        params = params or {}

        def run():
            if name not in NAMED_QUERIES:
                raise ToolError(f"unknown query '{name}'. Allowed: {sorted(NAMED_QUERIES)}")
            description, sql, required = NAMED_QUERIES[name]
            missing = [p for p in required if p not in params]
            if missing:
                raise ToolError(f"missing parameters {missing}")
            uri = f"file:{self.repo / 'data' / 'sandbox.db'}?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
            deadline = time.monotonic() + self.timeout_s

            def authorizer(action, *_):
                read_ops = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
                return sqlite3.SQLITE_OK if action in read_ops else sqlite3.SQLITE_DENY
            conn.set_authorizer(authorizer)
            conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
            try:
                cursor = conn.execute(sql, {k: params[k] for k in required})
                columns = [c[0] for c in cursor.description]
                rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
            except sqlite3.OperationalError as exc:
                if "interrupted" in str(exc):
                    raise ToolTimeout(f"query {name} exceeded {self.timeout_s}s") from exc
                raise
            finally:
                conn.close()
            return {"query": name, "description": description, "params": params, "rows": rows}
        return self._call("run_query", {"name": name, "params": params}, run,
                          lambda out: f"{name}: {len(json.loads(out)['rows'])} rows")

    # ---- knowledge base ----------------------------------------------------------
    def kb_search(self, kb, query: str, limit: int = 4) -> ToolResult:
        def run():
            return [{"id": d["id"], "doc_type": d["doc_type"], "title": d["title"], "content": d["content"],
                     "metadata": d["metadata"]} for d in kb.search(query, limit=limit)]
        return self._call("kb_search", {"query": query}, run, lambda out: f"{len(json.loads(out))} knowledge docs")
