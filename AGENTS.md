# GenOS architectural invariants

- Product name: GenOS. Python package: genos. Mode variable: GENOS_MODE.
- Python 3.10+, PySide6, Pydantic v2, SQLite. Run `QT_QPA_PLATFORM=offscreen python -m pytest`.
- AI produces declarative JSON only. Never execute generated code, SQL, shell commands, scripts or imported modules. No eval/exec.
- The versioned canonical schema is provider independent. Every generation must pass local Pydantic AND semantic verification before saving or rendering. Retain strict unknown-field rejection and size limits.
- All generation and future modification MUST call LLMProvider.generate(prompt, schema). Only provider adapter modules may import provider SDKs or translate canonical schemas. Never leak SDK objects into storage, verifier, manager, launcher or runtime.
- New providers require a new adapter, factory registration and optional configuration only; never change the canonical schema or runtime for a provider. No provider fallback or silently paid service.
- Construct providers lazily on explicit generation/modification only. Startup, opening apps, rendering and CRUD must work without credentials, SDK imports or network.
- Never transmit records, credentials or unrelated files to a model. Never print/log keys or raw SDK errors. Preserve .env; commit only .env.example.
- Stable collection/field IDs are independent of labels. UUID app IDs are assigned locally. Never replace an app based on its name. Failed generation must leave saved apps untouched. Modifications and charts are outside Phase 1.
- Manifest is UI source of truth. Runtime has no application-specific logic. Mock fixtures are strictly offline demos/test data; live generation never uses them.
- Parameterize all SQL. Validate all record payloads. Keep one independent manifest/database directory per app. Future schema changes must preserve data and need an explicit migration design.
- Cloud work runs outside the Qt main thread. Avoid destroying running threads. Keep safe user-facing errors and bounded retries; permanent config/auth errors must not retry.
- Resolve relative data paths from project root; shell environment overrides .env. Use temporary directories in tests.
