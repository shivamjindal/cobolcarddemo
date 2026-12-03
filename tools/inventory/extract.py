#!/usr/bin/env python3
"""Inventory and dependency map of the CardDemo mainframe sources under app/.

Reads CICS CSD exports, JCL, procs, control cards, schedulers, COBOL, ASM,
copybooks, BMS maps, LISTCAT, IMS DBD/PSB and Db2 DDL/DCLGEN, then writes one
JSON document. Static analysis only: see tools/inventory/README.md for what
each field means and where the extraction is approximate.

    python3 tools/inventory/extract.py              # writes tools/inventory/inventory.json
    python3 tools/inventory/extract.py --out -      # prints to stdout
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import xml.etree.ElementTree as ET
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCHEMA = "carddemo-inventory/1"

ACCESS_ORDER = ["read", "browse", "write", "update", "delete", "define"]

CICS_FILE_ACCESS = {
    "READ": "read", "WRITE": "write", "REWRITE": "update", "DELETE": "delete",
    "STARTBR": "browse", "READNEXT": "browse", "READPREV": "browse", "RESETBR": "browse", "ENDBR": "browse",
}
BATCH_VERB_ACCESS = {"READ": "read", "READ NEXT": "browse", "START": "browse", "WRITE": "write", "REWRITE": "update", "DELETE": "delete"}
OPEN_MODE_ACCESS = {"INPUT": ["read"], "OUTPUT": ["write"], "EXTEND": ["write"], "I-O": ["read", "update"]}
DLI_ACCESS = {
    "GU": "read", "GHU": "read", "GN": "browse", "GHN": "browse", "GNP": "browse", "GHNP": "browse",
    "ISRT": "write", "REPL": "update", "DLET": "delete",
}
PROCOPT_ACCESS = {"G": ["read"], "I": ["write"], "R": ["update"], "D": ["delete"], "L": ["write"], "A": ["read", "write", "update", "delete"]}
QUEUE_ACCESS = {"WRITEQ": "write", "READQ": "read", "DELETEQ": "delete"}
MQ_API = {"MQCONN", "MQCONNX", "MQDISC", "MQOPEN", "MQCLOSE", "MQGET", "MQPUT", "MQPUT1", "MQINQ", "MQSET"}
IMS_CALL_API = {"CBLTDLI", "AIBTDLI"}
DB2_UTILITIES = {"DSNTEP2", "DSNTEP4", "DSNTIAUL", "DSNTIAD"}
SYSTEM_DDS = {
    "STEPLIB", "JOBLIB", "SYSPRINT", "SYSOUT", "SYSUDUMP", "SYSABEND", "SYSABOUT", "CEEDUMP", "SYSTSPRT",
    "SYSTSIN", "SYSIN", "ISFIN", "ISFOUT", "CMDOUT", "DFSRESLB", "IMS", "PROCLIB", "DFSSEL", "DBRMLIB",
    "SYSEXEC", "IEFRDER", "IMSLOGR", "IMSERR", "ABENDAID", "SYSOUX", "SYSPUNCH", "SYSDBOUT", "OUTDD",
    "DFHCSD", "SYMNAMES", "SYSUT3", "SYSUT4", "DFSVSAMP", "RECON1", "RECON2", "RECON3",
}
CALL_STOP_WORDS = {
    "END-CALL", "ON", "EXCEPTION", "OVERFLOW", "NOT", "IF", "ELSE", "END-IF", "MOVE", "PERFORM", "DISPLAY",
    "EVALUATE", "WHEN", "GO", "GOBACK", "STOP", "EXIT", "SET", "CALL", "COMPUTE", "ADD", "SUBTRACT",
    "INITIALIZE", "STRING", "CONTINUE", "END-EVALUATE", "END-PERFORM", "RETURNING", "READ", "WRITE",
    "OPEN", "CLOSE", "BY", "REFERENCE", "CONTENT", "VALUE", "OF", "IN",
}

NAME_RE = re.compile(r"[A-Z$#@][A-Z0-9$#@]{0,7}")
LIT = re.compile(r"\x01(\d+)\x02")
LIT_SRC = re.compile(r"'(?:[^'\n]|'')*'|\"(?:[^\"\n]|\"\")*\"")
KW = r"(?<![A-Z0-9-])"
EXEC_RE = re.compile(KW + r"EXEC\s+(CICS|SQL|DLI)\b(.*?)" + KW + r"END-EXEC\b", re.S)
COPY_RE = re.compile(KW + r"COPY\s+['\"]?([A-Z0-9][A-Z0-9#@$-]*)")
INCLUDE_RE = re.compile(KW + r"INCLUDE\s+([A-Z0-9][A-Z0-9#@$-]*)")
MOVE_RE = re.compile(
    KW + r"MOVE\s+(?:ALL\s+)?(\x01\d+\x02|[A-Z0-9][A-Z0-9-]*)(?:\s+(?:OF|IN)\s+[A-Z0-9-]+)?\s+TO\s+([A-Z0-9][A-Z0-9-]*)"
)
CALL_RE = re.compile(KW + r"CALL\s+(\x01\d+\x02|[A-Z0-9][A-Z0-9-]*)((?:\s+USING\b(?:\s+(?:\x01\d+\x02|[A-Z0-9][A-Z0-9-]*),?)+)?)")
BATCH_IO_RE = re.compile(
    KW + r"(READ|WRITE|REWRITE|DELETE|START)\s+([A-Z0-9][A-Z0-9-]*)(\s+NEXT)?(?:\s+RECORD)?(?:\s+(?:INTO|FROM)\s+([A-Z0-9][A-Z0-9-]*))?"
)
SQL_TABLE_RE = re.compile(r"\b(FROM|JOIN|INTO|UPDATE|TABLE|ON)\s+([A-Z][A-Z0-9_]*(?:\.[A-Z][A-Z0-9_]*)?)")
QUEUE_FIELD_RE = re.compile(r"QUEUE|QNAME|Q-NAME|OBJECTNAME")
QUEUE_NAME_RE = re.compile(r"[A-Z0-9][A-Z0-9._%/]{0,47}")


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def ordered(accesses) -> list[str]:
    return [a for a in ACCESS_ORDER if a in set(accesses)]


def source_files(app: Path, subdir: str, exts: set[str]) -> list[Path]:
    return sorted(
        p for d in app.glob(f"**/{subdir}") if d.is_dir()
        for p in d.iterdir() if p.is_file() and p.suffix.lower() in exts
    )


def module_of(path: Path, app: Path) -> str:
    first = path.relative_to(app).parts[0]
    return first if first.startswith("app-") else "base"


def scan_options(body: str) -> list[tuple[str, str | None]]:
    """Split `WORD(arg) WORD WORD (arg)` into (word, arg) pairs, honouring nested parentheses."""
    out, i, n = [], 0, len(body)
    word_re = re.compile(r"\s*([A-Z0-9][A-Z0-9-]*)\s*")
    while i < n:
        m = word_re.match(body, i)
        if not m:
            i += 1
            continue
        word, i, arg = m[1], m.end(), None
        if i < n and body[i] == "(":
            depth, j = 0, i
            while j < n:
                depth += {"(": 1, ")": -1}.get(body[j], 0)
                if depth == 0:
                    break
                j += 1
            arg, i = body[i + 1:j].strip(), j + 1
        out.append((word, arg))
    return out


def first_opt(opts, *words):
    return next((arg for word, arg in opts if word in words and arg is not None), None)


def sql_table_access(statement: str, known_tables: set[str]) -> dict[str, set[str]]:
    """Map each table named in one SQL statement to the access it gets."""
    words = statement.split()
    if not words:
        return {}
    verb = words[0]
    if verb == "DECLARE":
        if "TABLE" in words[:4]:
            return {}
        verb = "CURSOR" if "CURSOR" in words[:4] else verb
    if verb not in {"SELECT", "CURSOR", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "WITH"}:
        return {}
    found: dict[str, set[str]] = defaultdict(set)
    target_done = False
    for m in SQL_TABLE_RE.finditer(statement):
        keyword, table = m[1], m[2]
        if table.startswith("SYSIBM.") or ("." not in table and table not in known_tables):
            continue
        if verb == "INSERT" and keyword == "INTO" and not target_done:
            found[table].add("write")
            target_done = True
        elif verb == "UPDATE" and keyword == "UPDATE":
            found[table].add("update")
        elif verb == "DELETE" and keyword == "FROM" and not target_done:
            found[table].add("delete")
            target_done = True
        elif verb in {"CREATE", "DROP"} and keyword in {"TABLE", "ON"}:
            found[table].add("define" if verb == "CREATE" else "delete")
        elif keyword in {"FROM", "JOIN"}:
            found[table].add("browse" if verb == "CURSOR" else "read")
    return found


# ---------------------------------------------------------------- COBOL


def cobol_code(path: Path) -> list[tuple[int, str]]:
    """Upper-cased code area (columns 8-72) of each non-comment line, continuation lines joined."""
    out: list[tuple[int, str]] = []
    for n, raw in enumerate(read_lines(path), 1):
        raw = raw.replace("\t", " ")
        if len(raw) < 7 or raw[6] in "*/Dd":
            continue
        code = raw[7:72].upper()
        if raw[6] == "-" and out:
            cont = code.lstrip()
            if cont[:1] in "'\"":
                cont = cont[1:]
            ln, prev = out[-1]
            out[-1] = (ln, prev.rstrip() + cont)
            continue
        out.append((n, code))
    return out


def strip_literals(code: str) -> str:
    return re.sub(r"'[^']*'?|\"[^\"]*\"?", "''", code)


def expand_copybooks(path, module, books, used, missing, stack=()) -> list[tuple[str, int, str]]:
    """Source lines with COPY and EXEC SQL INCLUDE members inlined, tagged with their origin member."""
    origin = path.stem.upper()
    lines: list[tuple[str, int, str]] = []
    sql_open, pending = False, []

    def include(name):
        member = books.find(name, module)
        if member is None:
            missing.add(name)
            return
        used.add(member.stem.upper())
        if member not in stack:
            lines.extend(expand_copybooks(member, module, books, used, missing, stack + (path,)))

    for n, code in cobol_code(path):
        bare = strip_literals(code)
        lines.append((origin, n, code))
        m = COPY_RE.search(bare)
        if m:
            include(m[1])
        if "EXEC SQL" in bare:
            sql_open = True
        if sql_open:
            pending += INCLUDE_RE.findall(bare)
        if "END-EXEC" in bare:
            sql_open = False
            for name in pending:
                include(name)
            pending = []
    return lines


class Copybooks:
    def __init__(self, app: Path):
        self.paths: dict[str, list[Path]] = defaultdict(list)
        for sub in ("cpy", "cpy-bms", "dcl"):
            for p in source_files(app, sub, {".cpy", ".dcl"}):
                self.paths[p.stem.upper()].append(p)
        self.app = app

    def find(self, name: str, module: str) -> Path | None:
        candidates = self.paths.get(name.upper(), [])
        for want in (module, "base"):
            for p in candidates:
                if module_of(p, self.app) == want:
                    return p
        return candidates[0] if candidates else None


def blank_exec(text: str) -> str:
    """Replace EXEC ... END-EXEC blocks with spaces (newlines kept) ending in a period, preserving offsets."""
    def sub(m):
        s = re.sub(r"[^\n]", " ", m[0])
        return s[:-1] + "."
    return EXEC_RE.sub(sub, text)


def sentences(text: str):
    start = 0
    for m in re.finditer(r"\.(?=\s|$)", text):
        yield start, text[start:m.start()]
        start = m.end()
    if text[start:].strip():
        yield start, text[start:]


def header_function(path: Path) -> str | None:
    """The 'Function :' line of the standard CardDemo header comment, with its continuation lines."""
    lines = [l[6:72].rstrip() for l in read_lines(path)[:60]]
    for i, line in enumerate(lines):
        m = re.match(r"\*\s*FUNCTION\s*:\s*(.*?)[\s*]*$", line, re.I)
        if not m:
            continue
        text = [m[1]]
        for nxt in lines[i + 1:i + 4]:
            c = re.match(r"\*\s{4,}(\S.*?)[\s*]*$", nxt)
            if not c or re.match(r"[\w ]+:", c[1]):
                break
            text.append(c[1])
        return " ".join(t for t in text if t) or None
    return None


class CobolProgram:
    """Static facts about one COBOL program, after copybook expansion."""

    def __init__(self, path: Path, app: Path, books: Copybooks):
        self.path, self.name, self.module = path, path.stem.upper(), module_of(path, app)
        self.used, self.missing = set(), set()
        lines = expand_copybooks(path, self.module, books, self.used, self.missing)
        self.origins = [o for o, _, _ in lines]
        self.linenos = [n for _, n, _ in lines]
        self.loc = sum(1 for o in self.origins if o == self.name)
        self.purpose = header_function(path)
        self.lits: list[str] = []
        self.masked = LIT_SRC.sub(self._keep_literal, "\n".join(code for _, _, code in lines))
        self.newlines = [i for i, c in enumerate(self.masked) if c == "\n"]
        pd = re.search(r"\bPROCEDURE\s+DIVISION\b", self.masked)
        self.data_end = pd.start() if pd else len(self.masked)
        self.items: dict[str, list[dict]] = defaultdict(list)
        self.values_by_origin: dict[str, set[str]] = defaultdict(set)
        self.selects: dict[str, dict] = {}
        self.fd_records: dict[str, str] = {}
        self.moves: dict[str, list[str]] = defaultdict(list)
        self._parse_data()
        self.proc = blank_exec(self.masked[self.data_end:])
        for m in MOVE_RE.finditer(self.proc):
            self.moves[m[2]].append(m[1])
        pid = re.search(r"\bPROGRAM-ID\.?\s+(\x01\d+\x02|[A-Z0-9][A-Z0-9-]*)", self.masked)
        self.program_id = (self._lit(pid[1]) or pid[1]).strip() if pid else None

    def _keep_literal(self, m) -> str:
        q = m[0][0]
        self.lits.append(m[0][1:-1].replace(q + q, q))
        return f"\x01{len(self.lits) - 1}\x02"

    def _lit(self, token: str) -> str | None:
        m = LIT.fullmatch(token.strip())
        return self.lits[int(m[1])] if m else None

    def where(self, offset: int) -> dict:
        i = bisect_left(self.newlines, offset)
        origin = self.origins[i]
        return {"line": self.linenos[i]} if origin == self.name else {"copybook": origin, "line": self.linenos[i]}

    def _parse_data(self):
        text = blank_exec(self.masked[:self.data_end])
        section, group01, current_fd = None, None, None
        for off, sentence in sentences(text):
            st = " ".join(sentence.split())
            sec = re.search(r"\b(FILE|WORKING-STORAGE|LOCAL-STORAGE|LINKAGE)\s+SECTION\b", st)
            if sec:
                section, current_fd = sec[1], None
                continue
            if st.startswith("SELECT "):
                self._parse_select(st)
                continue
            fd = re.match(r"(FD|SD)\s+([A-Z0-9-]+)", st)
            if fd:
                current_fd = fd[2]
                continue
            m = re.match(r"(\d{1,2})\s+([A-Z0-9][A-Z0-9-]*)?", st)
            if not m:
                continue
            level, name = int(m[1]), m[2] or "FILLER"
            if name in {"PIC", "PICTURE", "VALUE", "OCCURS", "REDEFINES", "USAGE", "COMP", "COMP-3"}:
                name = "FILLER"
            if level == 88:
                continue
            if level in (1, 77):
                group01 = name
                if section == "FILE" and current_fd:
                    self.fd_records[name] = current_fd
            value = re.search(r"\bVALUES?\s+(?:IS\s+|ARE\s+)?\x01(\d+)\x02", st)
            value = self.lits[int(value[1])] if value else None
            origin = self.origins[bisect_left(self.newlines, off + len(sentence) - len(sentence.lstrip()))]
            if value is not None:
                self.values_by_origin[origin].add(value.strip())
            self.items[name].append({
                "origin": origin,
                "value": value,
                "cross": section == "LINKAGE" or "COMMAREA" in (group01 or ""),
            })

    def _parse_select(self, st: str):
        m = re.match(r"SELECT\s+(?:OPTIONAL\s+)?([A-Z0-9-]+)\s+ASSIGN\s+(?:TO\s+)?(\x01\d+\x02|[A-Z0-9-]+)", st)
        if not m:
            return
        dd = (self._lit(m[2]) or m[2]).strip()
        dd = re.sub(r"^(?:(?:UT|DA)-)?(?:S|AS)-", "", dd)
        org = re.search(r"ORGANIZATION\s+(?:IS\s+)?(LINE\s+SEQUENTIAL|INDEXED|SEQUENTIAL|RELATIVE)", st)
        acc = re.search(r"ACCESS\s+(?:MODE\s+)?(?:IS\s+)?(SEQUENTIAL|RANDOM|DYNAMIC)", st)
        self.selects[m[1]] = {
            "dd": dd,
            "organization": org[1] if org else "SEQUENTIAL",
            "access_mode": acc[1] if acc else "SEQUENTIAL",
        }

    def is_cross(self, name: str) -> bool:
        return any(d["cross"] for d in self.items.get(name, []))

    def resolve(self, expr: str, depth: int = 0) -> tuple[set[str], set[str], set[str]]:
        """Possible literal values of an operand: (values, unresolved operands, how they were found)."""
        expr = expr.strip()
        while expr.startswith("(") and expr.endswith(")"):
            expr = expr[1:-1].strip()
        lit = self._lit(expr)
        if lit is not None:
            return {lit.strip()}, set(), {"literal"}
        m = re.match(r"([A-Z0-9][A-Z0-9-]*)\s*(\()?", expr)
        if not m:
            return set(), {expr}, set()
        name = m[1]
        if m[2]:
            values = set().union(*(self.values_by_origin[d["origin"]] for d in self.items.get(name, [])))
            return values, set() if values else {expr}, {"table"}
        values, unresolved, via = set(), set(), set()
        for d in self.items.get(name, []):
            if d["value"] is not None and d["value"].strip():
                values.add(d["value"].strip())
                via.add("constant")
        for src in self.moves.get(name, []):
            lit = self._lit(src)
            if lit is not None:
                values.add(lit.strip())
                via.add("move")
            elif depth < 3 and not self.is_cross(src):
                v, u, w = self.resolve(src, depth + 1)
                values, unresolved, via = values | v, unresolved | u, via | w
            else:
                unresolved.add(src)
        if not values and not unresolved:
            unresolved.add(name)
        return values, unresolved, via

    def names(self, expr: str, known: set[str]) -> tuple[list[str], list[str], str]:
        values, unresolved, via = self.resolve(expr)
        keep = sorted(v for v in values if NAME_RE.fullmatch(v) and ("table" not in via or v in known))
        if "table" in via and not keep:
            unresolved = {expr.strip()}
        return keep, sorted(unresolved), "+".join(sorted(via)) or "unresolved"

    def record_copybook(self, item: str | None) -> str | None:
        if not item:
            return None
        m = re.match(r"\(?\s*([A-Z0-9][A-Z0-9-]*)", item)
        origins = {d["origin"] for d in self.items.get(m[1], [])} if m else set()
        origins.discard(self.name)
        return min(origins) if origins else None

    def analyse(self, known_programs: set[str], known_tables: set[str], segment_dbd: dict[str, str]) -> dict:
        calls, unresolved_calls, transids, submits = [], [], [], []
        mapsets: dict[str, dict] = defaultdict(lambda: {"maps": set(), "ops": set()})
        cics_files: dict[str, dict] = defaultdict(lambda: {"ops": set(), "access": set(), "records": set()})
        queues: dict[str, dict] = defaultdict(lambda: {"ops": set(), "access": set()})
        db2: dict[str, dict] = defaultdict(lambda: {"ops": set(), "access": set()})
        segments: dict[str, dict] = defaultdict(lambda: {"ops": set(), "access": set()})
        psbs, mq_verbs, runtime, interfaces = set(), set(), set(), set()
        mq_trigger = False

        def add_call(kind, expr, offset):
            targets, unresolved, via = self.names(expr, known_programs)
            for t in targets:
                if t == self.name and via != "literal":
                    continue
                calls.append({"kind": kind, "target": t, "via": via, **self.where(offset)})
            for u in unresolved:
                unresolved_calls.append({"kind": kind, "expr": u, **self.where(offset)})

        for m in EXEC_RE.finditer(self.masked):
            kind, body, offset = m[1], m[2], m.start()
            if kind == "CICS":
                interfaces.add("CICS")
                opts = scan_options(body)
                if not opts:
                    continue
                verb = opts[0][0]
                if verb in ("XCTL", "LINK") and first_opt(opts, "PROGRAM"):
                    add_call(verb, first_opt(opts, "PROGRAM"), offset)
                elif verb in ("RETURN", "START") and first_opt(opts, "TRANSID"):
                    values, unresolved, _ = self.names(first_opt(opts, "TRANSID"), set())
                    for t in values + unresolved:
                        transids.append({"kind": verb, "transid": t, **self.where(offset)})
                elif verb in CICS_FILE_ACCESS and first_opt(opts, "FILE", "DATASET"):
                    for f in self.names(first_opt(opts, "FILE", "DATASET"), set())[0]:
                        op = verb + (" UPDATE" if ("UPDATE", None) in opts else "")
                        cics_files[f]["ops"].add(op)
                        cics_files[f]["access"].add(CICS_FILE_ACCESS[verb])
                        rec = self.record_copybook(first_opt(opts, "INTO", "FROM"))
                        if rec:
                            cics_files[f]["records"].add(rec)
                elif verb in ("SEND", "RECEIVE") and first_opt(opts, "MAP"):
                    maps = self.names(first_opt(opts, "MAP"), set())[0]
                    sets = self.names(first_opt(opts, "MAPSET"), set())[0] if first_opt(opts, "MAPSET") else maps
                    for ms in sets:
                        mapsets[ms]["maps"].update(maps)
                        mapsets[ms]["ops"].add(verb)
                elif verb in QUEUE_ACCESS:
                    qtype = "TD" if ("TD", None) in opts else "TS"
                    expr = first_opt(opts, "QUEUE", "QNAME")
                    for q in (self.names(expr, set())[0] if expr else []) or ["?"]:
                        queues[f"{qtype}:{q}"]["ops"].add(verb)
                        queues[f"{qtype}:{q}"]["access"].add(QUEUE_ACCESS[verb])
                elif verb == "RETRIEVE" and (first_opt(opts, "INTO") or "").strip() == "MQTM":
                    mq_trigger = True
            elif kind == "SQL":
                stmt = " ".join(body.split())
                if stmt.startswith("INCLUDE"):
                    continue
                interfaces.add("SQL")
                verb = stmt.split()[0]
                for table, acc in sql_table_access(stmt, known_tables).items():
                    db2[table]["ops"].add("CURSOR" if "browse" in acc else verb)
                    db2[table]["access"].update(acc)
            else:
                interfaces.add("EXEC DLI")
                opts = scan_options(body)
                if not opts:
                    continue
                verb = opts[0][0]
                if verb == "SCHD" and first_opt(opts, "PSB"):
                    psbs.update(self.names(first_opt(opts, "PSB"), set())[0])
                elif verb in DLI_ACCESS:
                    segs = [arg for word, arg in opts if word == "SEGMENT" and arg] or ["*"]
                    for seg in segs:
                        segments[seg]["ops"].add(verb)
                        segments[seg]["access"].add(DLI_ACCESS[verb])

        for m in CALL_RE.finditer(self.proc):
            args = []
            for tok in re.findall(r"\x01\d+\x02|[A-Z0-9][A-Z0-9-]*", m[2])[1:]:
                if tok in CALL_STOP_WORDS:
                    if tok in {"BY", "REFERENCE", "CONTENT", "VALUE", "OF", "IN"}:
                        continue
                    break
                args.append(tok)
            literal = self._lit(m[1])
            targets = [literal.strip()] if literal is not None else self.names(m[1], known_programs)[0]
            offset = self.data_end + m.start()
            if not targets:
                unresolved_calls.append({"kind": "CALL", "expr": m[1], **self.where(offset)})
            for t in targets:
                if t in MQ_API:
                    mq_verbs.add(t)
                elif t in IMS_CALL_API:
                    interfaces.add("CBLTDLI")
                    func = self.names(args[0], set())[0] if args else []
                    for f in func:
                        for a in args[3:]:
                            for ssa in self.resolve(a)[0] or {"*"}:
                                seg = ssa[:8].strip() or "*"
                                segments[seg]["ops"].add(f)
                                if f in DLI_ACCESS:
                                    segments[seg]["access"].add(DLI_ACCESS[f])
                        if len(args) <= 3 and f in DLI_ACCESS:
                            segments["*"]["ops"].add(f)
                            segments["*"]["access"].add(DLI_ACCESS[f])
                elif t.startswith(("CEE", "DSN")):
                    runtime.add(t)
                else:
                    calls.append({
                        "kind": "CALL", "target": t,
                        "via": "literal" if literal is not None else self.names(m[1], known_programs)[2],
                        **self.where(offset),
                    })
        if "MQTM-QNAME" in self.proc:
            mq_trigger = True

        mq_queues = set()
        for target, srcs in self.moves.items():
            if QUEUE_FIELD_RE.search(target):
                mq_queues.update(v for s in srcs if (v := (self._lit(s) or "").strip()) and QUEUE_NAME_RE.fullmatch(v))
        for name, defs in self.items.items():
            if QUEUE_FIELD_RE.search(name):
                mq_queues.update(v for d in defs if (v := (d["value"] or "").strip()) and QUEUE_NAME_RE.fullmatch(v))
        mq_queues = {q for q in mq_queues if len(q) >= 4}
        if not mq_verbs:
            mq_queues = set()

        for lit in self.lits:
            jcl = re.match(r"//\S*\s+EXEC\s+(PROC=|PGM=)?([A-Z0-9#@$]+)", lit.strip())
            if jcl:
                submits.append({"proc" if jcl[1] != "PGM=" else "pgm": jcl[2]})

        batch_files = self._batch_files()
        if self.selects:
            interfaces.add("FILE")

        dedup = {}
        for c in calls:
            dedup.setdefault((c["kind"], c["target"]), c)
        return {
            "module": self.module,
            "source": rel(self.path),
            "language": "COBOL",
            "program_id": self.program_id,
            "loc": self.loc,
            "purpose": self.purpose,
            "interfaces": sorted(interfaces | ({"MQ"} if mq_verbs else set())),
            "copybooks": sorted(self.used),
            "copybooks_missing": sorted(self.missing),
            "calls": sorted(dedup.values(), key=lambda c: (c["kind"], c["target"])),
            "unresolved_calls": sorted({(u["kind"], u["expr"]): u for u in unresolved_calls}.values(), key=lambda u: (u["kind"], u["expr"])),
            "transids": sorted({(t["kind"], t["transid"]): t for t in transids}.values(), key=lambda t: (t["kind"], t["transid"])),
            "mapsets": {k: {"maps": sorted(v["maps"]), "ops": sorted(v["ops"])} for k, v in sorted(mapsets.items())},
            "cics_files": {k: {"ops": sorted(v["ops"]), "access": ordered(v["access"]), "records": sorted(v["records"])} for k, v in sorted(cics_files.items())},
            "batch_files": batch_files,
            "db2": {k: {"ops": sorted(v["ops"]), "access": ordered(v["access"])} for k, v in sorted(db2.items())},
            "ims": {
                "psbs": sorted(psbs),
                "segments": {k: {"ops": sorted(v["ops"]), "access": ordered(v["access"]), "dbd": segment_dbd.get(k)} for k, v in sorted(segments.items())},
            },
            "mq": {"verbs": sorted(mq_verbs), "queues": sorted(mq_queues), "trigger": mq_trigger and bool(mq_verbs), "reply_to": "REPLYTOQ" in self.proc and bool(mq_verbs)},
            "queues": {k: {"ops": sorted(v["ops"]), "access": ordered(v["access"])} for k, v in sorted(queues.items())},
            "runtime": sorted(runtime),
            "submits": sorted(submits, key=lambda s: sorted(s.items())),
        }

    def _batch_files(self) -> dict:
        if not self.selects:
            return {}
        files = {f: {**sel, "open": set(), "ops": set(), "access": set(), "records": set()} for f, sel in self.selects.items()}
        for m in re.finditer(KW + r"OPEN(?![A-Z0-9-])", self.proc):
            mode = None
            for tok in re.findall(r"[A-Z0-9][A-Z0-9-]*", self.proc[m.end():m.end() + 400]):
                if tok in OPEN_MODE_ACCESS:
                    mode = tok
                elif tok in files and mode:
                    files[tok]["open"].add(mode)
                else:
                    break
        for m in BATCH_IO_RE.finditer(self.proc):
            verb, name, nxt, item = m[1], m[2], m[3], m[4]
            f = self.fd_records.get(name) if verb in ("WRITE", "REWRITE") else name
            if f not in files:
                continue
            keyed = files[f]["organization"] in ("INDEXED", "RELATIVE")
            op = "READ NEXT" if verb == "READ" and (nxt or (keyed and files[f]["access_mode"] == "SEQUENTIAL")) else verb
            files[f]["ops"].add(op)
            files[f]["access"].add(BATCH_VERB_ACCESS[op] if keyed or op != "READ NEXT" else "read")
            rec = self.record_copybook(item)
            if rec:
                files[f]["records"].add(rec)
        out = {}
        for f, v in sorted(files.items()):
            access = v["access"] or {a for mode in v["open"] for a in OPEN_MODE_ACCESS[mode]}
            out[f] = {**v, "open": sorted(v["open"]), "ops": sorted(v["ops"]), "access": ordered(access), "records": sorted(v["records"])}
        return out


def analyse_asm(path: Path, app: Path, macros: set[str]) -> dict:
    code = [l for l in read_lines(path) if l.strip() and not l.startswith("*")]
    text = "\n".join(l[:71].upper() for l in code)
    return {
        "module": module_of(path, app),
        "source": rel(path),
        "language": "ASM",
        "loc": len(code),
        "macros": sorted(m for m in macros if re.search(rf"\b{m}\b", text)),
    }


# ---------------------------------------------------------------- CICS CSD, BMS


def parse_csd(text: str) -> list[dict]:
    lines = [l for l in text.splitlines() if not l.lstrip().startswith("*")]
    body = " ".join(l.strip() for l in lines).upper()
    starts = list(re.finditer(r"\bDEFINE\s+([A-Z0-9]+)\(\s*([^)\s]+)\s*\)", body))
    defs = []
    for i, m in enumerate(starts):
        chunk = body[m.end(): starts[i + 1].start() if i + 1 < len(starts) else len(body)]
        attrs = {k: v for k, v in scan_options(chunk) if v is not None}
        defs.append({"type": m[1], "name": m[2], "attrs": attrs})
    return defs


def parse_bms(path: Path) -> dict:
    mapset, maps, current = None, {}, None
    for line in read_lines(path):
        if line.startswith("*"):
            continue
        m = re.match(r"([A-Z0-9#@$]*)\s+(DFHMSD|DFHMDI|DFHMDF)\b", line.upper())
        if not m:
            continue
        label, macro = m[1], m[2]
        if macro == "DFHMSD" and label:
            mapset = label
        elif macro == "DFHMDI":
            current = label
            maps[current] = {"fields": 0, "named_fields": 0}
        elif macro == "DFHMDF" and current:
            maps[current]["fields"] += 1
            maps[current]["named_fields"] += bool(label)
    return {"name": mapset or path.stem.upper(), "maps": maps}


# ---------------------------------------------------------------- IMS, Db2


def parse_ims(app: Path) -> tuple[dict, dict]:
    dbds, psbs = {}, {}
    for path in source_files(app, "ims", {".dbd", ".psb"}):
        text = "\n".join(l[:71].upper() for l in read_lines(path) if not l.startswith("*"))
        if path.suffix.lower() == ".dbd":
            name = re.search(r"\bDBD\s+NAME=([A-Z0-9#@$]+)", text)
            access = re.search(r"\bACCESS=\(?([A-Z,]+)", text)
            dbds[name[1] if name else path.stem.upper()] = {
                "source": rel(path),
                "access": access[1].split(",") if access else [],
                "datasets": {f"DD{n}": dd for n, dd in re.findall(r"\bDD([12])=([A-Z0-9#@$]+)", text)},
                "segments": re.findall(r"\bSEGM\s+NAME=([A-Z0-9#@$]+)", text),
            }
        else:
            name = re.search(r"\bPSBNAME=([A-Z0-9#@$]+)", text)
            pcbs = []
            for m in re.finditer(r"\bPCB\s+TYPE=(\w+),DBDNAME=([A-Z0-9#@$]+)(?:,PROCOPT=(\w+))?", text):
                pcbs.append({"type": m[1], "dbd": m[2], "procopt": m[3]})
            psbs[name[1] if name else path.stem.upper()] = {"source": rel(path), "file": path.stem.upper(), "pcbs": pcbs}
    return dbds, psbs


def parse_db2(app: Path) -> dict:
    tables = defaultdict(lambda: {"ddl": [], "indexes": [], "dclgen": []})
    for path in source_files(app, "ddl", {".ddl"}):
        text = " ".join(l.split("--")[0] for l in read_lines(path)).upper()
        for t in re.findall(r"\bCREATE\s+TABLE\s+([A-Z0-9_.]+)", text):
            tables[t]["ddl"].append(rel(path))
        for idx, t in re.findall(r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+([A-Z0-9_.]+)\s+ON\s+([A-Z0-9_.]+)", text):
            tables[t]["indexes"].append(idx)
    for path in source_files(app, "dcl", {".dcl"}):
        for t in re.findall(r"\bDECLARE\s+([A-Z0-9_.]+)\s+TABLE", " ".join(read_lines(path)).upper()):
            tables[t]["dclgen"].append(path.stem.upper())
    return {t: {k: sorted(set(v)) for k, v in d.items()} for t, d in sorted(tables.items())}


# ---------------------------------------------------------------- LISTCAT


def parse_listcat(path: Path) -> dict:
    entries, current = {}, None
    for line in read_lines(path):
        m = re.match(r"0(CLUSTER|AIX|PATH|NONVSAM|GDG BASE|DATA|INDEX|ALIAS)\s+-+\s+(\S+)", line)
        if m:
            current = {"type": m[1].replace("GDG BASE", "GDG"), "assoc": defaultdict(list), "attrs": {}}
            entries[m[2]] = current
            continue
        if current is None:
            continue
        a = re.match(r"\s+(CLUSTER|AIX|PATH|DATA|INDEX|NONVSAM)-+(\S+)", line)
        if a:
            current["assoc"][a[1]].append(a[2])
        for key in ("KEYLEN", "RKP", "MAXLRECL", "AVGLRECL"):
            k = re.search(rf"\b{key}-+(\d+)", line)
            if k:
                current["attrs"][key.lower()] = int(k[1])
        for flag in ("NONINDEXED", "INDEXED", "NUMBERED", "LINEAR", "UNIQUEKEY", "NONUNIQKEY"):
            if re.search(rf"(?<![A-Z]){flag}\b", line):
                current["attrs"].setdefault("flags", set()).add(flag)

    datasets = {}
    for name, e in entries.items():
        if e["type"] in ("DATA", "INDEX", "ALIAS"):
            continue
        if e["type"] == "NONVSAM" and re.search(r"\.G\d{4}V\d{2}$", name):
            continue
        d = {"type": e["type"]}
        if e["type"] in ("CLUSTER", "AIX"):
            data = entries.get(next(iter(e["assoc"].get("DATA", [])), ""), {"attrs": {}})["attrs"]
            flags = data.get("flags", set())
            if e["type"] == "CLUSTER":
                d["type"] = "ESDS" if "NONINDEXED" in flags else "RRDS" if "NUMBERED" in flags else "LDS" if "LINEAR" in flags else "KSDS"
            else:
                d["unique_key"] = "UNIQUEKEY" in flags
            for k in ("keylen", "rkp", "maxlrecl"):
                if k in data and (k != "keylen" or d["type"] in ("KSDS", "AIX")):
                    d[k] = data[k]
        if e["type"] == "AIX":
            d["cluster"] = (e["assoc"].get("CLUSTER") or [None])[0]
        if e["type"] == "PATH":
            aix = (e["assoc"].get("AIX") or [None])[0]
            d["aix"] = aix
            d["cluster"] = (entries.get(aix, {}).get("assoc", {}).get("CLUSTER") or [None])[0] if aix else None
        if e["type"] == "CLUSTER":
            d["aix"] = sorted(e["assoc"].get("AIX", []))
        if e["type"] == "GDG":
            d["generations"] = len(e["assoc"].get("NONVSAM", []))
        datasets[name] = d
    return dict(sorted(datasets.items()))


# ---------------------------------------------------------------- JCL


def take_operands(s: str) -> str:
    out, quoted = [], False
    for ch in s:
        if ch == "'":
            quoted = not quoted
        elif ch == " " and not quoted:
            break
        out.append(ch)
    return "".join(out)


def split_operands(s: str) -> tuple[dict, list]:
    parts, depth, quoted, buf = [], 0, False, ""
    for ch in s:
        if ch == "'":
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
        elif not quoted and ch == "," and depth == 0:
            parts.append(buf)
            buf = ""
            continue
        buf += ch
    parts.append(buf)
    kw, pos = {}, []
    for p in parts:
        m = re.match(r"([A-Z0-9#@$.]+)=(.*)", p, re.S)
        if m:
            kw[m[1]] = m[2]
        elif p:
            pos.append(p)
    return kw, pos


def jcl_statements(lines: list[str]) -> list[dict]:
    stmts, cur, data_for = [], None, None
    for n, raw in enumerate(lines, 1):
        if data_for is not None:
            if raw.startswith("/*") or (raw.startswith("//") and not data_for["dlm_data"]):
                data_for = None
                if raw.startswith("/*"):
                    continue
            else:
                data_for["instream"].append(raw.rstrip())
                continue
        if raw.startswith("//*") or not raw.startswith("//"):
            continue
        text = raw[2:72]
        if cur is not None and cur["cont"]:
            frag = take_operands(text.lstrip())
            cur["operands"] += frag
            cur["cont"] = frag.endswith(",")
            if not cur["cont"]:
                data_for = _instream_start(cur)
            continue
        m = re.match(r"(\S*)\s+(\S+)\s*(.*)", text)
        if not m:
            continue
        operands = take_operands(m[3])
        cur = {"name": m[1], "op": m[2], "operands": operands, "line": n, "cont": operands.endswith(","), "instream": None}
        stmts.append(cur)
        if not cur["cont"]:
            data_for = _instream_start(cur)
    return stmts


def _instream_start(stmt):
    if stmt["op"] == "DD" and re.match(r"(\*|DATA)(,|$)", stmt["operands"]):
        stmt["instream"] = []
        stmt["dlm_data"] = stmt["operands"].startswith("DATA")
        return stmt
    return None


def unquote(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    while v[:1] == "(" and v[-1:] == ")":
        v = v[1:-1]
    return v.strip("'")


def parse_jcl_member(path: Path) -> dict:
    member = {"name": path.stem.upper(), "source": rel(path), "symbols": {}, "defaults": {}, "steps": [], "job": None}
    step, last_dd = None, None
    for st in jcl_statements(read_lines(path)):
        kw, pos = split_operands(st["operands"])
        op = st["op"]
        if op == "JOB":
            member["job"] = st["name"]
        elif op == "PROC":
            member["defaults"].update(kw)
        elif op == "SET":
            member["symbols"].update(kw)
        elif op == "EXEC":
            proc = kw.get("PROC") or (pos[0] if pos and "PGM" not in kw else None)
            step = {
                "name": st["name"], "line": st["line"], "pgm": kw.get("PGM"), "proc": proc,
                "parm": unquote(kw.get("PARM")),
                "params": {k: v for k, v in kw.items() if k not in {"PGM", "PROC", "PARM", "COND", "REGION", "DYNAMNBR", "TIME"}},
                "dds": {}, "overrides": defaultdict(dict),
            }
            member["steps"].append(step)
            last_dd = None
        elif op == "DD" and step is not None:
            disp = unquote(kw.get("DISP"))
            dd = {
                "dsn": [kw.get("DSN") or kw.get("DSNAME")] if (kw.get("DSN") or kw.get("DSNAME")) else [],
                "disp": disp.split(",") if disp else [],
                "sysout": kw.get("SYSOUT"),
                "dummy": "DUMMY" in pos,
                "instream": st["instream"],
            }
            name = st["name"]
            if not name and last_dd is not None:
                last_dd["dsn"] += dd["dsn"]
            elif "." in name:
                procstep, ddname = name.split(".", 1)
                step["overrides"][procstep][ddname] = last_dd = dd
            elif name:
                step["dds"][name] = last_dd = dd
    return member


def substitute(value: str, symbols: dict) -> str:
    for _ in range(4):
        new = re.sub(r"&([A-Z0-9#@$]+)(\.?)", lambda m: symbols[m[1]] if m[1] in symbols else m[0], value)
        if new == value:
            break
        value = new
    return value


def expand_steps(steps, procs, symbols, depth=0) -> list[dict]:
    out = []
    for st in steps:
        proc = procs.get(st["proc"]) if st["proc"] else None
        if proc is None or depth > 4:
            s = copy.deepcopy(st)
            for dd in s["dds"].values():
                dd["dsn"] = [substitute(d, symbols) for d in dd["dsn"]]
            out.append(s)
            continue
        syms = {**symbols, **proc["defaults"], **st["params"]}
        for child in expand_steps(proc["steps"], procs, syms, depth + 1):
            local = child["name"]
            for ddname, dd in st["overrides"].get(local, {}).items():
                child["dds"][ddname] = {**copy.deepcopy(dd), "dsn": [substitute(d, syms) for d in dd["dsn"]]}
            child["name"] = f"{st['name']}.{local}"
            child["via_proc"] = [st["proc"]] + child.get("via_proc", [])
            out.append(child)
    return out


def control_lines(dd: dict | None, ctl: dict[str, Path]) -> list[str]:
    if not dd:
        return []
    if dd["instream"] is not None:
        return dd["instream"]
    for dsn in dd["dsn"]:
        m = re.search(r"\(([A-Z0-9#@$]+)\)$", dsn)
        if m and m[1] in ctl:
            return [l for l in read_lines(ctl[m[1]]) if not l.lstrip().startswith("/*")]
    return []


def idcams_commands(lines: list[str]) -> list[str]:
    cmds, buf = [], ""
    for line in lines:
        s = re.sub(r"/\*.*?\*/", "", line[:72]).rstrip().upper()
        if not s.strip():
            continue
        if s.endswith(("-", "+")):
            buf += s[:-1] + " "
            continue
        cmds.append(" ".join((buf + s).split()))
        buf = ""
    if buf.strip():
        cmds.append(" ".join(buf.split()))
    return cmds


def disp_access(dd: dict) -> list[str]:
    status = (dd["disp"] or ["NEW"])[0] or "NEW"
    if len(dd["disp"]) > 1 and dd["disp"][1] == "DELETE" and status != "NEW":
        return ["delete"]
    return ["write"] if status in ("NEW", "MOD") else ["read"]


def step_semantics(step: dict, ctl: dict[str, Path], app_programs: set[str], known_tables: set[str]) -> dict:
    """Effective program and utility-level data access for one expanded JCL step."""
    pgm = step["pgm"]
    dds = step["dds"]
    sem = {"program": pgm, "utility": None, "dd_access": [], "dsn_access": [], "db2": [], "control": {}}

    def ddio(name, access):
        if name in dds:
            sem["dd_access"].append((name, access))

    if pgm == "DFSRRC00" and step["parm"]:
        parts = [p.strip() for p in step["parm"].split(",")]
        sem["program"] = parts[1] if len(parts) > 1 else pgm
        sem["control"] = {"region": parts[0], "psb": parts[2] if len(parts) > 2 else None}
    elif pgm in ("IKJEFT01", "IKJEFT1B"):
        tsin = " ".join(control_lines(dds.get("SYSTSIN"), ctl)).upper()
        run = re.search(r"\bRUN\s+PROGRAM\(\s*([A-Z0-9#@$]+)\s*\)", tsin)
        plan = re.search(r"\bPLAN\(\s*([A-Z0-9#@$]+)\s*\)", tsin)
        rexx = re.search(r"%([A-Z0-9#@$]+)", tsin)
        sem["control"] = {"plan": plan[1] if plan else None}
        if run:
            sem["program"] = run[1]
        elif rexx:
            sem["program"], sem["utility"] = rexx[1], "REXX"
            out = re.search(r"\bOUT\s+'([^']+)'", tsin)
            ddio("INDD", "read")
            if out:
                sem["dsn_access"].append((out[1], "write"))
            return sem
    prog = sem["program"]
    if prog in app_programs:
        return sem
    sem["utility"] = prog
    sysin = control_lines(dds.get("SYSIN"), ctl)
    if prog == "IDCAMS":
        for cmd in idcams_commands(sysin):
            verb = cmd.split()[0]
            if verb in ("REPRO", "BLDINDEX", "PRINT", "EXPORT", "IMPORT"):
                for k, v in re.findall(r"\b(INFILE|IFILE|OUTFILE|OFILE)\(\s*([A-Z0-9#@$]+)", cmd):
                    ddio(v, "read" if k in ("INFILE", "IFILE") else "write")
                for k, v in re.findall(r"\b(INDATASET|IDS|OUTDATASET|ODS)\(\s*([^)\s]+)", cmd):
                    sem["dsn_access"].append((v, "read" if k in ("INDATASET", "IDS") else "write"))
            elif verb == "DEFINE":
                name = re.search(r"\bNAME\(\s*([^)\s]+)", cmd)
                if name:
                    sem["dsn_access"].append((name[1], "define"))
            elif verb == "DELETE":
                m = re.match(r"DELETE\s+\(?\s*([A-Z0-9.#@$&]+)", cmd)
                if m:
                    sem["dsn_access"].append((m[1], "delete"))
    elif prog in ("SORT", "ICEMAN", "SYNCSORT"):
        for name in dds:
            if name.startswith("SORTIN"):
                ddio(name, "read")
            elif name.startswith(("SORTOUT", "SORTOF")):
                ddio(name, "write")
    elif prog in ("IEBGENER", "ICEGENER"):
        ddio("SYSUT1", "read")
        if "INTRDR" in (dds.get("SYSUT2", {}).get("sysout") or ""):
            members = [m for d in dds.get("SYSUT1", {}).get("dsn", []) for m in re.findall(r"\(([A-Z0-9#@$]+)\)$", d)]
            sem["control"]["submits"] = members
        else:
            ddio("SYSUT2", "write")
    elif prog == "IEFBR14":
        for name, dd in dds.items():
            if dd["dsn"]:
                status = (dd["disp"] or [""])[0]
                if status == "NEW":
                    ddio(name, "define")
                elif len(dd["disp"]) > 1 and dd["disp"][1] == "DELETE":
                    ddio(name, "delete")
    elif prog == "SDSF":
        cemt = re.findall(r"CEMT\s+SET\s+FIL(?:E)?\(\s*([A-Z0-9#@$]+)\s*\)\s+(OPE|CLO)", " ".join(control_lines(dds.get("ISFIN"), ctl)).upper())
        sem["control"]["cics_files"] = sorted({f"{f}:{'open' if a == 'OPE' else 'close'}" for f, a in cemt})
    elif prog == "FTP":
        text = " ".join(sysin)
        sem["dsn_access"] += [(d, "read") for d in re.findall(r"\bPUT\s+'([^']+)'", text)]
        sem["dsn_access"] += [(d, "write") for d in re.findall(r"\bGET\s+\S+\s+'([^']+)'", text)]
    elif prog == "DFHCSDUP":
        sem["control"]["csd"] = [f"{d['type']}:{d['name']}" for d in parse_csd("\n".join(sysin))]
    elif prog in DB2_UTILITIES:
        for stmt in " ".join(l[:72] for l in sysin).upper().split(";"):
            for table, acc in sql_table_access(" ".join(stmt.split()), known_tables).items():
                sem["db2"].append((table, sorted(acc)))
        for name in dds:
            if name.startswith("SYSREC"):
                ddio(name, "write")
    else:
        for name, dd in dds.items():
            if name not in SYSTEM_DDS and dd["dsn"]:
                for a in disp_access(dd):
                    ddio(name, a)
    return sem


# ---------------------------------------------------------------- schedulers


def parse_ca7(path: Path) -> tuple[list[dict], dict]:
    """Trigger edges between JCL members, plus the CA7 job name -> JCL member map."""
    pairs, members, job, in_triggers = [], {}, None, False
    for line in read_lines(path):
        m = re.match(r"\s*1?LJOB,JOB=([A-Z0-9#@$]+)", line)
        if m:
            job, in_triggers = m[1], False
            continue
        row = re.match(r"\s*([A-Z0-9#@$]+)\s+\d+\s+([A-Z0-9#@$]+)\s+\S+\s+\d{3}\s", line)
        if row and row[1] == job:
            members[job] = row[2]
        if "TRIGGERED JOBS" in line:
            in_triggers = True
            continue
        t = re.match(r"\s+JOB=([A-Z0-9#@$]+)\s+SCHID=(\d+)", line)
        if in_triggers and t and job:
            pairs.append((job, t[1], t[2]))
    edges = [{"scheduler": "ca7", "folder": f"SCHID={s}", "from": members.get(a, a), "to": members.get(b, b)} for a, b, s in pairs]
    return edges, {j: m for j, m in sorted(members.items()) if j != m}


def parse_controlm(path: Path) -> tuple[list[dict], dict]:
    root = ET.parse(path).getroot()
    jobs, folders = [], {}
    for folder in root.iter():
        if folder.tag in ("FOLDER", "SMART_FOLDER"):
            members = [j for j in folder if j.tag == "JOB"]
            folders[folder.get("FOLDER_NAME")] = [j.get("MEMNAME") for j in members]
            jobs += [(folder.get("FOLDER_NAME"), j) for j in members]
    producers = defaultdict(set)
    for _, j in jobs:
        for oc in j.iter("OUTCOND"):
            if oc.get("SIGN") in ("+", "ADD"):
                producers[oc.get("NAME")].add(j.get("MEMNAME"))
    edges = []
    for fname, j in jobs:
        for ic in j.iter("INCOND"):
            for p in sorted(producers.get(ic.get("NAME"), ())):
                edges.append({"scheduler": "controlm", "folder": fname, "from": p, "to": j.get("MEMNAME")})
        if not any(producers.get(ic.get("NAME")) for ic in j.iter("INCOND")):
            edges.append({"scheduler": "controlm", "folder": fname, "from": None, "to": j.get("MEMNAME")})
    return edges, folders


# ---------------------------------------------------------------- assembly


def build(app: Path) -> dict:
    books = Copybooks(app)
    ctl = {p.stem.upper(): p for p in source_files(app, "ctl", {".ctl"})}
    db2_tables = parse_db2(app)
    dbds, psbs = parse_ims(app)
    psb_by_name = {**{v["file"]: v for v in psbs.values()}, **psbs}
    segment_dbd = {s: dbd for dbd, d in dbds.items() for s in d["segments"]}
    listcat = parse_listcat(app / "catlg" / "LISTCAT.txt")

    csd_defs = []
    for path in source_files(app, "csd", {".csd"}):
        for d in parse_csd(path.read_text(errors="replace")):
            csd_defs.append({**d, "module": module_of(path, app), "csd": rel(path)})
    by_type = defaultdict(dict)
    for d in csd_defs:
        by_type[d["type"]][d["name"]] = d

    cobol = {p.stem.upper(): CobolProgram(p, app, books) for p in source_files(app, "cbl", {".cbl"})}
    macros = {p.stem.upper() for p in source_files(app, "maclib", {".mac"})}
    asm = {p.stem.upper(): analyse_asm(p, app, macros) for p in source_files(app, "asm", {".asm"})}
    known_programs = set(cobol) | set(asm) | set(by_type["PROGRAM"])
    known_tables = set(db2_tables) | {t.split(".")[-1] for t in db2_tables}

    programs = {name: prog.analyse(known_programs, known_tables, segment_dbd) for name, prog in sorted(cobol.items())}
    programs.update(asm)
    for name, d in by_type["PROGRAM"].items():
        programs.setdefault(name, {"module": d["module"], "source": None, "language": d["attrs"].get("LANGUAGE")})

    transactions = {}
    db2_plans = {}
    for name, d in by_type["DB2TRAN"].items():
        entry = by_type["DB2ENTRY"].get(d["attrs"].get("ENTRY"), {"attrs": {}})
        db2_plans[d["attrs"].get("TRANSID")] = entry["attrs"].get("PLAN")
    for tid, d in sorted(by_type["TRANSACTION"].items()):
        transactions[tid] = {
            "program": d["attrs"].get("PROGRAM"),
            "module": d["module"],
            "csd": d["csd"],
            "description": d["attrs"].get("DESCRIPTION"),
            "db2_plan": db2_plans.get(tid),
        }

    mapsets = {}
    for path in source_files(app, "bms", {".bms"}):
        bms = parse_bms(path)
        sym = books.find(bms["name"], module_of(path, app))
        mapsets[bms["name"]] = {
            "module": module_of(path, app), "source": rel(path), "maps": bms["maps"],
            "symbolic_copybook": rel(sym) if sym else None, "in_csd": bms["name"] in by_type["MAPSET"],
        }

    procs = {}
    for path in source_files(app, "proc", {".prc"}):
        procs[path.stem.upper()] = parse_jcl_member(path)
    jobs = {}
    for path in source_files(app, "jcl", {".jcl"}):
        member = parse_jcl_member(path)
        member["module"] = module_of(path, app)
        jobs[member["name"]] = member

    app_programs = {n for n, p in programs.items() if p.get("source")}
    rows: dict[tuple[str, str], dict[str, set]] = defaultdict(lambda: defaultdict(set))
    referenced: set[str] = set()

    def canonical(dsn: str) -> tuple[str | None, str | None]:
        """Resource key for a dataset name: GDG generations and members folded, AIX paths mapped to their base cluster."""
        base = re.sub(r"\(\s*[+-]?\d+\s*\)$", "", dsn.strip())
        base = re.sub(r"\([A-Z0-9#@$]+\)$", "", base)
        if base.startswith("&&") or base in ("NULLFILE", ""):
            return None, None
        referenced.add(base)
        alias = None
        entry = listcat.get(base)
        if entry and entry["type"] in ("PATH", "AIX") and entry.get("cluster"):
            referenced.update(x for x in (entry.get("aix"), entry["cluster"]) if x)
            alias, base = base, entry["cluster"]
            entry = listcat.get(base)
        if entry:
            kind = "seq" if entry["type"] in ("NONVSAM", "GDG") else "vsam"
        else:
            kind = "vsam" if ".VSAM." in base else "seq"
        return f"{kind}:{base}", alias

    def add(program, resource, accesses, via):
        if resource is None:
            return
        rows[(program, resource)][via].update(accesses)

    for name, p in programs.items():
        for f, use in p.get("cics_files", {}).items():
            csd_file = by_type["FILE"].get(f)
            if csd_file and csd_file["attrs"].get("DSNAME"):
                res, alias = canonical(csd_file["attrs"]["DSNAME"])
                add(name, res, use["access"], f"CICS FILE {f}" + (f" ({alias})" if alias else ""))
            else:
                add(name, f"cics:{f}", use["access"], f"CICS FILE {f} (not in CSD)")
        for t, use in p.get("db2", {}).items():
            add(name, f"db2:{t}", use["access"], "EXEC SQL")
        for seg, use in p.get("ims", {}).get("segments", {}).items():
            if use["dbd"]:
                add(name, f"ims:{use['dbd']}", use["access"], f"DL/I {'/'.join(use['ops'])} {seg}")
        for q, use in p.get("queues", {}).items():
            qtype, qname = q.split(":", 1)
            add(name, f"{qtype.lower()}q:{qname}", use["access"], f"CICS {'/'.join(use['ops'])}")
        mq = p.get("mq", {})
        if mq.get("verbs"):
            gets = "MQGET" in mq["verbs"]
            puts = bool({"MQPUT", "MQPUT1"} & set(mq["verbs"]))
            if mq["trigger"] and gets:
                add(name, "mq:(trigger queue)", ["read"], "MQGET on the queue named in the CICS trigger message")
            if mq["reply_to"] and puts:
                add(name, "mq:(reply-to queue)", ["write"], "MQPUT to MQMD-REPLYTOQ")
            for q in mq["queues"]:
                add(name, f"mq:{q}", ["write"] if puts else ["read"], "MQ queue name literal")

    def callees(name, seen=None):
        seen = seen or {name}
        for c in programs.get(name, {}).get("calls", []):
            if c["kind"] == "CALL" and c["target"] not in seen and c["target"] in app_programs:
                seen.add(c["target"])
                callees(c["target"], seen)
        return seen

    dd_dbd = {dd: (dbd, slot) for dbd, d in dbds.items() for slot, dd in d["datasets"].items()}

    def add_dd(actor: str, step: dict, ddname: str, accesses: list[str], label: str) -> None:
        """Rows for one DD. Physical datasets of a full-function DBD belong to that IMS database; GSAM DD1/DD2 are its input/output."""
        if ddname in dd_dbd:
            dbd, slot = dd_dbd[ddname]
            if "GSAM" not in dbds[dbd]["access"]:
                add(actor, f"ims:{dbd}", accesses, f"{label} (DBD {dbd})")
                return
            accesses, label = (["read"] if slot == "DD1" else ["write"]), f"{label} (GSAM {dbd} {slot})"
        for dsn in step["dds"][ddname]["dsn"]:
            res, alias = canonical(dsn)
            add(actor, res, accesses, label + (f" ({alias})" if alias else ""))

    job_runs = defaultdict(list)
    for jname, job in sorted(jobs.items()):
        job["steps"] = expand_steps(job["steps"], procs, job["symbols"])
        for step in job["steps"]:
            sem = step_semantics(step, ctl, app_programs, known_tables)
            step["program"] = sem["program"]
            step["utility"] = sem["utility"]
            step["control"] = sem["control"]
            where = f"{jname}/{step['name']}"
            actor = sem["program"] or "?"
            if sem["program"] in app_programs:
                job_runs[sem["program"]].append(where)
                used_dds = set()
                for prog in sorted(callees(sem["program"])):
                    for use in programs[prog].get("batch_files", {}).values():
                        if use["dd"] in step["dds"]:
                            used_dds.add(use["dd"])
                            add_dd(prog, step, use["dd"], use["access"], f"JCL {where} DD {use['dd']}")
                for ddname, dd in step["dds"].items():
                    if ddname not in used_dds and ddname not in SYSTEM_DDS and dd["dsn"]:
                        add_dd(sem["program"], step, ddname, disp_access(dd), f"JCL {where} DD {ddname} (DD only)")
                psb = sem["control"].get("psb")
                for pcb in psb_by_name.get(psb, {}).get("pcbs", []):
                    acc = sorted({a for ch in (pcb["procopt"] or "") for a in PROCOPT_ACCESS.get(ch, [])})
                    add(sem["program"], f"ims:{pcb['dbd']}", acc, f"JCL {where} PSB {psb} PROCOPT={pcb['procopt']}")
            for ddname, acc in sem["dd_access"]:
                add_dd(actor, step, ddname, [acc], f"JCL {where} DD {ddname}")
            for dsn, acc in sem["dsn_access"]:
                add(actor, canonical(substitute(dsn, job["symbols"]))[0], [acc], f"JCL {where}")
            for table, acc in sem["db2"]:
                add(actor, f"db2:{table}", acc, f"JCL {where} SQL")
        for step in job["steps"]:
            step.pop("overrides", None)
            step.pop("params", None)
            for dd in step["dds"].values():
                dd["instream"] = len(dd["instream"]) if dd.get("instream") else None
    for proc in procs.values():
        proc["runs"] = [
            {"step": s["name"], "program": step_semantics(s, ctl, app_programs, known_tables)["program"]}
            for s in expand_steps(proc["steps"], procs, proc["defaults"])
        ]
    for proc in procs.values():
        for step in proc["steps"]:
            for dd in step["dds"].values():
                dd["instream"] = len(dd["instream"]) if dd.get("instream") else None

    callers = defaultdict(set)
    for name, p in programs.items():
        for c in p.get("calls", []):
            callers[c["target"]].add(name)
    tx_by_program = defaultdict(list)
    for tid, t in transactions.items():
        tx_by_program[t["program"]].append(tid)
    for name, p in programs.items():
        p["transactions"] = sorted(tx_by_program.get(name, []))
        p["called_by"] = sorted(callers.get(name, []))
        p["jobs"] = sorted(job_runs.get(name, []))
        cics = "CICS" in p.get("interfaces", []) or (p.get("source") is None and name in by_type["PROGRAM"])
        if p["transactions"]:
            kind = "online"
        elif cics:
            kind = "online-sub"
        elif p["jobs"]:
            kind = "batch"
        elif p["called_by"]:
            kind = "subprogram"
        else:
            kind = "unreferenced"
        p["kind"] = kind

    access = []
    resources = {}
    for (program, res), evidence in sorted(rows.items()):
        access.append({
            "program": program, "resource": res, "access": ordered(set().union(*evidence.values())),
            "evidence": [{"via": v, "access": ordered(a)} for v, a in sorted(evidence.items())],
        })
        rtype, rname = res.split(":", 1)
        info = resources.setdefault(res, {"type": rtype, "name": rname})
        if rtype in ("vsam", "seq"):
            info["label"] = rname.removeprefix("AWS.M2.CARDDEMO.")
            info["listcat"] = listcat.get(rname, {}).get("type")
            info["cics_files"] = sorted(f for f, d in by_type["FILE"].items() if canonical(d["attrs"].get("DSNAME", ""))[0] == res)
        else:
            info["label"] = rname

    used_by = defaultdict(set)
    for name, p in programs.items():
        for c in p.get("copybooks", []):
            used_by[c].add(name)
    copybooks = {}
    for name, paths in sorted(books.paths.items()):
        for path in paths:
            key = name if len(paths) == 1 else f"{name}@{module_of(path, app)}"
            copybooks[key] = {"module": module_of(path, app), "source": rel(path), "used_by": sorted(used_by.get(name, []))}

    schedules = []
    controlm_folders, ca7_members = {}, {}
    for path in source_files(app, "scheduler", {".ca7"}):
        edges, members = parse_ca7(path)
        schedules += edges
        ca7_members.update(members)
    for path in source_files(app, "scheduler", {".controlm"}):
        edges, folders = parse_controlm(path)
        schedules += edges
        controlm_folders.update(folders)
    schedules = [dict(t) for t in sorted({tuple(sorted(e.items(), key=lambda kv: kv[0])) for e in schedules}, key=str)]

    for job in jobs.values():
        job["scheduled_by"] = sorted({e["scheduler"] for e in schedules if job["name"] in (e["from"], e["to"])})
    submitted_jobs, submitted_procs = defaultdict(set), defaultdict(set)
    for jname, job in jobs.items():
        for step in job["steps"]:
            for m in step["control"].get("submits", []):
                submitted_jobs[m].add(f"job:{jname}")
    for name, p in programs.items():
        for s in p.get("submits", []):
            if s.get("proc"):
                submitted_procs[s["proc"]].add(f"program:{name}")
    for job in jobs.values():
        job["submitted_by"] = sorted(submitted_jobs.get(job["name"], []))
    for pname, proc in procs.items():
        proc["submitted_by"] = sorted(submitted_procs.get(pname, []))
        proc["used_by_jobs"] = sorted(j for j, job in jobs.items() if any(pname in s.get("via_proc", []) for s in job["steps"]))
        proc["steps"] = [{k: v for k, v in s.items() if k not in ("overrides", "params")} for s in proc["steps"]]

    for d in by_type["FILE"].values():
        canonical(d["attrs"].get("DSNAME", ""))
    for job in jobs.values():
        for step in job["steps"]:
            for dd in step["dds"].values():
                for dsn in dd["dsn"]:
                    canonical(dsn)
    findings = build_findings(programs, transactions, by_type, mapsets, copybooks, jobs, listcat, schedules, csd_defs, resources, referenced)

    summary = defaultdict(lambda: defaultdict(int))
    for p in programs.values():
        summary[p["module"]]["programs"] += 1
    for t in transactions.values():
        summary[t["module"]]["transactions"] += 1
    for j in jobs.values():
        summary[j["module"]]["jobs"] += 1
    for m in mapsets.values():
        summary[m["module"]]["mapsets"] += 1
    for c in copybooks.values():
        summary[c["module"]]["copybooks"] += 1

    return {
        "schema": SCHEMA,
        "source_root": rel(app),
        "summary": {k: dict(sorted(v.items())) for k, v in sorted(summary.items())},
        "programs": dict(sorted(programs.items())),
        "transactions": transactions,
        "mapsets": dict(sorted(mapsets.items())),
        "copybooks": copybooks,
        "cics": {
            kind.lower() + "s": {n: {"module": d["module"], "csd": d["csd"], **d["attrs"]} for n, d in sorted(by_type[kind].items())}
            for kind in ("FILE", "TDQUEUE", "LIBRARY", "DB2ENTRY", "DB2TRAN")
        },
        "resources": dict(sorted(resources.items())),
        "access": access,
        "jobs": dict(sorted(jobs.items())),
        "procs": dict(sorted(procs.items())),
        "schedules": schedules,
        "controlm_folders": dict(sorted(controlm_folders.items())),
        "ca7_job_members": ca7_members,
        "datasets": listcat,
        "db2_tables": db2_tables,
        "ims": {"dbds": dbds, "psbs": psbs},
        "findings": findings,
    }


def build_findings(programs, transactions, by_type, mapsets, copybooks, jobs, listcat, schedules, csd_defs, resources, referenced) -> dict:
    sources = {n for n, p in programs.items() if p.get("source")}
    called = {c["target"] for p in programs.values() for c in p.get("calls", [])}
    used_files = {f for p in programs.values() for f in p.get("cics_files", {})}
    used_mapsets = {m for p in programs.values() for m in p.get("mapsets", {})}
    scheduled = {e[k] for e in schedules for k in ("from", "to") if e.get(k)}
    csd_names = {(d["type"], d["name"]) for d in csd_defs}
    jcl_csd = sorted({
        f"{job['name']}: {entry}" for job in jobs.values() for step in job["steps"]
        for entry in step["control"].get("csd", []) if tuple(entry.split(":", 1)) not in csd_names
    })
    return {
        "csd_programs_without_source": sorted(n for n in by_type["PROGRAM"] if n not in sources),
        "transactions_without_source": sorted(t for t, d in transactions.items() if d["program"] not in sources),
        "called_programs_missing": sorted(called - set(programs)),
        "unresolved_calls": [
            {"program": n, **u} for n, p in programs.items() for u in p.get("unresolved_calls", [])
        ],
        "unreferenced_programs": sorted(n for n, p in programs.items() if p["kind"] == "unreferenced"),
        "unused_copybooks": sorted(n for n, c in copybooks.items() if not c["used_by"]),
        "missing_copybooks": {
            name: sorted(n for n, p in programs.items() if name in p.get("copybooks_missing", []))
            for name in sorted({c for p in programs.values() for c in p.get("copybooks_missing", [])})
        },
        "cics_files_unreferenced": sorted(set(by_type["FILE"]) - used_files),
        "cics_files_undefined": sorted(used_files - set(by_type["FILE"])),
        "mapsets_not_in_csd": sorted(n for n, m in mapsets.items() if not m["in_csd"]),
        "csd_mapsets_without_source": sorted(set(by_type["MAPSET"]) - set(mapsets)),
        "mapsets_unused": sorted(set(mapsets) - used_mapsets),
        "datasets_not_in_listcat": sorted(
            r["name"] for r in resources.values()
            if r["type"] in ("vsam", "seq") and r["name"].startswith("AWS.M2.CARDDEMO.") and r["name"] not in listcat
        ),
        "listcat_unreferenced": sorted(n for n, d in listcat.items() if n not in referenced and d["type"] in ("KSDS", "ESDS", "RRDS", "AIX", "PATH", "GDG")),
        "jobs_unscheduled": sorted(j for j in jobs if j not in scheduled),
        "scheduled_jobs_without_jcl": sorted(scheduled - set(jobs)),
        "jcl_csd_definitions_not_in_csd": jcl_csd,
        "program_id_mismatch": sorted(
            f"{n} declares PROGRAM-ID {p['program_id']}" for n, p in programs.items()
            if p.get("program_id") and p["program_id"] != n
        ),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--app", type=Path, default=REPO / "app", help="CardDemo source root (default: app/)")
    ap.add_argument("--out", default=str(Path(__file__).with_name("inventory.json")), help="output path, or - for stdout")
    args = ap.parse_args(argv)
    inventory = build(args.app.resolve())
    text = json.dumps(inventory, indent=1, sort_keys=False, default=sorted) + "\n"
    if args.out == "-":
        sys.stdout.write(text)
    else:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}: {len(inventory['programs'])} programs, {len(inventory['transactions'])} transactions, "
              f"{len(inventory['jobs'])} jobs, {len(inventory['access'])} access rows", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
