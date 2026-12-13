"""Phase 2 Lab v2: snapshots, pairing, prompt, fix trail, and coverage."""
from __future__ import annotations

import copy
import hashlib
import io

import pytest
from openpyxl import load_workbook

from services import phase2_lab as lab


@pytest.fixture
def lab_store(tmp_path, monkeypatch):
    path = tmp_path / "phase2_lab.json"
    monkeypatch.setattr(lab, "STORE_FILE", path)
    return path


def _run(case_id: str) -> dict:
    return lab.run_case(case_id)["run"]


def _expectation_rows(run: dict, mutate=None) -> list[dict]:
    rows = []
    for bar in run["case_snapshot"]["bars"]:
        rows.append({
            "time": bar["time"],
            "ce": bar["expected_ce"],
            "pe": bar["expected_pe"],
            "signal_ce": "trigger" in bar["expected_ce"].split(","),
            "signal_pe": "trigger" in bar["expected_pe"].split(","),
        })
    if mutate:
        mutate(rows)
    return rows


def _save_default_expectations(run: dict) -> dict:
    return lab.save_expectations({
        "case_id": run["case_id"],
        "revision": run["case_revision"],
        "run_id": run["id"],
        "expectations": _expectation_rows(run),
    })


def _wrong_review(run: dict) -> dict:
    return lab.review_run(run["id"], {
        "verdict": "change_requested",
        "observed": "The engine stayed armed at the reviewed candle.",
        "desired": "Emit one CE trigger and one CE call at that candle.",
        "reason": "My rule treats the wick break as the entry.",
        "comment_intent": "Reviewed with ce clean: the wick break is the entry.",
    })["review"]


def test_schema_v1_is_migrated_and_old_runs_are_marked_snippet_only(lab_store):
    run = _run("ce_clean")
    data = lab._load()
    data["version"] = 1
    for key in ("source_snapshots", "fix_records", "reviewed_expectations", "coverage_reviews"):
        data.pop(key, None)
    for item in data["runs"]:
        item.pop("source", None)
    lab._write(data)

    migrated = lab._load()
    assert migrated["version"] == 2
    assert migrated["source_snapshots"] == {}
    assert migrated["fix_records"] == []
    assert all(item["source"]["status"] == "missing" for item in migrated["runs"])
    case = next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean")
    assert case["last_run"]["id"] == run["id"]
    assert case["history"][0]["source_status"] == "missing"
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    check = next(row for row in list(book["Code Checks"].values)[1:] if row[0] == "ce_clean")
    assert check[10] == "snippet only (source snapshot unavailable)"


def test_run_captures_content_addressed_source_snapshots_and_hashes(lab_store):
    run = _run("pe_clean")
    assert run["source"]["status"] == "captured"
    hashes = {item["file"]: item["sha256"] for item in run["source"]["files"]}
    assert set(hashes) == set(lab.ALLOWLIST)
    for name, sha in hashes.items():
        assert sha == hashlib.sha256((lab.BASE_DIR / name).read_bytes()).hexdigest()
        snapshot = lab.source_snapshot(sha)["snapshot"]
        assert snapshot["content"] == (lab.BASE_DIR / name).read_bytes().decode("utf-8")
        assert snapshot["lines"] == snapshot["content"].splitlines()
    assert run["code_fingerprint"] == run["code_checks_fingerprint"] == lab._fingerprint()
    assert lab.source_view()["other_sources"][0]["file"] == "services/nifty_notifier.py"
    with pytest.raises(lab.LabError, match="SHA-256"):
        lab.source_snapshot("not-a-hash")


def test_loaded_engine_mismatch_blocks_a_new_run_and_reports_restart(lab_store, monkeypatch):
    loaded = list(lab._LOADED_FILES)
    bad = (loaded[0][0], "0" * 64)
    monkeypatch.setattr(lab, "_LOADED_FILES", (bad, *loaded[1:]))
    status = lab.engine_status()
    assert status["restart_required"] is True
    assert status["match"] is False
    assert status["changed_files"]
    with pytest.raises(lab.RestartRequired, match="Restart required"):
        lab.run_case("ce_clean")


def test_run_pair_comparison_reports_identical_and_changed_outcomes(lab_store):
    baseline = _run("ce_clean")
    current = _run("ce_clean")
    same = lab.compare_runs(baseline["id"], current["id"])
    assert same["pair"]["compatible"] is True
    assert same["summary"]["outcome_changed"] is False
    assert same["summary"]["changed_candles"] == 0
    assert same["diff"]["snippet_only"] is False
    assert all(all("unchanged" in item or item == "no change" for item in candle["differences"]) for candle in same["candles"])

    data = lab._load()
    changed = copy.deepcopy(current)
    changed["id"] = "changed000000001"
    changed["baseline_note"] = "synthetic behavior change"
    changed["steps"][3]["events"]["ce"] = []
    changed["signals"] = [item for item in changed["signals"] if not (item["side"] == "CE" and item["signal_idx"] == 3)]
    changed["actual_summary"] = "No call"
    data["runs"].append(changed)
    lab._write(data)

    result = lab.compare_runs(baseline["id"], changed["id"])
    assert result["summary"]["outcome_changed"] is True
    assert any(item["side"] == "CE" and item["kind"] == "trigger" for item in result["summary"]["removed"])
    assert any("CE trigger removed" in candle["differences"] for candle in result["candles"])
    assert result["candles"][3]["current"]["signal_ce"] is False


def test_source_diff_has_old_and_new_line_numbers_and_case_checks(lab_store):
    baseline = _run("ce_clean")
    current = _run("ce_clean")
    data = lab._load()
    current = copy.deepcopy(current)
    current["id"] = "shifted00000001"
    original = (lab.BASE_DIR / "nifty_three_phase.py").read_text(encoding="utf-8")
    shifted = "# synthetic one-line shift for the Lab diff test\n" + original
    sha = hashlib.sha256(shifted.encode("utf-8")).hexdigest()
    data["source_snapshots"][sha] = {
        "file": "nifty_three_phase.py", "sha256": sha, "bytes": len(shifted.encode("utf-8")),
        "lines": len(shifted.splitlines()), "encoding": "utf-8", "eol": "lf",
        "content": shifted, "files": ["nifty_three_phase.py"], "captured_at": "2026-12-08T18:00:00+05:30",
    }
    for item in current["source"]["files"]:
        if item["file"] == "nifty_three_phase.py":
            item["sha256"] = sha
            item["lines"] = len(shifted.splitlines())
    current["source"]["fingerprint"] = "shifted01"
    current["code_checks"] = [{**item, "line": item["line"] + 1} for item in current["code_checks"]]
    current["code_checks_fingerprint"] = "shifted01"
    current["code_fingerprint"] = "shifted01"
    data["runs"].append(current)
    lab._write(data)

    result = lab.compare_runs(baseline["id"], current["id"])
    strategy = next(item for item in result["diff"]["files"] if item["file"] == "nifty_three_phase.py")
    assert strategy["status"] == "changed"
    assert strategy["old_sha256"] != strategy["new_sha256"]
    assert strategy["hunks"]
    hunk = strategy["hunks"][0]
    assert hunk["old_start"] == 1
    assert hunk["new_start"] == 1
    assert any(line["type"] == "add" and line["new"] == 1 for line in hunk["lines"])
    assert strategy["current_checks"]
    assert all(item["line"] >= 2 for item in strategy["current_checks"])
    assert result["diff"]["available"] is True


def test_comparison_refuses_a_different_fixture(lab_store):
    baseline = _run("ce_clean")
    case = copy.deepcopy(next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean"))
    case["bars"][3]["close"] = 106.0
    case["bars"][3]["high"] = 106.5
    saved = lab.save_case(case)["case"]
    current = lab.run_case(saved["id"])["run"]
    with pytest.raises(lab.LabError, match="same case revision and fixture"):
        lab.compare_runs(baseline["id"], current["id"])


def test_pair_ignores_an_expectation_only_case_edit(lab_store):
    """A corrected starter suggestion is evidence, not a fixture change."""
    baseline = _run("ce_wick")
    data = lab._load()
    data["runs"][0]["case_snapshot"]["bars"][3]["expected_ce"] = "wick"
    lab._write(data)
    current = _run("ce_wick")
    pair = lab.compare_runs(baseline["id"], current["id"])
    assert pair["pair"]["compatible"] is True
    assert pair["summary"]["changed_candles"] == 0


def test_prompt_renders_saved_review_fixture_and_both_source_contexts(lab_store):
    run = _run("ce_clean")
    with pytest.raises(lab.LabError, match="Save a verdict"):
        lab.build_prompt(run["id"])
    review = _wrong_review(run)
    prompt = lab.build_prompt(run["id"])["prompt"]
    assert "{{" not in prompt
    assert "test case #1 (ID ce_clean, revision 1)" in prompt
    assert "# TestCase#1 (ce_clean): <my reason for this condition>" in prompt
    assert "Review verdict: change_requested" in prompt
    assert "The engine stayed armed" in prompt
    assert "Emit one CE trigger" in prompt
    assert "Reviewed with ce clean: the wick break is the entry." in prompt
    assert '"case": "ce_clean"' not in prompt  # case is nested inside the fixture object
    assert "Exact reproducible case fixture" in prompt
    assert "nifty_three_phase.py:" in prompt
    assert review["id"]
    assert run["id"] in prompt
    assert "starter suggestion only" in prompt

    expectation = _save_default_expectations(run)
    reviewed = lab.build_prompt(run["id"])["prompt"]
    assert '"expected_signal_source": "reviewed"' in reviewed
    assert "Reviewed expected event timeline" in reviewed
    assert expectation["expectation"]["fixture_hash"]


def test_prompt_uses_display_number_and_stable_id_for_a_custom_case(lab_store):
    custom = copy.deepcopy(lab.STARTER_BY_ID["ce_clean"])
    custom.pop("id")
    custom["title"] = "Custom CE condition"
    case = lab.save_case(custom)["case"]
    run = lab.run_case(case["id"])["run"]
    lab.review_run(run["id"], {"verdict": "correct", "view": "The crossing correctly starts this setup."})

    prompt = lab.build_prompt(run["id"])["prompt"]
    label = f"TestCase#{case['case_number']} ({case['id']})"
    assert f"test case #{case['case_number']} (ID {case['id']}, revision 1)" in prompt
    assert f"# {label}: <my reason for this condition>" in prompt
    assert "The crossing correctly starts this setup." in prompt


@pytest.mark.parametrize("case_id, verdict", [
    ("ce_clean", "change_requested"),
    ("pe_clean", "correct"),
    ("ce_wick", "needs_evidence"),
])
def test_single_reasoning_input_appears_once_in_prompt(lab_store, case_id, verdict):
    run = _run(case_id)
    note = f"My {verdict} reasoning at the selected candle."
    review = lab.review_run(run["id"], {"verdict": verdict, "view": note})["review"]
    assert review["legacy"] is True
    assert lab.get_run(run["id"])["review"]["view"] == note
    prompt = lab.build_prompt(run["id"])["prompt"]
    assert prompt.count(note) == 1
    assert "My review and" in prompt


def test_correct_and_evidence_prompts_branch(lab_store):
    run = _run("ce_wick")
    lab.review_run(run["id"], {"verdict": "correct", "observed": "Wick only.", "reason": "Bar-close rule."})
    prompt = lab.build_prompt(run["id"])["prompt"]
    assert "Review verdict: correct" in prompt
    assert "not applicable" in prompt
    assert "preserve the condition and behavior" in prompt

    evidence_run = _run("pe_clean")
    lab.review_run(evidence_run["id"], {"verdict": "needs_evidence", "observed": "Need more sessions.", "reason": "Compare a live replay."})
    evidence = lab.build_prompt(evidence_run["id"])["prompt"]
    assert "Review verdict: needs_evidence" in evidence
    assert "Gather evidence" in evidence
    assert "Do not change the strategy" in evidence
    assert "smallest strategy change" not in evidence


def test_reviewed_expectations_are_separate_and_gate_correct_approval(lab_store):
    run = _run("ce_clean")
    _save_default_expectations(run)
    lab.review_run(run["id"], {"verdict": "correct", "observed": "Matches.", "reason": "The reviewed timeline is right."})

    rows = _expectation_rows(run)
    rows[-1]["ce"] = ""
    rows[-1]["signal_ce"] = False
    saved = lab.save_expectations({"case_id": "ce_clean", "revision": 1, "expectations": rows})["expectation"]
    assert saved["expectations"][-1]["ce"] == ""
    with pytest.raises(lab.LabError, match="saved reviewed expectations"):
        lab.review_run(run["id"], {"verdict": "correct", "observed": "Matches.", "reason": "Still right."})

    with pytest.raises(lab.LabError, match="candle time"):
        lab.save_expectations({"case_id": "ce_clean", "revision": 1, "expectations": [{**item, "time": "2026-01-01 09:15"} for item in rows]})
    with pytest.raises(lab.LabError, match="true or false"):
        lab.save_expectations({"case_id": "ce_clean", "revision": 1, "expectations": [{**item, "signal_ce": "yes"} for item in rows]})


def test_fix_status_requires_pair_expectation_final_action_and_marks_stale(lab_store, monkeypatch):
    baseline = _run("ce_clean")
    _wrong_review(baseline)
    _save_default_expectations(baseline)

    result = lab.set_fix_status({"case_id": "ce_clean", "status": "prompt_ready", "note": "Prompt copied."})
    assert result["fix"]["status"] == "prompt_ready"
    assert result["fix"]["allowed"] == list(lab.FIX_STATUSES["change_requested"])

    with pytest.raises(lab.LabError, match="comparison run"):
        lab.set_fix_status({"case_id": "ce_clean", "status": "change_detected"})

    current = _run("ce_clean")
    lab.set_fix_status({
        "case_id": "ce_clean", "status": "change_detected",
        "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
    })
    lab.set_fix_status({
        "case_id": "ce_clean", "status": "retest_passed",
        "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
    })
    with pytest.raises(lab.LabError, match="final review"):
        lab.set_fix_status({
            "case_id": "ce_clean", "status": "verified_fixed",
            "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
            "reviewed_hunks": [{"file": "nifty_three_phase.py", "old_start": 1, "old_end": 2, "new_start": 1, "new_end": 2}],
        })
    with pytest.raises(lab.LabError, match="reviewed line or hunk"):
        lab.set_fix_status({
            "case_id": "ce_clean", "status": "verified_fixed", "final_review": True,
            "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
        })
    verified = lab.set_fix_status({
        "case_id": "ce_clean", "status": "verified_fixed", "final_review": True,
        "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
        "reviewed_hunks": [{"file": "nifty_three_phase.py", "old_start": 1, "old_end": 2, "new_start": 1, "new_end": 2, "id": "h1"}],
        "reviewed_lines": [{"file": "nifty_three_phase.py", "line": 1}],
        "reviewer_note": "Read the changed condition and reran the case.",
        "regressions": "No behavior outside this fixture changed in the Lab run.",
    })["fix"]
    assert verified["status"] == "verified_fixed"
    assert verified["stale"] is False
    assert verified["record"]["verification"]["baseline_run_id"] == baseline["id"]
    assert verified["record"]["verification"]["source_hashes"]["nifty_three_phase.py"]
    assert "No behavior outside" in verified["record"]["verification"]["regressions"]

    monkeypatch.setattr(lab, "_disk_hashes", lambda: {"nifty_three_phase.py": "0" * 64, "services/nifty_notifier.py": "0" * 64})
    case = next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean")
    assert case["fix"]["stale"] is True
    assert "source changed" in case["fix"]["stale_reason"]


def test_case_revision_removes_current_verification_and_rejects_wrong_statuses(lab_store):
    baseline = _run("ce_clean")
    _wrong_review(baseline)
    _save_default_expectations(baseline)
    current = _run("ce_clean")
    lab.set_fix_status({
        "case_id": "ce_clean", "status": "verified_fixed", "final_review": True,
        "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
        "reviewed_hunks": [{"file": "nifty_three_phase.py", "old_start": 1, "old_end": 1, "new_start": 1, "new_end": 1}],
    })
    case = copy.deepcopy(next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean"))
    case["title"] = "CE clean revision two"
    saved = lab.save_case(case)["case"]
    assert saved["fix"]["status"] == "not_started"
    data = lab._load()
    assert any(record["status"] == "verified_fixed" for record in data["fix_records"])

    with pytest.raises(lab.LabError, match="Save your verdict"):
        lab.set_fix_status({"case_id": "ce_clean", "status": "documentation_verified", "final_review": True})

    correct_run = _run("ce_wick")
    lab.review_run(correct_run["id"], {"verdict": "correct", "observed": "Wick only.", "reason": "Bar close."})
    with pytest.raises(lab.LabError, match="must be one of"):
        lab.set_fix_status({"case_id": "ce_wick", "status": "retest_passed"})
    with pytest.raises(lab.LabError, match="must be one of"):
        lab.set_fix_status({"case_id": "ce_wick", "status": "verified_fixed", "final_review": True})
    with pytest.raises(lab.LabError, match="comparison run"):
        lab.set_fix_status({"case_id": "ce_wick", "status": "documentation_verified", "final_review": True})

    evidence_run = _run("pe_clean")
    lab.review_run(evidence_run["id"], {"verdict": "needs_evidence", "observed": "Need data.", "reason": "More sessions."})
    with pytest.raises(lab.LabError, match="cannot have a fix status"):
        lab.set_fix_status({"case_id": "pe_clean", "status": "not_started"})
    evidence_case = next(item for item in lab.catalog()["cases"] if item["id"] == "pe_clean")
    assert evidence_case["fix"]["allowed"] == []
    assert "no fix status" in evidence_case["fix"]["status_label"]


def test_source_view_falls_back_when_anchors_disappear(lab_store, monkeypatch):
    def broken():
        raise KeyError("_find_break_up")

    monkeypatch.setattr(lab, "_source_view_impl", broken)
    view = lab.source_view()
    assert view["mapping_error"]
    assert view["lines"] and view["anchors"] == {}
    assert lab.catalog()["cases"]


def test_source_view_survives_a_syntax_error(lab_store, tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "BASE_DIR", tmp_path)
    (tmp_path / "services").mkdir()
    (tmp_path / "nifty_three_phase.py").write_text("def broken(:\n", encoding="utf-8")
    (tmp_path / "services" / "nifty_notifier.py").write_text("# notifier\n", encoding="utf-8")
    view = lab.source_view()
    assert view["parse_error"]
    assert view["ranges"] == {} and view["anchors"] == {}
    catalog = lab.catalog()
    assert catalog["cases"]
    assert all(not case["code_checks"] for case in catalog["cases"])


def test_documentation_verification_accepts_identical_behavior(lab_store):
    baseline = _run("ce_wick")
    lab.review_run(baseline["id"], {"verdict": "correct", "observed": "Wick only.", "reason": "Bar close."})
    current = _run("ce_wick")
    result = lab.set_fix_status({
        "case_id": "ce_wick", "status": "documentation_verified", "final_review": True,
        "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
        "reviewer_note": "Comment added without behavior change.",
    })
    assert result["fix"]["status"] == "documentation_verified"
    assert result["fix"]["record"]["verification"]["source_hashes"]


def test_retention_keeps_verified_pair_runs_and_referenced_snapshots(lab_store, monkeypatch):
    baseline = _run("ce_clean")
    _wrong_review(baseline)
    _save_default_expectations(baseline)
    current = _run("ce_clean")
    lab.set_fix_status({
        "case_id": "ce_clean", "status": "verified_fixed", "final_review": True,
        "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
        "reviewed_hunks": [{"file": "nifty_three_phase.py", "old_start": 1, "old_end": 1, "new_start": 1, "new_end": 1}],
    })
    data = lab._load()
    monkeypatch.setattr(lab, "MAX_RUNS", 1)
    data["runs"] = [baseline, current] + [
        {**copy.deepcopy(current), "id": f"filler{index:010d}"} for index in range(5)
    ]
    lab._trim_runs(data)
    ids = {item["id"] for item in data["runs"]}
    assert baseline["id"] in ids and current["id"] in ids
    assert data["runs"][-1]["id"].startswith("filler")

    referenced = {item["sha256"] for run in data["runs"] for item in lab._run_files(run)}
    monkeypatch.setattr(lab, "MAX_SNAPSHOTS", 1)
    lab._prune_snapshots(data)
    assert referenced.issubset(set(data["source_snapshots"]))


def test_coverage_tracks_manual_review_and_stale_hash(lab_store):
    coverage = lab.coverage_view()
    assert coverage["total_lines"] > 500
    assert coverage["reviewed_lines"] == 0
    assert coverage["complete"] is False
    assert coverage["branch_coverage"]["measured"] is False
    first = [item["line"] for item in coverage["lines"][:3]]
    result = lab.review_coverage({"file": "nifty_three_phase.py", "lines": first, "note": "manual read"})
    assert result["coverage"]["reviewed_lines"] >= 3
    assert all(line["status"] == "reviewed" for line in result["coverage"]["lines"] if line["line"] in first)
    data = lab._load()
    unreviewed_line = next(item["line"] for item in result["coverage"]["lines"] if item["status"] == "not_reviewed")
    data["coverage_reviews"].append({
        "id": "oldcoverage", "file": "nifty_three_phase.py", "sha256": "0" * 64,
        "lines": [unreviewed_line], "texts": {}, "note": "", "actor": "reviewer",
        "at": "2026-01-01T00:00:00+05:30",
    })
    lab._write(data)
    stale = lab.coverage_view()
    assert stale["stale_lines"] >= 1
    assert stale["unresolved"]
    with pytest.raises(lab.LabError, match="allowlisted"):
        lab.coverage_view("app.py")
    with pytest.raises(lab.LabError, match="at least one line"):
        lab.review_coverage({"file": "nifty_three_phase.py", "lines": []})


def test_export_includes_fix_trail_source_hashes_and_expectations(lab_store):
    baseline = _run("ce_clean")
    _wrong_review(baseline)
    _save_default_expectations(baseline)
    current = _run("ce_clean")
    lab.set_fix_status({
        "case_id": "ce_clean", "status": "verified_fixed", "final_review": True,
        "baseline_run_id": baseline["id"], "comparison_run_id": current["id"],
        "reviewed_hunks": [{"file": "nifty_three_phase.py", "old_start": 1, "old_end": 1, "new_start": 1, "new_end": 1}],
        "reviewed_lines": [{"file": "nifty_three_phase.py", "line": 2}],
        "reviewer_note": "Inspected and reran.",
    })
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    fixes = list(book["Fix History"].values)
    assert fixes[0][:5] == ("Fix ID", "Case ID", "Revision", "Status", "Verdict")
    row = next(item for item in fixes[1:] if item[1] == "ce_clean" and item[3] == "verified_fixed")
    assert row[7] == baseline["id"] and row[8] == current["id"]
    assert "nifty_three_phase.py=" in row[13]
    expectations = list(book["Reviewed Expectations"].values)
    assert len(expectations) > 1
    assert expectations[1][1] == 1
    log = next(item for item in list(book["Case Log"].values)[1:] if item[0] == "ce_clean")
    assert log[22] == "Verified fixed"
    assert "hunk" in log[28]


def test_new_routes_expose_pair_prompt_snapshot_status_and_error_codes(client, lab_store):
    assert client.get("/api/phase2-lab/engine").get_json()["match"] is True
    run = client.post("/api/phase2-lab/run", json={"case_id": "ce_clean"}).get_json()["run"]
    assert run["source"]["status"] == "captured"
    sha = run["source"]["files"][0]["sha256"]
    assert client.get(f"/api/phase2-lab/source-snapshots/{sha}").status_code == 200
    assert client.get("/api/phase2-lab/runs/not-a-run/prompt").status_code == 400
    review = client.post("/api/phase2-lab/reviews", json={
        "run_id": run["id"], "verdict": "change_requested",
        "observed": "Observed.", "desired": "Desired.", "reason": "Reason.", "comment_intent": "Comment.",
    })
    assert review.status_code == 200
    assert client.get(f"/api/phase2-lab/runs/{run['id']}/prompt").status_code == 200
    assert client.get("/api/phase2-lab/coverage").status_code == 200
    assert client.post("/api/phase2-lab/coverage/review", json={"file": "app.py", "lines": [1]}).status_code == 400
    current = client.post("/api/phase2-lab/run", json={"case_id": "ce_clean"}).get_json()["run"]
    assert client.get(f"/api/phase2-lab/runs/{run['id']}/compare/{current['id']}").status_code == 200
    assert client.get(f"/api/phase2-lab/runs/{run['id']}/compare/{run['id']}").status_code == 400
    assert client.post("/api/phase2-lab/expectations", json={"case_id": "missing", "expectations": []}).status_code == 400


def test_restart_required_route_returns_409(client, lab_store, monkeypatch):
    loaded = list(lab._LOADED_FILES)
    monkeypatch.setattr(lab, "_LOADED_FILES", ((loaded[0][0], "0" * 64), *loaded[1:]))
    response = client.post("/api/phase2-lab/run", json={"case_id": "ce_clean"})
    assert response.status_code == 409
    assert "Restart required" in response.get_json()["error"]
