//! AST nodes for YANG statements (mirrors `src/xyang/ast.py`).
//!
//! Python models each statement as a dataclass in a small hierarchy
//! (`YangStatement` -> `YangStatementWithMust` / `YangStatementWithWhen` -> concrete class).
//! Here every statement is a `Statement` with the shared base fields and a tagged `data`
//! payload for the class-specific fields. `hasMust`, `hasWhen` and friends answer the
//! `isinstance` / `hasattr` questions the Python parser asks.
//!
//! `must`, `when` and leafref `path` keep their source text next to the XPath AST parsed
//! and prefix-bound when the module loads (`xpath/`). `refine` targets stay text.

const std = @import("std");
const Module = @import("module.zig").Module;
const xsd_regex = @import("xsd_regex.zig");
const xpath_ast = @import("xpath/ast.zig");
const jv = @import("json_value.zig");

pub const StringList = std.ArrayList([]const u8);

pub const IdentifierRef = struct {
    prefix: ?[]const u8 = null,
    name: []const u8,
};

pub const BitStmt = struct {
    name: []const u8,
    position: ?i64 = null,
    description: []const u8 = "",
    reference: []const u8 = "",
    /// RFC 7950 §9.7.4. Empty means the bit is always available.
    if_features: StringList = .empty,
};

pub const PatternSpec = struct {
    pattern: []const u8,
    invert_match: bool = false,
    error_message: ?[]const u8 = null,
    error_app_tag: ?[]const u8 = null,
    /// The translated XSD regex; null only for an empty pattern, which never applies.
    compiled: ?*const xsd_regex.Regex = null,
};

/// Restriction metadata is allocated only when a range or length is present.
pub const TypeRestriction = struct {
    expression: ?[]const u8 = null,
    error_message: ?[]const u8 = null,
    error_app_tag: ?[]const u8 = null,
    description: []const u8 = "",
    reference: []const u8 = "",
};

pub const NumericType = struct { range: ?*TypeRestriction = null };
pub const DecimalType = struct { range: ?*TypeRestriction = null, fraction_digits: ?i64 = null };
pub const BinaryType = struct { length: ?*TypeRestriction = null };
pub const StringType = struct { length: ?*TypeRestriction = null, patterns: std.ArrayList(PatternSpec) = .empty };
/// Enum name → `if-feature` expressions (RFC 7950 §9.6.4). Names with no entry are unguarded.
pub const EnumGuards = std.array_hash_map.String(StringList);
/// Enum name → description. Names with no entry have no description.
pub const EnumDescriptions = std.array_hash_map.String([]const u8);

pub const EnumerationType = struct {
    enums: StringList = .empty,
    enum_if_features: EnumGuards = .empty,
    enum_descriptions: EnumDescriptions = .empty,
};
pub const BitsType = struct { bits: std.ArrayList(BitStmt) = .empty };
pub const UnionType = struct { types: std.ArrayList(*TypeStmt) = .empty };
pub const LeafrefType = struct {
    path: ?[]const u8 = null,
    path_ast: ?*xpath_ast.Expr = null,
    require_instance: bool = true,
};
pub const IdentityrefType = struct { identityref_bases: std.ArrayList(IdentifierRef) = .empty };
pub const InstanceIdentifierType = struct { require_instance: bool = true };
/// A typedef reference may carry restrictions before its base type is resolved.
pub const DerivedType = struct {
    range: ?*TypeRestriction = null,
    length: ?*TypeRestriction = null,
    patterns: std.ArrayList(PatternSpec) = .empty,
    enums: StringList = .empty,
    enum_if_features: EnumGuards = .empty,
    enum_descriptions: EnumDescriptions = .empty,
    bits: std.ArrayList(BitStmt) = .empty,
    require_instance: bool = true,
};

/// Pointer payloads keep even the largest family out of the common header.
/// Null means the family has no explicit attributes and needs no allocation.
pub const TypeData = union(enum) {
    plain: void,
    numeric: ?*NumericType,
    decimal: ?*DecimalType,
    binary: ?*BinaryType,
    string: ?*StringType,
    enumeration: ?*EnumerationType,
    bits: ?*BitsType,
    @"union": ?*UnionType,
    leafref: ?*LeafrefType,
    identityref: ?*IdentityrefType,
    instance_identifier: ?*InstanceIdentifierType,
    derived: ?*DerivedType,
};
pub const TypeKind = std.meta.Tag(TypeData);

pub const TypeStmt = struct {
    name: []const u8,
    prefix: ?[]const u8 = null,
    units: []const u8 = "",
    /// Module that wrote this type, retained when groupings or augments move it.
    scope: ?*Module = null,
    /// Lexical declaration context, preserved through uses expansion and native JSON.
    context: ?[]const u8 = null,
    data: TypeData,

    pub fn init(name: []const u8, prefix: ?[]const u8) TypeStmt {
        const family = @import("types/registry.zig").typeKind(name, prefix);
        const data: TypeData = switch (family) {
            .plain => .{ .plain = {} },
            inline else => |tag| @unionInit(TypeData, @tagName(tag), null),
        };
        return .{ .name = name, .prefix = prefix, .data = data };
    }

    pub fn kind(self: *const TypeStmt) TypeKind {
        return std.meta.activeTag(self.data);
    }

    fn Payload(comptime family: TypeKind) type {
        return @typeInfo(@typeInfo(@FieldType(TypeData, @tagName(family))).optional.child).pointer.child;
    }

    pub fn get(self: *const TypeStmt, comptime family: TypeKind) ?*const Payload(family) {
        if (self.kind() != family) return null;
        return @field(self.data, @tagName(family));
    }

    /// Callers must first establish the family (parser input is checked explicitly).
    /// Payloads and their lists live in the same arena as the owning module.
    pub fn ensure(self: *TypeStmt, comptime family: TypeKind, a: std.mem.Allocator) error{OutOfMemory}!*Payload(family) {
        std.debug.assert(self.kind() == family);
        const slot = &@field(self.data, @tagName(family));
        if (slot.* == null) {
            const value = try a.create(Payload(family));
            value.* = .{};
            slot.* = value;
        }
        return slot.*.?;
    }

    pub fn supportsRange(self: *const TypeStmt) bool {
        return switch (self.kind()) {
            .numeric, .decimal, .derived => true,
            else => false,
        };
    }
    pub fn supportsLength(self: *const TypeStmt) bool {
        return switch (self.kind()) {
            .string, .binary, .derived => true,
            else => false,
        };
    }

    pub fn rangeRestriction(self: *const TypeStmt) *const TypeRestriction {
        const value: ?*const TypeRestriction = switch (self.data) {
            inline .numeric, .decimal, .derived => |p| if (p) |v| v.range else null,
            else => null,
        };
        return value orelse &.{};
    }
    pub fn lengthRestriction(self: *const TypeStmt) *const TypeRestriction {
        const value: ?*const TypeRestriction = switch (self.data) {
            inline .string, .binary, .derived => |p| if (p) |v| v.length else null,
            else => null,
        };
        return value orelse &.{};
    }
    pub fn ensureRange(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*TypeRestriction {
        const slot = switch (self.data) {
            inline .numeric, .decimal, .derived => |_, tag| &((try self.ensure(tag, a)).range),
            else => unreachable,
        };
        if (slot.* == null) {
            const r = try a.create(TypeRestriction);
            r.* = .{};
            slot.* = r;
        }
        return slot.*.?;
    }
    pub fn ensureLength(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*TypeRestriction {
        const slot = switch (self.data) {
            inline .string, .binary, .derived => |_, tag| &((try self.ensure(tag, a)).length),
            else => unreachable,
        };
        if (slot.* == null) {
            const r = try a.create(TypeRestriction);
            r.* = .{};
            slot.* = r;
        }
        return slot.*.?;
    }

    pub fn patterns(self: *const TypeStmt) []const PatternSpec {
        return switch (self.data) {
            inline .string, .derived => |p| if (p) |v| v.patterns.items else &.{},
            else => &.{},
        };
    }
    pub fn ensurePatterns(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*std.ArrayList(PatternSpec) {
        return switch (self.data) {
            inline .string, .derived => |_, tag| &((try self.ensure(tag, a)).patterns),
            else => unreachable,
        };
    }

    pub fn enums(self: *const TypeStmt) []const []const u8 {
        return switch (self.data) {
            inline .enumeration, .derived => |p| if (p) |v| v.enums.items else &.{},
            else => &.{},
        };
    }
    pub fn ensureEnums(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*StringList {
        return switch (self.data) {
            inline .enumeration, .derived => |_, tag| &((try self.ensure(tag, a)).enums),
            else => unreachable,
        };
    }

    /// `if-feature` expressions for one enum name, or empty when it has none.
    pub fn enumGuard(self: *const TypeStmt, name: []const u8) []const []const u8 {
        const map = switch (self.data) {
            .enumeration => |p| if (p) |v| &v.enum_if_features else return &.{},
            .derived => |p| if (p) |v| &v.enum_if_features else return &.{},
            else => return &.{},
        };
        const found = map.get(name) orelse return &.{};
        return found.items;
    }

    pub fn enumGuardsMap(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*EnumGuards {
        return switch (self.data) {
            inline .enumeration, .derived => |_, tag| &((try self.ensure(tag, a)).enum_if_features),
            else => unreachable,
        };
    }

    pub fn enumDescription(self: *const TypeStmt, name: []const u8) []const u8 {
        const map = switch (self.data) {
            .enumeration => |p| if (p) |v| &v.enum_descriptions else return "",
            .derived => |p| if (p) |v| &v.enum_descriptions else return "",
            else => return "",
        };
        return map.get(name) orelse "";
    }

    pub fn enumDescriptionsMap(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*EnumDescriptions {
        return switch (self.data) {
            inline .enumeration, .derived => |_, tag| &((try self.ensure(tag, a)).enum_descriptions),
            else => unreachable,
        };
    }

    pub fn bits(self: *const TypeStmt) []const BitStmt {
        return switch (self.data) {
            inline .bits, .derived => |p| if (p) |v| v.bits.items else &.{},
            else => &.{},
        };
    }
    pub fn ensureBits(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*std.ArrayList(BitStmt) {
        return switch (self.data) {
            inline .bits, .derived => |_, tag| &((try self.ensure(tag, a)).bits),
            else => unreachable,
        };
    }

    pub fn members(self: *const TypeStmt) []const *TypeStmt {
        return switch (self.data) {
            inline .@"union" => |p| if (p) |v| v.types.items else &.{},
            else => &.{},
        };
    }
    pub fn ensureMembers(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*std.ArrayList(*TypeStmt) {
        return switch (self.data) {
            inline .@"union" => |_, tag| &((try self.ensure(tag, a)).types),
            else => unreachable,
        };
    }

    pub fn identityBases(self: *const TypeStmt) []const IdentifierRef {
        return switch (self.data) {
            inline .identityref => |p| if (p) |v| v.identityref_bases.items else &.{},
            else => &.{},
        };
    }
    pub fn ensureIdentityBases(self: *TypeStmt, a: std.mem.Allocator) error{OutOfMemory}!*std.ArrayList(IdentifierRef) {
        return switch (self.data) {
            inline .identityref => |_, tag| &((try self.ensure(tag, a)).identityref_bases),
            else => unreachable,
        };
    }

    pub fn fractionDigits(self: *const TypeStmt) ?i64 {
        return if (self.get(.decimal)) |p| p.fraction_digits else null;
    }
    pub fn leafrefPath(self: *const TypeStmt) ?[]const u8 {
        return if (self.get(.leafref)) |p| p.path else null;
    }
    pub fn pathAst(self: *const TypeStmt) ?*xpath_ast.Expr {
        return if (self.get(.leafref)) |p| p.path_ast else null;
    }
    pub fn requireInstance(self: *const TypeStmt) bool {
        return switch (self.data) {
            inline .leafref, .instance_identifier, .derived => |p| if (p) |v| v.require_instance else true,
            else => true,
        };
    }
};

pub const MustStmt = struct {
    expression: []const u8,
    /// Parsed and prefix-bound XPath; null for an empty expression.
    ast: ?*xpath_ast.Expr = null,
    description: []const u8 = "",
    reference: []const u8 = "",
    error_message: []const u8 = "",
    error_app_tag: []const u8 = "",
};

pub const WhenStmt = struct {
    expression: []const u8,
    /// Parsed and prefix-bound XPath; null for an empty expression.
    ast: ?*xpath_ast.Expr = null,
    description: []const u8 = "",
    reference: []const u8 = "",
    /// RFC 7950 7.21.5: a `when` merged from `uses` or `augment` is evaluated with the
    /// parent of that statement as the context node.
    evaluate_with_parent_context: bool = false,
};

pub const Kind = enum {
    typedef,
    identity,
    container,
    notification,
    input,
    output,
    rpc,
    action,
    list,
    leaf,
    leaf_list,
    anydata,
    anyxml,
    extension,
    extension_invocation,
    grouping,
    uses,
    augment,
    deviation,
    refine,
    choice,
    case,
};

/// `type(stmt).__name__` of the Python class for a kind, for messages that name it.
pub fn pythonClassName(k: Kind) []const u8 {
    return switch (k) {
        .typedef => "YangTypedefStmt",
        .identity => "YangIdentityStmt",
        .container => "YangContainerStmt",
        .notification => "YangNotificationStmt",
        .input => "YangInputStmt",
        .output => "YangOutputStmt",
        .rpc => "YangRpcStmt",
        .action => "YangActionStmt",
        .list => "YangListStmt",
        .leaf => "YangLeafStmt",
        .leaf_list => "YangLeafListStmt",
        .anydata => "YangAnydataStmt",
        .anyxml => "YangAnyxmlStmt",
        .extension => "YangExtensionStmt",
        .extension_invocation => "YangExtensionInvocationStmt",
        .grouping => "YangGroupingStmt",
        .uses => "YangUsesStmt",
        .augment => "YangAugmentStmt",
        .deviation => "YangDeviationStmt",
        .refine => "YangRefineStmt",
        .choice => "YangChoiceStmt",
        .case => "YangCaseStmt",
    };
}

pub const Container = struct {
    presence: ?[]const u8 = null,
    /// Groupings declared in this container; visible here and in descendants only.
    groupings: std.array_hash_map.String(*Statement) = .empty,
};

/// `min-elements` / `max-elements`: `null` is unset or `unbounded`, like Python's `None`.
pub const Bound = ?i64;

pub const Data = union(Kind) {
    typedef: struct {
        scope: ?[]const u8 = null,
        type: ?*TypeStmt = null,
        default: ?[]const u8 = null,
        /// The default as the native JSON form wrote it (any JSON value), when the module
        /// was loaded from that form; `default` is its Python `str`.
        default_value: ?jv.Val = null,
        /// Submodule the typedef was merged from by `include`.
        included_from: ?[]const u8 = null,
    },
    identity: struct { bases: std.ArrayList(IdentifierRef) = .empty },
    container: Container,
    notification: Container,
    input: Container,
    output: Container,
    rpc: void,
    action: void,
    list: struct {
        key: ?[]const u8 = null,
        min_elements: Bound = null,
        max_elements: Bound = null,
        unique: std.ArrayList([]const []const u8) = .empty,
    },
    leaf: struct { type: ?*TypeStmt = null, mandatory: bool = false, default: ?[]const u8 = null, mandatory_opt_out: bool = false },
    leaf_list: struct {
        type: ?*TypeStmt = null,
        min_elements: Bound = null,
        max_elements: Bound = null,
        defaults: StringList = .empty,
        /// The defaults as the native JSON form wrote them (any JSON values), when the
        /// module was loaded from that form; `defaults` holds their Python `str`.
        default_values: ?[]const jv.Val = null,
    },
    anydata: struct { mandatory: bool = false },
    anyxml: struct { mandatory: bool = false },
    extension: struct {
        argument_name: []const u8 = "",
        argument_yin_element: ?bool = null,
        /// Name of the (sub)module whose body declares the extension; with the extension
        /// name it selects the apply callback in `ext/capabilities.zig`.
        module_name: []const u8 = "",
    },
    extension_invocation: struct {
        prefix: []const u8,
        argument: ?[]const u8 = null,
        /// Name of the module that defines the invoked extension.
        resolved_module: []const u8,
        resolved_extension: *Statement,
    },
    grouping: struct {},
    uses: struct {
        grouping_name: []const u8 = "",
        grouping_prefix: ?[]const u8 = null,
        refines: std.ArrayList(*Statement) = .empty,
        augmentations: std.ArrayList(*Statement) = .empty,
    },
    augment: struct { augment_path: []const u8 = "", augment_path_segments: std.ArrayList(IdentifierRef) = .empty },
    deviation: struct {
        target_path: []const u8 = "",
        target_path_segments: std.ArrayList(IdentifierRef) = .empty,
        not_supported: bool = false,
        /// `deviate add|replace|delete`, applied in order.
        deviates: std.ArrayList(*Deviate) = .empty,
    },
    refine: struct {
        target_path: []const u8 = "",
        type: ?*TypeStmt = null,
        min_elements: Bound = null,
        max_elements: Bound = null,
        refined_defaults: StringList = .empty,
        refined_mandatory: ?bool = null,
        refined_config: ?bool = null,
    },
    choice: struct { mandatory: bool = false, default: ?[]const u8 = null, cases: std.ArrayList(*Statement) = .empty },
    case: void,
};

pub const DeviateKind = enum { add, replace, delete };

/// One `deviate add|replace|delete` (RFC 7950 7.20.3.2) and the properties it names.
/// Null / empty means the property is not named.
pub const Deviate = struct {
    kind: DeviateKind,
    config: ?bool = null,
    defaults: StringList = .empty,
    mandatory: ?bool = null,
    min_elements: ?i64 = null,
    /// `max-elements` named; `max_elements` null then means `unbounded`.
    max_elements_set: bool = false,
    max_elements: Bound = null,
    must_statements: std.ArrayList(*MustStmt) = .empty,
    type: ?*TypeStmt = null,
    units: ?[]const u8 = null,
    unique: std.ArrayList([]const []const u8) = .empty,
};

pub const Statement = struct {
    name: []const u8 = "",
    description: []const u8 = "",
    reference: []const u8 = "",
    units: []const u8 = "",
    statements: std.ArrayList(*Statement) = .empty,
    /// `YangStatementWithMust`.
    must_statements: std.ArrayList(*MustStmt) = .empty,
    /// `YangStatementWithWhen`.
    when: ?*WhenStmt = null,
    if_features: StringList = .empty,
    config: ?bool = null,
    /// RFC 7951: module that defined this node when it differs from the enclosing parent
    /// (merged from a foreign `augment`); null means the parent's module.
    defining_module: ?[]const u8 = null,
    /// Submodule this statement was merged from. The same submodule reached
    /// through two includes is one definition.
    included_from: ?[]const u8 = null,
    /// RFC 8791 provenance survives native JSON export and copy operations.
    augment_structure: ?[]const u8 = null,
    augment_structure_module: ?[]const u8 = null,
    rfc8791_applied: bool = false,
    data: Data,

    pub fn kind(self: *const Statement) Kind {
        return std.meta.activeTag(self.data);
    }

    /// `isinstance(stmt, YangStatementWithMust)`.
    pub fn hasMust(self: *const Statement) bool {
        return switch (self.kind()) {
            .container, .notification, .input, .output, .rpc, .action, .list, .leaf, .leaf_list, .anydata, .anyxml, .extension_invocation, .refine => true,
            else => false,
        };
    }

    /// `isinstance(stmt, YangStatementWithWhen)`.
    pub fn hasWhen(self: *const Statement) bool {
        return switch (self.kind()) {
            .container, .notification, .input, .output, .rpc, .action, .list, .leaf, .leaf_list, .anydata, .anyxml, .extension_invocation, .uses, .augment, .choice, .case => true,
            else => false,
        };
    }

    /// `hasattr(stmt, "if_features")`: `YangStatementWithWhen`, identity and refine.
    pub fn hasIfFeatures(self: *const Statement) bool {
        return self.hasWhen() or self.kind() == .identity or self.kind() == .refine;
    }

    /// The `type` slot of typedef, leaf, leaf-list and refine (`hasattr(parent, "type")`).
    pub fn typeSlot(self: *Statement) ?*?*TypeStmt {
        return switch (self.data) {
            .typedef => |*d| &d.type,
            .leaf => |*d| &d.type,
            .leaf_list => |*d| &d.type,
            .refine => |*d| &d.type,
            else => null,
        };
    }

    pub fn minElementsSlot(self: *Statement) ?*Bound {
        return switch (self.data) {
            .list => |*d| &d.min_elements,
            .leaf_list => |*d| &d.min_elements,
            .refine => |*d| &d.min_elements,
            else => null,
        };
    }

    pub fn maxElementsSlot(self: *Statement) ?*Bound {
        return switch (self.data) {
            .list => |*d| &d.max_elements,
            .leaf_list => |*d| &d.max_elements,
            .refine => |*d| &d.max_elements,
            else => null,
        };
    }

    /// `get_schema_node()`: the path segment this statement adds, or null.
    pub fn schemaNode(self: *const Statement) ?[]const u8 {
        if (!self.hasWhen()) return null;
        return switch (self.kind()) {
            .uses, .augment, .extension_invocation => null,
            else => if (self.name.len == 0) null else self.name,
        };
    }
};

test "type headers reserve only pointer payload storage" {
    try std.testing.expect(@sizeOf(TypeData) <= 2 * @sizeOf(usize));
    // Four string slices, a module pointer, and a tagged payload pointer.
    try std.testing.expect(@sizeOf(TypeStmt) <= 11 * @sizeOf(usize));
}

test "reading an unconstrained string leaves its payload unallocated" {
    const t = TypeStmt.init("string", null);
    try std.testing.expectEqual(TypeKind.string, t.kind());
    try std.testing.expectEqual(@as(usize, 0), t.patterns().len);
    try std.testing.expect(t.lengthRestriction().expression == null);
    try std.testing.expect(t.get(.string) == null);
}

test "type payload allocation failure leaves the header usable" {
    var t = TypeStmt.init("string", null);
    try std.testing.expectError(error.OutOfMemory, t.ensurePatterns(std.testing.failing_allocator));
    try std.testing.expect(t.get(.string) == null);
    try std.testing.expectEqual(@as(usize, 0), t.patterns().len);
}

test "prefixed built-in names remain typedef references" {
    const t = TypeStmt.init("string", "other");
    try std.testing.expectEqual(TypeKind.derived, t.kind());
    try std.testing.expect(t.get(.derived) == null);
}

test "separate string types own separate mutable pattern lists" {
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    var first = TypeStmt.init("string", null);
    var second = TypeStmt.init("string", null);
    try (try first.ensurePatterns(arena.allocator())).append(arena.allocator(), .{ .pattern = "a" });
    try (try second.ensurePatterns(arena.allocator())).append(arena.allocator(), .{ .pattern = "b" });
    try std.testing.expectEqualStrings("a", first.patterns()[0].pattern);
    try std.testing.expectEqualStrings("b", second.patterns()[0].pattern);
    try std.testing.expect(first.get(.string).?.length == null);
    try std.testing.expect(first.get(.decimal) == null);
}
