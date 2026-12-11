# GenOS — Phase 1

GenOS is a native desktop launcher that generates declarative applications and runs them locally. It supports generic text, multiline text, integer, number, boolean, date and enum fields; headings, paragraphs, forms, editable/deletable tables; and sum/count metrics. No generated code executes. AI modifications and charts are reserved for later phases.

## Ubuntu setup

Python 3.10 or newer is required. From the repository root:

```bash
sudo apt update
sudo apt install python3-venv libegl1 libopengl0 libxcb-cursor0 libxkbcommon-x11-0
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
# Only when .env does not already exist:
test -e .env || cp .env.example .env
```

Edit `.env` locally; never commit it:

```dotenv
GENOS_MODE=live
LLM_PROVIDER=gemini
LLM_MODEL=gemini-3.1-flash-lite
GEMINI_API_KEY=
LLM_TIMEOUT_SECONDS=60
LLM_MAX_RETRIES=2
GENOS_DATA_DIR=./data
```

Set `GEMINI_API_KEY` to a Gemini Developer API key from Google AI Studio. Use a project with free-tier access; GenOS does not require a paid subscription or enable billing. Availability and quotas depend on your account and model. GenOS never changes providers or models automatically. A model unavailable to your account produces a configuration error; select another structured-output-compatible Gemini model through `LLM_MODEL` only. No OpenAI key is used.

The [official Google Gen AI SDK documentation](https://googleapis.github.io/python-genai/) describes the structured JSON API used by the adapter. The canonical Pydantic schema stays local; Gemini receives a smaller structural schema built inside its adapter. All responses undergo independent structural and semantic validation.

Shell environment variables override `.env`. Relative data paths resolve from this repository root even when launched from another directory. Timeout is per request (maximum 300 seconds); retries are additional attempts (0–5), with bounded backoff for rate limits, server failures, network errors and timeouts. Authentication/configuration errors, refusals and malformed output are not retried.

## Launch

```bash
source .venv/bin/activate
python main.py              # live generation, per configuration
python main.py --mock       # offline demonstration, no credentials
# Equivalent offline setting:
GENOS_MODE=mock python main.py
```

Enter `Create a personal expense tracker with amount, category, description and date, a transaction table and total spending.` and click **Generate Application**. Add records with the form, select a table row to update/delete, and watch metrics refresh. Close and reopen from the launcher to verify persistence. Generate a notes application to exercise a different schema. Mock mode intentionally returns deterministic expense/notes fixtures (expense/spending/transaction keywords select expenses; otherwise notes); live mode genuinely calls Gemini and never substitutes fixtures.

Launching GenOS, opening saved apps and CRUD require neither network nor an API key. Generation uses a worker thread; the launcher remains responsive. Wait for generation to finish before closing. Saved windows are independent local views; changes refresh their own window immediately and are visible in other windows when reopened.

Applications live at `data/apps/<local UUID>/manifest.json` and `data.db` under `GENOS_DATA_DIR`. The manifest defines ordered UI components, references and built-in operations. SQLite stores validated JSON records with IDs and timestamps. Names never identify or replace applications. Delete requires confirmation and removes all records. Back up the data directory to retain your apps. Data is local and unencrypted; only the generation prompt and schema are sent to Gemini, never saved records.

## Tests

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q
```

Tests use temporary data directories and mocked cloud responses; they never make billed/cloud calls. A real Gemini request requires your local key and account access, so it is a separate manual acceptance check.

## Diagnosing live generation

The adapter uses `GenerateContentConfig(response_mime_type='application/json', response_json_schema=...)`, not `response_schema`. With the installed google-genai 1.75.0 SDK, this serializes to `generationConfig.responseJsonSchema`; the SDK passes that JSON schema through to the API. Offline HTTP-transport tests verify the actual serialized request and actual SDK error handling without contacting Google.

The previous adapter retained nested array limits (`collections: 10`, `fields: 30`, `options: 100`, `components: 50`), regex/length constraints, `$defs`/`$ref`, and nullable unions. It also incorrectly reported every HTTP 400 as model/configuration unavailability, discarding the useful error details. Google documents that [schema complexity can cause HTTP 400](https://ai.google.dev/gemini-api/docs/structured-output#simplifying-complex-schemas), especially with nested array bounds. This is a plausible explanation for rejection of the original request, not a confirmed diagnosis of any particular server response.

The adapter now inlines local references and sends only shape, required fields, enums (including conversion of `const`), and nullable `anyOf` branches. It omits array bounds, regexes and other local constraints from the generation grammar. Supported nullable unions remain intact; references and constraints are not categorically unsupported by Gemini. The full canonical Pydantic schema and semantic checks remain unchanged and reject invalid lengths, counts, identifiers, extra properties and references before saving. A simpler generation grammar cannot guarantee semantic validity.

Inspect the complete generation schema **offline**, without loading `.env`, initializing a cloud client, or making a request:

```bash
source .venv/bin/activate
python3 -m genos.llm.gemini_provider > /tmp/genos-gemini-schema.json
```

For a manual live acceptance check, keep your existing `.env` and configured model, then explicitly select live mode (the shell overrides any mock setting in `.env`):

```bash
GENOS_MODE=live LLM_PROVIDER=gemini python3 main.py --llm-diagnostics
```

Starting this command does not contact Gemini. Clicking **Generate Application** makes a live request. Use the expense tracker prompt from the Launch section. Confirm the new window opens; add a record; verify its table and total; close and reopen the app and confirm persistence. Also run `python3 main.py --mock` to check the offline path.

Diagnostics go to the terminal and enable only the adapter's logger, not SDK or HTTP debugging. They report the SDK version, schema size/hash, and actual API HTTP status, allowlisted API status, recognized schema keywords and error categories (such as `schema_complexity`). They do **not** print the raw API exception/message/body, request headers, prompts, model output, credentials, project identifiers or local records. Unrecognized error text is deliberately withheld rather than relying on incomplete secret redaction. Share these sanitized diagnostic lines if generation still fails. HTTP 400 now reports request/schema rejection; HTTP 404 separately reports model lookup failure. Neither is retried.

No live API request was made to verify this fix. Successful local serialization and mocked server responses establish SDK compatibility and error handling, but cannot establish that Google's current server accepts the schema or that a particular output passes local validation. Those require the manual live check above.

## Adding another provider

1. Add `genos/llm/<name>_provider.py`, implementing `LLMProvider.generate(prompt: str, schema: dict) -> dict`. Return plain decoded JSON only.
2. Keep all SDK imports, schema translation, timeout/retry policy and sanitized errors inside that adapter. Raise `LLMError` without raw provider messages. Never choose fallback services.
3. Register the adapter in `genos/llm/factory.py`, selected by `LLM_PROVIDER`. Import it lazily inside the selected branch.
4. Add optional provider configuration in `Settings` and `.env.example`; mark secrets `repr=False`. Document required dependencies. Do not change the runtime, schema, verifier, storage or launcher.
5. Add adapter contract tests for valid JSON, invalid output, refusals, auth/config errors, bounded transient retries and lazy/offline startup. All callers must continue through `generate_application` for local verification. Future modification must also use the common interface and verify before an atomic save; it is not implemented in Phase 1.

Changing a model within an implemented provider requires only `LLM_MODEL`. Saved applications contain no provider-specific objects and remain usable after provider changes.
