"""Flat input uses keyed paths and reports the source of decoded values."""

import io
import json
import subprocess
import sys

import pytest

from xyang.__main__ import main


@pytest.fixture(scope="module")
def schema(tmp_path_factory):
    path = tmp_path_factory.mktemp("flat") / "flat-example.yang"
    path.write_text(
        """
        module flat-example {
          yang-version 1.1;
          namespace "urn:flat-example";
          prefix f;
          container top {
            list row {
              key id;
              leaf id { type uint8; }
              leaf label { type string; mandatory true; }
              leaf-list addresses { type string; }
              list part {
                key name;
                leaf name { type string; }
                leaf bytes { type uint64; mandatory true; }
              }
            }
            leaf-list refs {
              type leafref { path "../row/id"; }
            }
          }
        }
        """,
        encoding="utf-8",
    )
    return str(path)


def test_flat_cli_projects_nested_keyed_lists(schema):
    result = subprocess.run(
        [sys.executable, "-m", "xyang", "validate", "--input-format", "flat", "--format", "json", schema],
        input=(
            'top.row.7={"label":"two words = value","addresses":["a,b","c:d"]}\n'
            'top.row.7.part.ethernet.bytes="18446744073709551615"\n'
            'top.refs=[7]\n'
        ),
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == {"valid": True, "errors": []}


@pytest.mark.parametrize(
    ("assignment", "expected_path", "code"),
    [
        ('top.row.7.label="repeated"', "top.row.7.label", "flat-duplicate"),
        ('top.row.7={"label":"repeated"}', "top.row.7.label", "flat-duplicate"),
        (r'top.row.8={"label":"one","l\u0061bel":"two"}', "top.row.8", "flat-duplicate"),
        ('top.row.8={"label":123}', "/top/row/1/label", "type"),
        ('top.row.8={"part.ethernet.bytes":"1"}', "top.row.8", "flat-path"),
        ('top.row.8={}', "top.row.8", "flat-path"),
        ('top.row.07.label="alias"', "top.row.07.label", "flat-key"),
        ('top.row.7.unknown=true', "top.row.7.unknown", "unknown-field"),
        ('top.refs=[8]', "/top/refs/0", "leafref"),
        ('top.row.7.part.ethernet.bytes=1', "/top/row/0/part/0/bytes", "type"),
        ('top.row.7.part.ethernet.bytes="unfinished', "top.row.7.part.ethernet.bytes", "flat-syntax"),
    ],
)
def test_flat_cli_reports_bad_assignment(schema, assignment, expected_path, code, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["xyang", "validate", "--input-format", "flat", "--format", "json", schema])
    monkeypatch.setattr(sys, "stdin", io.StringIO(f'top.row.7.label="example"\n{assignment}\n'))

    assert main() == 1
    errors = json.loads(capsys.readouterr().out)["errors"]
    assert (expected_path, code, 2) in {(e["path"], e["code"], e["line"]) for e in errors}
