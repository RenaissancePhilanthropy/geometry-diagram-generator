"""Repair simple variable/tool collisions inside the Python sandbox."""
from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Collection


def rename_reserved_names(script: str, reserved: Collection[str]) -> str:
    """Rename a single, unconditional assignment and subsequent data references.

    Direct calls still name tools, including in e.g. circle = circle(O, 2).
    Leave ambiguous bindings and malformed scripts to the executor's diagnostics.
    """
    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError, RecursionError):
        return script

    candidates = {
        target.id: (target, stmt)
        for stmt in tree.body
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
        for target in stmt.targets
        if isinstance(target, ast.Name) and target.id in reserved
    }
    if not candidates:
        return script

    names = []
    calls = set()
    bindings = Counter()
    for node in ast.walk(tree):
        # Don't guess at scope resolution or conditional pattern bindings.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                             ast.Lambda, ast.Match, ast.Global, ast.Nonlocal)):
            return script
        if isinstance(node, ast.Name):
            names.append(node)
            if not isinstance(node.ctx, ast.Load):
                bindings[node.id] += 1
        elif isinstance(node, ast.Call):
            calls.add(node.func)
        elif isinstance(node, ast.alias):
            bindings[node.asname or node.name.split(".")[0]] += 1
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bindings[node.name] += 1

    used = set(reserved) | set(bindings) | {node.id for node in names}
    replacements = {}
    for name in candidates:
        if bindings[name] != 1:
            continue
        fresh = f"{name}_obj"
        while fresh in used:
            fresh += "_"
        used.add(fresh)
        replacements[name] = fresh

    # AST columns count UTF-8 bytes. Splice just those spans so comments,
    # strings and whitespace survive verbatim for subsequent script edits.
    edits = []
    for node in names:
        if node.id not in replacements or node in calls:
            continue
        target, stmt = candidates[node.id]
        if node is target or (node.lineno, node.col_offset) >= (stmt.end_lineno, stmt.end_col_offset):
            edits.append((node.lineno - 1, node.col_offset, node.end_col_offset, replacements[node.id]))
    if not edits:
        return script
    lines = script.encode().splitlines(keepends=True)
    for i, start, end, fresh in sorted(edits, reverse=True):
        lines[i] = lines[i][:start] + fresh.encode() + lines[i][end:]
    return b"".join(lines).decode()
