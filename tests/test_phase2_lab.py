"""Phase 2 Lab: repeatable cases, review history, export, and test delivery."""
from __future__ import annotations

import copy
import io

import pytest
from openpyxl import load_workbook

from services import phase2_lab as lab


@pytest.fixture
def lab_store(tmp_path, monkeypatch):
    path = tmp_path / "phase2_lab.json"
    monkeypatch.setattr(lab, "STORE_FILE", path)
    return path


def test_starter_cases_are_unreviewed_and_exercise_the_engine(lab_store):
    cases = lab.catalog()["cases"]
    assert len(cases) >= 12
    assert [case["case_number"] for case in cases] == list(range(1, len(cases) + 1))
    assert all(case["last_review"] is None for case in cases)
    for case in cases:
        result = lab._execute(lab.validate_case(case, case_id=case["id"], revision=1, origin="starter"))
        assert result["suggestion_matches"], case["id"]
    multi = lab._execute(lab.STARTER_BY_ID["ce_two_levels"])
    assert multi["steps"][1]["events"]["ce"][0]["level"] == 105
    assert lab._execute(lab.STARTER_BY_ID["ce_exact_buffer"])["signals"] == []
    late = lab._execute(lab.STARTER_BY_ID["ce_outside_session"])
    assert late["signals"] == []
    assert "outside" in late["steps"][-1]["explain"]["ce"]["text"]
    cool = lab._execute(lab.STARTER_BY_ID["ce_cooldown"])
    assert "cooldown" in cool["steps"][-1]["explain"]["ce"]["text"]
    other_level = lab._execute(lab.STARTER_BY_ID["pe_other_level_cooldown"])
    assert [(signal["time"][-5:], signal["level"]) for signal in other_level["signals"]] == [("09:35", 25776.55), ("10:00", 25646.0)]
    assert other_level["steps"][7]["events"]["pe"][0]["kind"] == "breakout"
    assert other_level["steps"][7]["events"]["pe"][0]["level"] == 25646.0


def test_case_numbers_follow_catalog_order_across_revisions(lab_store):
    cases = lab.catalog()["cases"]
    edited = copy.deepcopy(cases[0])
    edited["title"] = "Updated CE breakout"
    assert lab.save_case(edited)["case"]["case_number"] == 1

    new_case = copy.deepcopy(cases[0])
    new_case.pop("id")
    new_case["title"] = "Additional CE case"
    created = lab.save_case(new_case)["case"]
    assert created["case_number"] == len(cases) + 1
    ordered = lab.catalog()["cases"]
    assert [case["case_number"] for case in ordered] == list(range(1, len(ordered) + 1))
    assert ordered[0]["revision"] == 2
    assert ordered[0]["case_number"] == 1
    assert ordered[-1]["id"] == created["id"]


def test_case_revision_preserves_run_and_review_history(lab_store):
    first = lab.run_case("ce_clean")["run"]
    assert first["signals"][0]["side"] == "CE"
    assert "trigger line" in first["steps"][3]["explain"]["ce"]["measured"]
    approved = lab.review_run(first["id"], {"verdict": "correct", "notes": "Matches my chart reading."})["review"]
    assert "Reproducible case data" in approved["change_request"]
    case = copy.deepcopy(lab.catalog()["cases"][0])
    case["title"] = "CE setup with my note"
    saved = lab.save_case(case)["case"]
    assert saved["revision"] == 2
    assert saved["last_review"] is None
    assert saved["history"][0]["verdict"] == "correct"
    assert lab.get_run(first["id"])["run"]["case_snapshot"]["revision"] == 1
    with pytest.raises(lab.LabError, match="another tab"):
        lab.save_case(case)


def test_disagreement_requires_a_desired_rule_and_cannot_be_approved_as_matching(lab_store):
    case = copy.deepcopy(lab.STARTER_BY_ID["ce_clean"])
    case["bars"][3]["expected_ce"] = ""
    saved = lab.save_case(case)["case"]
    run = lab.run_case(saved["id"])["run"]
    assert not run["suggestion_matches"]
    with pytest.raises(lab.LabError, match="Edit the expected events"):
        lab.review_run(run["id"], {"verdict": "correct", "notes": ""})
    with pytest.raises(lab.LabError, match="desired behavior"):
        lab.review_run(run["id"], {"verdict": "change_requested", "notes": "Wrong trigger"})
    review = lab.review_run(run["id"], {"verdict": "change_requested", "notes": "This is a false call.", "desired": "Do not trigger on this candle."})["review"]
    assert "Do not trigger on this candle" in review["change_request"]
    assert "Code checks (run snapshot):" in review["change_request"]
    assert "nifty_three_phase.py:" in review["change_request"]
    assert '"expected_signals": []' in review["change_request"]


def test_simple_review_keeps_the_existing_verdict_codes_and_one_view(lab_store):
    wrong_run = lab.run_case("ce_wick")["run"]
    with pytest.raises(lab.LabError, match="My view"):
        lab.review_run(wrong_run["id"], {"verdict": "change_requested", "view": ""})
    wrong = lab.review_run(wrong_run["id"], {"verdict": "change_requested", "view": "The wick break should trigger."})["review"]
    assert wrong["verdict"] == "change_requested"
    assert wrong["view"] == "The wick break should trigger."
    assert wrong["notes"] == wrong["desired"] == wrong["view"]
    assert "The wick break should trigger." in wrong["change_request"]
    assert lab.get_run(wrong_run["id"])["review"]["view"] == wrong["view"]

    correct_run = lab.run_case("ce_clean")["run"]
    correct = lab.review_run(correct_run["id"], {"verdict": "correct", "view": "The close confirms the entry."})["review"]
    assert correct["desired"] == ""
    assert correct["view"] == "The close confirms the entry."

    evidence_run = lab.run_case("pe_clean")["run"]
    evidence = lab.review_run(evidence_run["id"], {"verdict": "needs_evidence", "view": "Compare another live session."})["review"]
    assert evidence["verdict"] == "needs_evidence"
    assert evidence["view"] == "Compare another live session."


def test_old_two_field_reviews_appear_as_one_view_without_rewriting_state(lab_store):
    run = lab.run_case("ce_wick")["run"]
    lab.review_run(run["id"], {"verdict": "change_requested", "notes": "The alert was late.", "desired": "Trigger on the wick break."})
    stored = lab._load()
    stored["reviews"][-1].pop("view")
    lab._write(stored)

    case = next(case for case in lab.catalog()["cases"] if case["id"] == "ce_wick")
    assert case["last_review"]["view"] == "The alert was late.\n\nWhat should happen: Trigger on the wick break."
    assert lab.get_run(run["id"])["review"]["view"] == case["last_review"]["view"]
    assert "view" not in lab._load()["reviews"][-1]

    rerun = lab.run_case("ce_wick")["run"]
    case = next(case for case in lab.catalog()["cases"] if case["id"] == "ce_wick")
    assert case["last_run"]["id"] == rerun["id"]
    assert case["last_review"]["run_id"] == run["id"]
    assert "Trigger on the wick break." in case["last_review"]["view"]

    stored = lab._load()
    stored["reviews"][-1]["notes"] = ""
    lab._write(stored)
    case = next(case for case in lab.catalog()["cases"] if case["id"] == "ce_wick")
    assert case["last_review"]["view"] == "Trigger on the wick break."


def test_export_has_case_log_and_bar_events(lab_store):
    run = lab.run_case("pe_clean")["run"]
    lab.review_run(run["id"], {"verdict": "correct", "notes": "PE is right."})
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    assert book.sheetnames == ["Case Log", "Code Checks", "Bar Events", "Run History", "Decisions", "Telegram Tests", "Source Files", "Fix History", "Reviewed Expectations", "Coverage Summary"]
    rows = list(book["Case Log"].values)
    pe = next(row for row in rows[1:] if row[0] == "pe_clean")
    assert pe[10] == "PE trigger at 09:30"
    assert pe[12] == "correct"
    assert "PE L" in pe[18]
    assert pe[19] == "run snapshot"
    assert rows[0][21:23] == ("My view", "Case #")
    assert pe[22] == 2
    assert pe[23] == "Reviewed correct"
    assert pe[25] == run["id"]
    assert "nifty_three_phase.py=" in pe[27]
    checks = [row for row in list(book["Code Checks"].values)[1:] if row[0] == "pe_clean"]
    assert {(row[5], row[4]) for row in checks} == {("breakout", "2026-11-16 09:20"), ("pullback", "2026-11-16 09:25"), ("trigger", "2026-11-16 09:30")}
    assert all(isinstance(row[6], int) and row[8] in lab.source_view()["lines"][row[6] - 1] for row in checks)
    assert all(row[2] == run["id"] and row[10] == "run snapshot" and row[11] == run["code_fingerprint"] for row in checks)
    events = list(book["Bar Events"].values)
    assert any(row[0] == run["id"] and row[11] == "trigger" and row[12] == "trigger" for row in events[1:])
    assert any(row[1] == run["id"] and row[5] == "correct" and row[7] == "PE is right." for row in list(book["Decisions"].values)[1:])
    assert list(book["Decisions"].values)[0][-2:] == ("Legacy review", "Case #")
    for sheet in book.sheetnames:
        if sheet not in {"Case Log", "Coverage Summary"}:
            assert list(book[sheet].values)[0][-1] == "Case #", sheet
    source_rows = [row for row in list(book["Source Files"].values)[1:] if row[1] == "pe_clean"]
    assert {row[3] for row in source_rows} == {"nifty_three_phase.py", "services/nifty_notifier.py"}
    assert all(row[8] is True for row in source_rows)
    assert all(row[-1] == 2 for sheet, column in (("Code Checks", 0), ("Bar Events", 1), ("Run History", 1), ("Decisions", 2), ("Fix History", 1)) for row in list(book[sheet].values)[1:] if row[column] == "pe_clean")


def test_review_log_maps_case_candles_to_source_lines(lab_store):
    source = lab.source_view()
    cases = {case["id"]: case for case in lab.catalog()["cases"]}
    for case in cases.values():
        assert case["code_checks"]
        assert case["code_checks_origin"] == "current"
        assert case["code_checks_fingerprint"] == source["code_fingerprint"]
        times = {bar["time"] for bar in case["bars"]}
        for check in case["code_checks"]:
            assert check["candle_time"] in times
            assert check["source"] == source["lines"][check["line"] - 1].strip()
    wick = [(check["key"], check["candle_time"]) for check in cases["ce_wick"]["code_checks"] if check["rule"] == "trigger"]
    assert wick == [("wick", "2026-11-16 09:30"), ("close", "2026-11-16 09:30")]
    rearm = next(check for check in cases["ce_rearm"]["code_checks"] if check["key"] == "rearm")
    assert rearm["candle_time"] == "2026-11-16 09:30"
    assert "ce_pb_high" in rearm["source"]
    other_level = cases["pe_other_level_cooldown"]
    assert [(check["key"], check["candle_time"]) for check in other_level["code_checks"] if check["rule"] == "cooldown"] == [
        ("mark", "2026-12-03 09:35"), ("eligible", "2026-12-03 09:50"), ("scan", "2026-12-03 09:50")
    ]


def test_rerun_history_keeps_each_code_line_snapshot(lab_store):
    first = lab.run_case("ce_clean")["run"]
    second = lab.run_case("ce_clean")["run"]
    case = next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean")
    assert [item["id"] for item in case["history"]] == [first["id"], second["id"]]
    assert all(item["code_checks"] == first["code_checks"] for item in case["history"])
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    exported_ids = {row[2] for row in list(book["Code Checks"].values)[1:] if row[0] == "ce_clean"}
    assert exported_ids == {first["id"], second["id"]}


def test_older_run_without_captured_lines_is_labeled_current_source(lab_store):
    run = lab.run_case("ce_clean")["run"]
    data = lab._load()
    data["runs"][0].pop("code_checks")
    data["runs"][0].pop("code_checks_fingerprint")
    lab._write(data)
    case = next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean")
    assert case["last_run"]["id"] == run["id"]
    assert case["code_checks_origin"] == "current"
    assert case["history"][0]["code_checks"] == []
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    check = next(row for row in list(book["Code Checks"].values)[1:] if row[0] == "ce_clean")
    assert check[10] == "current source"


def test_test_alert_uses_real_formatter_and_does_not_touch_live_dedupe(lab_store, tmp_path, monkeypatch):
    from services import nifty_notifier

    live_state = tmp_path / "live_notifier_state.json"
    monkeypatch.setattr(nifty_notifier, "STATE_FILE", live_state)
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda text, kind: sent.append((text, kind)) or {"ok": True, "message_id": 731})
    run = lab.run_case("ce_clean")["run"]
    outcome = lab.send_test(run["id"], 0)
    assert outcome["delivery"]["message_id"] == 731
    assert sent[0][1] == "lab"
    assert "TEST — simulated setup" in sent[0][0]
    assert "NIFTY CE · TRIGGER" in sent[0][0]
    assert "Stop" in sent[0][0] and "Target" in sent[0][0]
    assert not live_state.exists()
    assert lab.get_run(run["id"])["deliveries"][0]["ok"] is True


def test_paced_replay_uses_separate_test_switches_and_bar_close_tickets(client, lab_store, isolated_state, monkeypatch):
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda text, kind: sent.append((text, kind)) or {"ok": True, "message_id": 800 + len(sent), "error": None})
    run = client.post("/api/phase2-lab/run", json={"case_id": "ce_clean"}).get_json()["run"]
    replay_id = "abcdef0123456789"
    armed = {"run_id": run["id"], "bar_index": 2, "side": "CE", "kind": "armed", "playback_id": replay_id}
    trigger = {**armed, "bar_index": 3, "kind": "trigger"}

    flags = client.get("/api/phase2-lab/replay-settings").get_json()
    assert flags["armed"] is False and flags["trigger"] is False
    assert client.post("/api/phase2-lab/replay-alert", json=armed).get_json()["skipped"] is True
    assert not sent

    saved = client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True}).get_json()["config"]["settings"]
    assert saved["nifty_lab_armed_test_enabled"] is True
    assert saved["nifty_lab_trigger_test_enabled"] is False
    armed_result = client.post("/api/phase2-lab/replay-alert", json=armed).get_json()
    assert armed_result["delivery"]["message_id"] == 801
    assert "TEST — PHASE 2 LAB · ARMED" in sent[0][0]
    assert "NIFTY CE · ARMED" in sent[0][0]
    assert "Trigger" in sent[0][0] and "105.00" in sent[0][0]
    assert "09:30 IST" in sent[0][0]
    assert "OI bypassed" in sent[0][0]
    assert sent[0][1] == "lab_armed"
    assert client.post("/api/phase2-lab/replay-alert", json=trigger).get_json()["skipped"] is True
    assert len(sent) == 1

    client.post("/api/telegram/config", json={"nifty_lab_trigger_test_enabled": True})
    trigger_result = client.post("/api/phase2-lab/replay-alert", json=trigger).get_json()
    assert trigger_result["delivery"]["message_id"] == 802
    assert "TEST — PHASE 2 LAB · TRIGGER" in sent[1][0]
    assert "NIFTY CE · TRIGGER" in sent[1][0]
    assert "09:35 IST" in sent[1][0]
    assert "Stop" in sent[1][0] and "Target" in sent[1][0]
    assert sent[1][1] == "lab_trigger"
    repeated = client.post("/api/phase2-lab/replay-alert", json=trigger).get_json()
    assert repeated["duplicate"] is True and len(sent) == 2
    assert client.post("/api/phase2-lab/replay-alert", json={**armed, "bar_index": 1}).status_code == 400
    assert not (isolated_state["SETTINGS_FILE"].parent / "nifty_telegram_state.json").exists()
    deliveries = client.get(f"/api/phase2-lab/runs/{run['id']}").get_json()["deliveries"]
    assert [(item["kind"], item["simulated_at"][-5:]) for item in deliveries] == [("armed", "09:30"), ("trigger", "09:35")]
    history = next(item for item in lab.catalog()["cases"] if item["id"] == "ce_clean")["history"][-1]
    assert [item["kind"] for item in history["deliveries"]] == ["armed", "trigger"]
    book = load_workbook(io.BytesIO(lab.export_workbook()), read_only=True)
    assert {row[9] for row in list(book["Telegram Tests"].values)[1:]} == {"armed", "trigger"}


def test_replay_respects_simulated_alert_window(client, lab_store, isolated_state, monkeypatch):
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda *args, **kwargs: sent.append(args) or {"ok": True, "message_id": 1})
    run = lab.run_case("ce_clean")["run"]
    client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True, "nifty_notify_window_start": "09:20", "nifty_notify_window_end": "09:25"})
    result = client.post("/api/phase2-lab/replay-alert", json={"run_id": run["id"], "bar_index": 2, "side": "CE", "kind": "armed", "playback_id": "12345678abcd"}).get_json()
    assert result["skipped"] is True
    assert "window" in result["reason"].lower()
    assert sent == []


def test_rearmed_pullback_does_not_send_a_second_armed_ticket(client, lab_store, isolated_state, monkeypatch):
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda text, kind: sent.append((text, kind)) or {"ok": True, "message_id": 91})
    run = lab.run_case("ce_rearm")["run"]
    client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True})
    base = {"run_id": run["id"], "side": "CE", "kind": "armed", "playback_id": "12345678abcd"}
    first = client.post("/api/phase2-lab/replay-alert", json={**base, "bar_index": 2}).get_json()
    second = client.post("/api/phase2-lab/replay-alert", json={**base, "bar_index": 3}).get_json()
    assert first["delivery"]["ok"] is True
    assert second["skipped"] is True and "one ARMED" in second["reason"]
    assert len(sent) == 1


def test_pe_replay_formats_armed_and_trigger_in_order(client, lab_store, isolated_state, monkeypatch):
    sent = []
    monkeypatch.setattr(lab.telegram, "send_message", lambda text, kind: sent.append((text, kind)) or {"ok": True, "message_id": 100 + len(sent)})
    client.post("/api/telegram/config", json={"nifty_lab_armed_test_enabled": True, "nifty_lab_trigger_test_enabled": True})
    run = lab.run_case("pe_clean")["run"]
    base = {"run_id": run["id"], "side": "PE", "playback_id": "fedcba9876543210"}
    armed = client.post("/api/phase2-lab/replay-alert", json={**base, "bar_index": 2, "kind": "armed"}).get_json()
    triggered = client.post("/api/phase2-lab/replay-alert", json={**base, "bar_index": 3, "kind": "trigger"}).get_json()
    assert armed["delivery"]["message_id"] == 101
    assert triggered["delivery"]["message_id"] == 102
    assert "NIFTY PE · ARMED" in sent[0][0]
    assert "· 95.20 ↓" in sent[0][0]
    assert "NIFTY PE · TRIGGER" in sent[1][0]
    assert [item[1] for item in sent] == ["lab_armed", "lab_trigger"]


def test_page_and_routes_are_separate_from_nifty_desk(client, lab_store):
    html = client.get("/?page=phase2_lab").data.decode("utf-8")
    assert 'id="page-phase2_lab"' in html
    assert 'href="#/phase2_lab"' in html
    assert "phase2_lab.js" in html
    assert 'id="labCasePicker"' in html
    assert 'id="labCaseSearch"' in html
    assert 'id="labCaseOptions"' in html
    assert 'id="labCaseStatus"' in html
    assert 'id="labCaseAssumption"' in html
    assert 'id="labCaseChallenge"' in html
    assert 'id="labCaseFocus"' in html
    assert 'id="labCaseTimeline"' in html
    assert 'id="labReplaySpeed"' in html
    assert 'id="labReplayEvents"' in html
    assert 'class="lab-analysis-grid"' in html
    assert 'class="lab-analysis-decision"' in html
    assert "<th>Code checks</th>" in html
    assert 'id="labReviewJump"' in html
    assert 'id="labReviewSection"' in html
    assert 'id="labView"' in html
    assert 'id="labNotes"' not in html
    assert 'id="labDesired"' in html
    assert 'id="labObserved"' in html
    assert 'id="labReason"' in html
    assert 'id="labCommentIntent"' in html
    assert 'id="labFixStatus"' in html
    assert 'id="labComparePanel"' in html
    assert 'id="labPromptPanel"' in html
    assert 'id="labDiffView"' in html
    assert 'id="labExpectationRows"' in html
    assert 'id="labCoverageRows"' in html
    assert 'id="labVerifyButton"' in html
    assert '<option value="correct">Correct</option>' in html
    assert '<option value="change_requested">Wrong</option>' in html
    assert '<option value="needs_evidence">Need more data</option>' in html
    assert 'id="labSignalBox"' in html
    assert 'class="lab-decision-more"' in html
    assert "Manual stepping and scrubbing do not send alerts" in html
    assert client.get("/api/phase2-lab").get_json()["cases"]
    run = client.post("/api/phase2-lab/run", json={"case_id": "ce_clean"}).get_json()["run"]
    assert run["code_checks"]
    assert run["code_checks_fingerprint"] == run["code_fingerprint"]
    logged = next(item for item in client.get("/api/phase2-lab").get_json()["cases"] if item["id"] == "ce_clean")
    assert logged["code_checks_origin"] == "run"
    assert [check["line"] for check in logged["code_checks"]] == [check["line"] for check in run["code_checks"]]
    assert client.get(f"/api/phase2-lab/runs/{run['id']}").get_json()["run"]["id"] == run["id"]
    saved_review = client.post("/api/phase2-lab/reviews", json={"run_id": run["id"], "verdict": "correct", "view": "This chart matches my rule."})
    assert saved_review.status_code == 200
    assert saved_review.get_json()["review"]["view"] == "This chart matches my rule."
    assert client.get(f"/api/phase2-lab/runs/{run['id']}").get_json()["review"]["view"] == "This chart matches my rule."
    reviewed_case = next(item for item in client.get("/api/phase2-lab").get_json()["cases"] if item["id"] == "ce_clean")
    assert reviewed_case["case_number"] == 1
    assert reviewed_case["review_status"] == "correct"
    export = client.get("/api/phase2-lab/export.xlsx")
    assert export.status_code == 200
    assert export.data[:2] == b"PK"
    assert client.post("/api/phase2-lab/send-test", json={"run_id": run["id"], "signal_index": 9}).status_code == 400


def test_lab_source_drawer_exposes_complete_fixed_strategy_and_rule_ranges(client):
    html = client.get("/?page=phase2_lab").data.decode("utf-8")
    assert 'id="labCodeToggle"' in html
    assert 'id="labCodePanel"' in html
    assert 'id="labCodeTarget"' in html
    assert "Jump to exact line" in html
    assert 'id="labEditorPanel"' in html
    assert 'aria-expanded="false"' in html
    assert html.index('id="labChart"') < html.index('id="labEditorPanel"')
    assert html.index('id="labChart"') < html.index('id="labCodePanel"')

    response = client.get("/api/phase2-lab/source")
    assert response.status_code == 200
    source = response.get_json()
    assert source["lines"] == (lab.BASE_DIR / "nifty_three_phase.py").read_text(encoding="utf-8").splitlines()
    assert len(source["lines"]) > 2000
    assert source["code_fingerprint"] == lab._fingerprint()
    ce_start, ce_end = source["ranges"]["trigger"]["CE"][0]
    pe_start, pe_end = source["ranges"]["trigger"]["PE"][0]
    assert ce_end < pe_start
    assert "CE trigger" in source["lines"][ce_start - 1]
    assert "PE trigger" in source["lines"][pe_start - 1]
    assert "ce_cool" in "\n".join(source["lines"][ce_start - 1:ce_end])
    for rule, sides in source["anchors"].items():
        for side, checks in sides.items():
            assert all(isinstance(line, int) and any(start <= line <= end for start, end in source["ranges"][rule][side]) for line in checks.values())
    assert source["lines"][source["anchors"]["trigger"]["CE"]["close"] - 1].strip() == "trig = bar_close > trigger_level"
    assert source["lines"][source["anchors"]["trigger"]["PE"]["close"] - 1].strip() == "trig = bar_close < trigger_level"
    assert "retest_dist" in source["lines"][source["anchors"]["pullback"]["CE"]["retest"] - 1]
    assert source["ranges"]["multi_level"]["CE"][0] == source["ranges"]["breakout"]["CE"][0]
    assert client.get("/api/phase2-lab/source?path=app.py").get_json()["file"] == "nifty_three_phase.py"


def test_browser_shaped_case_save_and_review_routes(client, lab_store):
    source = copy.deepcopy(lab.STARTER_BY_ID["pe_clean"])
    source["id"] = ""
    source["revision"] = 0
    source["title"] = "My PE chart example"
    source["levels"] = [str(value) for value in source["levels"]]
    for bar in source["bars"]:
        for key in ("open", "high", "low", "close"):
            bar[key] = str(bar[key])
    save = client.post("/api/phase2-lab/cases", json=source)
    assert save.status_code == 200
    case_id = save.get_json()["case"]["id"]
    run = client.post("/api/phase2-lab/run", json={"case_id": case_id}).get_json()["run"]
    response = client.post("/api/phase2-lab/reviews", json={"run_id": run["id"], "verdict": "correct", "notes": "This matches the chart."})
    assert response.status_code == 200
    found = next(item for item in client.get("/api/phase2-lab").get_json()["cases"] if item["id"] == case_id)
    assert found["review_status"] == "correct"
    assert found["history"][-1]["verdict"] == "correct"
