import { readFileSync, mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve, join } from "node:path";
import { spawnSync } from "node:child_process";
import { build } from "esbuild";
import { beforeAll, afterAll, describe, it, expect } from "vitest";
import { parseYangFile, YangParser } from "../src/parser";
import { emitConfig, type ConfigTarget } from "../src/config";
import { parseValidateArgs } from "../src/cli/args";

const fixtures = resolve(import.meta.dirname, "../../tests/fixtures/config");
const modulePath = join(fixtures, "model.yang");
const module = parseYangFile(modulePath);
const scenarios = JSON.parse(readFileSync(join(fixtures, "scenarios.json"), "utf8")) as {
  name: string; data: unknown; native_json?: boolean; features?: Record<string, string[]>
}[];
const targets: [ConfigTarget, string][] = [["c", "h"], ["zig", "zig"], ["rust", "rs"]];

describe.each(targets)("%s config snapshots", (target, extension) => {
  it.each(scenarios)("$name", scenario => {
    const data = structuredClone(scenario.data);
    const features = scenario.features ? Object.fromEntries(Object.entries(scenario.features).map(([k, v]) => [k, new Set(v)])) : undefined;
    expect(emitConfig(module, data, target, { nativeJson: scenario.native_json, features })).toBe(readFileSync(join(fixtures, `${scenario.name}.${extension}`), "utf8"));
    expect(data).toEqual(scenario.data);
  });
});

it.each([
  ["--emit-path=config.zig"], ["--emit-config=cpp"], ["--emit-config=zig", "--rpc=operation"]
])("rejects config usage %j", (...args) => {
  expect(() => parseValidateArgs([modulePath, ...args])).toThrow();
});

it.each([
  ['leaf x { type union { type uint8; type string; } }', { x: "text" }, "unsupported config type union"],
  ['leaf a-b { type string; } leaf a_b { type string; }', { "a-b": "x", a_b: "y" }, "identifier collision"],
  ['leaf a { type string; } leaf A { type string; }', { a: "x", A: "y" }, "identifier collision"]
])("rejects unsupported config %s", (body, data, error) => {
  const schema = new YangParser().parseString(`module m { namespace "urn:m"; prefix m; ${body} }`);
  expect(() => emitConfig(schema, data, "rust")).toThrow(error as string);
});

describe("config CLI", () => {
  const directory = mkdtempSync(join(tmpdir(), "xyang-config-"));
  const cli = join(directory, "cli.mjs");
  beforeAll(async () => {
    await build({ entryPoints: [resolve(import.meta.dirname, "../src/cli.ts")], bundle: true, platform: "node", format: "esm", outfile: cli, logLevel: "silent" });
  });
  afterAll(() => rmSync(directory, { recursive: true, force: true }));
  const run = (args: string[], input = "{}") => spawnSync(process.execPath, [cli, "validate", modulePath, ...args], { encoding: "utf8", input });
  it("writes source alone to stdout", () => {
    const result = run(["--emit-config=zig"]);
    expect(result.status, result.stderr).toBe(0);
    expect(result.stdout).toBe(readFileSync(join(fixtures, "defaults.zig"), "utf8"));
    expect(result.stderr).toBe("");
  });
  it("writes the requested destination", () => {
    const path = join(directory, "config.h");
    writeFileSync(path, "old");
    const result = run(["--emit-config=c", "--emit-path", path]);
    expect(result.status, result.stderr).toBe(0);
    expect(result.stdout).toBe("");
    expect(readFileSync(path, "utf8")).toBe(readFileSync(join(fixtures, "defaults.h"), "utf8"));
  });
  it("preserves the destination after invalid input", () => {
    const path = join(directory, "config.rs");
    writeFileSync(path, "old");
    const result = run(["--emit-config=rust", "--emit-path", path], '{"server":{"port":-1}}');
    expect(result.status).toBe(1);
    expect(result.stdout).toBe("");
    expect(JSON.parse(result.stderr).valid).toBe(false);
    expect(readFileSync(path, "utf8")).toBe("old");
  });
  it("preserves the destination after generation fails", () => {
    const schema = join(directory, "unsupported.yang");
    writeFileSync(schema, 'module m { namespace "urn:m"; prefix m; leaf x { type union { type uint8; type string; } } }');
    const path = join(directory, "unsupported.zig");
    writeFileSync(path, "old");
    const result = spawnSync(process.execPath, [cli, "validate", schema, "--emit-config=zig", "--emit-path", path], { encoding: "utf8", input: '{"x":"value"}' });
    expect(result.status).not.toBe(0);
    expect(result.stdout).toBe("");
    expect(result.stderr).toContain("unsupported config type union");
    expect(readFileSync(path, "utf8")).toBe("old");
  });
  it("emits flat input", () => {
    const result = run(["--emit-config=zig", "--emit-path=-", "--input-format=flat"], "server.port=42");
    expect(result.status, result.stderr).toBe(0);
    expect(result.stdout).toContain("pub const port: u16 = 42;");
  });
});


it("rejects an invalid inherited default", () => {
  const schema = new YangParser().parseString('module m { namespace "urn:m"; prefix m; typedef port { type uint8; default 256; } leaf x { type port; } }');
  expect(() => emitConfig(schema, {}, "zig")).toThrow("invalid schema default");
});

it("uses when to control emission and defaults", () => {
  const schema = new YangParser().parseString(`module m { namespace "urn:m"; prefix m; leaf gate { type string; } leaf x { when "../gate = 'yes'"; type uint8; default 3; } }`);
  expect(emitConfig(schema, { gate: "yes" }, "zig")).toContain("pub const x: u8 = 3;");
  expect(emitConfig(schema, { gate: "no" }, "zig")).not.toContain("pub const x");
  expect(() => emitConfig(schema, { gate: "no", x: 4 }, "zig")).toThrow("not allowed by when");
});
