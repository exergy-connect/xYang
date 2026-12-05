import { emitConfig, writeConfig } from "./config";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import process from "node:process";
import { decodeFlat, FlatInputError, flatSourceLine } from "./encoding/instance";
import { AnydataValidationMode } from "./ext/anydata_validation";
import { parseYangFile, YangParser } from "./parser";
import { ValidatorExtension } from "./validator/validator-extension";
import { YangValidator } from "./validator/yang-validator";
import type { ValidateCallOptions, ValidationIssue } from "./validator/yang-validator";
import { generateJsonSchema, generateJsonldContext, generateJsonldVocab } from "./json";
import { YangExportError } from "./core/errors";
import {
  CliUsageError,
  commandByName,
  formatCommandHelp,
  formatGlobalHelp,
  parseCommonArgs,
  parseConvertArgs,
  parseValidateArgs,
  requestsHelp
} from "./cli/args";
import { loadAnydataModules } from "./cli/load-anydata-modules";

function leadingHelp(args: readonly string[]): boolean {
  for (const arg of args) {
    if (arg === "--help" || arg === "-h") {
      return true;
    }
    if (!arg.startsWith("-") || arg === "-") {
      return false;
    }
  }
  return false;
}

function featureSets(features: Record<string, string[]> | null): Record<string, Set<string>> | undefined {
  if (features == null) {
    return undefined;
  }
  return Object.fromEntries(Object.entries(features).map(([name, feats]) => [name, new Set(feats)]));
}

function writeJsonWarnings(warnings: ValidationIssue[]): void {
  for (const issue of warnings) {
    process.stderr.write(`Warning: ${issue.path}: ${issue.message}\n`);
  }
}

function runValidate(rest: string[]): number {
  const { emitConfig: configTarget, emitPath, includePaths, positional, anydataValidation, anydataModulePaths, format, flat, features, nativeJson, canonical, rpc, action, output, contextFile, allowJsonld, allowJsonSchema } =
    parseValidateArgs(rest);
  const yangFile = positional[0];
  if (!yangFile) {
    throw new Error("Missing <file.yang>");
  }
  if (!existsSync(yangFile)) {
    throw new Error(`file not found: ${yangFile}`);
  }

  let operation: ValidateCallOptions = {};
  if (rpc !== undefined || action !== undefined) {
    operation = { ...(rpc !== undefined ? { rpc } : { action }), direction: output ? "output" : "input" };
    if (contextFile !== undefined) {
      if (!existsSync(contextFile)) {
        throw new Error(`file not found: ${contextFile}`);
      }
      operation.context = JSON.parse(readFileSync(contextFile, "utf-8"));
    }
  }

  const parseOpts = includePaths.length > 0 ? { includePath: includePaths } : {};
  const module = parseYangFile(yangFile, parseOpts);
  const enabled = featureSets(features);
  const validator = new YangValidator(module, enabled ? { enabledFeaturesByModule: enabled } : {});

  if (anydataValidation !== "off") {
    for (const path of anydataModulePaths) {
      if (!existsSync(path)) {
        throw new Error(`file not found: ${path}`);
      }
    }
    const modules = loadAnydataModules({
      hostPath: resolve(yangFile),
      hostModule: module,
      includePaths,
      extraModulePaths: anydataModulePaths,
      parseOpts
    });
    if (modules.length < 2 && anydataModulePaths.length === 0) {
      process.stderr.write(
        "Warning: --anydata-validation enabled but no extra modules were loaded; " +
          "use --include-path or --anydata-module\n"
      );
    }
    const mode =
      anydataValidation === "complete" ? AnydataValidationMode.COMPLETE : AnydataValidationMode.CANDIDATE;
    validator.enableExtension(ValidatorExtension.ANYDATA_VALIDATION, { modules, mode });
  }

  let raw: string;
  const dataArg = positional[1];
  if (dataArg && dataArg !== "-") {
    if (!existsSync(dataArg)) {
      throw new Error(`file not found: ${dataArg}`);
    }
    raw = readFileSync(dataArg, "utf-8");
  } else {
    raw = readFileSync(0, "utf-8");
  }
  if (flat) {
    type FlatIssue = { path: string; code: string; message: string; line?: number };
    let report: { valid: boolean; errors: FlatIssue[] };
    const printIssue = (issue: FlatIssue) =>
      `${issue.line === undefined ? "" : `line ${issue.line}: `}${issue.path}: ${issue.message}`;
    try {
      const { data, lines } = decodeFlat(raw, module);
      const detailed = validator.validateDetailed(data, { allowJsonld, allowJsonSchema });
      const locate = ({ path, code, message }: ValidationIssue): FlatIssue =>
        ({ path, code, message, line: flatSourceLine(lines, path) });
      report = { valid: detailed.valid, errors: detailed.errors.map(locate) };
      for (const warning of detailed.warnings) process.stderr.write(`Warning: ${printIssue(locate(warning))}\n`);
    } catch (error) {
      if (!(error instanceof FlatInputError)) throw error;
      const { line, path, code, message } = error;
      report = { valid: false, errors: [{ line, path, code, message }] };
    }
    if (configTarget) {
      if (!report.valid) {
        process.stderr.write(`${JSON.stringify(report)}\n`);
        return 1;
      }
      writeConfig(emitConfig(module, decodeFlat(raw, module).data, configTarget, { features: enabled }), emitPath);
      return 0;
    }
    if (format === "json") {
      process.stdout.write(`${JSON.stringify(report)}\n`);
    } else if (report.valid) {
      process.stdout.write("Valid.\n");
    } else {
      process.stderr.write("Validation failed:\n");
      for (const issue of report.errors) process.stderr.write(`  ${printIssue(issue)}\n`);
    }
    return report.valid ? 0 : 1;
  }
  let data: unknown = JSON.parse(raw);
  const additionalDataFiles = positional.slice(2);
  if (additionalDataFiles.length > 0) {
    if (data === null || typeof data !== "object" || Array.isArray(data)) {
      throw new CliUsageError(`${dataArg}: expected an object`);
    }
    const members = new Map(Object.entries(data));
    const qualified = new Set([...members.keys()].filter(name => name.includes(":")).map(name => name.slice(name.indexOf(":") + 1)));
    for (const path of additionalDataFiles) {
      const fragment: unknown = JSON.parse(readFileSync(path, "utf-8"));
      if (fragment === null || typeof fragment !== "object" || Array.isArray(fragment)) {
        throw new CliUsageError(`${path}: expected an object`);
      }
      for (const [name, value] of Object.entries(fragment)) {
        const colon = name.indexOf(":");
        const local = name.slice(colon + 1);
        if (members.has(name) || (colon >= 0 ? members.has(local) : qualified.has(name))) {
          throw new CliUsageError(`${path}: duplicate top-level member ${JSON.stringify(name)}`);
        }
        members.set(name, value);
        if (colon >= 0) qualified.add(local);
      }
    }
    data = Object.fromEntries(members);
  }
  if (configTarget) {
    const detailed = validator.validateDetailed(data, { nativeJson, canonical, allowJsonld, allowJsonSchema });
    writeJsonWarnings(detailed.warnings);
    if (!detailed.valid) {
      process.stderr.write(`${JSON.stringify({ valid: false, errors: detailed.errors })}\n`);
      return 1;
    }
    writeConfig(emitConfig(module, data, configTarget, { nativeJson, features: enabled }), emitPath);
    return 0;
  }
  if (format === "json") {
    const detailed = validator.validateDetailed(data, { nativeJson, canonical, allowJsonld, allowJsonSchema, ...operation });
    writeJsonWarnings(detailed.warnings);
    const report = {
      valid: detailed.valid,
      errors: detailed.errors.map((issue) => ({
        ...(issue.document ? { document: issue.document } : {}),
        path: issue.path,
        code: issue.code,
        message: issue.message
      }))
    };
    process.stdout.write(`${JSON.stringify(report)}\n`);
    return detailed.valid ? 0 : 1;
  }

  const result = validator.validate(data, { nativeJson, canonical, allowJsonld, allowJsonSchema, ...operation });
  if (result.warnings?.length) {
    for (const line of result.warnings) {
      process.stderr.write(`Warning: ${line}\n`);
    }
  }
  if (!result.isValid) {
    process.stderr.write("Validation failed:\n");
    for (const line of result.errors) {
      process.stderr.write(`  ${line}\n`);
    }
    return 1;
  }
  process.stdout.write("Valid.\n");
  return 0;
}

function main(argv: string[]): number {
  const args = argv.slice(2);
  if (args.length === 0 || leadingHelp(args)) {
    process.stdout.write(formatGlobalHelp());
    return 0;
  }

  const [command, ...rest] = args;
  if (!command || command.startsWith("-")) {
    throw new CliUsageError(command ? `unrecognized argument: ${command}` : "Missing command");
  }
  const spec = commandByName(command);
  if (!spec) {
    throw new CliUsageError(`Unknown command: ${command}`);
  }
  if (requestsHelp(spec.options, rest)) {
    process.stdout.write(formatCommandHelp(spec));
    return 0;
  }

  if (command === "parse") {
    const { includePaths, positional } = parseCommonArgs(rest, "parse");
    const file = positional[0];
    if (!file) {
      throw new Error("Missing <file.yang>");
    }
    const parseOpts = includePaths.length > 0 ? { includePath: includePaths } : {};
    const module = parseYangFile(file, parseOpts);
    process.stdout.write(`${module.name}\n`);
    return 0;
  }

  if (command === "validate") {
    try {
      return runValidate(rest);
    } catch (error) {
      process.stderr.write(`${(error as Error).message}\n`);
      return 2;
    }
  }

  if (command === "convert") {
    const { includePaths, positional, ...options } = parseConvertArgs(rest);
    const file = positional[0];
    if (!file) {
      throw new Error("Missing <file.yang>");
    }
    const module = new YangParser({ expandUses: false, includePath: includePaths }).parseFile(file);
    let schema: Record<string, unknown>;
    try {
      schema = options.jsonld ? generateJsonldContext(module) : options.jsonldVocab ? generateJsonldVocab(module) : generateJsonSchema(module, options).schema;
    } catch (error) {
      if (!(error instanceof YangExportError)) {
        throw error;
      }
      process.stderr.write(`${error.message}\n`);
      return 2;
    }
    process.stdout.write(`${JSON.stringify(schema, null, 2)}\n`);
    return 0;
  }

  throw new Error(
    `CLI command ${command} is registered but not implemented. Wire it in main() next to the registry entry in cli/args.ts.`
  );
}

/**
 * Exit only after stdout and stderr have been handed to the OS.
 *
 * `process.stdout.write` of a large JSON Schema fills the pipe buffer and
 * returns while the rest sits in the stream (Node's pipe highWaterMark is
 * 64 KiB). `process.exit` right after that drops the tail, so piped
 * `convert` output is truncated. `stream.end` runs its callback once that
 * buffer has been written.
 */
function finish(code: number): void {
  const streams = [process.stdout, process.stderr];

  let pending = streams.length;
  let exited = false;
  const exit = (): void => {
    if (exited) {
      return;
    }
    exited = true;
    process.exit(code);
  };

  for (const stream of streams) {
    let settled = false;
    const done = (): void => {
      if (settled) {
        return;
      }
      settled = true;
      pending -= 1;
      if (pending === 0) {
        exit();
      }
    };
    stream.once("error", done);
    stream.end(done);
  }
}

try {
  finish(main(process.argv));
} catch (error) {
  process.stderr.write(`${(error as Error).message}\n`);
  finish(error instanceof CliUsageError ? 2 : 1);
}
