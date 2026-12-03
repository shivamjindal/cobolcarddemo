"""Checks the extractor against facts stated independently of it: the README tables and hand-read source lines.

    python3 -m unittest discover -s tools/inventory -v
"""
import json, re, sys, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import extract  # noqa: E402

INV = extract.build(extract.REPO / "app")


def readme_table(header: str) -> list[list[str]]:
    lines = (extract.REPO / "README.md").read_text().splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(header))
    rows = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    return rows


def targets(program: str, kind: str) -> set[str]:
    return {c["target"] for c in INV["programs"][program]["calls"] if c["kind"] == kind}


def access(program: str, resource: str) -> set[str]:
    return {a for r in INV["access"] if r["program"] == program and r["resource"] == resource for a in r["access"]}


class ReadmeOracle(unittest.TestCase):
    def test_every_readme_transaction_maps_to_its_program_and_mapset(self):
        rows = readme_table("| Transaction | BMS Map")
        self.assertEqual(len(rows), 24)
        for tid, mapset, program, *_ in rows:
            with self.subTest(tid=tid):
                self.assertEqual(INV["transactions"][tid]["program"], program)
                self.assertEqual(set(INV["programs"][program]["mapsets"]), {mapset} if mapset else set())

    def test_csd_has_exactly_one_transaction_the_readme_omits(self):
        readme = {r[0] for r in readme_table("| Transaction | BMS Map")}
        self.assertEqual(set(INV["transactions"]) - readme, {"CDV1"})
        self.assertIn("COCRDSEC", INV["findings"]["csd_programs_without_source"])

    def test_every_readme_job_runs_its_program(self):
        drift = {"CLOSEFIL": "SDSF", "OPENFIL": "SDSF"}
        for job, program, *_ in readme_table("| Job      | Program"):
            with self.subTest(job=job):
                ran = {s["program"] for s in INV["jobs"][job]["steps"]}
                self.assertIn(drift.get(job, program), ran)


class CallGraph(unittest.TestCase):
    def test_signon_routes_to_both_menus(self):
        self.assertEqual(targets("COSGN00C", "XCTL"), {"COADM01C", "COMEN01C"})

    def test_main_menu_table_resolves_every_option(self):
        expected = {"COACTVWC", "COACTUPC", "COCRDLIC", "COCRDSLC", "COCRDUPC", "COTRN00C", "COTRN01C",
                    "COTRN02C", "CORPT00C", "COBIL00C", "COPAUS0C", "COSGN00C"}
        self.assertEqual(targets("COMEN01C", "XCTL"), expected)

    def test_admin_menu_table_resolves_every_option(self):
        expected = {"COUSR00C", "COUSR01C", "COUSR02C", "COUSR03C", "COTRTLIC", "COTRTUPC", "COSGN00C"}
        self.assertEqual(targets("COADM01C", "XCTL"), expected)

    def test_link_call_and_submit_edges(self):
        self.assertEqual(targets("COPAUS1C", "LINK"), {"COPAUS2C"})
        self.assertEqual(targets("CBSTM03A", "CALL"), {"CBSTM03B"})
        self.assertEqual(INV["programs"]["CORPT00C"]["submits"], [{"proc": "TRANREPT"}])
        self.assertIn("CBTRN03C", {r["program"] for r in INV["procs"]["TRANREPT"]["runs"]})

    def test_return_to_caller_stays_unresolved_instead_of_guessed(self):
        unresolved = {(u["program"], u["expr"]) for u in INV["findings"]["unresolved_calls"]}
        self.assertIn(("COACTUPC", "CDEMO-FROM-PROGRAM"), unresolved)
        self.assertTrue(all(u["expr"] == "CDEMO-FROM-PROGRAM" for u in INV["findings"]["unresolved_calls"]))

    def test_every_call_target_is_a_known_program_and_not_itself(self):
        for name, p in INV["programs"].items():
            for c in p.get("calls", []):
                self.assertIn(c["target"], INV["programs"], f"{name} -> {c['target']}")
                self.assertNotEqual(c["target"], name)


class Access(unittest.TestCase):
    def test_online_vsam_access_matches_cics_verbs(self):
        usrsec = "vsam:AWS.M2.CARDDEMO.USRSEC.VSAM.KSDS"
        self.assertEqual(access("COSGN00C", usrsec), {"read"})
        self.assertEqual(access("COUSR00C", usrsec), {"browse"})
        self.assertEqual(access("COUSR01C", usrsec), {"write"})
        self.assertEqual(access("COUSR02C", usrsec), {"read", "update"})
        self.assertEqual(access("COUSR03C", usrsec), {"read", "delete"})

    def test_aix_path_folds_into_base_cluster(self):
        self.assertEqual(access("COACTVWC", "vsam:AWS.M2.CARDDEMO.CARDXREF.VSAM.KSDS"), {"read"})

    def test_batch_access_joins_select_dd_to_jcl_dsn(self):
        self.assertEqual(access("CBTRN02C", "vsam:AWS.M2.CARDDEMO.TRANSACT.VSAM.KSDS"), {"write"})
        self.assertEqual(access("CBTRN02C", "vsam:AWS.M2.CARDDEMO.ACCTDATA.VSAM.KSDS"), {"read", "update"})
        self.assertEqual(access("CBTRN02C", "seq:AWS.M2.CARDDEMO.DALYREJS"), {"write"})

    def test_called_subprogram_gets_the_callers_dds(self):
        self.assertEqual(access("CBSTM03B", "vsam:AWS.M2.CARDDEMO.TRXFL.VSAM.KSDS"), {"browse"})

    def test_db2_ims_mq_access(self):
        self.assertEqual(access("COPAUS2C", "db2:CARDDEMO.AUTHFRDS"), {"write", "update"})
        self.assertIn("delete", access("COTRTLIC", "db2:CARDDEMO.TRANSACTION_TYPE"))
        self.assertEqual(access("COPAUS0C", "ims:DBPAUTP0"), {"read", "browse"})
        self.assertEqual(access("COPAUA0C", "mq:(trigger queue)"), {"read"})
        self.assertEqual(access("CORPT00C", "tdq:JOBS"), {"write"})


class Lexing(unittest.TestCase):
    def test_hyphenated_names_are_not_keywords(self):
        self.assertIsNone(extract.COPY_RE.search("INITIALIZE REQUEST-MSG-COPY REPLACING"))
        self.assertIsNone(extract.CALL_RE.search("PERFORM 1000-CALL THRU 1000-EXIT"))
        self.assertEqual(extract.COPY_RE.search(" COPY CVACT01Y.")[1], "CVACT01Y")


class Freshness(unittest.TestCase):
    def test_committed_json_matches_a_fresh_extraction(self):
        committed = json.loads((HERE / "inventory.json").read_text())
        fresh = json.loads(json.dumps(INV, default=sorted))
        self.assertEqual(committed, fresh, "run: python3 tools/inventory/extract.py")


if __name__ == "__main__":
    unittest.main()
