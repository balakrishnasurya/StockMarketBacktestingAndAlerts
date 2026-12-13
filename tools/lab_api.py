"""Minimal local Phase 2 Lab API client (UTF-8 safe, no external deps)."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:5000"


def _request(method: str, path: str, payload: dict | None = None) -> dict:
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise SystemExit(f"HTTP {exc.code} {method} {path}: {body}") from None


def get(path: str) -> dict:
    return _request("GET", path)


def post(path: str, payload: dict) -> dict:
    return _request("POST", path, payload)


if __name__ == "__main__":
    print(json.dumps(get(sys.argv[1] if len(sys.argv) > 1 else "/api/phase2-lab"), indent=1)[:2000])
