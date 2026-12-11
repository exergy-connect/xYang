//! Source constants from validated datastore values, matching Python/TypeScript.
const std = @import("std");
const ast = @import("ast.zig");
const mod = @import("module.zig");
const jv = @import("json_value.zig");
const instance = @import("encoding/instance.zig");
const rfc = @import("encoding/rfc7951.zig");
const features = @import("if_feature_eval.zig");
const tc = @import("validator/type_checker.zig");
const xpath = @import("xpath/xpath.zig");
const xpath_utils = @import("xpath/utils.zig");
const schema_nav = @import("xpath/schema_nav.zig");
const A = std.mem.Allocator;
const S = ast.Statement;
const Val = jv.Val;

pub const Target = enum { c, zig, rust };
const Constant = struct { path: []const u8, kind: []const u8, value: Val, array: bool = false };
pub const Options = struct { native_json: bool = false, enabled_features: ?*const features.EnabledFeatures = null };
const Error = tc.Error || error{Config};

pub const Generator = struct {
    a: A,
    module: *mod.Module,
    message: []const u8 = "",
    enabled: features.EnabledFeatures = .empty,
    constants: std.ArrayList(Constant) = .empty,
    xpath_index: schema_nav.Index = .{},

    fn fail(self: *Generator, path: []const u8, comptime fmt: []const u8, args: anytype) Error {
        self.message = self.a.print("/{s}: {s}", .{ path, self.a.print(fmt, args) catch return error.OutOfMemory }) catch return error.OutOfMemory;
        return error.Config;
    }

    fn active(self: *Generator, s: *const S) Error!bool {
        return features.ifFeaturesSatisfied(self.a, s.if_features.items, self.module, &self.enabled, s.included_from);
    }

    fn children(self: *Generator, statements: []const *S, obj: *const jv.Object, keys: *rfc.MemberKeys, parent_node: *const xpath.Node, root_node: *const xpath.Node, path: []const u8) Error![]const *S {
        var result: std.ArrayList(*S) = .empty;
        for (statements) |s| {
            if (!try self.active(s)) continue;
            switch (s.kind()) {
                .choice => {
                    var selected: std.ArrayList(*S) = .empty;
                    for (s.data.choice.cases.items) |case| {
                        for (try self.children(case.statements.items, obj, keys, parent_node, root_node, path)) |child| {
                            if (try keys.present(obj, child)) {
                                try selected.append(self.a, case);
                                break;
                            }
                        }
                    }
                    const choice_path = if (path.len == 0) s.name else try self.a.print("{s}/{s}", .{ path, s.name });
                    if (!try self.whenActive(s, parent_node, parent_node, root_node, choice_path, selected.items.len > 0)) continue;
                    if (selected.items.len == 0) if (s.data.choice.default) |default| {
                        for (s.data.choice.cases.items) |case| if (std.mem.eql(u8, case.name, default)) try selected.append(self.a, case);
                    };
                    for (selected.items) |case| {
                        if (!try self.active(case)) continue;
                        var has_data = false;
                        for (try self.children(case.statements.items, obj, keys, parent_node, root_node, path)) |child| {
                            if (try keys.present(obj, child)) { has_data = true; break; }
                        }
                        const case_path = if (path.len == 0) case.name else try self.a.print("{s}/{s}", .{ path, case.name });
                        if (try self.whenActive(case, parent_node, parent_node, root_node, case_path, has_data))
                            try result.appendSlice(self.a, try self.children(case.statements.items, obj, keys, parent_node, root_node, path));
                    }
                },
                .case => {
                    const case_path = if (path.len == 0) s.name else try self.a.print("{s}/{s}", .{ path, s.name });
                    if (try self.whenActive(s, parent_node, parent_node, root_node, case_path, false))
                        try result.appendSlice(self.a, try self.children(s.statements.items, obj, keys, parent_node, root_node, path));
                },
                .container, .list, .leaf, .leaf_list, .anydata, .anyxml => try result.append(self.a, s),
                else => {},
            }
        }
        return result.items;
    }

    fn whenActive(self: *Generator, s: *const S, parent_node: *const xpath.Node, current_node: *const xpath.Node, root_node: *const xpath.Node, path: []const u8, present: bool) Error!bool {
        const w = s.when orelse return true;
        const expr = w.ast orelse return self.fail(path, "cannot evaluate empty when expression", .{});
        const node = if (w.evaluate_with_parent_context) parent_node else current_node;
        var ev: xpath.Evaluator = .{ .a = self.a, .schema_index = &self.xpath_index };
        const result = ev.eval(expr, .{ .current = node, .root = root_node }, node) catch |err| switch (err) {
            error.OutOfMemory => return error.OutOfMemory,
            error.XPathEval => return self.fail(path, "error evaluating when expression: {s}", .{ev.message}),
        };
        const allowed = xpath_utils.yangBool(result);
        if (!allowed and present) return self.fail(path, "node is not allowed by when condition", .{});
        return allowed;
    }

    fn walk(self: *Generator, statements: []const *S, obj: *const jv.Object, path: []const u8, parent: []const u8, checker: *tc.TypeChecker, parent_node: *const xpath.Node, root_node: *const xpath.Node) Error!void {
        var keys: rfc.MemberKeys = .{ .a = self.a, .parent_module = parent };
        const nodes = try self.children(statements, obj, &keys, parent_node, root_node, path);
        var recognized: std.StringHashMapUnmanaged(void) = .empty;
        for (nodes) |s| if (try keys.key(s)) |key| try recognized.put(self.a, key, {});
        for (obj.keys()) |key| if (!recognized.contains(key)) return self.fail(path, "unsupported config member: {s}", .{key});
        for (nodes) |s| {
            const name = (try keys.key(s)).?;
            const here = if (path.len == 0) name else try self.a.print("{s}/{s}", .{ path, name });
            const owner = rfc.definingModuleName(s, parent);
            const found = try keys.lookup(obj, s);
            const current_node = try xpath.node.newNode(self.a, if (found.json_key != null) found.value else .null, .{ .stmt = s }, parent_node);
            if (s.kind() == .list and found.json_key != null) {
                for (found.value.array) |entry| {
                    const entry_node = try xpath.node.newNode(self.a, .{ .object = entry.object }, .{ .stmt = s }, parent_node);
                    _ = try self.whenActive(s, parent_node, entry_node, root_node, here, true);
                }
            } else if (!try self.whenActive(s, parent_node, current_node, root_node, here, found.json_key != null)) continue;
            switch (s.kind()) {
                .container => {
                    if (found.json_key != null and s.data.container.presence != null)
                        try self.constants.append(self.a, .{ .path = try self.a.print("{s}/present", .{here}), .kind = "boolean", .value = .{ .bool = true } });
                    if (found.json_key != null or s.data.container.presence == null) {
                        const empty: jv.Object = .empty;
                        try self.walk(s.statements.items, if (found.json_key != null) found.value.object else &empty, here, owner, checker, current_node, root_node);
                    }
                },
                .list => if (found.json_key != null) {
                    try self.constants.append(self.a, .{ .path = try self.a.print("{s}/count", .{here}), .kind = "uint64", .value = .{ .int = found.value.array.len } });
                    for (found.value.array, 0..) |entry, i| {
                        const entry_node = try xpath.node.newNode(self.a, .{ .object = entry.object }, .{ .stmt = s }, parent_node);
                        try self.walk(s.statements.items, entry.object, try self.a.print("{s}/item_{d}", .{ here, i }), owner, checker, entry_node, root_node);
                    }
                },
                .anydata, .anyxml => if (found.json_key != null) {
                    return self.fail(here, "unsupported config node", .{});
                },
                .leaf, .leaf_list => {
                    const array = s.kind() == .leaf_list;
                    const original = if (array) s.data.leaf_list.type else s.data.leaf.type;
                    var t = original orelse return self.fail(here, "missing config type", .{});
                    var inherited: ?[]const u8 = null;
                    var seen: std.AutoHashMapUnmanaged(*const ast.TypeStmt, void) = .empty;
                    while (mod.resolveTypedef(t, self.module)) |resolved| {
                        if (seen.contains(t)) return self.fail(here, "cyclic config type", .{});
                        try seen.put(self.a, t, {});
                        if (inherited == null) inherited = resolved.typedef.data.typedef.default;
                        t = resolved.typedef.data.typedef.type orelse return self.fail(here, "missing config type", .{});
                    }
                    var value = found.value;
                    var from_default = false;
                    if (found.json_key == null or (array and value.array.len == 0)) {
                        if (array) {
                            const defaults = s.data.leaf_list.defaults.items;
                            if ((s.data.leaf_list.min_elements orelse 0) == 0 and (defaults.len > 0 or inherited != null)) {
                                const values = try self.a.alloc(Val, if (defaults.len > 0) defaults.len else 1);
                                for (values, 0..) |*v, i| v.* = .{ .string = if (defaults.len > 0) defaults[i] else inherited.? };
                                value = .{ .array = values };
                                from_default = true;
                            } else if (found.json_key == null) continue;
                        } else if (s.data.leaf.default orelse inherited) |default| {
                            value = .{ .string = default };
                            from_default = true;
                        } else continue;
                    }
                    if (!supported(t.name)) return self.fail(here, "unsupported config type {s}", .{t.name});
                    if (array) {
                        const values = try self.a.alloc(Val, value.array.len);
                        for (value.array, 0..) |v, i| values[i] = try self.decode(v, t.name, original.?, from_default, here, checker);
                        value = .{ .array = values };
                    } else value = try self.decode(value, t.name, original.?, from_default, here, checker);
                    try self.constants.append(self.a, .{ .path = here, .kind = t.name, .value = value, .array = array });
                },
                else => unreachable,
            }
        }
    }

    fn decode(self: *Generator, v: Val, kind: []const u8, t: *const ast.TypeStmt, default: bool, path: []const u8, checker: *tc.TypeChecker) Error!Val {
        const value: Val = if (intWidth(kind) != null) switch (v) {
            .int => v,
            .string => |s| .{ .int = std.fmt.parseInt(i128, s, 10) catch return self.fail(path, "invalid integer default", .{}) },
            else => return self.fail(path, "invalid integer config value", .{}),
        } else if (std.mem.eql(u8, kind, "boolean")) switch (v) {
            .bool => v,
            .string => |s| if (std.mem.eql(u8, s, "true")) .{ .bool = true } else if (std.mem.eql(u8, s, "false")) .{ .bool = false } else return self.fail(path, "invalid boolean default", .{}),
            else => return self.fail(path, "invalid boolean config value", .{}),
        } else if (std.mem.eql(u8, kind, "empty")) .{ .bool = true } else .{ .string = try self.a.print("{f}", .{jv.pyStr(v)}) };
        if (default) {
            const checked: Val = if (std.mem.eql(u8, kind, "decimal64")) .{ .decimal = jv.Decimal.parse(self.a, value.string) catch return self.fail(path, "invalid decimal default", .{}) } else value;
            const issues = try checker.checkWithoutXPath(checked, t);
            if (issues.len > 0) return self.fail(path, "invalid schema default: {s}", .{issues[0].message});
        }
        return value;
    }

    pub fn generate(self: *Generator, data: Val, target: Target, options: Options) Error![]const u8 {
        self.constants = .empty;
        self.enabled = try features.buildEnabledFeatures(self.a, self.module, options.enabled_features);
        var checker: tc.TypeChecker = .{ .a = self.a, .root = self.module, .enabled = &self.enabled, .feature_module = self.module };
        defer checker.deinit();
        var keys: rfc.MemberKeys = .{ .a = self.a, .parent_module = self.module.name };
        var walker: instance.Walk = .{ .a = self.a, .module = self.module, .native = options.native_json, .keys = &keys, .checker = &checker };
        const nodes = try walker.iterDocument(data, null, true);
        const projected = try instance.project(self.a, &keys, nodes.items);
        self.xpath_index = .{};
        const root_node = try xpath.node.newNode(self.a, .{ .object = projected.data }, .{ .module = self.module }, null);
        try self.walk(self.module.statements.items, projected.data, "", self.module.name, &checker, root_node, root_node);
        var output: std.Io.Writer.Allocating = .init(self.a);
        self.render(&output.writer, target) catch |err| switch (err) {
            error.WriteFailed => return error.OutOfMemory,
            error.Config => return error.Config,
            error.OutOfMemory => return error.OutOfMemory,
            error.Unsupported => return error.Unsupported,
            error.Raised => return error.Raised,
        };
        return output.written();
    }

    fn render(self: *Generator, w: *std.Io.Writer, target: Target) (Error || std.Io.Writer.Error)!void {
        try w.writeAll("// Generated by xYang. Do not edit.\n");
        if (target == .c) try w.writeAll("#pragma once\n#include <stdbool.h>\n#include <stdint.h>\n#include <stddef.h>\n");
        if (target == .zig) {
            const root = try self.a.create(Branch);
            root.* = .{};
            for (self.constants.items) |item| {
                var branch = root;
                var segments = std.mem.splitScalar(u8, item.path, '/');
                while (segments.next()) |segment| {
                    if (branch.item != null) return self.fail(item.path, "generated identifier collision", .{});
                    var found: ?*Branch = null;
                    for (branch.children.items) |child| if (std.mem.eql(u8, child.name, segment)) {
                        found = child;
                        break;
                    };
                    if (found == null) {
                        const child = try self.a.create(Branch);
                        child.* = .{ .name = segment };
                        try branch.children.append(self.a, child);
                        found = child;
                    }
                    branch = found.?;
                }
                if (branch.item != null or branch.children.items.len > 0) return self.fail(item.path, "generated identifier collision", .{});
                branch.item = item;
            }
            try renderBranch(w, root, 0);
            return;
        }
        var used: std.StringHashMapUnmanaged(void) = .empty;
        for (self.constants.items) |item| {
            var name: std.Io.Writer.Allocating = .init(self.a);
            try name.writer.writeAll("config_");
            for (item.path) |c| {
                if (c == '/') try name.writer.writeAll("__") else try name.writer.writeByte(if (std.ascii.isAlphanumeric(c) or c == '_') c else '_');
            }
            const id = name.written();
            if (target == .rust) for (id) |*c| {
                c.* = std.ascii.toUpper(c.*);
            };
            if (used.contains(id)) return self.fail(item.path, "generated identifier collision: {s}", .{id});
            try used.put(self.a, id, {});
            const typ = if (intWidth(item.kind)) |width|
                (if (target == .c) try self.a.print("{s}int{s}_t", .{ if (item.kind[0] == 'u') "u" else "", width }) else try self.a.print("{s}{s}", .{ if (item.kind[0] == 'u') "u" else "i", width }))
            else if (std.mem.eql(u8, item.kind, "boolean") or std.mem.eql(u8, item.kind, "empty")) "bool" else switch (target) {
                .c => "char *const",
                .zig => "[]const u8",
                .rust => "&str",
            };
            const n = if (item.array) item.value.array.len else 0;
            switch (target) {
                .c => {
                    try w.print("static const {s} {s}", .{ typ, id });
                    if (item.array) try w.print("[{d}] = {{ ", .{@max(1, n)}) else try w.writeAll(" = ");
                },
                .zig => {
                    try w.print("pub const {s}: ", .{id});
                    if (item.array) try w.print("[{d}]", .{n});
                    try w.print("{s} = ", .{typ});
                    if (item.array) try w.writeAll(".{ ");
                },
                .rust => {
                    try w.print("pub const {s}: ", .{id});
                    if (item.array) try w.print("[{s}; {d}] = [", .{ typ, n }) else try w.print("{s} = ", .{typ});
                },
            }
            if (item.array) {
                for (item.value.array, 0..) |v, i| {
                    if (i > 0) try w.writeAll(", ");
                    try literal(w, v, item.kind, target);
                }
                if (target == .c and n == 0) try w.writeByte('0');
                try w.writeAll(if (target == .rust) "]" else " }");
            } else try literal(w, item.value, item.kind, target);
            try w.writeAll(";\n");
            if (target == .c and item.array) {
                const count = try self.a.print("{s}__count", .{id});
                if (used.contains(count)) return self.fail(item.path, "generated identifier collision: {s}", .{count});
                try used.put(self.a, count, {});
                try w.print("static const size_t {s} = {d};\n", .{ count, n });
            }
        }
    }
};

fn intWidth(kind: []const u8) ?[]const u8 {
    const width = if (std.mem.startsWith(u8, kind, "uint")) kind[4..] else if (std.mem.startsWith(u8, kind, "int")) kind[3..] else return null;
    for ([_][]const u8{ "8", "16", "32", "64" }) |n| if (std.mem.eql(u8, width, n)) return width;
    return null;
}
fn supported(kind: []const u8) bool {
    if (intWidth(kind) != null) return true;
    for ([_][]const u8{ "boolean", "string", "enumeration", "identityref", "bits", "binary", "decimal64", "empty" }) |k| if (std.mem.eql(u8, k, kind)) return true;
    return false;
}
fn literal(w: *std.Io.Writer, value: Val, kind: []const u8, target: Target) std.Io.Writer.Error!void {
    if (intWidth(kind)) |width| {
        if (target == .c) {
            const prefix = if (kind[0] == 'u') "U" else "";
            if (value.int < 0) try w.print("(-{s}INT{s}_C({d}) - 1)", .{ prefix, width, -(value.int + 1) }) else try w.print("{s}INT{s}_C({d})", .{ prefix, width, value.int });
        } else try w.print("{d}", .{value.int});
    } else if (value == .bool) try w.writeAll(if (value.bool) "true" else "false") else {
        try w.writeByte('"');
        if (target == .rust) {
            var it = std.unicode.Utf8View.initUnchecked(value.string).iterator();
            while (it.nextCodepoint()) |c| {
                if (c >= 32 and c < 127 and c != '"' and c != '\\') try w.writeByte(@intCast(c)) else try w.print("\\u{{{x}}}", .{c});
            }
        } else for (value.string) |c| {
            if (c >= 32 and c < 127 and c != '"' and c != '\\' and c != '?') try w.writeByte(c) else if (target == .c) try w.print("\\{o:0>3}", .{c}) else try w.print("\\x{x:0>2}", .{c});
        }
        try w.writeByte('"');
    }
}

const Branch = struct {
    name: []const u8 = "",
    children: std.ArrayList(*Branch) = .empty,
    item: ?Constant = null,
};
fn renderBranch(w: *std.Io.Writer, branch: *const Branch, depth: usize) std.Io.Writer.Error!void {
    for (branch.children.items) |child| {
        try w.splatByteAll(' ', depth * 4);
        try w.writeAll("pub const ");
        const quoted = std.zig.isPrimitive(child.name) or std.zig.Token.getKeyword(child.name) != null or std.mem.eql(u8, child.name, "_") or
            std.mem.findNone(u8, child.name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_") != null or std.ascii.isDigit(child.name[0]);
        if (quoted) {
            try w.writeByte('@');
            try literal(w, .{ .string = child.name }, "string", .zig);
        } else try w.writeAll(child.name);
        if (child.item) |item| {
            try w.writeAll(": ");
            if (item.array) try w.print("[{d}]", .{item.value.array.len});
            if (intWidth(item.kind)) |width| try w.print("{s}{s}", .{ if (item.kind[0] == 'u') "u" else "i", width }) else try w.writeAll(if (std.mem.eql(u8, item.kind, "boolean") or std.mem.eql(u8, item.kind, "empty")) "bool" else "[]const u8");
            try w.writeAll(" = ");
            if (item.array) {
                try w.writeAll(".{ ");
                for (item.value.array, 0..) |v, i| {
                    if (i > 0) try w.writeAll(", ");
                    try literal(w, v, item.kind, .zig);
                }
                try w.writeAll(" }");
            } else try literal(w, item.value, item.kind, .zig);
            try w.writeAll(";\n");
        } else {
            try w.writeAll(" = struct {\n");
            try renderBranch(w, child, depth + 1);
            try w.splatByteAll(' ', depth * 4);
            try w.writeAll("};\n");
        }
    }
}
