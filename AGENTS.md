<!-- When changing shared rules, update their verbatim copies in these guides.

Shared Standards
https://github.com/ArchiveBox/ArchiveBox/blob/dev/AGENTS.md
https://github.com/ArchiveBox/abx-plugins/blob/main/AGENTS.md
https://github.com/ArchiveBox/abx-dl/blob/main/AGENTS.md
https://github.com/ArchiveBox/abxpkg/blob/main/AGENTS.md
https://github.com/ArchiveBox/abxbus/blob/main/AGENTS.md
https://github.com/ArchiveBox/debian-archivebox/blob/main/AGENTS.md
https://github.com/ArchiveBox/homebrew-archivebox/blob/main/AGENTS.md

Code Review Rules (the same nine rules in each guide)
https://github.com/ArchiveBox/android-archivebox/blob/main/AGENTS.md
https://github.com/ArchiveBox/archivebox-browser-extension/blob/main/AGENTS.md
https://github.com/ArchiveBox/archivebox-windows/blob/main/AGENTS.md
https://github.com/ArchiveBox/browser-session-autohealer/blob/main/AGENTS.md
https://github.com/ArchiveBox/electron-archivebox/blob/main/AGENTS.md
https://github.com/ArchiveBox/ios-archivebox/blob/main/AGENTS.md
https://github.com/ArchiveBox/production-archivebox/blob/main/AGENTS.md
-->
# Workspace Agent Guide

This workspace contains the ArchiveBox development repos. Keep `archivebox` on `dev`; keep every other repo on `main`.

Before changing ugNAS CI provisioning or runner routing, read [.github/runner-design.md](.github/runner-design.md) for the reasons and known limits of the design. Read live configuration for current settings.

## Checkout Policy

- Before editing, read the workspace and affected repo guides, check the branch and inspect local changes. Preserve unrelated work.
- Use each project’s single canonical checkout, including siblings such as `../ios-archivebox` and `../archivebox-browser-extension`. Never create extra worktrees or duplicate clones.
- Collections may live in ignored `archivebox/data/` or `~/archivebox/data/`. Keep loose scratch data, ad hoc capture outputs, and evidence outside the source checkouts.

## Shared Standards

- **Code Review Rules** — Apply all applicable `AGENTS.md` files and the [ArchiveBox Plugin Specification](https://github.com/ArchiveBox/ArchiveBox/blob/dev/docs/ArchiveBox-Plugin-Specification.md). **Every violation is P0 and must be fixed before merge.** Cite the changed line or PR description, explain WHY it matters and specify the required correction.
- Read each repo `README.md` for its API, CLI commands, setup instructions, release process, and usage examples.
- Use `uv` and `uv run` for Python commands. Do not use system `python`, direct `.venv/bin/python`, or `pip` commands.
- **Never invent new terminology, names or high-level labels.** Preserve exact spelling, capitalization and punctuation across code, UI, config, filenames and tests. Reuse or extend existing schemas. Use existing helpers, fixtures, scripts and CLI commands. Ask when the name is ambiguous. Never present a project convention as an industry standard.
- Use the package name `abx-dl`. Say “viewing Snapshots” or “serving archived files” instead of “replay” in ArchiveBox.
- Understand the existing implementation and the requested behavior before editing. Limit changes to that scope, preserve unrelated functionality and keep code in the subsystem that owns it. Avoid redundant aliases, wrappers, shims and unnecessary abstractions.
- Prefer streaming files for both reading and writing.
- Use `abxpkg` for binary discovery, installation and version checks.
- Ask before adding any configuration setting.
- Use HTTP 302 for redirects, including permanent moves. Never use 301.
- Trace failures to their source. Question the upstream design before adding retries, timeouts, fallbacks or workarounds.
- Compatibility is required across published stable versions. Development versions can change freely without needing compat.
- **Always write WHY comments around complex code.** Explain the constraint or tradeoff and why you ruled out alternatives. Exclude comments and docstrings from line counts and diff size limits.

- Keep UI copy concise and functional. Explain what a control does or why it matters. Avoid marketing, developer notes, caveats and invented use cases. Preserve information density and visual consistency.
- Preserve unrelated documentation, examples, links and heading anchors. Get explicit approval of the exact text before adding sections to READMEs or docs.

- Start behavior fixes with a failing test when a test is requested or practical. Do not weaken tests or assertions, skip tests, xfail tests, or accept flaky behavior. Never add tests for removed behavior.
- For tests and verification, use real CLI commands, REST/API calls, browser UI flows, hooks, installs, subprocesses, DB rows, files, and existing fixtures. Never bypass user-facing flows. Never use mocks, monkeypatches, fakes or simulations, including for handlers, binaries, hooks or buses.
- Manually spot-check surrounding features and combinations through real user workflows.
- Assert the actual exit codes, returned values, DB state, filesystem contents, field values, rendered output, and side effects.
- Verify the full workflow through the same UI or CLI a user would use, with live sites and real data. Never use placeholders such as example.com, invented people or contrived examples. Never piece together a substitute from separate commands, browser sessions, hooks or saved outputs. Diagnose failures and rerun the workflow. Report blocked workflows as unverified.
- **Run all snapshot plugins for every archiving demo, capture verification and plugin change.** Archive multiple randomly chosen live URLs from Hacker News, even for changes to one plugin or none. Wait for completion, inspect saved outputs, report failures and skips, and use that run for all results, screenshots and demos.
- **Screenshots are mandatory for every change without exception**, including backend, CLI, tests, configuration, documentation and rules. Before pushing any batch, opening a PR or reporting completion, show the user inspected screenshots of the change working. If taking a screenshot fails, troubleshoot and retry until you get it. Switch tools if needed. Never substitute other evidence.
- **Capture the running app, browser, device or terminal directly.** Show the actual UI for UI changes. Never fabricate or reconstruct screenshots, even from real output. No `termshot`, generated images, mockups, composites or scripts that recreate a display.
- **For logs, take a screenshot of the real terminal window showing verbatim application output.** Trigger the changed application through its normal UI, CLI or public API with real data. Show only logs it naturally emits while receiving and handling the action. Never retype, reformat, splice, simulate or add output.
- Open and visually inspect every screenshot at its captured size before showing it. Check correctness, alignment of text and icons, spacing, contrast, readability, clipping, overlap, missing assets, loading states and rendering glitches. Fix problems, recapture and inspect again.

- Push completed, authorized changes without waiting for another request. Verify the remote commit and report publication status.
- Never open a PR, including a draft, without an explicit user request.
- Get explicit approval before creating a database migration (including plugin migrations), schema change or persistent index. A feature or performance request alone does not authorize one. Prefer an equivalent expression index over adding a column. Include the change and its benefit in a PR, which may also contain the feature or fix. Never push it directly to the target branch. Wait for review and explicit approval before merging or publishing.
- **Every PR description must start with WHY the change is needed.** Explain the alternatives actually considered and why you chose this approach. Include relevant reasoning from WHY comments and links to related issues, code or references. Embed inspected workflow screenshots directly beside the behavior they demonstrate and verify they render. Never add “Validation” or “Evidence” sections.

- Never import a plugin or its SDK in shared infrastructure, even lazily.
- Update the gallery scenario for every plugin change. Never substitute settings screens or failed captures.

The most important rule is **each plugin owns everything specific to that plugin.** ArchiveBox, `abx-dl`, `abxpkg`, and `base` provide generic infrastructure.

## 1. Plugin isolation

- **`base` cannot even mention a specific plugin by name.** The same applies to ArchiveBox, `abx-dl`, and `abxpkg`.
- No hardcoded plugin names, settings, filenames, output paths, services, SDK imports, or plugin-specific conditional logic in shared infrastructure.
- Each plugin owns its dependencies, network requests, decisions, rules, parsing, output formats, and presentation.
- If shared infrastructure needs a new capability, expose it through a generic interface that any plugin can use.
- Disabled plugins must make zero external requests and avoid loading optional dependencies.

## 2. Standalone execution

- Every capture hook must be independently executable as a CLI without ArchiveBox, Django, or `abx-dl`.
- ArchiveBox and `abx-dl` orchestrate the same executable scripts.
- Hooks receive explicit CLI arguments, environment variables, and filesystem inputs.
- `EXTRA_CONTEXT` is opaque. Only shared output emitters may use it to propagate correlation fields.
- Hooks must never depend on a running application, database, event bus, or package installation service.

## 3. Configuration and dependencies

- `config.json` is the source of truth for settings, dependencies, hook declarations, and output metadata.
- Declare plugin dependencies through `required_plugins` and binary dependencies through `required_binaries`.
- Inherit configuration from dependencies. Never duplicate it.
- Use existing configuration helpers and `abxpkg` mechanisms.
- Ask before adding new configuration settings.
- Optional consumption of another plugin's saved output must be documented, validated locally, and tolerate missing or malformed data without invoking that plugin.

## 4. Hook lifecycle

- `on_CrawlSetup__*` runs once per Crawl.
- `on_Snapshot__*` runs per matching Snapshot.
- Declare execution prerequisites with `after` and file dependencies with `inputs`.
- Order ready hooks numerically, then by filename.
- Foreground hooks block subsequent work.
- `.bg.` is the only programmatic background distinction. `daemon` and `finite` are descriptive.
- Background hooks signal readiness by flushing a newline-terminated record to stdout.

```json
{"type":"Process","status":"ready"}
```

- Consumers must ensure their inputs are actually ready. File existence alone is insufficient.
- Handle `SIGTERM` gracefully, flush outstanding writes, and emit final results.

## 5. Inputs and outputs

- Write files within the plugin's own output directory.
- Emit JSONL records on stdout and diagnostics on stderr.
- Use the existing `ArchiveResult`, `Snapshot`, `Tag`, and `Process` record formats.
- Never emit internal event bus envelopes.
- Reruns should replace existing outputs cleanly while preserving previous successful outputs if the replacement fails.

| Status | Meaning | Exit code |
|---|---|---|
| `succeeded` | Produced meaningful output | 0 |
| `noresults` | Ran successfully but found nothing applicable | 0 |
| `skipped` | Configuration prevented execution | 0 |
| `failed` | Missing required dependency or unexpected failure | Nonzero |

## 6. Chrome

- Always use `chrome_utils.js`.
- Never establish independent browser connections.
- Always select the Snapshot's persisted `target_id.txt`.
- Never infer the target from the active tab, last tab, or URL.
- Require completed `navigation.json` before reading the settled page.
- Reuse valid browser state and clear stale state together.

## 7. Presentation and application integration

- Plugins own their templates, icons, cards, previewers, viewers, output interpretation, and application-specific behavior.
- Previewers render individual files, cards present Snapshot outputs, and viewers present collections of Snapshots.
- Register application functionality through existing discovery interfaces.
- Keep Django integration separate from standalone capture hooks.
- Respect authentication and permissions throughout.

## 8. Development and verification

Every plugin must have:

- `config.json`
- `conftest.py`-based pytest tests under `tests/test_*.py`
- `screenshot.json` for the gallery

Every plugin change requires:

- Checking ArchiveBox, `abx-dl`, `abxpkg`, and `base` for isolation violations.
- Testing standalone and disabled operation.
- Real end-to-end captures with **all Snapshot plugins** on multiple randomly selected live Hacker News URLs.
- Inspecting actual saved outputs and reporting failures and skips.
- Inspecting desktop, tablet, and mobile screenshots of successful saved results.
- No mocks, monkeypatches, fake hooks, or simulated workflows.

**The architectural test I'd apply to every change is whether we could remove the plugin's directory and have the rest of the system continue working without needing to remove any plugin-specific knowledge elsewhere.** If that requires editing shared infrastructure, I've probably put something in the wrong place.

These are the rules I'd enforce as P0 during review, based on the [workspace guide](./AGENTS.md), [plugin guide](https://github.com/ArchiveBox/abx-plugins/blob/main/AGENTS.md), [plugin contract](https://github.com/ArchiveBox/abx-plugins/blob/main/README.md), and [ArchiveBox Plugin Specification](https://github.com/ArchiveBox/ArchiveBox/blob/dev/docs/ArchiveBox-Plugin-Specification.md).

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
- `production-archivebox`: Docker Compose deployments for single servers and clusters, shared ArchiveBox Hub services and a Kubernetes example.
- `browser-session-autohealer`: Browser Session Autohealer (alpha) monitors and restores browser sessions.
- `docs`: one documentation/wiki checkout, with `origin` (ArchiveBox/docs) and `wiki` (ArchiveBox/ArchiveBox.wiki) remotes. Local branch: `main`; both remote publication branches: `master`. Fetch/merge both before editing; plain `git push` is configured to publish to both. Verify equal remote SHAs after every push. See README synchronization setup.
- Root `evals`, `bin`, and `skills`: maintained workspace tooling; `old`: historical notes and experiments.

See the README project table for canonical checkout locations and setup.

## App and cross-repo verification

- Android uses Gradle/JDK/Android SDK; Electron uses npm and its package lock; Apple uses Swift/Xcode plus the Safari preparation script; the browser extension uses pnpm/WXT. Use each repository's own documented scripts.
- Test UI work with real local servers, browsers, emulators, or devices. Verify saved artifacts and state changes, not just build success.
- For persona changes across clients, the server API and the Chrome plugin, verify cookie attributes, explicit clearing versus omitted fields, browser session reuse and preservation of unrelated cookies.
- Root setup installs `abxbus`, `abxpkg`, `abx-plugins`, `abx-dl`, and `archivebox` as editable packages. It does not provision mobile SDKs or app toolchains.
- For performance work, measure real workloads under production conditions. Distinguish server processing time from end-to-end latency. Local timings alone cannot establish production performance.
- Size concurrency using CPU affinity, fractional CPU quotas, cgroup memory limits and current headroom.
- Keep patch and release candidate counters below 1000 through the shared release coordinator. Use `.github/release-graph.toml` and `.github/workflows/cascade-release.yml` for dependency updates. Do not manually dispatch downstream releases or treat a local build as a published release.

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
