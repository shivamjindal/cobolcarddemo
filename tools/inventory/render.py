#!/usr/bin/env python3
"""Render tools/inventory/inventory.json as markdown tables and Mermaid graphs.

    python3 tools/inventory/render.py                  # markdown to stdout
    python3 tools/inventory/render.py --out tables.md
"""
from __future__ import annotations
import argparse, json, re, sys
from collections import defaultdict
from pathlib import Path

LETTER = {"read": "R", "browse": "B", "write": "W", "update": "U", "delete": "D", "define": "C"}
MODULE_LABEL = {
    "base": "base",
    "app-authorization-ims-db2-mq": "authorization (IMS, Db2, MQ)",
    "app-transaction-type-db2": "transaction type (Db2)",
    "app-vsam-mq": "VSAM-MQ bridge",
}
HUBS = {"COSGN00C", "COMEN01C", "COADM01C"}
STORE_TYPES = ("vsam", "db2", "ims", "mq", "tdq", "tsq", "cics")


def letters(access) -> str:
    return "".join(v for k, v in LETTER.items() if k in access)


def short(resource: str) -> str:
    kind, name = resource.split(":", 1)
    if kind in ("vsam", "seq"):
        name = name.removeprefix("AWS.M2.CARDDEMO.").removesuffix(".VSAM.KSDS").replace(".VSAM.", ".")
        return name
    if kind == "db2":
        return name.split(".")[-1]
    return f"{kind.upper()} {name}"


READS = {"read", "browse"}


def jobs_in(row: dict, reads: bool) -> list[str]:
    """Jobs whose evidence for this row includes a read (reads=True) or a change (reads=False)."""
    return sorted({
        m[1] for e in row["evidence"]
        if (m := re.match(r"JCL ([A-Z0-9#@$]+)/", e["via"])) and (bool(set(e["access"]) & READS) if reads else bool(set(e["access"]) - READS))
    })


def with_jobs(row: dict, reads: bool) -> str:
    jobs = jobs_in(row, reads)
    return f"{row['program']} ({', '.join(jobs)})" if jobs else row["program"]


def actor_label(inv: dict, row: dict, reads: bool) -> str:
    """Application programs by name; utilities qualified by the jobs that run them."""
    return row["program"] if inv["programs"].get(row["program"], {}).get("source") else with_jobs(row, reads)


def table(header: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) if c not in (None, "") else "" for c in r) + " |" for r in rows]
    return "\n".join(out)


def is_online(inv: dict, actor: str) -> bool:
    return inv["programs"].get(actor, {}).get("kind") in ("online", "online-sub")


def render(inv: dict) -> str:
    programs, access = inv["programs"], inv["access"]
    out = []

    out.append("## Counts by module\n")
    out.append(table(
        ["Module", "Programs", "Transactions", "Mapsets", "Copybooks", "Jobs"],
        [[MODULE_LABEL.get(m, m), c.get("programs", 0), c.get("transactions", 0), c.get("mapsets", 0), c.get("copybooks", 0), c.get("jobs", 0)]
         for m, c in inv["summary"].items()],
    ))

    out.append("\n\n## Transactions\n")
    rows = []
    for tid, t in inv["transactions"].items():
        p = programs.get(t["program"], {})
        rows.append([tid, t["program"], MODULE_LABEL.get(t["module"], t["module"]), ", ".join(p.get("mapsets", {})),
                     p.get("purpose") or ("no source" if not p.get("source") else ""), t.get("db2_plan")])
    out.append(table(["Transaction", "Program", "Module", "Mapset", "Purpose", "Db2 plan"], rows))

    out.append("\n\n## Programs\n")
    out.append("Kind: `online` is a transaction's first program, `online-sub` is reached only by XCTL/LINK, `batch` runs as a JCL step, "
               "`subprogram` is reached only by CALL.\n")
    rows = []
    for name, p in programs.items():
        entry = p.get("transactions", []) + [j.split("/")[0] for j in p.get("jobs", [])]
        calls = sorted({f"{c['kind']} {c['target']}" for c in p.get("calls", [])})
        rows.append([name, MODULE_LABEL.get(p["module"], p["module"]), p.get("kind"), p.get("language"), p.get("loc"),
                     ", ".join(entry), ", ".join(calls), ", ".join(p.get("mapsets", {})), p.get("purpose")])
    out.append(table(["Program", "Module", "Kind", "Lang", "LOC", "Entered from", "Calls", "Mapset", "Purpose"], rows))

    out.append("\n\n## CICS files\n")
    users = defaultdict(set)
    for name, p in programs.items():
        for f, use in p.get("cics_files", {}).items():
            users[f].add(f"{name} {letters(use['access'])}")
    out.append(table(["CICS file", "Dataset", "Programs"], [
        [f, (d.get("DSNAME") or "").removeprefix("AWS.M2.CARDDEMO."), ", ".join(sorted(users.get(f, [])))]
        for f, d in inv["cics"]["files"].items()
    ]))

    store_rows = [r for r in access if r["resource"].split(":")[0] in STORE_TYPES]
    stores = sorted({r["resource"] for r in store_rows}, key=lambda s: (STORE_TYPES.index(s.split(":")[0]), s))
    by_actor = defaultdict(dict)
    for r in store_rows:
        by_actor[r["program"]][r["resource"]] = r["access"]
    order = sorted(by_actor, key=lambda a: (not programs.get(a, {}).get("source"), not is_online(inv, a), a))
    out.append("\n\n## Access matrix\n")
    out.append("Letters: R read, B browse (sequential scan), W write/insert, U update/rewrite, D delete, C define/create. "
               "A utility row (IDCAMS, SORT, DSNTIAUL...) aggregates every job step that runs it. "
               "Alternate-index paths are folded into their base cluster. Online programs first, then batch.\n")
    for title, kinds in (("VSAM files", ("vsam", "cics")), ("Db2 tables, IMS databases, MQ and CICS queues", ("db2", "ims", "mq", "tdq", "tsq"))):
        cols = [s for s in stores if s.split(":")[0] in kinds]
        actors = [a for a in order if any(s in by_actor[a] for s in cols)]
        out.append(f"\n### {title}\n")
        out.append(table(["Program"] + [short(s) for s in cols], [[a] + [letters(by_actor[a].get(s, [])) for s in cols] for a in actors]))

    out.append("\n\n## Who reads and writes each store\n")
    out.append("Online means a CICS program; batch means a JCL step (application program, or utility with the jobs that run it).\n")
    rows = []
    for s in stores:
        cells = {"or": set(), "ow": set(), "br": set(), "bw": set()}
        for r in store_rows:
            if r["resource"] != s:
                continue
            online = is_online(inv, r["program"])
            changes = set(r["access"]) - READS
            if set(r["access"]) & READS:
                cells["or" if online else "br"].add(actor_label(inv, r, True))
            if changes:
                cells["ow" if online else "bw"].add(f"{actor_label(inv, r, False)} {letters(changes)}")
        rows.append([short(s)] + [", ".join(sorted(cells[k])) for k in ("or", "ow", "br", "bw")])
    out.append(table(["Store", "Online readers", "Online writers", "Batch readers", "Batch writers"], rows))

    out.append("\n\n## Sequential and GDG datasets\n")
    seq = defaultdict(lambda: {"w": set(), "r": set()})
    for r in access:
        if r["resource"].startswith("seq:"):
            changes = set(r["access"]) - READS
            if changes:
                seq[r["resource"]]["w"].add(f"{with_jobs(r, False)} {letters(changes)}")
            if set(r["access"]) & READS:
                seq[r["resource"]]["r"].add(with_jobs(r, True))
    datasets = inv["datasets"]
    rows = [[short(s), datasets.get(s.split(":", 1)[1], {}).get("type", "not in LISTCAT"),
             ", ".join(sorted(v["w"])), ", ".join(sorted(v["r"]))] for s, v in sorted(seq.items())]
    out.append(table(["Dataset", "LISTCAT", "Written by", "Read by"], rows))

    out.append("\n\n## Online call graph\n")
    returns = sorted({(n, c["target"]) for n, p in programs.items() for c in p.get("calls", []) if is_return_edge(n, c["target"])})
    out.append("Solid arrows are XCTL, thick arrows LINK, dotted arrows CALL. Rounded nodes are transaction IDs. "
               f"The {len(returns)} return edges back to sign-on or a menu (PF3, session timeout) are left out to keep the graph readable; "
               "they are in `inventory.json`.\n")
    out.append(online_graph(inv))

    out.append("\n\n## Batch graph\n")
    out.append("Jobs (rectangles) run application programs; dotted arrows are CALL; the dashed arrow is an online program submitting a proc "
               "through the internal reader.\n")
    out.append(batch_graph(inv))

    out.append("\n\n## Scheduler chains\n")
    chains = defaultdict(list)
    for e in inv["schedules"]:
        if e["from"]:
            chains[(e["scheduler"], e["folder"])].append(f"{e['from']} → {e['to']}")
        else:
            chains[(e["scheduler"], e["folder"])].insert(0, f"starts {e['to']}")
    out.append(table(["Scheduler", "Folder / schedule", "Edges"], [[s, f, "; ".join(v)] for (s, f), v in sorted(chains.items(), key=str)]))
    unscheduled = inv["findings"]["jobs_unscheduled"]
    out.append(f"\n\nNot in any scheduler ({len(unscheduled)}): {', '.join(unscheduled)}.")

    out.append("\n\n## Findings from the extractor\n")
    for key, value in inv["findings"].items():
        if not value:
            continue
        if isinstance(value, dict):
            items = [f"{k} ({', '.join(v)})" for k, v in value.items()]
        else:
            items = [v if isinstance(v, str) else f"{v['program']} {v['kind']} {v['expr']}" for v in value]
        out.append(f"- **{key}** ({len(items)}): {'; '.join(items)}")
    return "\n".join(out) + "\n"


def is_return_edge(source: str, target: str) -> bool:
    """XCTL back to sign-on or a menu. Sign-on's own XCTLs to the two menus are forward edges."""
    return target in HUBS and (source not in HUBS or target == "COSGN00C")


def node(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def online_graph(inv: dict) -> str:
    programs = inv["programs"]
    online = {n for n, p in programs.items() if p.get("kind") in ("online", "online-sub")}
    online |= {c["target"] for n in list(online) for c in programs[n].get("calls", [])}
    lines = ["```mermaid", "flowchart LR"]
    by_module = defaultdict(list)
    for n in sorted(online):
        by_module[programs[n]["module"]].append(n)
    for module, names in by_module.items():
        lines.append(f"  subgraph {node(module)}[\"{MODULE_LABEL.get(module, module)}\"]")
        for n in names:
            label = n if programs[n].get("source") else f"{n} (no source)"
            lines.append(f"    {node(n)}[\"{label}\"]")
            for tid in programs[n].get("transactions", []):
                lines.append(f"    t_{node(tid)}([\"{tid}\"]) --> {node(n)}")
        lines.append("  end")
    arrow = {"XCTL": "-->", "LINK": "==>", "CALL": "-.->"}
    for n in sorted(online):
        for c in sorted({(c["kind"], c["target"]) for c in programs[n].get("calls", [])}):
            kind, target = c
            if is_return_edge(n, target):
                continue
            lines.append(f"  {node(n)} {arrow[kind]} {node(target)}")
        for s in programs[n].get("submits", []):
            lines.append(f"  {node(n)} -. submits .-> p_{node(s.get('proc') or s.get('pgm'))}[[\"{s.get('proc') or s.get('pgm')}\"]]")
    lines.append("```")
    return "\n".join(lines)


def batch_graph(inv: dict) -> str:
    programs = inv["programs"]
    lines = ["```mermaid", "flowchart LR"]
    seen = set()
    for jname, job in inv["jobs"].items():
        app_steps = [s for s in job["steps"] if s.get("program") in programs]
        if not app_steps:
            continue
        lines.append(f"  j_{node(jname)}[\"{jname}\"]")
        for s in app_steps:
            lines.append(f"  j_{node(jname)} --> {node(s['program'])}([\"{s['program']}\"])")
            seen.add(s["program"])
    for pname, proc in inv["procs"].items():
        if proc.get("submitted_by"):
            for r in proc["runs"]:
                if r["program"] in programs:
                    lines.append(f"  p_{node(pname)}[[\"{pname} proc\"]] --> {node(r['program'])}")
            for s in proc["submitted_by"]:
                kind, name = s.split(":", 1)
                lines.append(f"  {node(name)}[\"{name} ({'online' if kind == 'program' else kind})\"] -. submits .-> p_{node(pname)}")
    for jname, job in inv["jobs"].items():
        for s in job.get("submitted_by", []):
            kind, name = s.split(":", 1)
            src = f"j_{node(name)}" if kind == "job" else node(name)
            lines.append(f"  {src}[\"{name}\"] -. submits .-> j_{node(jname)}[\"{jname}\"]")
    for n in sorted(seen | {c["target"] for n in seen for c in programs[n].get("calls", [])}):
        for c in programs.get(n, {}).get("calls", []):
            if c["kind"] == "CALL":
                lines.append(f"  {node(n)} -.-> {node(c['target'])}")
    lines.append("```")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", type=Path, default=Path(__file__).with_name("inventory.json"))
    ap.add_argument("--out", default="-")
    args = ap.parse_args(argv)
    text = render(json.loads(args.json.read_text()))
    if args.out == "-":
        sys.stdout.write(text)
    else:
        Path(args.out).write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
