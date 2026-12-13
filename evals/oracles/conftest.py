"""Hidden acceptance oracles. They live outside the target repository, so the agent cannot read them.

They run against a worktree given by the SANDBOX_ROOT environment variable.
"""
import os
import sys
from pathlib import Path

import pytest

SANDBOX_ROOT = Path(os.environ["SANDBOX_ROOT"]).resolve()
sys.path.insert(0, str(SANDBOX_ROOT))


@pytest.fixture()
def sandbox_root():
    return SANDBOX_ROOT
