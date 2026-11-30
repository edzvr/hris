import runpy
from pathlib import Path
from unittest.mock import patch

import pytest

from hris import db


@pytest.mark.parametrize("revision,expected", [
    (None, [("stamp", "b2c3d4e5f6a7"), ("upgrade",)]),
    ("f3b4c5d6e7f8", [("upgrade",)]),
    ("c1d3e5f7a9b2", [("upgrade",)]),
])
def test_existing_migration_revision_is_not_restamped(revision, expected, monkeypatch):
    monkeypatch.setenv("PORT", "8080")
    script = Path(__file__).resolve().parents[1] / "railway_start.py"
    with patch("sqlalchemy.inspect") as inspector, patch.object(db.session, "execute") as execute, \
            patch("subprocess.run") as run, patch("os.execvp"):
        inspector.return_value.has_table.return_value = revision is not None
        execute.return_value.scalar.return_value = revision
        runpy.run_path(str(script))
    commands = [tuple(call.args[0][6:]) for call in run.call_args_list]
    assert commands == expected
