# CardDemo inventory

Static inventory and dependency map of the mainframe sources under `app/`, for planning the Java/Postgres migration.
Python 3.9+ standard library only.

```sh
python3 tools/inventory/extract.py                 # rewrites tools/inventory/inventory.json
python3 tools/inventory/render.py > tables.md      # markdown tables and Mermaid graphs from the JSON
python3 -m unittest discover -s tools/inventory    # checks against the README tables and hand-read facts
```

The test suite fails when `inventory.json` is stale, so rerun `extract.py` after changing anything under `app/`.

## What it reads

| Source | Facts |
|---|---|
| `app/**/csd/*` | CICS transactions, programs, mapsets, files (with DSN), TD queues, Db2 entries |
| `app/**/cbl/*`, `app/**/asm/*` | XCTL/LINK/CALL, RETURN/START TRANSID, SEND/RECEIVE MAP, CICS file verbs, batch SELECT/FD/OPEN/READ/WRITE, EXEC SQL, EXEC DLI and CBLTDLI, MQ calls, TD/TS queues, JCL written to the internal reader |
| `app/**/cpy/*`, `app/**/cpy-bms/*`, `app/**/dcl/*` | COPY and EXEC SQL INCLUDE, expanded inline, so data definitions and constants are visible |
| `app/**/bms/*` | maps and fields per mapset |
| `app/**/jcl/*`, `app/proc/*`, `app/**/ctl/*` | steps, DD to DSN, proc expansion with overrides and symbols, utility control cards (IDCAMS, SORT, IEBGENER, SDSF, FTP, DFHCSDUP, IKJEFT01, DFSRRC00, DSNTEP4/DSNTIAUL/DSNTIAD) |
| `app/scheduler/*` | CA7 trigger edges (by SCHID) and Control-M conditions (across folders) |
| `app/catlg/LISTCAT.txt` | cluster type, AIX and PATH to base cluster, GDG bases |
| `app/**/ims/*`, `app/**/ddl/*` | DBDs (segments, DD names), PSBs (PCBs, PROCOPT), Db2 tables |

## Output shape (`carddemo-inventory/1`)

- `programs`: one entry per program with `kind` (`online`, `online-sub`, `batch`, `subprogram`, `unreferenced`), `calls` (kind, target, how the target was resolved, line), `transids`, `mapsets`, `cics_files`, `batch_files`, `db2`, `ims`, `mq`, `queues`, `submits`, `copybooks`.
- `transactions`, `mapsets`, `copybooks`, `cics`: CSD and copybook catalogs with users.
- `access`: one row per (program, resource) with the union of accesses and an `evidence` list (`via` plus the accesses that evidence implies). Utilities appear as the program (IDCAMS, SORT...).
- `resources`: canonical keys `vsam:DSN`, `seq:DSN`, `db2:SCHEMA.TABLE`, `ims:DBD`, `mq:QUEUE`, `tdq:NAME`.
- `jobs`, `procs`: expanded steps with DDs, effective program and control-card interpretation; `scheduled_by`, `submitted_by`.
- `schedules`, `controlm_folders`, `ca7_job_members`, `datasets` (LISTCAT), `db2_tables`, `ims`.
- `findings`: drift and gaps worth a human look (CSD entries without source, unscheduled jobs, datasets missing from LISTCAT, and so on).

Access words: `read` (keyed read), `browse` (sequential scan, cursor or GN), `write` (insert), `update` (rewrite), `delete`, `define` (create).

## Where it approximates

- Program names in XCTL/LINK/CALL resolve from a literal, a VALUE constant, or a MOVE of either into the operand, ignoring control flow. Subscripted menu tables resolve to program names among the table's VALUE literals. Commarea and LINKAGE fields stay unresolved on purpose: `CDEMO-FROM-PROGRAM` means "return to the caller".
- A non-literal XCTL from a program to itself is dropped as flow-insensitive noise.
- Batch file access comes from the program's verbs and OPEN mode, mapped to a dataset through the SELECT `ASSIGN` DD name in the JCL step that runs the program or any program it CALLs.
- A DD that the program never SELECTs is kept with access from DISP, marked `(DD only)`.
- Call-level DL/I (`CBLTDLI`) without SSAs takes its database access from the PSB PROCOPT named in the DFSRRC00 PARM.
- MQ queue names come from literals in queue-name fields. Trigger and reply-to queues are runtime values and appear as `(trigger queue)` and `(reply-to queue)`.
- System copybooks (DFHAID, DFHBMSCA, SQLCA, CMQ*) are not in the repo and are reported as missing, not as errors.
