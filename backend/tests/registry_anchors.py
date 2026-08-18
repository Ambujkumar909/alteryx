"""Read each tool's real anchor names out of the frontend registry.

The importer emits `sourceAnchor` / `targetAnchor` strings that React Flow matches
against the handles a tool renders. An anchor the tool does not have does not
error — the connection is simply never drawn, which is how a Block Until Done
connection went missing without a single warning. Parsing the registry keeps that
check honest as the tool list changes, instead of freezing a copy in the tests.
"""
from __future__ import annotations

import os
import re

REGISTRY = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "..", "frontend", "src", "shared", "registry.ts")


def _anchor_names(decl: str, default: str) -> list[str]:
    """Anchor names from an `inputs:`/`outputs:` array literal.

    Handles both shorthands the registry uses: the IN()/OUT() factories (whose
    first argument is the name, defaulting to 'input'/'output') and inline object
    literals with an explicit `name`.
    """
    names: list[str] = []
    for call in re.finditer(r"\b(IN|OUT)\(\s*([^),]*)", decl):
        arg = call.group(2).strip()
        m = re.match(r"^'([^']*)'", arg)
        names.append(m.group(1) if m else default)
    for obj in re.finditer(r"\{[^{}]*?name:\s*'([^']+)'[^{}]*?\}", decl):
        names.append(obj.group(1))
    return names


def tool_anchors() -> dict[str, dict[str, list[str]]]:
    """{toolId: {'in': [...], 'out': [...]}} for every registered tool."""
    src = open(REGISTRY, encoding="utf-8").read()
    out: dict[str, dict[str, list[str]]] = {}
    for block in src.split("  t({")[1:]:
        m = re.search(r"toolId: '([^']+)'", block)
        if not m:
            continue
        head = block.split("config:")[0]
        # Tools are written both multi-line and all on one line, so do not require
        # a newline after the closing bracket.
        ins = re.search(r"inputs:\s*\[(.*?)\],", head, re.S)
        outs = re.search(r"outputs:\s*\[(.*?)\],", head, re.S)
        out[m.group(1)] = {
            "in": _anchor_names(ins.group(1) if ins else "", "input"),
            "out": _anchor_names(outs.group(1) if outs else "", "output"),
        }
    return out
