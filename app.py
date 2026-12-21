"""NSE Strategy Desk — Flask application.

Run with:  python app.py     (defaults to http://127.0.0.1:5000)

The page is server-rendered once (templates/index.html); vanilla JS in
static/dashboard.js handles navigation, charts and the JSON API below.
Alert only — this app never places, modifies or cancels an order.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, send_file, url_for
import io
from markupsafe import Markup

from config import token_status
from services import (
    nifty_levels,
    nifty_notifier,
    phase2_lab,
    phase3_lab,
    scheduler,
    store,
    telegram,
    telegram_preview,
    telegram_service,
    theme as theme_service,
)
from services.common import (
    fmt_money,
    fmt_pct,
    ist_now,
    json_safe,
    market_state,
    to_float,
)
from services.store import load_settings, save_settings

# [inactive:imports] The deactivated features' services (dashboard_service,
# scan, charts, backtest_service, journal_service, pnl_service,
# api_monitor_service, strategies_service, labels) are documented in
# inactive/RESTORE.md.

BASE_DIR = Path(__file__).parent
app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static"),
)
app.config["JSON_SORT_KEYS"] = False
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
# API bodies are a handful of scalars or short text; reject anything bigger
# before Flask parses it into memory (413 is answered as JSON for /api/ paths).
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
app.jinja_env.trim_blocks = True
app.jinja_env.lstrip_blocks = True

NAV = [
    {"id": "nifty", "icon": "📈", "label": "Nifty Live Desk"},
    {"id": "phase2_lab", "icon": "🧪", "label": "Phase 2 Lab"},
    {"id": "phase3_lab", "icon": "🎯", "label": "Phase 3 Lab"},
    {"id": "telegram", "icon": "✈️", "label": "Telegram Alerts"},
]
# [inactive:nav] The other eight workspaces are documented in
# inactive/RESTORE.md; nifty must stay first so unknown pages fall back to it.
NAV_IDS = {item["id"] for item in NAV}


# ── Template filters ────────────────────────────────────────────────────


@app.template_filter("money")
def _money(value, decimals: int = 0, signed: bool = False):
    return fmt_money(value, int(decimals), signed=bool(signed))


@app.template_filter("price")
def _price(value):
    number = to_float(value)
    return f"₹{number:,.2f}" if number is not None else "—"


@app.template_filter("pct")
def _pct(value, decimals: int = 2, signed: bool = True):
    return fmt_pct(value, int(decimals), signed=bool(signed))


@app.template_filter("tone")
def _tone(value):
    number = to_float(value, 0.0) or 0.0
    return "pos" if number > 0 else ("neg" if number < 0 else "flat")


@app.template_filter("num")
def _num(value):
    number = to_float(value)
    if number is None:
        return "—"
    if number == int(number):
        return f"{int(number):,}"
    return f"{number:,.2f}"


@app.template_filter("clock")
def _clock(value):
    text = str(value or "")
    return text[11:16] if len(text) >= 16 and "T" in text else (text[:5] if len(text) >= 5 else "—")


@app.template_filter("js")
def _js(value):
    """Safe JSON for embedding in a <script> tag."""
    return Markup(json.dumps(json_safe(value), ensure_ascii=False).replace("</", "<\\/"))


def _asset_url(name: str) -> str:
    """``static/<name>?v=<mtime>`` so a cached stylesheet can never go stale.

    Without the stamp a browser keeps the previous ``telegram.css`` (or any
    other asset) cached and an already-open tab renders new message HTML with
    old rules — the ticket rows fold into one line.
    """
    try:
        stamp = int((BASE_DIR / "static" / name).stat().st_mtime)
    except OSError:
        stamp = 0
    return f"{url_for('static', filename=name)}?v={stamp}"


@app.context_processor
def inject_globals():
    return {
        "nav": NAV,
        "market": market_state(),
        "token": token_status(),
        "now_ist": ist_now(),
        "telegram": telegram.telegram_status(),
        # The Telegram page renders its scenario tabs from this same metadata
        # that the preview API serves, so a new alert family cannot appear in
        # the API and go missing from the page.
        "preview_options": telegram_preview.options(),
        # Read-only strike-selection thresholds shown on the Telegram page.
        "option_plan_rules": telegram_service.option_plan_rules(),
        "asset": _asset_url,
    }


def _active_page() -> str:
    page = str(request.args.get("page") or "nifty").strip()
    return page if page in NAV_IDS else "nifty"


# [inactive:index-context] _alert_context() built the deactivated pages' context.


def _render_index():
    active = _active_page()
    theme = theme_service.active_theme()

    ctx = {
        "active": active,
        "theme": theme,
        "theme_css": theme_service.theme_css_vars(theme),
        "settings": load_settings(),
    }
    return render_template("index.html", **ctx)


@app.get("/")
def index():
    return _render_index()


# ── Small helpers for the JSON API ──────────────────────────────────────


def _payload() -> dict:
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    if request.form:
        return request.form.to_dict(flat=True)
    return {}


def _as_bool(value: object) -> bool:
    """Strict boolean coercion for JSON/form payloads.

    ``bool("false")`` is ``True``, so intent flags (``locked``/``force``) must
    be parsed explicitly: JSON booleans win, the strings ``"true"/"1"/"on"``
    mean True, and anything else means False.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "on")
    return False


# Fixed client-facing text for unexpected failures: exception text stays in the log.
_INTERNAL_ERROR = "The desk hit an internal error; retry."


def _error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": str(message)}), status


@app.get("/api/health")
def api_health():
    return jsonify(
        {
            "ok": True,
            "time": ist_now().isoformat(),
            "market": market_state(),
            "token": token_status(),
        }
    )


@app.get("/api/jobs/<job_id>")
def api_job(job_id: str):
    from services.jobs import get_job

    job = get_job(job_id)
    if job is None:
        return _error("Unknown job.", 404)
    return jsonify({"ok": True, "job": job})


# ── Settings ────────────────────────────────────────────────────────────


@app.get("/api/settings")
def api_get_settings():
    return jsonify({"ok": True, "settings": json_safe(load_settings())})


@app.post("/api/settings")
def api_save_settings():
    payload = _payload()
    patch = {}
    if "nifty_notify_interval_minutes" in payload:
        try:
            patch["nifty_notify_interval_minutes"] = int(payload["nifty_notify_interval_minutes"])
        except (TypeError, ValueError):
            pass
    if "nifty_telegram_enabled" in payload:
        patch["nifty_telegram_enabled"] = bool(payload["nifty_telegram_enabled"])
    if "nifty_level_tracks" in payload:
        patch["nifty_level_tracks"] = payload["nifty_level_tracks"]
    settings = save_settings(patch)
    return jsonify({"ok": True, "settings": json_safe(settings)})


# [inactive:alerts] Watchlist, Chartink sync, scan and alert-history routes.

# [inactive:chart] /api/chart (shared by the deactivated chart modals).

# [inactive:backtest] Backtest routes.

# [inactive:journal] Trade-journal routes.

# [inactive:pnl] Today's P&L routes.

# [inactive:api-monitor] API-calls-and-data monitor routes.

# [inactive:strategies] Strategy-manager routes.

# ── Theme ───────────────────────────────────────────────────────────────


def _theme_response(extra: dict | None = None):
    theme = theme_service.active_theme()
    body = {
        "ok": True,
        "theme": json_safe(theme),
        "css": theme_service.theme_css_vars(theme),
        "contrast": theme["contrast"],
    }
    if extra:
        body.update(json_safe(extra))
    return jsonify(body)


@app.get("/api/theme")
def api_theme():
    return _theme_response()


# [inactive:theme-studio] POST /api/theme (custom palette + toggles).

@app.post("/api/theme/apply")
def api_theme_apply():
    payload = _payload()
    name = str(payload.get("name") or "")
    theme_service.apply_named_theme(name)
    return _theme_response({"message": f"Applied “{name}”."})


# [inactive:theme-studio-admin] Theme save/delete/reset/export routes.

# ── Nifty Live Desk (backend module is optional during the rewrite) ────


_NIFTY_IMPORT_FAILED = False


def _nifty_module():
    """Import the optional Nifty backend, logging its first failure.

    The module is optional during the rewrite; when the import fails every
    route answers the same generic 503 body. The exception is logged once per
    process so a deploy-time import regression is not mistaken for the feature
    being intentionally disabled.
    """
    global _NIFTY_IMPORT_FAILED
    try:
        from services import nifty_desk  # type: ignore

        return nifty_desk
    except Exception as exc:  # noqa: BLE001
        if not _NIFTY_IMPORT_FAILED:
            _NIFTY_IMPORT_FAILED = True
            app.logger.exception("nifty desk backend import failed")
        return exc


@app.get("/api/nifty/live")
def api_nifty_live():
    module = _nifty_module()
    if isinstance(module, Exception):
        return _error("Nifty desk backend is not available yet.", 503)
    force = str(request.args.get("force") or "") in ("1", "true")
    oi_threshold = (
        request.args.get("oi_threshold")
        or request.args.get("threshold")
        or "12"
    )
    tracks = request.args.get("tracks")
    try:
        return jsonify(
            json_safe(
                module.live_payload(
                    force=force,
                    oi_threshold=oi_threshold,
                    tracks=tracks,
                )
            )
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty live payload failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/nifty/replay/options")
def api_nifty_replay_options():
    module = _nifty_module()
    if isinstance(module, Exception):
        return _error("Nifty desk backend is not available yet.", 503)
    try:
        return jsonify(json_safe(module.replay_options()))
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty replay options failed")
        return _error(_INTERNAL_ERROR, 500)


# ── Separate Phase 2 Lab page ───────────────────────────────────────────


@app.get("/api/phase2-lab")
def api_phase2_lab_catalog():
    try:
        return jsonify(json_safe(phase2_lab.catalog()))
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab catalog failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/source")
def api_phase2_lab_source():
    try:
        return jsonify(phase2_lab.source_view())
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab source failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/replay-settings")
def api_phase2_lab_replay_settings():
    try:
        return jsonify(phase2_lab.replay_settings())
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab replay settings failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/phase2-lab/replay-alert")
def api_phase2_lab_replay_alert():
    body = _payload()
    try:
        return jsonify(json_safe(phase2_lab.send_replay_alert(
            str(body.get("run_id") or ""), body.get("bar_index"),
            str(body.get("side") or ""), str(body.get("kind") or ""),
            str(body.get("playback_id") or ""),
        )))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab replay alert failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/phase2-lab/cases")
def api_phase2_lab_save_case():
    try:
        payload = _payload()
        if payload.get("id") and not str(payload.get("base_hash") or "").strip():
            return _error(
                "This Lab page is out of date. Reload it (Ctrl+Shift+R), then run the case again.",
                400,
            )
        return jsonify(json_safe(phase2_lab.save_case(payload)))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab case save failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/phase2-lab/run")
def api_phase2_lab_run():
    try:
        return jsonify(json_safe(phase2_lab.run_case(str(_payload().get("case_id") or ""))))
    except phase2_lab.RestartRequired as exc:
        return _error(str(exc), 409)
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab run failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/runs/<run_id>")
def api_phase2_lab_run_detail(run_id: str):
    try:
        return jsonify(json_safe(phase2_lab.get_run(run_id)))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 404)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab run detail failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/engine")
def api_phase2_lab_engine():
    try:
        return jsonify(json_safe(phase2_lab.engine_status()))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab engine status failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/source-snapshots/<sha256>")
def api_phase2_lab_source_snapshot(sha256: str):
    try:
        return jsonify(json_safe(phase2_lab.source_snapshot(sha256)))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 404)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab source snapshot failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/runs/<run_id>/compare/<comparison_id>")
def api_phase2_lab_compare(run_id: str, comparison_id: str):
    try:
        return jsonify(json_safe(phase2_lab.compare_runs(run_id, comparison_id)))
    except phase2_lab.RestartRequired as exc:
        return _error(str(exc), 409)
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab run comparison failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/runs/<run_id>/prompt")
def api_phase2_lab_prompt(run_id: str):
    try:
        review_id = request.args.get("review_id") or None
        return jsonify(json_safe(phase2_lab.build_prompt(run_id, review_id)))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab prompt failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/phase2-lab/expectations")
def api_phase2_lab_expectations():
    try:
        return jsonify(json_safe(phase2_lab.save_expectations(_payload())))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab expectation save failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/phase2-lab/fix-status")
def api_phase2_lab_fix_status():
    try:
        return jsonify(json_safe(phase2_lab.set_fix_status(_payload())))
    except phase2_lab.RestartRequired as exc:
        return _error(str(exc), 409)
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab fix status failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/coverage")
def api_phase2_lab_coverage():
    try:
        return jsonify(json_safe(phase2_lab.coverage_view(request.args.get("file") or "nifty_three_phase.py")))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab coverage failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/phase2-lab/coverage/review")
def api_phase2_lab_coverage_review():
    try:
        return jsonify(json_safe(phase2_lab.review_coverage(_payload())))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab coverage review failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/phase2-lab/reviews")
def api_phase2_lab_review():
    body = _payload()
    try:
        return jsonify(json_safe(phase2_lab.review_run(str(body.get("run_id") or ""), body)))
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab review failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase2-lab/export.xlsx")
def api_phase2_lab_export():
    try:
        workbook = phase2_lab.export_workbook()
        return send_file(
            io.BytesIO(workbook),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name="phase2_lab_log.xlsx",
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab export failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/phase2-lab/send-test")
def api_phase2_lab_send_test():
    body = _payload()
    try:
        result = phase2_lab.send_test(
            str(body.get("run_id") or ""), body.get("signal_index")
        )
        return jsonify(json_safe(result)), 200 if result["ok"] else 502
    except phase2_lab.LabError as exc:
        return _error(str(exc), 400)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 2 lab test alert failed")
        return _error(_INTERNAL_ERROR, 500)


# ── Phase 3 Lab page ────────────────────────────────────────────────────


def _phase3_view(callable_):
    """Run one Phase 3 Lab service call and translate its errors."""
    try:
        return jsonify(json_safe(callable_()))
    except phase3_lab.RestartRequired as exc:
        return _error(str(exc), 409)
    except phase3_lab.LabError as exc:
        return _error(str(exc), 400)
    except json.JSONDecodeError:  # pragma: no cover - defensive
        return _error(_INTERNAL_ERROR, 500)
    except Exception:  # noqa: BLE001
        app.logger.exception("phase 3 lab request failed")
        return _error(_INTERNAL_ERROR, 500)


@app.get("/api/phase3-lab")
def api_phase3_lab_catalog():
    return _phase3_view(phase3_lab.catalog)


@app.get("/api/phase3-lab/cases/<case_id>")
def api_phase3_lab_case(case_id: str):
    return _phase3_view(lambda: phase3_lab.case_detail(case_id))


@app.post("/api/phase3-lab/cases")
def api_phase3_lab_save_case():
    return _phase3_view(lambda: phase3_lab.save_case(_payload()))


@app.post("/api/phase3-lab/runs")
def api_phase3_lab_run():
    body = _payload()
    return _phase3_view(
        lambda: phase3_lab.run_case(
            str(body.get("case_id") or ""),
            str(body.get("anchor") or phase3_lab.DEFAULT_ANCHOR),
            str(body.get("view") or "bar_close"),
        )
    )


@app.get("/api/phase3-lab/runs/<run_id>")
def api_phase3_lab_run_detail(run_id: str):
    return _phase3_view(lambda: phase3_lab.get_run(run_id))


@app.get("/api/phase3-lab/runs/<run_id>/prompt")
def api_phase3_lab_prompt(run_id: str):
    return _phase3_view(
        lambda: phase3_lab.build_prompt(
            run_id, request.args.get("review_id") or None
        )
    )


@app.post("/api/phase3-lab/reviews")
def api_phase3_lab_review():
    return _phase3_view(lambda: phase3_lab.save_review(_payload()))


@app.get("/api/phase3-lab/compare")
def api_phase3_lab_compare():
    return _phase3_view(
        lambda: phase3_lab.compare_runs(
            str(request.args.get("baseline") or ""),
            str(request.args.get("comparison") or ""),
        )
    )


# ── NIFTY Live Desk replay ──────────────────────────────────────────────


@app.get("/api/nifty/replay")
def api_nifty_replay():
    module = _nifty_module()
    if isinstance(module, Exception):
        return _error("Nifty desk backend is not available yet.", 503)
    oi_threshold = (
        request.args.get("oi_threshold")
        or request.args.get("threshold")
        or "12"
    )
    try:
        payload = module.replay_payload(
            session_date=request.args.get("session") or None,
            character=str(request.args.get("character") or "all"),
            scenario=str(request.args.get("scenario") or "mixed"),
            oi_threshold=oi_threshold,
            tracks=request.args.get("tracks") or None,
        )
        return jsonify(json_safe(payload))
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty replay failed")
        return _error(_INTERNAL_ERROR, 500)


@app.post("/api/nifty/reload")
def api_nifty_reload():
    module = _nifty_module()
    if isinstance(module, Exception):
        return _error("Nifty desk backend is not available yet.", 503)
    try:
        module.reload_caches()
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty cache reload failed")
        return (
            jsonify(
                {
                    "ok": False,
                    "reload": False,
                    "error": "Cache reload failed; the desk data was not refreshed.",
                }
            ),
            500,
        )
    return api_nifty_live()


# ── NIFTY Phase-1 curated levels ──────────────────────────────────────


def _price_field(payload: dict) -> tuple[float | None, str | None]:
    """Return ``(price, error)`` for a level add/update body.

    A missing field yields ``(None, None)``. A present but unusable value is
    reported as an error for the route to answer 400 with. ``to_float`` rejects
    huge integers (``OverflowError``), NaN and Inf by returning ``None``, so a
    legal-but-absurd JSON number such as ``10**400`` cannot leak a 500 out of
    the service's own ``float()`` validation.
    """
    raw = payload.get("price")
    if raw is None:
        return None, None
    price = to_float(raw)
    if price is None:
        return None, "Price must be a finite number."
    return price, None


def _levels_context(payload: dict | None = None):
    module = _nifty_module()
    if isinstance(module, Exception):
        return None, _error("Nifty desk backend is not available yet.", 503)
    data = payload or {}
    try:
        # A client-supplied ``spot`` is deliberately ignored: the trusted
        # reference comes from the desk context, because the service uses it
        # as the anchor for the ±10 % level band. ``source=replay`` asks the
        # desk for the replay candle frame, so a historical session's editor
        # is seeded from and validated against the candles being replayed.
        context = module.levels_context(
            session_date=data.get("session") or request.args.get("session"),
            spot=None,
            source=(
                data.get("source")
                or request.args.get("source")
                or "live"
            ),
        )
    except Exception:  # noqa: BLE001
        app.logger.exception("nifty levels context failed")
        return None, _error(_INTERNAL_ERROR, 500)
    if not context.get("ok"):
        return None, _error(context.get("error") or "Levels are unavailable.", 400)
    return context, None


def _levels_response(result: dict, context: dict):
    if not isinstance(result, dict) or not result.get("ok"):
        return (
            jsonify(
                json_safe(
                    result
                    or {"ok": False, "error": "The level update failed."}
                )
            ),
            400,
        )
    state = nifty_levels.levels_state(
        context["session"], context["ladder"], context["spot"]
    )
    payload = dict(result)
    payload["levels_state"] = state
    return jsonify(json_safe(payload))


@app.get("/api/nifty/levels")
def api_nifty_levels():
    context, error = _levels_context()
    if error is not None:
        return error
    state = nifty_levels.levels_state(
        context["session"], context["ladder"], context["spot"]
    )
    return jsonify(
        json_safe({"ok": True, **state, "source": context.get("source")})
    )


@app.post("/api/nifty/levels/seed")
def api_nifty_levels_seed():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.seed_session(
            context["session"],
            context["ladder"],
            force=_as_bool(payload.get("force")),
        ),
        context,
    )


@app.post("/api/nifty/levels/lock")
def api_nifty_levels_lock():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.lock_level(
            context["session"],
            str(payload.get("id") or ""),
            _as_bool(payload.get("locked")),
        ),
        context,
    )


@app.post("/api/nifty/levels/update")
def api_nifty_levels_update():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    price, price_error = _price_field(payload)
    if price_error is not None:
        return _error(price_error)
    return _levels_response(
        nifty_levels.update_level(
            context["session"],
            str(payload.get("id") or ""),
            price=price,
            tag=payload.get("tag"),
            note=payload.get("note"),
            spot=context.get("spot"),
        ),
        context,
    )


@app.post("/api/nifty/levels/add")
def api_nifty_levels_add():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    price, price_error = _price_field(payload)
    if price_error is not None:
        return _error(price_error)
    return _levels_response(
        nifty_levels.add_level(
            context["session"],
            price,
            tag=payload.get("tag"),
            note=str(payload.get("note") or ""),
            spot=context.get("spot"),
            carry=(
                _as_bool(payload.get("carry"))
                if "carry" in payload
                else None
            ),
        ),
        context,
    )


@app.post("/api/nifty/levels/carry")
def api_nifty_levels_carry():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.set_carry(
            context["session"],
            str(payload.get("id") or ""),
            _as_bool(payload.get("carry")),
        ),
        context,
    )


@app.post("/api/nifty/levels/remove")
def api_nifty_levels_remove():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.remove_level(
            context["session"], str(payload.get("id") or "")
        ),
        context,
    )


@app.post("/api/nifty/levels/restore")
def api_nifty_levels_restore():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.restore_level(
            context["session"],
            str(payload.get("id") or ""),
            context["ladder"],
        ),
        context,
    )


@app.post("/api/nifty/levels/sync")
def api_nifty_levels_sync():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.sync_session(context["session"], context["ladder"]),
        context,
    )


@app.post("/api/nifty/levels/reset")
def api_nifty_levels_reset():
    payload = _payload()
    context, error = _levels_context(payload)
    if error is not None:
        return error
    return _levels_response(
        nifty_levels.reset_session(context["session"]),
        context,
    )


# ── Telegram notifications (NIFTY Live Desk CE/PE triggers) ────────────


@app.get("/api/telegram/status")
def api_telegram_status():
    return jsonify(
        {
            "ok": True,
            "telegram": telegram.telegram_status(),
            "notifier": nifty_notifier.status(),
            "scheduler": scheduler.status(),
            "log": telegram.recent_log(12),
        }
    )


@app.post("/api/telegram/test")
def api_telegram_test():
    result = telegram.send_test_message()
    code = 200 if result.get("ok") else 502
    return jsonify({"ok": bool(result.get("ok")), **result}), code


# ``nifty_notifier.check()`` has no stage/reason field, so these error-string
# prefixes are the only reliable markers that the de-dupe store (not Telegram)
# failed: an unreadable store is re-raised as ``StateReadError``, a failed write
# sets "Could not save notification state.".
_NOTIFIER_STATE_ERROR_MARKERS = (
    "StateReadError:",
    "Could not save notification state",
)


def _telegram_check_status(result: dict) -> int:
    """HTTP status for a ``nifty_notifier.check()`` result.

    The notifier reports ``ok=False`` for desk/data unavailability, notification
    state read/write failures and Telegram delivery failures:
    503 when the check failed before any trigger was parsed (desk/data down),
    500 for a de-dupe store failure, and 502 for a delivery failure (only
    possible once a trigger was parsed). Other notifier-internal errors are
    shaped like send errors, so they keep falling back to the trigger count.
    """
    if result.get("ok"):
        return 200
    error = str(result.get("error") or "")
    if error.startswith(_NOTIFIER_STATE_ERROR_MARKERS):
        return 500
    try:
        triggers = int(result.get("triggers") or 0)
    except (TypeError, ValueError):
        triggers = 0
    return 502 if triggers > 0 else 503


@app.post("/api/telegram/check")
def api_telegram_check():
    payload = _payload()
    check_kwargs = {"force": _as_bool(payload.get("force"))}
    if _as_bool(payload.get("dry_run")):
        check_kwargs["dry_run"] = True
    result = nifty_notifier.check(**check_kwargs)
    return (
        jsonify({"ok": bool(result.get("ok")), **result}),
        _telegram_check_status(result),
    )


@app.get("/api/telegram/config")
def api_telegram_config():
    return jsonify(json_safe(telegram_service.config_payload()))


@app.post("/api/telegram/config")
def api_telegram_config_save():
    settings, error = telegram_service.save_config(_payload())
    if error:
        return _error(error)
    return jsonify(
        {
            "ok": True,
            "settings": json_safe(settings),
            "config": json_safe(telegram_service.config_payload()),
        }
    )


@app.get("/api/telegram/preview")
def api_telegram_preview():
    footer = request.args.get("footer")
    footer_value = _as_bool(footer) if footer is not None else None
    payload = telegram_service.preview_messages(
        str(request.args.get("style") or "c1"),
        footer=footer_value,
        kind=str(request.args.get("kind") or "trigger"),
    )
    return jsonify(json_safe(payload))


@app.post("/api/telegram/sample")
def api_telegram_sample():
    payload = _payload()
    footer = payload.get("footer")
    result = telegram_service.send_sample(
        str(payload.get("style") or "c1"),
        str(payload.get("scenario") or "pe_block_curated"),
        footer=_as_bool(footer) if footer is not None else None,
        kind=str(payload.get("kind") or "trigger"),
    )
    code = 200 if result.get("ok") else 502
    return jsonify({"ok": bool(result.get("ok")), **json_safe(result)}), code


@app.post("/api/telegram/pause")
def api_telegram_pause():
    payload = _payload()
    if _as_bool(payload.get("resume")):
        settings, error = telegram_service.pause_notifications(resume=True)
    elif _as_bool(payload.get("until_day")):
        settings, error = telegram_service.pause_notifications(until_day=True)
    else:
        settings, error = telegram_service.pause_notifications(
            minutes=payload.get("minutes")
        )
    if error:
        return _error(error)
    return jsonify({"ok": True, "settings": json_safe(settings)})


# ── Errors ──────────────────────────────────────────────────────────────


@app.errorhandler(404)
def not_found(_error_value):
    if request.path.startswith("/api/"):
        return _error("Not found.", 404)
    return redirect(url_for("index"))


@app.errorhandler(413)
def request_too_large(_error_value):
    if request.path.startswith("/api/"):
        return _error("Request body is too large.", 413)
    return ("<h1>Request too large</h1><p>The body limit is 64 KB.</p>", 413)


@app.errorhandler(500)
def server_error(_error_value):
    if request.path.startswith("/api/"):
        # Flask logs the traceback (``handle_exception``) before this handler
        # runs; the client only gets a fixed message so internals never leak.
        return _error(_INTERNAL_ERROR, 500)
    return (
        "<h1>Internal error</h1><p>Check the Flask console for the traceback.</p>",
        500,
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    # The debug reloader spawns a second process; start the scheduler only in
    # the child so two daemon threads never poll the desk.
    if not debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        scheduler.start()
        from services import nifty_option_recorder
        nifty_option_recorder.start()
    print(f"\n  NSE Strategy Desk -> http://127.0.0.1:{port}\n")
    app.run(host="127.0.0.1", port=port, debug=debug, threaded=True)
