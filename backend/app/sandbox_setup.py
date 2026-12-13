"""Builds the isolated target repository the agent investigates and patches."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Optional

from .config import SANDBOX_TEMPLATE, Settings

GIT_IDENTITY = ["-c", "user.name=OpsPilot", "-c", "user.email=opspilot@sandbox.local", "-c", "commit.gpgsign=false"]


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *GIT_IDENTITY, *args], cwd=str(repo), capture_output=True, text=True, check=check)


def build_target(settings: Settings, template_cache: Optional[Path] = None) -> Path:
    target = settings.target_repo
    if (target / ".git").exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    if template_cache and (template_cache / ".git").exists():
        shutil.copytree(template_cache, target)
        return target
    shutil.copytree(SANDBOX_TEMPLATE, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", "sandbox.db"))
    subprocess.run([settings.python, "scripts/seed.py"], cwd=str(target), check=True, capture_output=True, text=True)
    git(target, "init", "-q", "-b", "main")
    (target / ".gitignore").write_text("__pycache__/\n*.pyc\n.pytest_cache/\n", encoding="utf-8")
    git(target, "add", "-A")
    git(target, "commit", "-q", "-m", "Baseline: collections & lending ops service")
    return target


def build_template(cache_dir: Path, python: str) -> Path:
    """Build a seeded, committed target repo once so evals can copy it per case."""
    settings = Settings(runtime_dir=cache_dir, python=python)
    return build_target(settings)
