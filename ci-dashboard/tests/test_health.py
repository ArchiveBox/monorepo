import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from collect import PROJECTS

SITE = Path(__file__).resolve().parents[1] / "site"

# A real passing run from each workflow, plus the newer abxpkg NodeProvider failure.
RUNS = (
    ("abxpkg", "main", 48369537413, "failure"),
    ("archivebox", "dev", 48365252581, "success"),
    ("abxbus", "main", 48365242651, "success"),
    ("abx-dl", "main", 48367812068, "success"),
    ("abx-plugins", "main", 48363095461, "success"),
    ("abxpkg", "main", 48327681056, "success"),
)


def test_workflow_health_does_not_use_filtered_or_stale_runs(tmp_path: Path) -> None:
    # Keep the captured run ordering inside the browser's rolling date windows.
    now = datetime.now(UTC)
    snapshot = {
        "projects": [{"slug": project["slug"]} for project in PROJECTS],
        "collection": {},
        "generated_at": now.isoformat(),
        "source": "GitHub Actions",
    }
    snapshot["runs"] = [
        {
            "id": run_id,
            "project": project,
            "branch": branch,
            "status": "completed",
            "conclusion": conclusion,
            "started_at": (now - timedelta(minutes=index)).isoformat(),
            **(
                {"job_metrics": {"required_ci_conclusion": "success"}}
                if project == "archivebox"
                else {}
            ),
        }
        for index, (project, branch, run_id, conclusion) in enumerate(RUNS)
    ]
    for scenario, errors in (
        ("results", []),
        (
            "unavailable",
            [
                {"source": "github", "project": "abxbus"},
                {"source": "pypi", "project": "abx-dl"},
            ],
        ),
    ):
        target = tmp_path / scenario
        target.mkdir()
        for name in ("index.html", "styles.css", "app.js"):
            shutil.copyfile(SITE / name, target / name)
        snapshot["collection"]["errors"] = errors
        (target / "data.json").write_text(json.dumps(snapshot))

    target = tmp_path / "skipped-gate"
    target.mkdir()
    for name in ("index.html", "styles.css", "app.js"):
        shutil.copyfile(SITE / name, target / name)
    (target / "data.json").write_text(
        json.dumps(
            {
                **snapshot,
                "collection": {},
                "runs": [
                    {
                        "id": 49079032122,
                        "project": "archivebox",
                        "branch": "dev",
                        "status": "completed",
                        "conclusion": "success",
                        "job_metrics": {"required_ci_conclusion": "skipped"},
                        "started_at": (now + timedelta(seconds=30)).isoformat(),
                    },
                    *snapshot["runs"],
                ],
            }
        )
    )

    (tmp_path / "index.html").write_text(
        """<!doctype html><meta charset="utf-8"><output id="result">Not ready</output>
<script>
const show = (message) => document.querySelector("output").textContent = message;
function visit(scenario, check) {
  const frame = document.createElement("iframe");
  frame.src = "/" + scenario + "/";
  frame.onload = () => {
    const doc = frame.contentDocument;
    const value = doc.querySelector("#healthValue");
    const ready = () => value.textContent !== "—";
    const done = () => {
      if (!ready()) return;
      observer.disconnect();
      try { check(doc, value); } catch (error) { show(error.message); }
    };
    const observer = new MutationObserver(done);
    observer.observe(value, { childList: true });
    done();
  };
  document.body.append(frame);
}
function expect(condition, message) { if (!condition) throw new Error(message); }
visit("results", (doc, value) => {
  expect(value.textContent === "4 / 5", "Unfiltered: " + value.textContent);
  const status = doc.querySelector("#statusSelect");
  status.value = "success";
  status.dispatchEvent(new Event("change"));
  expect(!doc.querySelector('[data-run-id="48369537413"]'), "Failure still shown");
  expect(doc.querySelector('[data-run-id="48327681056"]'), "Passing run hidden");
  expect(value.textContent === "4 / 5", "Filtered: " + value.textContent);
  doc.querySelector('[data-project="abxpkg"]').click();
  expect(value.textContent === "4 / 5", "Project filtered: " + value.textContent);
  const search = doc.querySelector("#searchInput");
  search.value = "abx-dl";
  search.dispatchEvent(new Event("input"));
  expect(doc.querySelectorAll("#runsBody [data-run-id]").length === 1, "Search not applied");
  expect(value.textContent === "4 / 5", "Search filtered: " + value.textContent);
  visit("unavailable", (staleDoc, staleValue) => {
    expect(staleValue.textContent === "3 / 5", "Stale: " + staleValue.textContent);
    expect(staleDoc.querySelector("#healthNote").textContent.includes("1 unknown"),
           "GitHub status should be unknown; PyPI does not affect CI");
    visit("skipped-gate", (skippedDoc, skippedValue) => {
      expect(skippedValue.textContent === "3 / 5", "Skipped required CI counted as green: " + skippedValue.textContent);
      expect(skippedDoc.querySelector('[data-run-id="49079032122"] .status').textContent === "skipped",
             "Skipped required CI shown as a pass");
      show("PASS");
    });
  });
});
</script>"""
    )

    chrome = (
        shutil.which("google-chrome")
        or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    )
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=tmp_path)
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = subprocess.run(
                [
                    chrome,
                    "--headless",
                    "--disable-background-networking",
                    f"--user-data-dir={tmp_path / 'profile'}",
                    "--virtual-time-budget=10000",
                    "--dump-dom",
                    f"http://127.0.0.1:{server.server_port}/",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
        finally:
            server.shutdown()
            thread.join()
    output = result.stdout.split('<output id="result">', 1)[1].split("</output>", 1)[0]
    assert output == "PASS"
