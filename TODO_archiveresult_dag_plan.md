# ArchiveResult, File, Process and breadth-first crawling

Use one File per stored snapshot path. Two hooks can report the same path. They should see the same final byte count and MIME type, and either result should still be useful after deleting the other. A Process records an actual invocation. One invocation can report multiple ArchiveResults. Later processing can read files from a sealed Snapshot without changing its capture time.

## 1. Verify existing data and fix registration

- Reproduce shared Chrome output growing after an early report, blank legacy MIME types and the ambiguous OpenTimestamps .ots extension. Compare each reported path to final local bytes or a verified remote listing. Preserve explicit types and exclude partial uploads, directories and missing files.
- Use the existing seal, storage backfill, upload and rescan paths. Keep filesystem and bucket I/O out of database transactions. Run backfill twice with different batch sizes. Check IDs, sizes, types, unique byte totals, database integrity and unchanged archived bytes.
- Measure admin, public and grid queries on the same pages before and after. Record query count, transferred metadata, median and p95. Check paths, counts, selected thumbnails and sizes as well as latency.

## 2. Make File authoritative for every collection

- Register local outputs as well as remote outputs. Reuse the storage inventory, snapshot-relative path resolver, batch insertion, snapshot claim and upload checkpoint. A local File alone cannot prove that a remote copy was published.
- Record one verified size and MIME per path. Capture file metadata once from the hook report. At seal, reconcile shared or late-written files once. Avoid scanning each plugin directory again for each result. Keep snapshot and result size summaries cheap to read. Count a shared path once per snapshot.
- Move previous stable archives to File in bounded, restartable batches. Preserve existing File IDs, original archives, unknown metadata, cross-plugin paths and partial upload state. Use index.jsonl and the API as import/export boundaries. Verify round trips before removing the ArchiveResult.output_files database column and the duplicate code that maintains it. Do not introduce a second permanent manifest.
- Check SQLite and PostgreSQL, a previous stable collection, new local captures, remote upload, cold reads, restore and a second pass. Existing dev-only layouts need no separate compatibility layer.

## 3. Link files, results and processes

- Retain File.snapshot and use the existing ArchiveResult relationship for ownership. Preserve additional result references to the same File without duplicating its metadata. Keep a direct nullable File.process for producer queries. Prefer the emitting Process, then the producing plugin directory and its matching result. Leave it empty when there is no plausible process. A consumer reading a file must not replace its producer.
- A Process can produce several results. Use the existing process identity and result UUIDs. Preserve completed results on later runs. Keep late exit corrections and duplicate delivery scoped to the same emission. Do not create Processes for filtering decisions or reuse a Process for a later invocation.
- Keep deletion and retention safe. Removing one result must preserve shared bytes, other references and replay. Use existing cleanup jobs for the final removal. Validate a restore and repeat import with stable IDs. Reuse existing foreign key indexes and replace the unique snapshot/plugin/hook constraint with its nonunique lookup index. Add further indexes only for measured query needs.

## 4. Read files efficiently and support multiple outputs

- Fetch only the required File columns for a page. Preserve batched lookups for icons, cards, progress, thumbnails, search, the API, replay, static files and exports. Avoid per-result queries, filesystem stats in list views and full JSON decoding for a single path.
- Use the newest usable output with earlier successful alternatives. Group cards by plugin and expose individual result IDs. Count progress by hook, refresh previews when new results arrive, and count shared bytes once. Keep replay revisions sensitive to changed files and sibling results.
- Carry explicit result UUIDs through stdout, persistence, index.jsonl, rescan and import. Store only the files reported by each emission. Preserve old ID-less records through the existing importer. Confirm retries, cleanup and cancellation keep previous good outputs.

## 5. Run independent hooks as soon as their inputs are ready

- Extend existing hook configuration, output groups and numbered phases. Express dependencies by phase or matching outputs such as a MIME type. Keep the existing default CRAWL_ALGORITHM and the current per-crawl queues, host limits, worker claims, cancellation and resource admission.
- Launch independent listeners concurrently. Wait for each real stdout readiness signal before navigation. Failed, disabled or cancelled producers must settle. Avoid artificial readiness and full-snapshot barriers where only a browser slot is needed.
- Dispatch incremental consumers once per new matching input. Let URL parsers discover children immediately, including from a later HTML or text producer. Reuse existing URL admission, deduplication, depth, limit and refill logic. Remove the extra early parser path when the same work runs through normal hooks.
- For `run: all`, close the input set at the declared numbered phase. Wait for all earlier eligible producers and their already scheduled work to finish or skip, then run once on the collected inputs. Disallow cycles within that dependency order. Later explicit indexing of a sealed snapshot is a new invocation. It must not reopen the old capture.
- Keep the final scheduling change under 500 lines of implementation by landing the persistence, consumer and readiness work first.

## 6. Verify and roll out

- Prefer a few longer pytest-httpserver flows with the full installed plugin set. Capture linked HTML, images, scripts, text and documents. Exercise live discovery, simultaneous listeners, delayed output, an indexer, cancellation, result deletion, replay, export, reimport and a second backfill. Check real Process rows and file bytes alongside the rendered pages.
- Compare time to navigation, first child queued, first preview, successful URLs/hour, plugin failures, memory and database work on the same workload. Inspect icon and card pages, grouped deletion and replay on desktop and mobile. Include slow and parallel crawls.
- Publish schema work for review in a separate PR. Run the repository CI and existing dependency release automation. Verify the running Cabbage revision, migrations, queue, hook success and saved files independently of CI. Preserve backups and keep the pre-upgrade database and archive together until restore has been checked.
