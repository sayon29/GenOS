# GenOS — Phase 2

GenOS is a native Ubuntu desktop launcher for declarative, AI-generated applications. Its trusted local runtime renders forms, tables, headings, paragraphs, metrics and Matplotlib pie/bar charts. Phase 2 adds AI modification previews, compatibility verification, immutable manifest revisions and offline rollback. No generated code executes.

## Ubuntu setup and configuration

Use Python 3.10 or newer and the existing project virtual environment when available:

```bash
sudo apt update
sudo apt install python3-venv libegl1 libopengl0 libxcb-cursor0 libxkbcommon-x11-0
# Only if you do not already have a project virtual environment:
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
# Only if .env does not already exist:
test -e .env || cp .env.example .env
```

Configuration is read with python-dotenv. Shell values override `.env`; relative data paths resolve from the repository root, regardless of the launch directory.

```dotenv
GENOS_MODE=live
LLM_PROVIDER=gemini
LLM_MODEL=gemini-3.1-flash-lite
GEMINI_API_KEY=
LLM_TIMEOUT_SECONDS=60
LLM_MAX_RETRIES=2
GENOS_DATA_DIR=./data
```

Set your Gemini Developer API key locally. Keep `.env` private. GenOS does not require OpenAI credentials, enable billing, change providers/models, or fall back to mock responses. Account/model availability and free-tier quotas depend on your Gemini account. Timeout is per request (0–300 seconds, excluding zero); retries are additional attempts (0–5). Only transient failures receive bounded retries.

```bash
source .venv/bin/activate
python3 main.py --mock                         # fully offline demo
GENOS_MODE=live LLM_PROVIDER=gemini python3 main.py --llm-diagnostics
```

Starting GenOS, opening apps, CRUD, charts, history and rollback require neither cloud credentials nor network access. Only clicking generation or modification in live mode sends an API request. `--llm-diagnostics` enables only sanitized adapter diagnostics; it does not enable HTTP/SDK debugging.

## Using application evolution

Generate an application or open one from the launcher. Application UUIDs appear in launcher item tooltips. Names do not identify/replace apps.

1. In its window, click **Modify with AI** and enter a presentation change.
2. Click **Generate modification preview**. The cloud request runs in a worker thread; duplicate submissions are disabled.
3. Review the deterministic comparison: added/removed/changed components, component order, application metadata and data-schema compatibility. Invalid/incompatible proposals cannot be applied.
4. Click **Apply Changes** to create a revision and reload all open views of that application, or **Cancel** to discard it. Merely requesting a preview never changes the active manifest or database.
5. Click **View version history**, select a revision and inspect its diff and full manifest. **Restore revision** creates a new rollback revision while preserving all current records. It does not restore historical record contents.

Cancellation during an active request immediately discards its eventual result. The dialog waits for the bounded request to finish before closing, and GenOS prevents shutdown from destroying a running thread. Submit any unsaved form edits before applying or restoring a definition; rebuilding views clears unsubmitted inputs. One modification dialog per app is allowed. A restore or another update invalidates an older preview, even when the resulting manifest is identical.

Record changes refresh tables, metrics and charts across sibling windows in the same launcher. Applied modifications/rollback reload their definitions together. Separate GenOS processes use file locks and stale-revision checks; their already open views may need reopening to see another process's presentation changes.

## Chart schema and behavior

The canonical schema remains provider independent and accepts all Phase 1 `schema_version: "1.0"` manifests. The additive chart component uses:

```json
{
  "id": "spending_by_category",
  "type": "chart",
  "label": "Spending by category",
  "collection": "expenses",
  "chart_type": "pie",
  "group_by": "category",
  "operation": "sum",
  "value_field": "amount"
}
```

This is an illustrative component; its collection and fields must exist in that app. `chart_type` supports `pie` and `bar`. `operation` supports grouped `sum` (requires a numeric `value_field`) and grouped `count` (omit/null `value_field`). Grouping supports text, enum, boolean, date and integer fields. Chart `fields` and `actions` must be empty/omitted. Chart-only properties must be omitted/null on other components.

Calculations live in `aggregation.py`; rendering uses [Matplotlib's native Qt embedding](https://matplotlib.org/stable/gallery/user_interfaces/embedding_in_qt_sgskip.html), without pyplot or a web server. Labels wrap, pie legends show totals, and bars display values. Missing optional groups get a distinct missing-value label. Missing sum values contribute zero; counts include the record. Empty datasets show an empty state. Pie charts omit zero slices, show a message for all-zero data, and reject negative group totals with an explanatory state; bars support zero and negative totals. All of this is local.

Phase 2 preserves stored collection/field IDs, field types, enum options and required constraints exactly. It permits display labels/order, headings, descriptions, application names and supported components to change. Adding/deleting stored fields or collections, changing constraints/default semantics, and database migrations are rejected. Field defaults are not a supported schema property. Older GenOS builds will not understand new chart components.

## Storage, revisions and recovery

```text
data/apps/<local-UUID>/
    manifest.json
    data.db
    .revision.lock
    versions/
        0001.json
        0002.json
    .pending-revision.json     # present only while an approved update is pending
```

`manifest.json` is the active plain manifest; `data.db` contains validated JSON records in SQLite. Revision files are envelopes containing the manifest, sequential revision number, UTC creation time, modification description, revision kind and optional restored-from revision. Publication never replaces an existing revision file.

New apps receive revision 1 inside their creation staging directory. Existing Phase 1 apps open without migration; the first history/modification operation lazily snapshots their current validated manifest as revision 1. That initialization does not rewrite the active manifest or touch the database. No app needs regeneration. Existing files were preserved during Phase 2 implementation, including `.env`; automated tests use temporary directories.

Updates are **not collectively atomic across all files**. The protocol is:

1. Under an application `flock`, recover any prior pending update, validate the current revision and recheck compatibility and the preview's app identity/revision/hash.
2. Fsync and atomically publish a pending journal containing the approved candidate and base revision/hash. Its durable publication is the commit intent.
3. Publish the fsynced immutable revision with an atomic, no-clobber hard link.
4. Replace `manifest.json` with `os.replace` of a fsynced temporary file; fsync directories.
5. Remove the journal and fsync the application directory.

If interrupted after durable intent, loading/history automatically completes the **approved** update forward. An error after intent can therefore mean the update is pending or already committed: reopen the app to recover/check its revision; do not blindly reapply the preview. Recovery is idempotent and does not add a duplicate revision. Failures before intent leave the active definition untouched. Record files are never opened by revision management. Rollback uses this same protocol and produces the next revision rather than deleting newer snapshots.

If a journal, immutable snapshot or active manifest conflicts with recorded history, GenOS refuses to overwrite it and reports a recovery error. Preserve the entire application directory and restore a consistent backup; do not manually remove the journal or edit snapshot files to bypass recovery. Direct manifest edits after history initialization are detected as inconsistent. Temporary `.revision-*` files left by a hard crash are not active revisions and are ignored. Hardware/filesystem failures cannot be repaired automatically; back up the complete app directory. Local data and history are unencrypted. Snapshot immutability is enforced by GenOS publication, not protection against a local user deliberately editing files.

The Phase 1 audit fixes remain in place: compact manifests stay within the loader limit, missing/corrupt databases are not silently recreated, symbolic links are rejected, malformed manifests cannot disrupt healthy-app listing, labels are plain text, ISO dates round-trip, and provider cleanup errors remain sanitized.

## LLM privacy and portability

Both generation and modification call `LLMProvider.generate(prompt, schema)`. Modification sends the existing declarative manifest, supported capabilities and the user's explicit instruction; it has no database handle and never automatically sends records, database files, environment variables, unrelated files or API credentials as model contents. The key is used for API authentication. Avoid putting sensitive records/credentials into an instruction or manifest label yourself: those explicit task contents are sent to the model and instructions are retained in local revision descriptions.

Only `gemini_provider.py` imports the Gemini SDK and transforms the canonical schema. Its existing simplified `response_json_schema` grammar is retained: inline references, basic structure, enums and nullable branches, without nested cardinality/regex constraints. All outputs still pass full local strict Pydantic, semantic and compatibility checks. No second Gemini implementation or fallback was introduced.

```bash
# Inspect the complete generation schema offline; does not read .env or create a client:
python3 -m genos.llm.gemini_provider > /tmp/genos-gemini-schema.json
```

Diagnostics report SDK version, schema size/hash, actual HTTP status, allowlisted API status, recognized schema keywords and error categories. They withhold raw exception bodies/messages, headers, prompts, responses and credentials. HTTP 400 request/schema rejection is distinguished from HTTP 404 model lookup failure. The [official SDK documentation](https://googleapis.github.io/python-genai/) describes the JSON schema request parameter. User-confirmed Phase 1 live generation works; **Phase 2 live Gemini modification/chart-schema acceptance has not been tested**, because no live cloud calls were authorized or made. Actual SDK serialization is tested with an intercepted HTTP transport.

To add a provider: implement a new adapter's `generate`, register it lazily in `llm/factory.py`, add optional configuration/dependencies and contract tests, and document setup. Keep SDKs, schema adaptation, retries and sanitized errors inside that adapter. The generation/modification services, runtime, storage, compatibility checks and saved apps must remain provider independent.

## Tests

```bash
source .venv/bin/activate
QT_QPA_PLATFORM=offscreen MPLCONFIGDIR=/tmp/genos-mpl-cache python3 -m pytest -q
```

The pre-implementation baseline was 95 passing tests. All original tests are retained. Phase 2 adds schema, aggregation, native chart rendering/refresh, preview/apply/cancel, incompatible/stale proposals, sequential immutable history, app identity, concurrency, fault injection, recovery, rollback, data preservation, intercepted SDK serialization and offline process-restart tests. Automated tests never make real cloud requests.

Final implementation run: **163 passed in 9.47 seconds**. `pip check` found no broken requirements. A native offscreen preview/apply and two-chart layout smoke check passed. All seven pre-existing data/configuration files were verified byte-for-byte unchanged; no user data files were added or removed.

Phase 2 source changes:

| Files | Responsibility |
| --- | --- |
| `genos/schema.py`, `verifier.py`, `generation.py` | Additive chart definitions, semantic checks and supported capabilities. |
| `genos/aggregation.py`, `charts.py` (new) | Local grouped calculations and native Matplotlib rendering. |
| `genos/compatibility.py`, `modification.py` (new) | Exact storage compatibility, deterministic previews and provider-independent proposal generation. |
| `genos/versions.py` (new), `manager.py` | Revision metadata, identity/revision tokens, immutable publication, journal recovery and manager integration. |
| `genos/evolution_ui.py` (new), `runtime.py`, `launcher.py` | Threaded modification dialog, preview approval/cancellation, history/restore and synchronized app views. |
| `genos/llm/mock_provider.py`, `genos/fixtures/` | Fixture-driven generation and deterministic evolution demo/test cases, including assignments. |
| `tests/test_evolution.py`, `test_evolution_ui.py` (new), `test_gemini.py` | Phase 2 regressions and intercepted SDK request coverage; original Phase 1 tests retained. |
| `requirements.txt`, `README.md`, `AGENTS.md` | Matplotlib dependency, acceptance/recovery instructions and permanent architecture invariants. |

Mock mode routes fixture generation through `fixtures/catalog.json` (expenses, notes, assignments). Modification command routing is documented in `fixtures/modifications.json`: pie/bar additions (including both), chart/count-metric removal, chart reordering, heading rename, `invalid response` and `incompatible schema` test cases. This is a deterministic test/demo language, not a substitute for arbitrary live-language understanding. All runtime calculations remain generic.

## Exact manual acceptance demonstration

Run the complete scenario in mock mode first, in a disposable data directory so existing apps stay untouched:

```bash
source .venv/bin/activate
GENOS_DATA_DIR=/tmp/genos-phase2-acceptance python3 main.py --mock
```

For a **user-initiated live check**, run instead (keep the configured model/key in your existing `.env`):

```bash
GENOS_DATA_DIR=/tmp/genos-phase2-live-acceptance GENOS_MODE=live LLM_PROVIDER=gemini python3 main.py --llm-diagnostics
```

**A. Generate and enter records.** Enter: `Create a personal expense tracker with description, amount as number, category as enum Food/Travel/Education/Other, and date; an expense form, transaction table with editing/deleting, total spending sum, and transaction count.` Add the following records, choosing a valid date for each:

| Description | Category | Amount |
| --- | --- | ---: |
| Lunch | Food | 150 |
| Coffee | Food | 100 |
| Auto fare | Travel | 80 |
| Bus ticket | Travel | 200 |
| Textbook | Education | 500 |

Verify total **1030**, count **5**, and note the launcher's UUID tooltip.

**B. Add charts.** Click Modify with AI and request: `Add a pie chart and a bar chart showing total spending grouped by category. Preserve all existing fields, records and functionality.` Generate the preview and apply. Verify Food **250**, Travel **280**, Education **500**, total **1030**, count **5**, unchanged UUID and five records. History should show revisions 1 and 2.

**C. Remove components.** Request: `Remove the bar chart and transaction count metric. Keep the pie chart, expense form, transaction table and total spending.` Preview/apply. Verify only the bar chart and count metric disappear, with all records retained (revision 3).

**D. Restore functionality without restoring data.** Add Dinner / Food / **200** with a valid date. Verify total **1230**. Open history, inspect revision 1 and click Restore revision. Verify charts disappear, count returns as **6**, total remains **1230**, and history contains all four revisions, with revision 4 marked rollback to 1.

**E. Demonstrate generality.** Generate: `Create a university assignment manager with course name, assignment title, deadline date, priority enum Low/Medium/High, completion status boolean, a form and an editable table.` Add several records. Request: `Add a bar chart showing the number of assignments grouped by priority.` Preview/apply and check the counts against the table. No runtime changes are needed.

**F. Restart offline.** Disconnect the network and relaunch using the **same** `GENOS_DATA_DIR` as your preceding run. Open both apps; check charts on an appropriate revision, create/edit/delete records and verify refresh, view history and restore a revision. After the expense rollback in D, select a chart-bearing historical revision to verify charts again. Rollback continues to retain all current records. To check graceful live failure without waiting the full default timeout, use temporary shell overrides (do not change `.env`):

```bash
GENOS_DATA_DIR=/tmp/genos-phase2-live-acceptance GENOS_MODE=live LLM_PROVIDER=gemini LLM_TIMEOUT_SECONDS=5 LLM_MAX_RETRIES=0 python3 main.py --llm-diagnostics
```

Attempt generation and modification while offline. They should show safe errors, leave existing definitions/records intact, and never fall back to fixtures. A transient failure does not block opening local apps.

Phase 2 is implemented for this acceptance process. Remaining limitations: no storage-schema evolution/data migrations, no historical record snapshots, in-memory table/group calculations, history loading linear in revision count, limited label space for very many chart groups, and no cross-process UI notifications. Comprehensive UI polish and later phases are outside this implementation. Live Gemini Phase 2 acceptance and the human desktop/network-disconnection demonstration remain manual checks; automated success alone is not a claim that they were performed.
