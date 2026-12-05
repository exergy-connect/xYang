"""CLI entry point for xyang (python -m xyang / xyang command)."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys
import textwrap
from pathlib import Path
from typing import Any
from collections.abc import Iterable

from xyang.errors import YangExportError, YangSemanticError, YangSyntaxError

_CLI_ERRORS: tuple[type[BaseException], ...] = (
    YangSyntaxError,
    YangSemanticError,
    OSError,
    ValueError,
    json.JSONDecodeError,
)
try:
    import yaml as _yaml

    _CLI_ERRORS = (*_CLI_ERRORS, _yaml.YAMLError)
except ImportError:
    pass


def _print_cli_error(exc: BaseException) -> None:
    print(f"Error: {exc}", file=sys.stderr)


def _add_include_path_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--include-path",
        type=Path,
        action="append",
        default=[],
        metavar="DIR",
        help=(
            "Directory to search for imported modules "
            "(repeatable; searched after the main file's directory). Default: none"
        ),
    )


def _include_path_from_args(args: argparse.Namespace) -> tuple[str, ...]:
    return tuple(str(Path(p).resolve()) for p in args.include_path)


def _yang_files_in_dirs(dirs: Iterable[Path]) -> list[Path]:
    """Sorted ``*.yang`` files under each directory (non-recursive)."""
    seen: set[Path] = set()
    out: list[Path] = []
    for directory in dirs:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.yang")):
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                out.append(path)
    return out


def _load_anydata_module_map(
    host_path: Path,
    host_module: Any,
    include_path: tuple[str, ...],
    extra_module_paths: list[Path],
) -> dict[str, Any]:
    """Build ``module-name -> YangModule`` for anydata subtree validation."""
    from xyang.augment_expand import (
        apply_augmentations_across_module_map,
        register_module_closure,
    )
    from xyang.module import YangModule
    from xyang.parser import YangParser

    modules: dict[str, YangModule] = {}
    register_module_closure(modules, host_module)

    if extra_module_paths:
        paths = extra_module_paths
    else:
        search_dirs = [host_path.parent, *[Path(p) for p in include_path]]
        paths = _yang_files_in_dirs(search_dirs)

    extras = tuple(Path(p) for p in include_path)
    parser = YangParser(include_path=extras)
    for yang_path in paths:
        if yang_path.resolve() == host_path.resolve():
            continue
        try:
            mod = parser.parse_file(yang_path)
        except _CLI_ERRORS as exc:
            print(f"Warning: skipping {yang_path}: {exc}", file=sys.stderr)
            continue
        register_module_closure(modules, mod)

    apply_augmentations_across_module_map(modules)
    return modules


def _features_arg(raw: str | None) -> dict[str, frozenset[str]] | None:
    """Parse ``--features`` JSON. ``None`` and JSON ``null`` enable every feature."""
    if raw is None:
        return None
    from xyang import _feature_map

    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--features must be a JSON object or null: {exc}") from exc
    if value is None:
        return None
    try:
        return _feature_map(value)
    except TypeError as exc:
        raise ValueError(str(exc)) from exc


def _json_validation_report(result: dict[str, Any]) -> str:
    errors = [
        {
            **({"document": issue["document"]} if "document" in issue else {}),
            **({"line": issue["line"]} if "line" in issue else {}),
            "path": issue["path"],
            "code": issue["code"],
            "message": issue["message"],
        }
        for issue in result["errors"]
    ]
    return json.dumps({"valid": result["valid"], "errors": errors})


def _load_instance_data(data_path: Path) -> Any:
    """Load JSON or YAML instance data from a file path."""
    text = data_path.read_text(encoding="utf-8")
    suffix = data_path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ValueError("Reading .yaml or .yml requires PyYAML. Install it with: pip install PyYAML") from exc
        return yaml.safe_load(text)
    return json.loads(text)


class _CliHelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Fixed width so help text does not depend on the terminal size.

    Option names stay intact: the stock wrapper breaks on hyphens, which
    splits ``--include-path`` across lines.
    """

    def __init__(self, prog: str) -> None:
        super().__init__(prog, max_help_position=32, width=88)

    def _split_lines(self, text: str, width: int) -> list[str]:
        text = self._whitespace_matcher.sub(" ", text).strip()
        return textwrap.wrap(text, width, break_long_words=False, break_on_hyphens=False)


def build_parser() -> argparse.ArgumentParser:
    """Build the xyang CLI parser.

    This parser is the source of truth for commands, options, defaults, and
    examples. Add a flag with ``add_argument`` on its subparser. Help and the
    tests read this parser; do not keep a second command list.
    """
    try:
        cli_version = importlib.metadata.version("xyang")
    except importlib.metadata.PackageNotFoundError:
        cli_version = "unknown"
    parser = argparse.ArgumentParser(
        prog="xyang",
        description="xYang: Parse YANG modules, validate RFC 7951 JSON instance data, and export JSON Schema",
        formatter_class=_CliHelpFormatter,
        epilog=(
            "examples:\n"
            "  xyang --help\n"
            "  xyang -h\n"
            "  xyang -V\n"
            "  xyang parse module.yang\n"
            "  xyang validate --format json module.yang data.json\n"
            "  xyang validate --rpc add-link --output --context state.json module.yang output.json\n"
            "  xyang convert module.yang -o module.yang.json"
        ),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {cli_version}",
    )
    subparsers = parser.add_subparsers(dest="cmd", help="Commands")
    path_parent = argparse.ArgumentParser(add_help=False, formatter_class=_CliHelpFormatter)
    _add_include_path_argument(path_parent)

    parse_parser = subparsers.add_parser(
        "parse",
        parents=[path_parent],
        help="Parse a YANG file and print module info",
        description=(
            "Parse a YANG file and print module name, yang-version, namespace, prefix,\n"
            "organization (if set), typedef count, and top-level statement count."
        ),
        formatter_class=_CliHelpFormatter,
        epilog=(
            "examples:\n"
            "  xyang parse --help\n"
            "  xyang parse -h\n"
            "  xyang parse module.yang\n"
            "  xyang parse --include-path ./modules module.yang"
        ),
    )
    parse_parser.add_argument("yang_file", type=Path, help="Path to .yang file")

    validate_parser = subparsers.add_parser(
        "validate",
        parents=[path_parent],
        help="Validate instance data against a YANG module",
        description=(
            "Validate JSON, YAML, or flat text instance data against a YANG module.\n"
            "Exit 0 is valid, 1 is invalid, and 2 is a usage or module error."
        ),
        formatter_class=_CliHelpFormatter,
        epilog=(
            "examples:\n"
            "  xyang validate --help\n"
            "  xyang validate -h\n"
            "  xyang validate --format json module.yang data.json\n"
            "  xyang validate module.yang data.yaml\n"
            "  xyang validate module.yang profile.json catalog.json\n"
            "  xyang validate --rpc add-link module.yang rpc-input.json\n"
            "  xyang validate --rpc add-link --output --context state.json module.yang output.json\n"
            "  xyang validate --native-json --rpc add-link module.yang params.json\n"
            "  xyang validate --native-json --canonical module.yang canonical.json\n"
            "  xyang validate --action /ex:interfaces/interface=eth0/reset --context state.json module.yang in.json"
        ),
    )
    validate_parser.add_argument("yang_file", type=Path, help="Path to .yang file")
    validate_parser.add_argument("--emit-config", choices=("c", "zig", "rust"),
                                 help="Generate source constants, including schema defaults, after validation")
    validate_parser.add_argument("--emit-path", metavar="PATH",
                                 help="Generated source destination; omitted or '-' writes to stdout. Requires --emit-config")

    validate_parser.add_argument(
        "data_files",
        type=Path,
        nargs="*",
        metavar="data_file",
        help=(
            "Instance data files. Multiple JSON datastore files must have disjoint top-level members. "
            "A single .yaml or .yml file needs PyYAML. "
            "'-' or omitted reads the selected input format from stdin. Default: stdin"
        ),
    )
    validate_parser.add_argument(
        "--input-format",
        choices=("flat",),
        help="Read dotted YANG path=JSON value assignments. Default: infer JSON or YAML as usual.",
    )
    validate_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default=None,
        help="Output format: text or json ({valid, errors} on stdout). Default: json for YAML data files; text otherwise.",
    )
    validate_parser.add_argument(
        "--native-json",
        action="store_true",
        help="Accept native dict-style JSON instead of strict RFC 7951. Default: on for YAML data files; off otherwise.",
    )
    validate_parser.add_argument(
        "--canonical",
        action="store_true",
        help=(
            "The native data is already canonical (lists as arrays, no dotted keys or other normalization left): "
            "check that strictly and validate it as written, without a projected copy. A failed check exits 1 "
            "with only its errors. Needs native JSON. Default: off"
        ),
    )
    validate_parser.add_argument(
        "--rpc",
        metavar="NAME",
        default=None,
        help=(
            "Validate the data as rpc NAME (RFC 7950 §7.14): the RFC 8040 "
            '{"module:input": {...}} wrapper, or {"module:output": {...}} with --output, '
            "or bare parameters with --native-json or a YAML data file. Default direction: input"
        ),
    )
    validate_parser.add_argument(
        "--action",
        metavar="PATH",
        default=None,
        help=(
            "Validate the data as the action at PATH (RFC 7950 §7.15): the RFC 8040 "
            "§3.5.3 data resource identifier /module:list=key/action. Mutually exclusive with --rpc. "
            "Needs --context containing that instance. Default direction: input"
        ),
    )
    validate_parser.add_argument(
        "--output",
        action="store_true",
        help=(
            "With --rpc or --action, validate the output instead of the input. "
            "Requires --rpc or --action. Default: input"
        ),
    )
    validate_parser.add_argument(
        "--context",
        type=Path,
        default=None,
        metavar="FILE",
        help=(
            "With --rpc or --action, JSON or YAML server data. Validated against the module first "
            '(errors carry "document": "context"), then joined to the operation node '
            "(RFC 7950 §6.4.1) so must and leafref can reach it. Required with --action. Default: none"
        ),
    )
    validate_parser.add_argument(
        "--features",
        default=None,
        metavar="JSON",
        help=(
            'Enabled features as a JSON object {"module": ["feature", ...]}, '
            "or null to enable every declared feature (the default)"
        ),
    )
    validate_parser.add_argument(
        "--anydata-validation",
        choices=("off", "complete", "candidate"),
        default="off",
        help=(
            "Optional draft-ietf-netmod-yang-anydata-validation: validate JSON under "
            "anydata using extra modules (RFC 7951 names). Default: off. "
            "When enabled, modules are taken from --anydata-module and/or every "
            "*.yang file in --include-path and the host file's directory."
        ),
    )
    validate_parser.add_argument(
        "--anydata-module",
        type=Path,
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "Additional .yang file for the anydata module map (repeatable). "
            "If omitted, all *.yang files in --include-path and the host directory "
            "are loaded (unparseable files are skipped with a warning)."
        ),
    )

    convert_parser = subparsers.add_parser(
        "convert",
        parents=[path_parent],
        help="Export JSON Schema with x-yang, or JSON-LD",
        description=(
            "Write JSON Schema (2020-12) with x-yang, or a JSON-LD context/vocabulary.\n"
            "Default path: <stem>.yang.json beside the input."
        ),
        formatter_class=_CliHelpFormatter,
        epilog=(
            "examples:\n"
            "  xyang convert --help\n"
            "  xyang convert -h\n"
            "  xyang convert module.yang\n"
            "  xyang convert module.yang -o module.yang.json\n"
            "  xyang convert --include-path ./modules module.yang -o out.yang.json"
        ),
    )
    convert_parser.add_argument("yang_file", type=Path, help="Path to .yang file")
    convert_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Output file (default: <stem>.yang.json, .context.jsonld, or .vocab.jsonld beside the input). "
            "An explicit path is used exactly as given"
        ),
    )
    convert_parser.add_argument(
        "--schema-id", metavar="URI", default=None,
        help="Schema resource $id (default: the YANG namespace); does not change x-yang.namespace",
    )
    convert_parser.add_argument("--native-json", action="store_true",
                                help="Export int64/uint64 as integers and decimal64 as numbers (default: RFC 7951 strings)")
    convert_parser.add_argument("--no-x-yang", dest="x_yang", action="store_false",
                                help="Omit xYang annotations (x-yang, x-fraction-digits): a plain JSON Schema that cannot be converted back to YANG")
    jsonld = convert_parser.add_mutually_exclusive_group()
    jsonld.add_argument("--jsonld", action="store_true", help="Export a JSON-LD 1.1 context instead of JSON Schema")
    jsonld.add_argument("--jsonld-vocab", action="store_true", help="Export a JSON-LD vocabulary instead of JSON Schema")
    for command in (validate_parser, convert_parser):
        command.add_argument("--no-jsonld", action="store_false", dest="allow_jsonld", default=True,
                             help="Reject JSON-LD annotation keywords (allowed by default)")
        command.add_argument("--no-json-schema-annotations", action="store_false", dest="allow_json_schema", default=True,
                             help="Reject JSON Schema $ annotation keywords (allowed by default)")
    return parser


def command_parsers(parser: argparse.ArgumentParser | None = None) -> dict[str, argparse.ArgumentParser]:
    """Subcommand name to parser, in registry order. Tests enumerate help from this."""
    parser = build_parser() if parser is None else parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise RuntimeError("xyang CLI registered no subcommands")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.cmd is None:
        parser.print_help()
        return 0

    if args.cmd == "parse":
        from xyang import parse_yang_file

        p = Path(args.yang_file)
        if not p.exists():
            print(f"Error: file not found: {p}", file=sys.stderr)
            return 1
        try:
            module = parse_yang_file(str(p), include_path=_include_path_from_args(args))
            print(f"Module: {module.name}")
            print(f"  yang-version: {module.yang_version}")
            print(f"  namespace: {module.namespace}")
            print(f"  prefix: {module.prefix}")
            if module.organization:
                print(f"  organization: {module.organization}")
            print(f"  typedefs: {len(module.typedefs)}")
            print(f"  top-level statements: {len(module.statements)}")
        except _CLI_ERRORS as e:
            _print_cli_error(e)
            return 1
        return 0

    if args.cmd == "validate":
        from xyang import parse_yang_file, YangValidator
        from xyang.ext.anydata_validation import AnydataValidationMode
        from xyang.validator import ValidatorExtension

        p = Path(args.yang_file)
        if not p.exists():
            print(f"Error: file not found: {p}", file=sys.stderr)
            return 2
        if args.emit_path is not None and args.emit_config is None:
            parser.error("--emit-path requires --emit-config")
        if args.emit_config and (args.rpc is not None or args.action is not None):
            parser.error("--emit-config applies only to datastore data")
        flat = args.input_format == "flat"
        data_files = args.data_files
        data_path = data_files[0] if data_files else None
        additional = data_files[1:]
        if additional and (
            flat or args.rpc is not None or args.action is not None
            or Path("-") in data_files
            or any(path.suffix.lower() in (".yaml", ".yml") for path in data_files)
        ):
            print("Error: multiple input files require named JSON datastore files", file=sys.stderr)
            return 2
        if flat and (args.native_json or args.canonical or args.rpc is not None or args.action is not None):
            print("Error: --input-format flat applies to datastore data and uses RFC 7951 values", file=sys.stderr)
            return 2
        if args.rpc is not None and args.action is not None:
            print("Error: --rpc and --action are mutually exclusive", file=sys.stderr)
            return 2
        if args.rpc is None and args.action is None and (args.output or args.context is not None):
            print("Error: --output and --context apply only together with --rpc or --action", file=sys.stderr)
            return 2
        try:
            include_path = _include_path_from_args(args)
            features = _features_arg(args.features)
            operation: dict[str, Any] = {}
            if args.rpc is not None or args.action is not None:
                target = {"rpc": args.rpc} if args.rpc is not None else {"action": args.action}
                operation = {**target, "direction": "output" if args.output else "input"}
                if args.context is not None:
                    if not args.context.exists():
                        print(f"Error: file not found: {args.context}", file=sys.stderr)
                        return 2
                    operation["context"] = _load_instance_data(args.context)
            module = parse_yang_file(str(p), include_path=include_path)
            validator = YangValidator(module, enabled_features_by_module=features)
            if args.anydata_validation != "off":
                extra_paths: list[Path] = list(args.anydata_module)
                for ep in extra_paths:
                    if not ep.exists():
                        print(f"Error: file not found: {ep}", file=sys.stderr)
                        return 2
                modules = _load_anydata_module_map(
                    p.resolve(),
                    module,
                    include_path,
                    extra_paths,
                )
                if len(modules) < 2 and not extra_paths:
                    print(
                        "Warning: --anydata-validation enabled but no extra modules "
                        "were loaded; use --include-path or --anydata-module",
                        file=sys.stderr,
                    )
                mode = (
                    AnydataValidationMode.COMPLETE
                    if args.anydata_validation == "complete"
                    else AnydataValidationMode.CANDIDATE
                )
                validator.enable_extension(
                    ValidatorExtension.ANYDATA_VALIDATION,
                    modules=modules,
                    mode=mode,
                )
            if flat:
                if data_path is not None and data_path != Path("-"):
                    raw = data_path.read_text(encoding="utf-8")
                else:
                    raw = sys.stdin.read()
                result = validator.validate_flat(
                    raw, allow_jsonld=args.allow_jsonld, allow_json_schema=args.allow_json_schema,
                )
                if args.emit_config:
                    for issue in result["warnings"]:
                        print(f"Warning: {issue['path']}: {issue['message']}", file=sys.stderr)
                    if not result["valid"]:
                        print(_json_validation_report(result), file=sys.stderr)
                        return 1
                    from .encoding.instance import decode_flat
                    from .config import emit_config, write_config
                    data, _ = decode_flat(raw, module)
                    write_config(emit_config(module, data, args.emit_config, features=features), args.emit_path)
                    return 0
                if args.format == "json":
                    print(_json_validation_report(result))
                elif result["valid"]:
                    print("Valid.")
                else:
                    print("Validation failed:", file=sys.stderr)
                    for issue in result["errors"]:
                        location = f"line {issue['line']}: " if "line" in issue else ""
                        print(f"  {location}{issue['path']}: {issue['message']}", file=sys.stderr)
                for issue in result["warnings"]:
                    location = f"line {issue['line']}: " if "line" in issue else ""
                    print(f"Warning: {location}{issue['path']}: {issue['message']}", file=sys.stderr)
                return 0 if result["valid"] else 1

            yaml_input = False
            if data_path is not None and data_path != Path("-"):
                if not data_path.exists():
                    print(f"Error: file not found: {data_path}", file=sys.stderr)
                    return 2
                yaml_input = data_path.suffix.lower() in (".yaml", ".yml")
                data = _load_instance_data(data_path)
                if additional:
                    if not isinstance(data, dict):
                        raise ValueError(f"{data_path}: expected an object")
                    qualified = {
                        name.split(":", 1)[1] for name in data
                        if isinstance(name, str) and ":" in name
                    }
                    for extra_path in additional:
                        fragment = _load_instance_data(extra_path)
                        if not isinstance(fragment, dict):
                            raise ValueError(f"{extra_path}: expected an object")
                        for name, value in fragment.items():
                            _, separator, local = name.partition(":") if isinstance(name, str) else ("", "", "")
                            if name in data or (local in data if separator else name in qualified):
                                raise ValueError(f"{extra_path}: duplicate top-level member {name!r}")
                            data[name] = value
                            if separator:
                                qualified.add(local)
            else:
                data = json.load(sys.stdin)
            native_json = args.native_json or yaml_input
            if args.canonical:
                operation["canonical"] = True
            if args.emit_config:
                result = validator.validate_detailed(data, native_json=native_json, allow_jsonld=args.allow_jsonld,
                    allow_json_schema=args.allow_json_schema, **operation)
                for warning in result["warnings"]:
                    print(f"Warning: {warning['path']}: {warning['message']}", file=sys.stderr)
                if not result["valid"]:
                    print(_json_validation_report(result), file=sys.stderr)
                    return 1
                from .config import emit_config, write_config
                write_config(emit_config(module, data, args.emit_config, native_json=native_json, features=features), args.emit_path)
                return 0
            output_format = args.format or ("json" if yaml_input else "text")
            if output_format == "json":
                result = validator.validate_detailed(data, native_json=native_json, allow_jsonld=args.allow_jsonld, allow_json_schema=args.allow_json_schema, **operation)
                for warning in result["warnings"]:
                    print(f"Warning: {warning['path']}: {warning['message']}", file=sys.stderr)
                print(_json_validation_report(result))
                return 0 if result["valid"] else 1
            is_valid, errors, warnings = validator.validate(data, native_json=native_json, allow_jsonld=args.allow_jsonld, allow_json_schema=args.allow_json_schema, **operation)
            if is_valid:
                print("Valid.")
                for w in warnings:
                    print(f"  Warning: {w}")
                return 0
            print("Validation failed:", file=sys.stderr)
            for e in errors:
                print(f"  {e}", file=sys.stderr)
            return 1
        except _CLI_ERRORS as e:
            _print_cli_error(e)
            return 2

    if args.cmd == "convert":
        if (args.jsonld or args.jsonld_vocab) and (args.schema_id is not None or args.native_json or not args.x_yang or not args.allow_jsonld or not args.allow_json_schema):
            parser.error("JSON-LD output cannot be combined with JSON Schema export options")
        from xyang.parser import YangParser
        from xyang.json import schema_to_yang_json

        p = Path(args.yang_file)
        if not p.exists():
            print(f"Error: file not found: {p}", file=sys.stderr)
            return 1
        out = args.output
        if out is None:
            out = p.with_suffix(".context.jsonld" if args.jsonld else ".vocab.jsonld" if args.jsonld_vocab else ".yang.json")
        else:
            out = Path(out)
        try:
            include_path = tuple(Path(p) for p in _include_path_from_args(args))
            yang_parser = YangParser(expand_uses=False, include_path=include_path)
            module = yang_parser.parse_file(p)
            if args.jsonld or args.jsonld_vocab:
                from xyang.json import generate_jsonld_context, generate_jsonld_vocab
                document = generate_jsonld_context(module) if args.jsonld else generate_jsonld_vocab(module)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            else:
                schema_to_yang_json(module, output_path=out, schema_id=args.schema_id,
                                    allow_jsonld=args.allow_jsonld, allow_json_schema=args.allow_json_schema, native_json=args.native_json,
                                    x_yang=args.x_yang)
            print(f"Wrote {out}")
        except YangExportError as e:
            _print_cli_error(e)
            return 2
        except _CLI_ERRORS as e:
            _print_cli_error(e)
            return 1
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
