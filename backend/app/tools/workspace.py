"""Isolated git worktrees, patch application and sandboxed test runs."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from ..config import ORACLES_DIR, Settings
from ..sandbox_setup import git


@dataclass
class TestRun:
    passed: list = field(default_factory=list)
    failed: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    duration_s: float = 0.0
    output_tail: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return not self.failed and not self.errors and not self.timed_out and bool(self.passed)

    @property
    def failing(self) -> list:
        return sorted({f["id"] for f in self.failed} | {e["id"] for e in self.errors})

    def summary(self) -> str:
        if self.timed_out:
            return "timed out"
        return f"{len(self.passed)} passed, {len(self.failed)} failed, {len(self.errors)} errors"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["ok"] = self.ok
        data["summary"] = self.summary()
        return data


class Workspace:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.repo = settings.target_repo

    # ---- worktrees ---------------------------------------------------------
    def create(self, name: str) -> tuple[Path, str]:
        branch = f"fix/{name}"
        path = self.settings.worktrees_dir / name
        if path.exists():
            self.remove(path, branch)
        self.settings.worktrees_dir.mkdir(parents=True, exist_ok=True)
        git(self.repo, "worktree", "add", "-q", "-b", branch, str(path), "main")
        return path, branch

    def remove(self, path: Path, branch: Optional[str] = None) -> None:
        git(self.repo, "worktree", "remove", "--force", str(path), check=False)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
        git(self.repo, "worktree", "prune", check=False)
        if branch:
            git(self.repo, "branch", "-D", branch, check=False)

    # ---- edits ---------------------------------------------------------------
    @staticmethod
    def _inside(root: Path, rel: str) -> Path:
        candidate = (root / rel).resolve()
        if root.resolve() not in candidate.parents:
            raise ValueError(f"{rel} is outside the worktree")
        return candidate

    def write_file(self, wt: Path, rel: str, content: str) -> None:
        path = self._inside(wt, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def apply_edits(self, wt: Path, edits: list[dict]) -> list[str]:
        """Exact search/replace edits. Returns a list of problems; an empty list means every edit applied."""
        problems = []
        for edit in edits:
            path = self._inside(wt, edit["path"])
            if not path.exists():
                if edit.get("old", "") == "":
                    self.write_file(wt, edit["path"], edit["new"])
                    continue
                problems.append(f"{edit['path']}: file does not exist")
                continue
            text = path.read_text(encoding="utf-8")
            count = text.count(edit["old"]) if edit["old"] else 0
            if count != 1:
                problems.append(f"{edit['path']}: expected exactly one match for the edit, found {count}")
                continue
            path.write_text(text.replace(edit["old"], edit["new"], 1), encoding="utf-8")
        return problems

    def diff(self, wt: Path) -> str:
        git(wt, "add", "-A", "-N", ".", check=False)
        return git(wt, "diff", "--no-color", check=False).stdout

    def changes(self, wt: Path) -> list[tuple[str, str]]:
        git(wt, "add", "-A", "-N", ".", check=False)
        out = git(wt, "diff", "--name-status", check=False).stdout
        result = []
        for line in out.splitlines():
            status, _, path = line.partition("\t")
            # intent-to-add files show as modified against an empty blob; detect new files explicitly
            if not git(wt, "cat-file", "-e", f"HEAD:{path}", check=False).returncode == 0:
                status = "A"
            result.append((status[0], path))
        return result

    def commit(self, wt: Path, message: str) -> str:
        git(wt, "add", "-A")
        git(wt, "commit", "-q", "-m", message)
        return git(wt, "rev-parse", "HEAD").stdout.strip()

    def merge(self, branch: str, message: str) -> str:
        git(self.repo, "merge", "-q", "--no-ff", branch, "-m", message)
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    # ---- tests ---------------------------------------------------------------
    def _pytest(self, cwd: Path, args: list[str], env: dict) -> TestRun:
        report = Path(tempfile.mkstemp(suffix=".xml")[1])
        cmd = [self.settings.python, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}", *args]
        started = time.monotonic()
        full_env = {**os.environ, **env, "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=self.settings.pytest_timeout_s, env=full_env)
            output = proc.stdout + proc.stderr
        except subprocess.TimeoutExpired as exc:
            return TestRun(duration_s=round(time.monotonic() - started, 2), output_tail=str(exc)[-2000:], timed_out=True)
        run = TestRun(duration_s=round(time.monotonic() - started, 2), output_tail=output[-3500:])
        try:
            root = ET.parse(report).getroot()
        except (ET.ParseError, FileNotFoundError):
            run.errors.append({"id": "collection", "message": output[-1500:]})
            return run
        finally:
            report.unlink(missing_ok=True)
        for case in root.iter("testcase"):
            # Locally generated by our own pytest run, so the stdlib parser is acceptable here.
            test_id = f"{case.get('classname', '').replace('.', '/')}.py::{case.get('name')}"
            failure = case.find("failure")
            error = case.find("error")
            if failure is not None:
                run.failed.append({"id": test_id, "message": (failure.get("message") or "")[:600], "detail": (failure.text or "")[-1500:]})
            elif error is not None:
                run.errors.append({"id": test_id, "message": (error.get("message") or "")[:600], "detail": (error.text or "")[-1500:]})
            elif case.find("skipped") is None:
                run.passed.append(test_id)
        return run

    def run_tests(self, wt: Path, targets: Optional[list[str]] = None) -> TestRun:
        return self._pytest(wt, targets or ["tests"], {})

    def run_oracles(self, wt: Path, component: str) -> Optional[TestRun]:
        oracle = ORACLES_DIR / f"test_oracle_{component}.py"
        if not oracle.exists():
            return None
        with tempfile.TemporaryDirectory(prefix="oracle-") as tmp:
            shutil.copy(ORACLES_DIR / "conftest.py", tmp)
            shutil.copy(oracle, tmp)
            return self._pytest(Path(tmp), ["."], {"SANDBOX_ROOT": str(wt), "PYTHONPATH": str(wt)})
