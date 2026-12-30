# Workspace Agent Guide

This workspace contains the ArchiveBox development repos. Keep `archivebox` on `dev`; keep every other repo on `main`.

Before changing ugNAS CI provisioning or runner routing, read [.github/runner-design.md](.github/runner-design.md) for the reasons and known limits of the design. Read live configuration for current settings.

## Checkout Policy

- Before editing, read the workspace and affected repo guides, check the branch and inspect local changes.
- Use each project’s single canonical checkout, including siblings such as `../ios-archivebox` and `../archivebox-browser-extension`. Never create extra worktrees or duplicate clones.
- Collections may live in ignored `archivebox/data/` or `~/archivebox/data/`. Keep loose scratch data, ad hoc capture outputs, and evidence outside the source checkouts.

## Shared Standards

- **Code Review Rules** — **Every violation is P0 and must be fixed before merge.** This applies to every rule below, the [monorepo Shared Standards](https://github.com/ArchiveBox/monorepo/blob/main/AGENTS.md#shared-standards), all applicable `AGENTS.md` files and the [ArchiveBox Plugin Specification](https://github.com/ArchiveBox/ArchiveBox/blob/dev/docs/ArchiveBox-Plugin-Specification.md). For each violation, cite the changed line or PR description, explain WHY it matters and specify the required correction.
  - Never invent terminology, names or high-level labels. Never introduce naming drift, redundant aliases or duplicate schemas. Reuse existing helpers and fixtures. Preserve established spelling and capitalization across code, UI, config, filenames, test filenames and test names. Complex logic must have WHY comments explaining constraints, tradeoffs and alternatives.
  - Every PR description must start with WHY the change is needed, explain alternatives considered and the choice made, link relevant issues, code or references and embed inspected screenshots of the real workflow, including CLI and backend changes. Put results beside the behavior they demonstrate. Never add “Validation” or “Evidence” sections.
  - Use real end-to-end tests with existing fixtures and user-facing paths. Never use mocks or fakes, weaken assertions or skip tests. Verify actual outputs and side effects. Migrations, database schema changes and persistent indexes require a separate PR and explicit approval.
  - Never mention or special-case individual plugins in ArchiveBox, `abx-dl`, `abxpkg` or the `base` plugin. Never import a specific plugin or its SDK, even lazily, or branch on its name, settings, service, filenames or output paths. Each plugin must own its dependencies, requests, decisions, parsing and presentation. Use generic discovery, hooks and presentation contracts. Only share service-independent helpers used by multiple plugins in `base`.
  - Hooks must run independently of ArchiveBox and `abx-dl`, handle missing or malformed optional outputs without running another plugin and make no external requests when disabled. Follow the specification for `required_plugins`, hook ordering, readiness, stdout JSONL and stderr diagnostics.
  - Every plugin must have `config.json`, `conftest.py`-based pytest tests under `tests/test_*.py` and a `screenshot.json` gallery scenario. Include desktop, tablet and mobile screenshots showing the working result from a completed all-plugin run on multiple live URLs from Hacker News. Never substitute settings screens or failed captures.
  - Plugins using Chrome must use `chrome_utils.js`. Select the Snapshot page by persisted `target_id.txt` and require completed `navigation.json` before reading the settled page. Never open independent browser connections or select a page by active tab, last tab or URL.

- Read each repo `README.md` for its API, CLI commands, setup instructions, release process, and usage examples.
- Use `uv` and `uv run` for Python commands. Do not use system `python`, direct `.venv/bin/python`, or `pip` commands.
- **Never invent new terminology, names or high-level labels.** Reuse or extend existing schemas and follow the repo’s naming and implementation patterns. Use existing helper APIs, fixtures, scripts and CLI commands.
- Keep edits focused and minimal. Do not add wrappers, shims, aliases, layers of naming drift, or extra abstraction layers unless absolutely required.
- Trace root causes from observed behavior. Every time you are tempted to add a retry, timeout, or fallback branch, ask if we can go a level or two deeper and prevent the underlying issue from happening in the first place. Don't assume existing code is a constraint we must work around, you are free to question upstream design decisions and propose improvements to avoid adding downstream complexity. Remember we don't care about Python API or plugin compat at all, do not add unnecessary defensiveness or compat code. We only need compat across published stable versions (no compat within dev is needed).
- **Always write WHY comments around complex code.** Explain the constraint or tradeoff and why you ruled out alternatives. Exclude comments and docstrings from line counts and diff size limits.

- Start behavior fixes with a failing test when a test is requested or practical. Do not weaken tests or assertions, skip tests, xfail tests, or accept flaky behavior.
- For tests and verification, use real CLI commands, REST/API calls, browser UI flows, hooks, installs, subprocesses, DB rows, files, and existing fixtures. Never bypass user-facing flows. Never use mocks, monkeypatches, fakes or simulations, including for handlers, binaries, hooks or buses.
- Assert the actual exit codes, returned values, DB state, filesystem contents, field values, rendered output, and side effects.
- Verify the full workflow through the same UI or CLI a user would use, with live sites and real data. Never use placeholders such as example.com, invented people or contrived examples. Never piece together a substitute from separate commands, browser sessions, hooks or saved outputs. Diagnose failures and rerun the workflow. Report blocked workflows as unverified.
- **Run all snapshot plugins for every archiving demo, capture verification and plugin change.** Archive multiple randomly chosen live URLs from Hacker News, even for changes to one plugin or none. Wait for completion, inspect saved outputs, report failures and skips, and use that run for all results, screenshots and demos. Opening a persona alone skips crawl setup.
- **Screenshots are mandatory for every change without exception**, including backend, CLI, tests, configuration, documentation and rules. Before pushing any batch, opening a PR or reporting completion, show the user inspected screenshots of the change working. If taking a screenshot fails, troubleshoot and retry until you get it. Switch tools if needed. Never substitute other evidence.
- **Capture the running app, browser, device or terminal directly.** Show the actual UI for UI changes. Never fabricate or reconstruct screenshots, even from real output. No `termshot`, generated images, mockups, composites or scripts that recreate a display.
- **For logs, take a screenshot of the real terminal window showing verbatim application output.** Trigger the changed application through its normal UI, CLI or public API with real data. Show only logs it naturally emits while receiving and handling the action. Never retype, reformat, splice, simulate or add output.
- Open and visually inspect every screenshot at its captured size before showing it. Check correctness, alignment of text and icons, spacing, contrast, readability, clipping, overlap, missing assets, loading states and rendering glitches. Fix problems, recapture and inspect again.

- Never open a PR, including a draft, without an explicit user request.
- Database migrations, schema changes and persistent indexes require a separate PR explaining the benefit. This includes migrations supplied by plugins. Never push them directly to `dev` in `archivebox` or `main` in `abx-plugins`. Wait for the user’s review and explicit approval before merging or publishing. General feature or performance requests do not authorize these changes.
- **Every PR description** must explain the need for the change, the alternatives actually considered and why you chose this approach. Include relevant reasoning from WHY comments. Embed the inspected workflow screenshots directly in the description and verify they render.

- Keep plugins independent of ArchiveBox Python. Each plugin owns its SDK imports, requests, decisions, rules, output parsing and presentation. ArchiveBox and `base` must use existing discovery, hook and presentation contracts. Never import a specific plugin or its SDK there, or branch on its name, settings, output paths or the service it calls.
- Share code in `base` only if multiple plugins use it and it works independently of any plugin or service. Document optional use of another plugin’s saved output. Validate it locally and handle missing or malformed data without running that plugin. Disabling a plugin must stop it from sending data to external services.
- For every plugin change, inspect ArchiveBox and `base` for plugin-specific imports (including lazy imports) and special cases. Verify disabled and independent operation. Update or add gallery scenarios and check desktop, tablet and mobile screenshots of the saved result in action. Settings screens and failed captures cannot demonstrate a working result.

## Repos

- `archivebox`: full ArchiveBox app and Docker image.
- `abx-dl`: standalone CLI for running ArchiveBox plugin hooks.
- `abx-plugins`: plugin hook suite and config schemas.
- `abxpkg`: binary/package provider library and CLI.
- `abxbus`: event bus for Python, TypeScript, Rust, and Go.
- `debian-archivebox`: Debian package wrapper.
- `homebrew-archivebox`: Homebrew tap.

- `android-archivebox`: Kotlin/Compose Android client and share flow.
- `electron-archivebox`: Electron desktop client and Docker server controls.
- `../ios-archivebox`: Apple client, extensions, and `ServerApp` macOS server companion.
- `../archivebox-browser-extension`: WXT extension and persona/browser-state sync.
- `docker-archivebox`: Docker Compose and Kubernetes configuration.
- `account-checker`: account access monitoring and recovery alongside shared browser personas; currently architecture and prototype planning.
- `docs`: one documentation/wiki checkout, with `origin` (ArchiveBox/docs) and `wiki` (ArchiveBox/ArchiveBox.wiki) remotes. Local branch: `main`; both remote publication branches: `master`. Fetch/merge both before editing; plain `git push` is configured to publish to both. Verify equal remote SHAs after every push. See README synchronization setup.
- Root `evals`, `bin`, and `skills`: maintained workspace tooling; `old`: historical notes and experiments.

See the README project table for canonical checkout locations and setup.

## App and cross-repo verification

- Android uses Gradle/JDK/Android SDK; Electron uses npm and its package lock; Apple uses Swift/Xcode plus the Safari preparation script; the browser extension uses pnpm/WXT. Use each repository's own documented scripts.
- Test UI work with real local servers, browsers, emulators, or devices. Verify saved artifacts and state changes, not just build success.
- Persona changes cross the server API and Chrome plugin. Verify cookie attributes, explicit clearing versus omitted fields, reuse of browser sessions, and unrelated-cookie preservation.
- Root setup installs `abxbus`, `abxpkg`, `abx-plugins`, `abx-dl`, and `archivebox` as editable packages. It does not provision mobile SDKs or app toolchains.
- Use `.github/release-graph.toml` and `.github/workflows/cascade-release.yml` for dependency updates. Do not manually dispatch downstream releases or treat a local build as a published release.

## Workspace Setup

Run the shared editable environment setup once from the monorepo root:

```bash
uv sync --all-extras --all-groups --no-cache --active
```

For package wrapper repos, read their `README.md` and use the repo scripts:

```bash
cd debian-archivebox
./bin/build_deb.sh

cd ../homebrew-archivebox
./bin/build_brew.sh
```

## Basic Usage

Recommended ArchiveBox CLI install:

```bash
cd archivebox
# if not in a local checkout, use `uv tool install archivebox` instead
uv sync
mkdir -p data
cd data
uv run --project .. archivebox init --install
uv run --project .. archivebox add 'https://example.com'
```

Alternative ArchiveBox install methods:

- Docker Compose / Docker
- Homebrew
- Debian package
- pip

ArchiveBox collection:

```bash
cd archivebox/data
uv run --project .. archivebox status
uv run --project .. archivebox add 'https://example.com'
uv run --project .. archivebox run
```

Standalone extraction:

```bash
cd abx-dl
uv run abx-dl dl --plugins=title,wget,screenshot 'https://example.com'
```

Plugin inspection:

<!--pytest.mark.skip(reason="pytest invocation")-->
```bash
cd abx-plugins
uv run pytest abx_plugins/plugins/title/tests -q
```

Package provider usage:

```bash
cd abxpkg
uv run abxpkg load wget
uv run abxpkg run wget --version
```

Event bus tests:

<!--pytest.mark.skip(reason="pytest invocation")-->
```bash
cd abxbus
uv run pytest tests -q
```
