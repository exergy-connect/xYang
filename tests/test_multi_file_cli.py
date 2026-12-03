"""CLI validation of datastore members supplied in separate files."""

import json
import sys

import pytest

from xyang.__main__ import main


@pytest.mark.parametrize(
    ("fragment", "exit_code", "diagnostic"),
    [
        ({"example:catalog": "enabled"}, 0, None),
        ({"example:catalog": "disabled"}, 1, "The catalog entry must be enabled."),
        ({"example:profile": "different"}, 2, "duplicate top-level member"),
        ({"profile": "different"}, 2, "duplicate top-level member"),
        ([], 2, "expected an object"),
    ],
)
def test_validate_datastore_files(tmp_path, capsys, monkeypatch, fragment, exit_code, diagnostic):
    schema = tmp_path / "example.yang"
    schema.write_text(
        """module example {
  yang-version 1.1;
  namespace "urn:example";
  prefix ex;
  leaf profile {
    type string;
    must "/catalog = 'enabled' and /policy = 'allow'" {
      error-message "The catalog entry must be enabled.";
    }
  }
  leaf catalog { type string; }
  leaf policy { type string; }
}
""",
        encoding="utf-8",
    )
    profile = tmp_path / "profile.json"
    profile.write_text('{"example:profile": "selected"}', encoding="utf-8")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(fragment), encoding="utf-8")
    policy = tmp_path / "policy.json"
    policy.write_text('{"example:policy": "allow"}', encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "xyang", "validate", str(schema), str(profile),
        "--data-file", str(catalog), "--data-file", str(policy),
    ])

    assert main() == exit_code
    stdout, stderr = capsys.readouterr()
    if diagnostic:
        assert stdout == ""
        assert diagnostic in stderr
    else:
        assert stdout == "Valid.\n"
        assert stderr == ""
