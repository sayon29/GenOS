# GenOS architectural invariants

- Product name: GenOS. Python package: genos. Mode variable: GENOS_MODE.
- Python 3.10+, PySide6, Pydantic v2, SQLite. Run `QT_QPA_PLATFORM=offscreen python -m pytest`.
- AI produces declarative JSON only. Never execute generated code, SQL, shell commands, scripts or imported modules. No eval/exec.
- The versioned canonical schema is provider independent. Every generation must pass local Pydantic AND semantic verification before saving or rendering. Retain strict unknown-field rejection and size limits.
- All generation and future modification MUST call LLMProvider.generate(prompt, schema). Only provider adapter modules may import provider SDKs or translate canonical schemas. Never leak SDK objects into storage, verifier, manager, launcher or runtime.
- New providers require a new adapter, factory registration and optional configuration only; never change the canonical schema or runtime for a provider. No provider fallback or silently paid service.
- Construct providers lazily on explicit generation/modification only. Startup, opening apps, rendering and CRUD must work without credentials, SDK imports or network.
- Never transmit records, credentials or unrelated files to a model. Never print/log keys or raw SDK errors. Preserve .env; commit only .env.example.
- Stable collection/field IDs are independent of labels. UUID app IDs are assigned locally. Never replace an app based on its name. Failed generation must leave saved apps untouched. Phase 2 supports presentation-only modifications, charts, manifest history and rollback; no data migrations.
- Manifest is UI source of truth. Runtime has no application-specific logic. Mock fixtures are strictly offline demos/test data; live generation never uses them.
- Parameterize all SQL. Validate all record payloads. Keep one independent manifest/database directory per app. Phase 2 MUST preserve storage signatures exactly: collection/field IDs, types, enum options and required constraints. Reject data-schema evolution. Revision operations never open or write data.db.
- Cloud work runs outside the Qt main thread. Avoid destroying running threads. Keep safe user-facing errors and bounded retries; permanent config/auth errors must not retry.
- Resolve relative data paths from project root; shell environment overrides .env. Use temporary directories in tests.
- Publish new applications only after staging a validated manifest and initialized DB. Keep serialized manifests within the loader's size limit. Opening a saved app must never recreate a missing DB or silently repair its schema.
- Treat generated labels and validation messages as plain text. Honor component field-reference order. Application-specific mock selection metadata belongs in fixtures, not runtime logic.
- Provider cleanup must preserve successful results and sanitized errors; never allow raw cleanup exceptions to escape. Keep fault-injection, offline process-restart and application-isolation tests.

- Charts use manifest-driven pie/bar and grouped sum/count only. Aggregation stays local and independent of Matplotlib; handle empty, missing, zero and negative groups. Never hardcode domain calculations.
- Generation and modification both use the same provider interface and full local verifier. Modification prompts may include only the current manifest, capabilities and explicit instruction, never records/environment/credentials. Preserve the simplified Gemini adapter and intercepted-request tests.
- Preview is deterministic and does not write the active manifest or DB. Revalidate compatibility at Apply, and bind each preview to app UUID plus revision/hash. Rejected/cancelled/stale proposals never publish changes.
- Revisions are immutable sequential envelopes. New apps initialize revision 1 in staging; legacy apps initialize history lazily without rewriting their manifest/DB. Rollback creates a new compatible manifest revision and retains all current records and prior snapshots.
- Revision transactions use flock, fsynced temporary files, a durable pending journal, no-clobber snapshot publication, atomic active-manifest replacement and explicit roll-forward recovery. Do not claim the independent file writes are collectively atomic. Once journal intent is durable, reopen to complete an approved update rather than blindly retrying. Conflicting history must fail closed.
- Changes reload all affected views in one launcher; sibling record views refresh together. One modification dialog per app; keep cancelled workers alive until finished, discard late results, and never destroy a running thread. Stale histories/previews must not overwrite newer definitions.
- Preserve real user apps, DBs and .env during development. Tests must use temporary directories, mocked/intercepted providers and offline guards; no live API requests without explicit approval. Stop at Phase 2; no Phase 3 work.
