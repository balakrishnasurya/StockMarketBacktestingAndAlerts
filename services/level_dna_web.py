"""Flask adapter; research logic lives in src and runs outside request threads."""
import io
import json
from datetime import timedelta

import pandas as pd
from flask import Blueprint, jsonify, request, send_file

from config import IST
from services.jobs import start_job
from src import pipeline

blueprint = Blueprint("level_dna", __name__)


@blueprint.get("/api/level-dna")
def latest():
    today = pd.Timestamp.now(tz=IST).date()
    with pipeline.REPORT_LOCK:
        path = pipeline.REPORTS_DIR / "summary.json"
        result = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    return jsonify(ok=True, result=result, defaults={"start": str(today - timedelta(days=90)), "end": str(today)})


@blueprint.post("/api/level-dna/run")
def run():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, error="Send a JSON object."), 400
    try:
        start, end, cfg = pipeline.validate_request(data.get("start"), data.get("end"), data.get("options"))
        offline = data.get("offline", False)
        if not isinstance(offline, bool):
            raise ValueError("offline must be a JSON boolean.")
    except (ValueError, TypeError) as exc:
        return jsonify(ok=False, error=str(exc)), 400
    if pipeline.RUN_LOCK.locked():
        return jsonify(ok=False, error="A Level DNA run is already active."), 409
    options = {key: cfg[key] for key in ("zone_mode", "fixed_tolerance", "atr_multiplier")}

    def runner(progress):
        result = pipeline.run_research(start, end, offline=offline, options=options, progress=progress)
        return {"best_detector": result["metadata"]["best_detector"], "touch_events": result["touch_events"]}

    return jsonify(ok=True, job=start_job("level_dna", "Level DNA research", runner)), 202


@blueprint.get("/api/level-dna/files/<name>")
def artifact(name):
    if name not in pipeline.ARTIFACTS or name == "summary.json":
        return jsonify(ok=False, error="Unknown report artifact."), 404
    with pipeline.REPORT_LOCK:
        path = pipeline.REPORTS_DIR / name
        if not path.exists():
            return jsonify(ok=False, error="Run the profiler first."), 404
        content = path.read_bytes()
    response = send_file(io.BytesIO(content), download_name=name, as_attachment=request.args.get("download") == "1")
    response.headers["Cache-Control"] = "no-store"
    if name.endswith(".html"):
        response.headers["Content-Security-Policy"] = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; sandbox allow-scripts"
    return response
