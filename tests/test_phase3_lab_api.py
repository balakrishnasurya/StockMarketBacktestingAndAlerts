"""Phase 3 Lab HTTP surface: page shell, JSON endpoints and error envelopes."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from services import phase3_lab as lab

ROOT = Path(__file__).resolve().parent.parent


def _no_nan(payload):
    """The API must never emit NaN/Infinity (Flask would render invalid JSON)."""
    return json.dumps(payload, allow_nan=False)


def _assert_error(response, status: int):
    assert response.status_code == status, response.data
    body = response.get_json()
    assert body["ok"] is False
    assert body["error"]
    return body


def test_phase3_page_renders_with_its_assets(client):
    response = client.get("/?page=phase3_lab")
    assert response.status_code == 200
    html = response.data.decode("utf-8")
    assert 'id="page-phase3_lab"' in html
    assert 'href="#/phase3_lab"' in html
    assert "static/phase3_lab.js" in html
    assert "static/phase3_lab.css" in html
    assert "Phase 3 Lab" in html
    assert "Lab evidence only." in html
    # The page must be the active section on a direct load.
    assert 'class="page phase3-lab is-active"' in html.replace("\n", " ")


def test_catalog_endpoint_shape(client, isolated_state):
    response = client.get("/api/phase3-lab")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert [case["id"] for case in payload["cases"]] == [
        lab.CASE_REAL_ID,
        lab.CASE_SYNTH_ID,
        lab.CASE_NOT_REACHED_ID,
    ]
    assert payload["engine"]["restart_required"] is False
    assert payload["defaults"]["oi_strike_step"] == 50
    assert "expected_gates" not in payload
    _no_nan(payload)
    real = payload["cases"][0]
    assert real["recorded"]["gate"] == "PASS"
    assert real["recorded"]["ref_strike"] == pytest.approx(25800.0)
    assert real["anchors"]["entry_atm"] == pytest.approx(25850.0)


def test_case_detail_endpoint(client, isolated_state):
    detail = client.get(f"/api/phase3-lab/cases/{lab.CASE_REAL_ID}")
    assert detail.status_code == 200
    payload = detail.get_json()
    assert payload["ok"] is True
    assert payload["case"]["setup_id"] == "CUR-2026-12-11-CE-1230-06-25776"
    assert len(payload["case"]["bars"]) == 77
    assert len(payload["case"]["observations"]) == 3
    assert payload["summary"]["anchors"]["entry_atm"] == pytest.approx(25850.0)
    # The removed evidence inspector and expected-answer payloads are gone.
    for removed in ("evidence", "candidates", "expectation", "expected_gates"):
        assert removed not in payload, removed
    _no_nan(payload)
    _assert_error(client.get("/api/phase3-lab/cases/does-not-exist"), 400)


def test_removed_evidence_and_expectation_routes_are_not_served(client, isolated_state):
    evidence = client.get(f"/api/phase3-lab/cases/{lab.CASE_REAL_ID}/evidence")
    assert evidence.status_code == 404
    expectations = client.post(
        "/api/phase3-lab/expectations",
        json={"case_id": lab.CASE_REAL_ID, "expected_gate": "PASS"},
    )
    assert expectations.status_code == 404


def test_run_endpoints_and_comparison(client, isolated_state):
    baseline = client.post(
        "/api/phase3-lab/runs",
        json={"case_id": lab.CASE_REAL_ID, "anchor": "broken_level"},
    )
    assert baseline.status_code == 200
    first = baseline.get_json()
    assert first["run"]["status"] == "PASS"
    assert first["run"]["reference_strike"] == pytest.approx(25800.0)
    assert first["detail"]["recorded_comparison"]["matches_recorded"] is True
    _no_nan(first)

    entry = client.post(
        "/api/phase3-lab/runs",
        json={"case_id": lab.CASE_REAL_ID, "anchor": "entry_price", "view": "bar_close"},
    )
    assert entry.status_code == 200
    second = entry.get_json()
    assert second["run"]["status"] == "BLOCK"
    assert second["run"]["reference_strike"] is None
    assert "25850" in second["run"]["gate"]["reason"]

    run_detail = client.get(f"/api/phase3-lab/runs/{first['run']['id']}")
    assert run_detail.status_code == 200
    stored = run_detail.get_json()
    assert stored["case"]["id"] == lab.CASE_REAL_ID
    assert stored["review"] is None
    assert stored["detail"]["case_snapshot"]["revision"] == 1

    comparison = client.get(
        f"/api/phase3-lab/compare?baseline={first['run']['id']}&comparison={second['run']['id']}"
    )
    assert comparison.status_code == 200
    payload = comparison.get_json()
    assert payload["result"]["changed"] is True
    assert payload["anchor_changed"] is True
    _no_nan(payload)


def test_review_endpoint(client, isolated_state):
    run = client.post(
        "/api/phase3-lab/runs",
        json={"case_id": lab.CASE_REAL_ID},
    ).get_json()
    assert run["run"]["anchor"]["key"] == lab.ANCHOR_ENTRY

    review = client.post(
        "/api/phase3-lab/reviews",
        json={
            "run_id": run["run"]["id"],
            "verdict": "needs_evidence",
            "notes": "Capture the 25,850 row before deciding.",
        },
    )
    assert review.status_code == 200
    body = review.get_json()
    assert body["review"]["verdict"] == "needs_evidence"
    assert "expectation" not in body
    _no_nan(body)

    detail = client.get(f"/api/phase3-lab/cases/{lab.CASE_REAL_ID}").get_json()
    assert detail["review"]["verdict"] == "needs_evidence"
    assert "expectation" not in detail
    _no_nan(detail)


def test_not_reached_case_can_record_a_verdict_through_the_api(client, isolated_state):
    """The page auto-creates the no-trigger outcome run so its verdict card works."""
    detail = client.get(f"/api/phase3-lab/cases/{lab.CASE_NOT_REACHED_ID}").get_json()
    assert detail["case"]["phase3"]["reached"] is False
    assert detail["history"] == []
    assert detail["review"] is None

    run_response = client.post(
        "/api/phase3-lab/runs",
        json={
            "case_id": lab.CASE_NOT_REACHED_ID,
            "anchor": "broken_level",
            "view": "bar_close",
        },
    )
    assert run_response.status_code == 200
    run = run_response.get_json()
    assert run["run"]["status"] == "NOT_REACHED"
    assert run["detail"]["gate"] is None

    review_response = client.post(
        "/api/phase3-lab/reviews",
        json={
            "run_id": run["run"]["id"],
            "verdict": "correct",
            "notes": "Phase 2 never triggered, so Phase 3 was correctly skipped.",
        },
    )
    assert review_response.status_code == 200
    assert review_response.get_json()["review"]["verdict"] == "correct"

    saved = client.get(f"/api/phase3-lab/cases/{lab.CASE_NOT_REACHED_ID}").get_json()
    assert saved["summary"]["run_count"] == 1
    assert saved["review"]["verdict"] == "correct"
    prompt = client.get(f"/api/phase3-lab/runs/{run['run']['id']}/prompt")
    assert prompt.status_code == 200
    assert "Phase 3 not reached" in prompt.get_json()["prompt"]


def test_synthetic_case_edit_endpoint(client, isolated_state):
    edited = client.post(
        "/api/phase3-lab/cases",
        json={
            "case_id": lab.CASE_SYNTH_ID,
            "revision": 1,
            "settings": {"oi_threshold": 10.0},
            "ladder": [
                {"strike": 25800, "put_lakh": 27, "call_lakh": 16},
                {"strike": 25850, "put_lakh": 36, "call_lakh": 20},
            ],
        },
    )
    assert edited.status_code == 200
    body = edited.get_json()
    assert body["revision"] == 2
    assert body["case"]["revision"] == 2
    detail = client.get(f"/api/phase3-lab/cases/{lab.CASE_SYNTH_ID}").get_json()
    assert detail["case"]["revision"] == 2
    assert detail["case"]["settings"]["oi_threshold"] == pytest.approx(10.0)


def test_endpoint_error_envelopes(client, isolated_state):
    _assert_error(client.post("/api/phase3-lab/runs", json={"case_id": "nope"}), 400)
    _assert_error(
        client.post(
            "/api/phase3-lab/runs",
            json={"case_id": lab.CASE_REAL_ID, "anchor": "elsewhere"},
        ),
        400,
    )
    _assert_error(client.get("/api/phase3-lab/runs/nope"), 400)
    _assert_error(client.get("/api/phase3-lab/compare"), 400)
    _assert_error(
        client.post(
            "/api/phase3-lab/cases",
            json={"case_id": lab.CASE_REAL_ID, "revision": 1, "settings": {"oi_threshold": 1}},
        ),
        400,
    )
    _assert_error(
        client.post(
            "/api/phase3-lab/reviews",
            json={"run_id": "nope", "verdict": "correct", "notes": "x"},
        ),
        400,
    )


def test_prompt_endpoint_requires_a_verdict_and_returns_the_agent_prompt(
    client, isolated_state
):
    run = client.post(
        "/api/phase3-lab/runs",
        json={"case_id": lab.CASE_REAL_ID, "anchor": "broken_level"},
    ).get_json()
    _assert_error(client.get(f"/api/phase3-lab/runs/{run['run']['id']}/prompt"), 400)
    review = client.post(
        "/api/phase3-lab/reviews",
        json={
            "run_id": run["run"]["id"],
            "verdict": "change_requested",
            "notes": "The gate should also check 25,850 before passing.",
        },
    ).get_json()
    response = client.get(f"/api/phase3-lab/runs/{run['run']['id']}/prompt")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["review_id"] == review["review"]["id"]
    assert payload["verdict"] == "change_requested"
    text = payload["prompt"]
    assert "Phase 3 Lab review" in text
    assert lab.CASE_REAL_ID in text
    assert "25,800.00" in text and "25,850.00" in text
    assert "evaluate_oi_gate" in text
    assert "# Phase 3 Lab" in text
    assert "The gate should also check 25,850" in text
    _no_nan(payload)
    explicit = client.get(
        f"/api/phase3-lab/runs/{run['run']['id']}/prompt?review_id={review['review']['id']}"
    ).get_json()
    assert explicit["prompt"] == text
    _assert_error(client.get("/api/phase3-lab/runs/nope/prompt"), 400)


def test_prompt_follows_the_saved_verdicts_own_run_after_a_new_run(
    client, isolated_state
):
    """Phase-2 parity: the prompt follows the verdict, not the newest run.

    A reviewer saves a verdict, reopens the case (a new baseline run is created)
    and can still generate the agent prompt from the saved verdict, without
    re-recording it.
    """
    reviewed_run = client.post(
        "/api/phase3-lab/runs",
        json={"case_id": lab.CASE_REAL_ID, "anchor": "entry_price"},
    ).get_json()
    review = client.post(
        "/api/phase3-lab/reviews",
        json={
            "run_id": reviewed_run["run"]["id"],
            "verdict": "change_requested",
            "notes": "The current rule should read the 25,850 row before passing.",
        },
    ).get_json()["review"]
    newer_run = client.post(
        "/api/phase3-lab/runs",
        json={"case_id": lab.CASE_REAL_ID, "anchor": "broken_level"},
    ).get_json()
    assert newer_run["run"]["id"] != reviewed_run["run"]["id"]

    # The case-level review still points at the reviewed run, not the newer run.
    detail = client.get(f"/api/phase3-lab/cases/{lab.CASE_REAL_ID}").get_json()
    assert detail["review"]["id"] == review["id"]
    assert detail["review"]["run_id"] == reviewed_run["run"]["id"]

    # What the page requests when the Copy agent prompt button is usable.
    prompt = client.get(
        f"/api/phase3-lab/runs/{review['run_id']}/prompt?review_id={review['id']}"
    )
    assert prompt.status_code == 200
    payload = prompt.get_json()
    assert payload["run_id"] == reviewed_run["run"]["id"]
    assert payload["review_id"] == review["id"]
    assert "25,850 row before passing" in payload["prompt"]


def test_restart_guard_returns_409(client, isolated_state, tmp_path, monkeypatch):
    different = tmp_path / "nifty_three_phase.py"
    different.write_text("# different engine build\n", encoding="utf-8")
    monkeypatch.setattr(lab, "STRATEGY_FILE", different)
    catalog = client.get("/api/phase3-lab").get_json()
    assert catalog["engine"]["restart_required"] is True
    response = client.post(
        "/api/phase3-lab/runs",
        json={"case_id": lab.CASE_REAL_ID, "anchor": "broken_level"},
    )
    _assert_error(response, 409)


def test_page_script_is_vanilla_and_booted():
    script_path = ROOT / "static" / "phase3_lab.js"
    script = script_path.read_text(encoding="utf-8")
    assert "window.Phase3Lab" in script
    assert "async function init" in script
    assert "async function refresh" in script
    assert "fetch(" in script
    assert "/api/phase3-lab" in script
    # The simple verdict flow loads/creates the recorded run automatically and
    # renders the at-a-glance facts above the verdict form.
    assert "renderQuickFacts" in script
    assert "ensureBaselineRun" in script
    # A saved verdict can be turned into a copy/paste coding-agent prompt.
    assert "previewPrompt" in script
    assert "copyPrompt" in script
    assert "/prompt" in script
    # Phase-2 parity: the prompt button follows a saved verdict (its own run),
    # not only the run that happens to be loaded.
    assert "function activeReview" in script
    assert "return state.runReview || state.review || null;" in script
    assert "review.run_id" in script
    dashboard = (ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    assert "pageInit.phase3_lab = () => window.Phase3Lab?.init();" in dashboard
    assert "pageInit.phase3_lab.refresh = () => window.Phase3Lab?.refresh();" in dashboard
    partial = (ROOT / "templates" / "partials" / "phase3_lab.html").read_text(encoding="utf-8")
    for element_id in (
        "p3Chart",
        "p3ReviewSection",
        "p3QuickFacts",
        "p3PromptPreview",
        "p3PromptPanel",
        "p3PromptText",
        "p3HistoryRows",
        "p3CompareRun",
    ):
        assert f'id="{element_id}"' in partial, element_id
    # The removed evidence inspector and expected-answer sections are gone.
    for removed_id in (
        "p3EvidenceSection",
        "p3AnswerSection",
        "p3ChainRows",
        "p3CandidateRows",
        "p3ContractChart",
        "p3ExpectationStrikes",
        "p3SaveExpectation",
    ):
        assert f'id="{removed_id}"' not in partial, removed_id
    # The agent prompt lives inside the primary verdict card.
    review_start = partial.index('id="p3ReviewSection"')
    prompt_at = partial.index('id="p3PromptPreview"')
    history_start = partial.index('id="p3HistorySection"')
    assert review_start < prompt_at < history_start


def test_page_orders_the_chart_then_the_verdict_then_collapsed_details():
    """After the chart the reviewer should see quick facts + verdict, nothing else."""
    html = (ROOT / "templates" / "partials" / "phase3_lab.html").read_text(encoding="utf-8")
    order = [
        'id="p3Chart"',
        'id="p3ReviewSection"',
        'id="p3HistorySection"',
        'id="p3ExplainPanel"',
    ]
    positions = [html.index(marker) for marker in order]
    assert positions == sorted(positions), positions
    # The two remaining disclosures stay collapsed by default.
    for section in ("p3HistorySection", "p3ExplainPanel"):
        opening = re.search(rf"<details[^>]*id=\"{section}\"[^>]*>", html).group(0)
        assert " open" not in opening, opening
    # The old in-panel verdict block is gone; the verdict has its own primary card.
    assert 'class="p3-review-block"' not in html
    assert "Give your verdict" in html
    assert "Strike evidence and gate comparison" not in html
    assert "Optional: expected strikes and expected gate" not in html
