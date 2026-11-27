"""Test-wide safety net.

``Settings.cookie_file`` and ``Settings.data_dir`` default to *relative* paths
that resolve against the repository root. A test that forgets to override them
will therefore read and write the developer's real credential export.

This autouse fixture moves the working directory into a throwaway directory for
every test, so a relative default can never reach the real ``./cookie`` or
``./data``. Tests that need files still get isolated paths via ``tmp_path``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    sandbox = tmp_path / "cwd"
    sandbox.mkdir(exist_ok=True)
    monkeypatch.chdir(sandbox)
    yield
