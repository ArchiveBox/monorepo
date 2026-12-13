from datetime import UTC, datetime

from collect import (
    aggregate_run,
    duration_ms,
    likely_test_job,
    merge_history,
    parse_test_log,
    reconcile_run,
    summarize_jobs,
)
from measure_import import measure


def test_parse_pytest_counts_duration_and_slowest() -> None:
    result = parse_test_log(
        """
        2026-08-28T00:00:00Z 2.41s call tests/test_cli.py::test_add
        2026-08-28T00:00:01Z 0.10s call tests/test_cli.py::test_help
        ================= 12 passed, 2 skipped, 1 xfailed in 4.25s =================
        ABX_EVALS {"ttfi_ms": 18.75}
        """
    )

    assert result["total"] == 15
    assert result["passed"] == 12
    assert result["skipped"] == 2
    assert result["suite_duration_ms"] == 4250
    assert result["slowest"] == {
        "name": "tests/test_cli.py::test_add",
        "duration_ms": 2410,
    }
    assert result["ttfi_ms"] == 18.75


def test_parse_rust_and_go_without_double_counting_go_lines() -> None:
    result = parse_test_log(
        """
        test result: ok. 8 passed; 1 failed; 0 ignored; finished in 0.42s
        --- PASS: TestPublish (0.01s)
        --- PASS: TestPublish (0.01s)
        --- FAIL: TestTimeout (0.02s)
        """
    )

    assert result["total"] == 11
    assert result["passed"] == 9
    assert result["failed"] == 2


def test_parse_pytest_ignores_progress_line_numbers_and_allows_spaces() -> None:
    result = parse_test_log(
        """
        README.md::line 60 PASSED
        README.md::line 196 PASSED
        34.72s call     README.md::line 6
        14.13s call     README.md::line 196
        ================= 20 passed, 1 deselected in 109.50s =================
        """
    )

    assert result["total"] == 20
    assert result["suite_duration_ms"] == 109500
    assert result["slowest"] == {
        "name": "README.md::line 6",
        "duration_ms": 34720,
    }


def test_test_job_filter_excludes_discovery_and_build_jobs() -> None:
    assert likely_test_job("Discovered test matrix / main/test_cli_add")
    assert likely_test_job("python / tests_api")
    assert not likely_test_job("Discover every test")
    assert not likely_test_job("Docker build and test / build linux/amd64")


def test_duration_ms_accepts_github_timestamps() -> None:
    assert duration_ms("2026-08-28T00:00:00Z", "2026-08-28T00:01:01.250Z") == 61250


def test_measure_import_reports_real_module_version() -> None:
    result = measure("json")

    assert result["package"] == "json"
    assert result["version"] == "2.0.9"
    assert isinstance(result["ttfi_ms"], float)


def test_reconcile_run_refreshes_a_new_attempt_of_completed_run() -> None:
    # GitHub kept the run ID when abxbus CI attempt 1 failed and attempt 2 passed.
    project = {"slug": "abxbus", "workflow": "ci.yml"}
    first = {
        "id": 48365242651,
        "run_attempt": 1,
        "status": "completed",
        "conclusion": "failure",
        "updated_at": "2026-12-09T17:54:27Z",
    }
    cached = reconcile_run(project, first, None)
    cached["job_metrics"] = summarize_jobs(
        [{"id": 148522718651, "conclusion": "failure"}]
    )
    assert reconcile_run(project, first, cached) is cached

    second = {
        **first,
        "run_attempt": 2,
        "conclusion": "success",
        "updated_at": "2026-12-09T18:02:43Z",
    }
    refreshed = reconcile_run(project, second, cached)
    assert refreshed["id"] == cached["id"]
    assert refreshed["attempt"] == 2
    assert refreshed["conclusion"] == "success"
    assert refreshed["completed_at"] == second["updated_at"]
    assert refreshed["jobs"] == []
    assert "job_metrics" not in refreshed

    legacy = {key: value for key, value in cached.items() if key != "attempt"}
    assert reconcile_run(project, second, legacy) == refreshed
    without_attempt = {
        key: value for key, value in second.items() if key != "run_attempt"
    }
    assert reconcile_run(project, without_attempt, legacy)["conclusion"] == "success"


def test_merge_history_keeps_old_summaries_but_compacts_jobs() -> None:
    fresh = [
        {
            "id": 2,
            "project": "abxbus",
            "started_at": "2026-08-28T00:00:00Z",
            "jobs": [{"id": 20}],
        }
    ]
    previous = [
        {
            "id": 1,
            "project": "abxbus",
            "started_at": "2026-08-27T00:00:00Z",
            "jobs": [{"id": 10}],
            "tests": {"total": 5},
        }
    ]

    merged = merge_history(
        fresh, previous, datetime(2026, 8, 1, tzinfo=UTC), detailed_per_project=1
    )

    assert [run["id"] for run in merged] == [2, 1]
    assert merged[0]["jobs"] == [{"id": 20}]
    assert merged[1]["jobs"] == []
    assert merged[1]["tests"]["total"] == 5


def test_summarize_jobs_preserves_top_regression_signals() -> None:
    summary = summarize_jobs(
        [
            {
                "id": 1,
                "name": "fast",
                "duration_ms": 1000,
                "conclusion": "success",
                "url": "https://github.com/ArchiveBox/abxbus/actions/runs/1/job/1",
            },
            {
                "id": 2,
                "name": "slow",
                "duration_ms": 9000,
                "conclusion": "success",
                "url": "https://github.com/ArchiveBox/abxbus/actions/runs/1/job/2",
            },
        ]
    )

    assert summary["count"] == 2
    assert summary["total_runner_ms"] == 10000
    assert summary["slowest"]["name"] == "slow"
    assert [job["name"] for job in summary["top"]] == ["slow", "fast"]


def test_aggregate_run_excludes_metrics_from_an_old_parser() -> None:
    run = {
        "duration_ms": 10000,
        "jobs": [
            {
                "name": "pytest stale",
                "tests": {"total": 60, "slowest": None},
                "log_parser_version": 1,
                "steps": [],
            },
            {
                "name": "pytest current",
                "tests": {"total": 20, "slowest": None},
                "log_parser_version": 2,
                "steps": [],
            },
        ],
    }

    aggregate_run(run)

    assert run["tests"]["total"] == 20
    assert run["tests"]["jobs_reported"] == 1


def test_summarize_jobs_preserves_skipped_required_ci() -> None:
    # GitHub reported success for CI 49079032122, but its required job never ran.
    summary = summarize_jobs(
        [
            {
                "id": 150969726511,
                "name": "All required CI lanes",
                "duration_ms": 0,
                "status": "completed",
                "conclusion": "skipped",
            }
        ]
    )
    assert summary["required_ci_conclusion"] == "skipped"
