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

The [official Google Gen AI SDK documentation](https://googleapis.github.io/python-genai/) describes the structured JSON API used by the adapter. The canonical Pydantic schema stays local; Gemini-specific annotation removal happens inside its adapter. All responses undergo independent structural and semantic validation.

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

## Adding another provider

1. Add `genos/llm/<name>_provider.py`, implementing `LLMProvider.generate(prompt: str, schema: dict) -> dict`. Return plain decoded JSON only.
2. Keep all SDK imports, schema translation, timeout/retry policy and sanitized errors inside that adapter. Raise `LLMError` without raw provider messages. Never choose fallback services.
3. Register the adapter in `genos/llm/factory.py`, selected by `LLM_PROVIDER`. Import it lazily inside the selected branch.
4. Add optional provider configuration in `Settings` and `.env.example`; mark secrets `repr=False`. Document required dependencies. Do not change the runtime, schema, verifier, storage or launcher.
5. Add adapter contract tests for valid JSON, invalid output, refusals, auth/config errors, bounded transient retries and lazy/offline startup. All callers must continue through `generate_application` for local verification. Future modification must also use the common interface and verify before an atomic save; it is not implemented in Phase 1.

Changing a model within an implemented provider requires only `LLM_MODEL`. Saved applications contain no provider-specific objects and remain usable after provider changes.
