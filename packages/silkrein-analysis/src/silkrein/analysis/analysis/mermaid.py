"""Mermaid diagram emitters for power + enable trees."""
from __future__ import annotations

import re


def _sanitize(name: str) -> str:
    """Make a string safe to use as a mermaid node ID."""
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def _escape_label(label: str) -> str:
    return label.replace('"', "'").replace("\n", " ")


def render_power_tree(power_tree: dict) -> str:
    """Render a power tree as a mermaid ``flowchart TD`` diagram.

    ``power_tree`` is the dict returned by :func:`power_tree.build_power_tree`.
    """
    lines = ["flowchart TD"]

    # External sources
    for src in power_tree["sources"]:
        node_id = _sanitize(f"SRC_{src}")
        lines.append(f'  {node_id}["{_escape_label(src)} (external)"]')

    # Regulators
    for reg in power_tree["regulators"]:
        rid = _sanitize(f"REG_{reg['ref']}")
        label = f"{reg['ref']} {reg['value']} ({reg['kind_guess']})"
        lines.append(f'  {rid}["{_escape_label(label)}"]')

    # Rails as rounded nodes
    for rail in power_tree["rails"]:
        nid = _sanitize(f"NET_{rail['name']}")
        label = f"{rail['name']}"
        if rail.get("voltage_nominal_v"):
            label += f" ({rail['voltage_nominal_v']} V)"
        label += f" · {rail['consumer_count']} consumers"
        lines.append(f'  {nid}(("{_escape_label(label)}"))')

    # Source → rail edges (for top-level rails with no regulator)
    rail_names = {r["name"] for r in power_tree["rails"]}
    for src in power_tree["sources"]:
        lines.append(f"  {_sanitize('SRC_' + src)} --> {_sanitize('NET_' + src)}")

    # Regulator input/output edges
    for reg in power_tree["regulators"]:
        rid = _sanitize(f"REG_{reg['ref']}")
        for net in reg["input_rails"]:
            if net in rail_names:
                lines.append(f"  {_sanitize('NET_' + net)} --> {rid}")
        for net in reg["output_rails"]:
            if net in rail_names:
                lines.append(f"  {rid} --> {_sanitize('NET_' + net)}")

    return "\n".join(lines)


def _judged_pins(enable_tree: dict) -> list[str]:
    """Held-inactive pins (red), and those that wait for a driver or whose active
    level is undecided (dotted, with the question)."""
    lines = [f'  {_sanitize("C_" + row["target"])}["{row["target"]} '
             f'({row["target_pin"]} held {row["held_level"]}: inactive!)"]:::held'
             for row in enable_tree.get("held_inactive", ())]
    if lines:
        lines.append("  classDef held fill:#fdd,stroke:#c00,stroke-width:2px")
    for key, says in (("waits_for_driver", "inactive until driven"),
                      ("undecided", "active level undecided")):
        for row in enable_tree.get(key, ()):
            sources = [p["pulled_to"] for p in row["pulls"]] or [row["net"]]
            lines += [f'  {_sanitize("NET_" + s)}(("{s}")) -.->|{says}| '
                      f'{_sanitize("C_" + row["target"])}["{row["target"]}"]' for s in sources]
    return lines


def render_enable_tree(enable_tree: dict) -> str:
    """Render the enable-tree as a mermaid ``flowchart LR`` diagram.

    ``enable_tree`` is the dict returned by :func:`enable_tree.build_enable_tree`.
    """
    lines = ["flowchart LR"]

    # Active driver edges. When the proximate driver is a logic gate
    # (Phase 12a close-out tagged the edge with ``ultimate_drivers``),
    # also surface each ultimate driver as a dotted edge into the gate
    # so reviewers see "U1 -.-> [U8] -->|enable| U2" instead of just
    # "U8 --> U2". Dedupe ultimates across the gate node's fan-in so
    # a single gate with multiple edges doesn't duplicate lines.
    gate_ultimates: dict[str, set[tuple[str, str]]] = {}
    for e in enable_tree["active_edges"]:
        driver = _sanitize(f"C_{e['driver']}")
        target = _sanitize(f"C_{e['target']}")
        lines.append(f'  {driver}["{e["driver"]}"] -->|{e["function"]}| {target}["{e["target"]}"]')
        for u in e.get("ultimate_drivers", []) or ():
            kind = u.get("kind", "active")
            if kind == "active":
                gate_ultimates.setdefault(e["driver"], set()).add(
                    (u["ref"], u.get("via_net") or "")
                )

    for gate_ref, ultimates in gate_ultimates.items():
        gate = _sanitize(f"C_{gate_ref}")
        for u_ref, via in sorted(ultimates):
            u_node = _sanitize(f"C_{u_ref}")
            label = f"via {via}" if via else "ultimate"
            lines.append(
                f'  {u_node}["{u_ref}"] -.->|{label}| {gate}'
            )

    # HW-enabled (pull resistor)
    for h in enable_tree["hw_enabled"]:
        target = _sanitize(f"C_{h['target']}")
        for p in h["pulls"]:
            rail = _sanitize(f"NET_{p['pulled_to']}")
            lines.append(
                f'  {rail}(("{p["pulled_to"]}")) -.->|pull {p["direction"]} via {p["resistor"]}| {target}["{h["target"]}"]'
            )

    # Rail-tied enable
    for r in enable_tree["rail_tied"]:
        rail = _sanitize(f"NET_{r['rail']}")
        target = _sanitize(f"C_{r['target']}")
        lines.append(
            f'  {rail}(("{r["rail"]}")) -.->|always-on| {target}["{r["target"]}"]'
        )

    lines += _judged_pins(enable_tree)

    # Floating pins — render as red node for the target
    for f in enable_tree["floating"]:
        target = _sanitize(f"C_{f['target']}")
        lines.append(f'  {target}["{f["target"]} ({f["target_pin"]} floating!)"]:::floating')

    if enable_tree["floating"]:
        lines.append("  classDef floating fill:#fdd,stroke:#c00,stroke-width:2px")

    return "\n".join(lines)
