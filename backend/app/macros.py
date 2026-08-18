"""Alteryx macro support: inline a .yxmc into the calling workflow.

A .yxmc is the same XML document as a .yxmd, plus interface tools that mark its
boundary — Macro Input, Macro Output, and (for a batch macro) Control Parameter
with Action tools that rewrite a downstream tool's configuration.

Two shapes are handled:

* **Standard macro** — one pass. The body is spliced straight into the caller:
  whatever fed the macro node now feeds the Macro Input's successors, and the
  Macro Output's predecessors feed whatever the macro node fed.

* **Batch macro** — "a batch macro runs, beginning to end, for each record that
  is passed through it and then unions all of those iterations". The body is
  spliced once per control value with the parameter substituted, and the copies
  are unioned. Expansion needs the control VALUES, so it happens at run time
  (see expand_batches) rather than at import.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

# Interface tools that mark a macro's boundary rather than doing any work.
IFACE = {
    "MacroInput": "input", "MacroOutput": "output",
    "ControlParam": "control", "ControlParameter": "control",
    "Action": "action",
}


def _short(plugin: str) -> str:
    return (plugin or "").split(".")[-1]


def classify(xml_bytes: bytes) -> str:
    """'batch' when the document declares a Control Parameter, else 'standard'."""
    return "batch" if re.search(rb"ControlParam", xml_bytes) else "standard"


def _iface_nodes(root: ET.Element) -> dict[str, list[str]]:
    """Boundary tool ids by role."""
    out: dict[str, list[str]] = {}
    for n in root.iter("Node"):
        gs = n.find("GuiSettings")
        role = IFACE.get(_short(gs.get("Plugin") if gs is not None else ""))
        if role:
            out.setdefault(role, []).append(n.get("ToolID") or "")
    return out


def action_targets(root: ET.Element) -> list[dict]:
    """What each Action tool rewrites: (target tool id, the XML path it updates).

    An Action is how a Control Parameter reaches into a tool — it replaces a value
    in that tool's configuration on every iteration.
    """
    out = []
    for n in root.iter("Node"):
        gs = n.find("GuiSettings")
        if _short(gs.get("Plugin") if gs is not None else "") != "Action":
            continue
        cfg = n.find("./Properties/Configuration")
        if cfg is None:
            continue
        upd = cfg.find(".//UpdateValue")
        out.append({
            "action": n.get("ToolID"),
            "path": (upd.get("nodeId") if upd is not None else "")
                    or "".join((cfg.findtext("Value") or "")),
            "attr": (upd.get("attribute") if upd is not None else "") or "",
        })
    return out


def inline(parent_nid: str, macro_xml: bytes, convert_fn) -> dict:
    """Convert a macro document and namespace it under the calling node.

    Returns {nodes, edges, issues, unresolvedInputs, placeholders, roles} where
    roles maps 'input' / 'output' / 'control' to the namespaced boundary ids.
    """
    root = ET.fromstring(macro_xml)
    sub = convert_fn(macro_xml)
    roles = {k: [f"{parent_nid}~{i}" for i in v] for k, v in _iface_nodes(root).items()}

    def ns(i: str) -> str:
        return f"{parent_nid}~{i}"

    nodes = [{**n, "id": ns(n["id"]), "macroOf": parent_nid} for n in sub["nodes"]]
    edges = [{**e, "source": ns(e["source"]), "target": ns(e["target"])} for e in sub["edges"]]
    for u in sub.get("unresolvedInputs", []):
        u["nodeId"] = ns(u["nodeId"])
    for p in sub.get("placeholders", []):
        p["nodeId"] = ns(p["nodeId"])
    return {
        "nodes": nodes, "edges": edges, "roles": roles,
        "issues": [f"{parent_nid}: {m}" for m in sub.get("issues", [])],
        "unresolvedInputs": sub.get("unresolvedInputs", []),
        "placeholders": sub.get("placeholders", []),
        "kind": classify(macro_xml),
        "actions": action_targets(root),
    }


def splice(parent_nid: str, body: dict, wf_nodes: list, wf_edges: list) -> list[str]:
    """Wire an inlined body into the caller in place of the macro node.

    Whatever fed the macro node now feeds the Macro Input's successors; the Macro
    Output's predecessors now feed whatever the macro node fed. Returns issues.
    """
    issues: list[str] = []
    roles = body["roles"]
    mi = (roles.get("input") or [None])[0]
    mo = (roles.get("output") or [None])[0]
    ctrl = (roles.get("control") or [None])[0]

    incoming = [e for e in wf_edges if e["target"] == parent_nid]
    outgoing = [e for e in wf_edges if e["source"] == parent_nid]

    wf_nodes.extend(body["nodes"])
    wf_edges.extend(body["edges"])

    # data in -> Macro Input's consumers
    data_in = [e for e in incoming if e.get("targetAnchor") != "control"]
    if mi is not None:
        for consumer in [e for e in body["edges"] if e["source"] == mi]:
            for e in data_in:
                wf_edges.append({"source": e["source"], "target": consumer["target"],
                                 "sourceAnchor": e["sourceAnchor"],
                                 "targetAnchor": consumer["targetAnchor"]})
        wf_edges[:] = [e for e in wf_edges if e["source"] != mi and e["target"] != mi]
        wf_nodes[:] = [n for n in wf_nodes if n["id"] != mi]
    elif data_in:
        issues.append(f"{parent_nid}: the macro has no Macro Input, so its incoming "
                      f"connection has nowhere to go.")

    # Macro Output's producers -> whatever the macro node fed
    if mo is not None:
        producers = [e for e in body["edges"] if e["target"] == mo]
        for p in producers:
            for e in outgoing:
                wf_edges.append({"source": p["source"], "target": e["target"],
                                 "sourceAnchor": p["sourceAnchor"],
                                 "targetAnchor": e["targetAnchor"]})
        wf_edges[:] = [e for e in wf_edges if e["source"] != mo and e["target"] != mo]
        wf_nodes[:] = [n for n in wf_nodes if n["id"] != mo]
    elif outgoing:
        issues.append(f"{parent_nid}: the macro has no Macro Output, so nothing "
                      f"downstream of it will receive records.")

    # the macro node itself is replaced by its body
    wf_nodes[:] = [n for n in wf_nodes if n["id"] != parent_nid]
    wf_edges[:] = [e for e in wf_edges
                   if e["source"] != parent_nid and e["target"] != parent_nid]
    if ctrl is not None:
        wf_nodes[:] = [n for n in wf_nodes if n["id"] != ctrl]
        wf_edges[:] = [e for e in wf_edges if e["source"] != ctrl and e["target"] != ctrl]
    return issues


# --------------------------------------------------------------- batch run ---

def expand_batches(workflow: dict, control_values, max_iterations: int = 200) -> dict:
    """Replace each batch-macro marker with one copy of its body per control value.

    `control_values(node_id) -> list[value]` supplies the values; the caller owns
    running the control branch, since only it can execute SQL. Copies are unioned,
    which is what Alteryx does with the iterations' outputs.
    """
    nodes = [dict(n) for n in workflow.get("nodes", [])]
    edges = [dict(e) for e in workflow.get("edges", [])]
    markers = [n for n in nodes if n.get("toolId") == "velocity.batchmacro"]
    if not markers:
        return {"nodes": nodes, "edges": edges, "issues": []}

    issues: list[str] = []
    for m in markers:
        mid = m["id"]
        cfg = m.get("config") or {}
        body_nodes = cfg.get("bodyNodes") or []
        body_edges = cfg.get("bodyEdges") or []
        param = cfg.get("param") or ""
        targets = cfg.get("targets") or []          # [{node, key}]
        values = list(control_values(mid) or [])[:max_iterations]
        if not values:
            issues.append(f"{mid}: the batch macro's control input produced no values, "
                          f"so it contributed no records.")
            values = []
        if len(values) == max_iterations:
            issues.append(f"{mid}: stopped after {max_iterations} iterations.")

        downstream = [e for e in edges if e["source"] == mid]
        copies: list[str] = []
        for i, val in enumerate(values):
            pre = f"{mid}#{i}~"
            for bn in body_nodes:
                n = {**bn, "id": pre + bn["id"], "config": dict(bn.get("config") or {})}
                for t in targets:
                    if t.get("node") == bn["id"]:
                        n["config"][t["key"]] = val      # the parameter substitution
                nodes.append(n)
            for be in body_edges:
                edges.append({**be, "source": pre + be["source"],
                              "target": pre + be["target"]})
            # the caller's records enter this iteration where the Macro Input did
            for src in cfg.get("dataFrom") or []:
                for ent in cfg.get("entries") or []:
                    edges.append({"source": src["source"], "target": pre + ent["target"],
                                  "sourceAnchor": src.get("sourceAnchor", "output"),
                                  "targetAnchor": ent.get("targetAnchor", "input")})
            tail = cfg.get("outputOf")
            if tail:
                copies.append(pre + tail)

        # union every iteration, then feed whatever the macro node fed
        if copies:
            uid = f"{mid}#union"
            nodes.append({"id": uid, "toolId": "velocity.union",
                          "config": {"by": cfg.get("unionBy", "name")}})
            for c in copies:
                edges.append({"source": c, "target": uid,
                              "sourceAnchor": "output", "targetAnchor": "input"})
            for e in downstream:
                edges.append({"source": uid, "target": e["target"],
                              "sourceAnchor": "output", "targetAnchor": e["targetAnchor"]})
        nodes[:] = [n for n in nodes if n["id"] != mid]
        edges[:] = [e for e in edges if e["source"] != mid and e["target"] != mid]
        _ = param
    return {"nodes": nodes, "edges": edges, "issues": issues}
