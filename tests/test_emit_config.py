"""Shared source snapshots plus Python CLI stream and destination contracts."""
import copy
import io
import json
import sys
from pathlib import Path

import pytest

from xyang import parse_yang_file
from xyang.__main__ import main
from xyang.config import emit_config

FIXTURES = Path(__file__).parent / "fixtures" / "config"
SCENARIOS = json.loads((FIXTURES / "scenarios.json").read_text())
TARGETS = [("c", "h"), ("zig", "zig"), ("rust", "rs")]


@pytest.fixture(scope="module")
def module():
    return parse_yang_file(str(FIXTURES / "model.yang"))


@pytest.mark.parametrize("target,extension", TARGETS)
@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s["name"])
def test_config_snapshot(module, scenario, target, extension):
    data = copy.deepcopy(scenario["data"])
    features = {k: set(v) for k, v in scenario["features"].items()} if "features" in scenario else None
    source = emit_config(module, data, target, native_json=scenario.get("native_json", False), features=features)
    assert source == (FIXTURES / f"{scenario['name']}.{extension}").read_text()
    assert data == scenario["data"]


def run_cli(monkeypatch, *args, data="{}"):
    monkeypatch.setattr(sys, "argv", ["xyang", "validate", str(FIXTURES / "model.yang"), *args])
    monkeypatch.setattr(sys, "stdin", io.StringIO(data))
    return main()


def test_config_stdout(monkeypatch, capsys):
    assert run_cli(monkeypatch, "--emit-config=zig") == 0
    captured = capsys.readouterr()
    assert captured.out == (FIXTURES / "defaults.zig").read_text()
    assert captured.err == ""


def test_config_file(monkeypatch, tmp_path, capsys):
    destination = tmp_path / "config.h"
    destination.write_text("old")
    assert run_cli(monkeypatch, "--emit-config=c", "--emit-path", str(destination)) == 0
    assert destination.read_text() == (FIXTURES / "defaults.h").read_text()
    assert capsys.readouterr().out == ""


def test_invalid_config_preserves_destination(monkeypatch, tmp_path, capsys):
    destination = tmp_path / "config.rs"
    destination.write_text("old")
    assert run_cli(monkeypatch, "--emit-config=rust", "--emit-path", str(destination), data='{"server":{"port":-1}}') == 1
    assert destination.read_text() == "old"
    captured = capsys.readouterr()
    assert captured.out == ""
    assert '"valid": false' in captured.err


@pytest.mark.parametrize("args", [["--emit-path=config.zig"], ["--emit-config=cpp"], ["--emit-config=zig", "--rpc=operation"]])
def test_config_usage_errors(monkeypatch, args):
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, *args)
    assert exc.value.code == 2


def test_flat_config(monkeypatch, capsys):
    assert run_cli(monkeypatch, "--emit-config=zig", "--emit-path=-", "--input-format=flat", data="server.port=42") == 0
    assert "pub const port: u16 = 42;" in capsys.readouterr().out


@pytest.mark.parametrize("body,data,error", [
    ('leaf x { type union { type uint8; type string; } }', {"x": "text"}, "unsupported config type union"),
    ('leaf a-b { type string; } leaf a_b { type string; }', {"a-b": "x", "a_b": "y"}, "identifier collision"),
    ('leaf a { type string; } leaf A { type string; }', {"a": "x", "A": "y"}, "identifier collision"),
])
def test_config_unsupported(tmp_path, body, data, error):
    path = tmp_path / "m.yang"
    path.write_text('module m { namespace "urn:m"; prefix m; ' + body + ' }')
    with pytest.raises(ValueError, match=error):
        emit_config(parse_yang_file(str(path)), data, "rust")


def test_generation_failure_preserves_destination(monkeypatch, tmp_path, capsys):
    schema = tmp_path / "m.yang"
    schema.write_text('module m { namespace "urn:m"; prefix m; leaf x { type union { type uint8; type string; } } }')
    destination = tmp_path / "config.zig"
    destination.write_text("old")
    monkeypatch.setattr(sys, "argv", ["xyang", "validate", str(schema), "--emit-config=zig", "--emit-path", str(destination)])
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"x":"value"}'))
    assert main() == 2
    assert destination.read_text() == "old"
    assert capsys.readouterr().out == ""


def test_invalid_inherited_default(tmp_path):
    schema = tmp_path / "m.yang"
    schema.write_text('module m { namespace "urn:m"; prefix m; typedef port { type uint8; default 256; } leaf x { type port; } }')
    with pytest.raises(ValueError, match="invalid schema default"):
        emit_config(parse_yang_file(str(schema)), {}, "zig")


def test_when_controls_emission_and_defaults(tmp_path):
    schema = tmp_path / "when.yang"
    schema.write_text('module m { namespace "urn:m"; prefix m; leaf gate { type string; } leaf x { when "../gate = \'yes\'"; type uint8; default 3; } }')
    module = parse_yang_file(str(schema))
    assert "pub const x: u8 = 3;" in emit_config(module, {"gate": "yes"}, "zig")
    assert "pub const x" not in emit_config(module, {"gate": "no"}, "zig")
    with pytest.raises(ValueError, match="not allowed by when"):
        emit_config(module, {"gate": "no", "x": 4}, "zig")
