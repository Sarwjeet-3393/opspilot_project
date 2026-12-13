"""Runtime settings. Everything is overridable through environment variables."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Minimal .env support (KEY=VALUE lines). Real environment variables always win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


_load_dotenv(ROOT / ".env")
SANDBOX_TEMPLATE = ROOT / "sandbox_app"
ORACLES_DIR = ROOT / "evals" / "oracles"
CASSETTES_DIR = ROOT / "evals" / "cassettes"
PROMPTS_DIR = Path(__file__).resolve().parent / "llm" / "prompts"
KB_SEED = Path(__file__).resolve().parent / "kb_seed.json"

# USD per million tokens (input, output). Source: Anthropic pricing, cached 2026-11-03.
MODEL_PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
MODEL_TIERS = {"fast": "claude-haiku-5-5", "reasoning": "claude-opus-5-5"}

# The scenario clock starts at 19:04 IST on 12 Dec 2026 unless real time is requested.
DEFAULT_SCENARIO_START = datetime(2026, 12, 12, 13, 34, tzinfo=timezone.utc)


def _default_llm_mode() -> str:
    return "live" if os.environ.get("ANTHROPIC_API_KEY") else "scripted"


@dataclass
class Settings:
    runtime_dir: Path = field(default_factory=lambda: Path(os.environ.get("OPSPILOT_RUNTIME", ROOT / ".runtime")))
    llm_mode: str = field(default_factory=lambda: os.environ.get("OPSPILOT_LLM_MODE", _default_llm_mode()))
    scenario_start: Optional[datetime] = DEFAULT_SCENARIO_START
    # When the live model or a cassette fails, answer from the offline model instead of failing the case.
    fallback: bool = field(default_factory=lambda: os.environ.get("OPSPILOT_FALLBACK", "1") not in ("0", "false", "no"))
    case_budget_usd: float =float(os.environ.get("OPSPILOT_CASE_BUDGET_USD", "0.50"))
    max_fix_attempts: int = 2
    sla_hours: int = 24
    tool_timeout_s: float = 5.0
    pytest_timeout_s: int = 90
    max_diff_lines: int = 80
    python: str = sys.executable

    @property
    def target_repo(self) -> Path:
        return self.runtime_dir / "target"

    @property
    def worktrees_dir(self) -> Path:
        return self.runtime_dir / "worktrees"

    @property
    def store_path(self) -> Path:
        return self.runtime_dir / "opspilot.db"

    @property
    def prs_dir(self) -> Path:
        return self.runtime_dir / "prs"

    @property
    def learned_cases_path(self) -> Path:
        return self.runtime_dir / "learned_eval_cases.json"
