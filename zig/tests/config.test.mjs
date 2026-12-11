// Source snapshots shared with the Python and TypeScript emitters, plus CLI contracts.
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { test, after } from "node:test";

const binary = fileURLToPath(new URL("../zig-out/bin/xyang-zig", import.meta.url));
const fixtures = fileURLToPath(new URL("../../tests/fixtures/config/", import.meta.url));
const model = join(fixtures, "model.yang");
const directory = mkdtempSync(join(tmpdir(), "xyang-zig-config-"));
after(() => rmSync(directory, { recursive: true, force: true }));
const run = (args, input = "{}", schema = model) => spawnSync(binary, ["validate", schema, ...args], { encoding: "utf8", input });

for (const scenario of JSON.parse(readFileSync(join(fixtures, "scenarios.json"), "utf8"))) {
  for (const [target, extension] of [["c", "h"], ["zig", "zig"], ["rust", "rs"]]) {
    test(`${target}: ${scenario.name}`, () => {
      const args = [`--emit-config=${target}`];
      if (scenario.native_json) args.push("--native-json");
      if (scenario.features) args.push("--features", JSON.stringify(scenario.features));
      const result = run(args, JSON.stringify(scenario.data));
      assert.equal(result.status, 0, result.stderr);
      assert.equal(result.stderr, "");
      assert.equal(result.stdout, readFileSync(join(fixtures, `${scenario.name}.${extension}`), "utf8"));
    });
  }
}

test("file destination replaces an existing file without a stdout report", () => {
  const destination = join(directory, "config.zig");
  writeFileSync(destination, "old");
  const result = run(["--emit-config", "zig", "--emit-path", destination]);
  assert.equal(result.status, 0, result.stderr);
  assert.equal(result.stdout, "");
  assert.equal(readFileSync(destination, "utf8"), readFileSync(join(fixtures, "defaults.zig"), "utf8"));
});

test("invalid data preserves destination and keeps stdout empty", () => {
  const destination = join(directory, "invalid.zig");
  writeFileSync(destination, "old");
  const result = run(["--emit-config=zig", "--emit-path", destination, "--format=json"], '{"server":{"port":-1}}');
  assert.equal(result.status, 1);
  assert.equal(result.stdout, "");
  assert.match(result.stderr, /Validation failed/);
  assert.equal(readFileSync(destination, "utf8"), "old");
});

for (const [name, body, input, message] of [
  ["unsupported type", 'leaf x { type union { type uint8; type string; } }', '{"x":"text"}', /unsupported config type union/],
  ["invalid inherited default", 'typedef port { type uint8; default 256; } leaf x { type port; }', '{}', /invalid schema default/],
  ["namespace collision", 'container x { presence enabled; leaf present { type boolean; } }', '{"x":{"present":true}}', /identifier collision/],
]) {
  test(`${name} fails before replacing the destination`, () => {
    const schema = join(directory, name + ".yang");
    const destination = join(directory, name + ".zig");
    writeFileSync(schema, `module m { namespace "urn:m"; prefix m; ${body} }`);
    writeFileSync(destination, "old");
    const result = run(["--emit-config=zig", "--emit-path", destination], input, schema);
    assert.equal(result.status, 2, result.stderr);
    assert.match(result.stderr, message);
    assert.equal(result.stdout, "");
    assert.equal(readFileSync(destination, "utf8"), "old");
  });
}

test("when controls emission and defaults", () => {
  const schema = join(directory, "when.yang");
  writeFileSync(schema, `module m { namespace "urn:m"; prefix m; leaf gate { type string; } leaf x { when "../gate = 'yes'"; type uint8; default 3; } }`);
  const yes = run(["--emit-config=zig"], '{"gate":"yes"}', schema);
  assert.equal(yes.status, 0, yes.stderr);
  assert.match(yes.stdout, /pub const x: u8 = 3;/);
  const no = run(["--emit-config=zig"], '{"gate":"no"}', schema);
  assert.equal(no.status, 0, no.stderr);
  assert.doesNotMatch(no.stdout, /pub const x/);
  const invalid = run(["--emit-config=zig"], '{"gate":"no","x":4}', schema);
  assert.equal(invalid.status, 1, invalid.stderr);
  assert.match(invalid.stderr, /condition evaluates to false/);
});

for (const args of [["--emit-path=config.zig"], ["--emit-config=cpp"], ["--emit-config=zig", "--rpc=operation"]]) {
  test(`usage error: ${args.join(" ")}`, () => {
    const result = run(args);
    assert.equal(result.status, 2, result.stderr);
    assert.equal(result.stdout, "");
  });
}

test("flat input can emit nested Zig constants to explicit stdout", () => {
  const result = run(["--emit-config=zig", "--emit-path=-", "--input-format=flat"], "server.port=42");
  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /pub const server = struct/);
  assert.match(result.stdout, /pub const port: u16 = 42;/);
});
