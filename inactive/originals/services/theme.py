"""Theme engine: curated palettes, derived colours, saved themes and CSS vars.

Preferences live in ``state/ui_prefs.json`` (the file the original app
used), so an existing theme survives the rewrite.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from config import STATE_DIR
from services.common import read_json, write_json

UI_PREFS_FILE = STATE_DIR / "ui_prefs.json"

THEME_PRESETS: dict[str, dict] = {
    # Terminal atmospheres from the reference NIFTY desk.
    "Midnight Terminal": {
        "bg": "#060b17",
        "surface": "#111a2e",
        "accent": "#38bdf8",
        "glow": "#a855f7",
        "text": "#f1f5f9",
    },
    "Cyber Terminal": {
        "bg": "#051014",
        "surface": "#0d1d24",
        "accent": "#2dd4bf",
        "glow": "#c084fc",
        "text": "#e6f4f1",
    },
    "Daylight Terminal": {
        "bg": "#eef2f7",
        "surface": "#ffffff",
        # WCAG AA: #0284c7 is only 4.10:1 as text on the white card; #0369a1 is 5.93:1.
        "accent": "#0369a1",
        "glow": "#9333ea",
        "text": "#0f172a",
    },
    "Midnight Emerald": {"bg": "#070b14", "accent": "#10b981", "glow": "#38bdf8", "text": "#f1f5f9"},
    "Ocean Sapphire": {"bg": "#050d1c", "accent": "#38bdf8", "glow": "#22d3ee", "text": "#eef6ff"},
    "Royal Violet": {"bg": "#0a0714", "accent": "#a78bfa", "glow": "#f472b6", "text": "#f6f2ff"},
    "Sunset Amber": {"bg": "#0c0803", "accent": "#f59e0b", "glow": "#fb923c", "text": "#fff7ed"},
    "Crimson Rose": {"bg": "#10050a", "accent": "#fb7185", "glow": "#f472b6", "text": "#fff1f2"},
    "Graphite Mono": {"bg": "#0a0a0c", "accent": "#94a3b8", "glow": "#64748b", "text": "#f4f4f5"},
}

CUSTOM_THEME = "Custom"

ATMOSPHERE_PRESETS = {
    "midnight": "Midnight Terminal",
    "cyber": "Cyber Terminal",
    "daylight": "Daylight Terminal",
}

ATMOSPHERE_LABELS = {
    "midnight": "Midnight",
    "cyber": "Cyber",
    "daylight": "Daylight",
}

THEME_DEFAULTS: dict[str, Any] = {
    "preset": "Midnight Terminal",
    "bg": "#060b17",
    "surface": "#111a2e",
    "accent": "#38bdf8",
    "glow": "#a855f7",
    "text": "#f1f5f9",
    "ambient": True,
    "compact": False,
    "hover_sidebar": True,
    "saved_themes": {},
}


# ── Colour maths ────────────────────────────────────────────────────────


def parse_hex(value: str) -> tuple[int, int, int]:
    text = str(value or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        return (15, 23, 42)
    try:
        return tuple(int(text[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (15, 23, 42)


def is_hex_color(value: Any) -> bool:
    text = str(value or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        return False
    try:
        int(text, 16)
        return True
    except ValueError:
        return False


def clean_hex(value: Any, fallback: str) -> str:
    if is_hex_color(value):
        text = str(value).strip()
        return text if text.startswith("#") else f"#{text}"
    return fallback


def hex_to_rgb(value: str) -> str:
    r, g, b = parse_hex(value)
    return f"{r},{g},{b}"


def mix_hex(base: str, other: str, ratio: float) -> str:
    ratio = max(0.0, min(1.0, float(ratio)))
    b1, b2 = parse_hex(base), parse_hex(other)
    mixed = tuple(round(b1[i] + (b2[i] - b1[i]) * ratio) for i in range(3))
    return "#" + "".join(f"{c:02x}" for c in mixed)


def surface_for(bg: str) -> str:
    return mix_hex(bg, "#ffffff", 0.055)


def relative_luminance(value: str) -> float:
    channels = []
    for raw in parse_hex(value):
        channel = raw / 255.0
        channels.append(channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(foreground: str, background: str) -> float:
    lum1, lum2 = relative_luminance(foreground), relative_luminance(background)
    lighter, darker = max(lum1, lum2), min(lum1, lum2)
    return (lighter + 0.05) / (darker + 0.05)


# ── Preference load / save ──────────────────────────────────────────────


def sanitize_theme_spec(spec: Any) -> dict:
    """Validate one saved palette, filling in sensible derived values."""
    if not isinstance(spec, dict):
        return {}
    bg = clean_hex(spec.get("bg"), THEME_DEFAULTS["bg"])
    accent = clean_hex(spec.get("accent"), THEME_DEFAULTS["accent"])
    return {
        "bg": bg,
        "surface": clean_hex(spec.get("surface"), surface_for(bg)),
        "accent": accent,
        "glow": clean_hex(spec.get("glow"), accent),
        "text": clean_hex(spec.get("text"), THEME_DEFAULTS["text"]),
    }


def load_ui_prefs() -> dict:
    """Load appearance preferences saved in state/ui_prefs.json."""
    prefs = dict(THEME_DEFAULTS)
    prefs["saved_themes"] = {}
    data = read_json(UI_PREFS_FILE, {})
    if isinstance(data, dict):
        for key in THEME_DEFAULTS:
            if key in data:
                prefs[key] = data[key]
        saved = data.get("saved_themes")
        if isinstance(saved, dict):
            cleaned = {}
            for name, spec in saved.items():
                clean_name = str(name or "").strip()
                clean_spec = sanitize_theme_spec(spec)
                if clean_name and clean_spec and clean_name not in THEME_PRESETS:
                    cleaned[clean_name] = clean_spec
            prefs["saved_themes"] = cleaned

    prefs["bg"] = clean_hex(prefs.get("bg"), THEME_DEFAULTS["bg"])
    prefs["surface"] = clean_hex(prefs.get("surface"), "") or surface_for(prefs["bg"])
    prefs["accent"] = clean_hex(prefs.get("accent"), THEME_DEFAULTS["accent"])
    prefs["glow"] = clean_hex(prefs.get("glow"), prefs["accent"])
    prefs["text"] = clean_hex(prefs.get("text"), THEME_DEFAULTS["text"])
    prefs["ambient"] = bool(prefs.get("ambient", True))
    prefs["compact"] = bool(prefs.get("compact", False))
    prefs["hover_sidebar"] = bool(prefs.get("hover_sidebar", True))

    valid_names = theme_names(prefs)
    if prefs.get("preset") not in valid_names:
        prefs["preset"] = THEME_DEFAULTS["preset"]
    return prefs


def save_ui_prefs(prefs: dict) -> None:
    """Persist appearance preferences (atomic, skipping no-op writes)."""
    current = read_json(UI_PREFS_FILE, None)
    if current == prefs:
        return
    write_json(UI_PREFS_FILE, prefs)


def theme_names(prefs: dict | None = None) -> list[str]:
    prefs = prefs or load_ui_prefs()
    names = list(THEME_PRESETS)
    names.extend(name for name in (prefs.get("saved_themes") or {}) if name not in THEME_PRESETS)
    names.append(CUSTOM_THEME)
    return names


def theme_spec_for(name: str) -> dict:
    if name in THEME_PRESETS:
        return sanitize_theme_spec(THEME_PRESETS[name])
    prefs = load_ui_prefs()
    saved = prefs.get("saved_themes") or {}
    if name in saved:
        return sanitize_theme_spec(saved[name])
    return {}


def active_theme() -> dict:
    """Resolve the live palette into every derived colour the CSS uses."""
    prefs = load_ui_prefs()
    bg = prefs["bg"]
    surface = prefs["surface"]
    accent = prefs["accent"]
    glow = prefs["glow"]
    text = prefs["text"]
    preset_name = prefs.get("preset") if prefs.get("preset") in theme_names(prefs) else CUSTOM_THEME

    mode = "light" if relative_luminance(bg) > 0.55 else "dark"
    light = mode == "light"
    if preset_name == "Cyber Terminal":
        atmosphere = "cyber"
    elif preset_name == "Daylight Terminal" or (light and preset_name == CUSTOM_THEME):
        atmosphere = "daylight"
    else:
        atmosphere = "midnight"

    # Light-theme semantic colours are the *text* colours of the desk's PASS /
    # BLOCK / warn / info states, so they must clear WCAG AA 4.5:1 against the
    # white card and the #f1f5f9 control surface. The previous light values
    # (#10b981 green, #d97706 amber, #0284c7 accent) measured 2.5-4.1:1.
    semantic = {
        "green": "#065f46" if light else "#10b981",
        "green_soft": "#047857" if light else "#34d399",
        "red": "#9f1239" if light else "#f43f5e",
        "red_soft": "#be123c" if light else "#fb7185",
        "amber": "#92400e" if light else "#f59e0b",
        "amber_soft": "#a34d0a" if light else "#fbbf24",
        "purple": "#9333ea" if light else "#b07af7",
        "purple_soft": "#7e22ce" if light else "#c084fc",
        "sky": accent,
    }

    control = mix_hex(surface, accent, 0.10) if not light else "#f1f5f9"
    control_hover = mix_hex(surface, accent, 0.18) if not light else "#e2e8f0"
    chart_bg = mix_hex(bg, "#ffffff", 0.02) if not light else "#f8fafc"

    theme = {
        "preset": preset_name,
        "mode": mode,
        "atmosphere": atmosphere,
        "bg": bg,
        "accent": accent,
        "glow": glow,
        "surface": surface,
        "surface2": mix_hex(bg, "#ffffff", 0.028),
        "panel": mix_hex(bg, "#ffffff", 0.038),
        "accent2": mix_hex(accent, "#ffffff", 0.22),
        "accent3": mix_hex(accent, "#ffffff", 0.46),
        "text": text,
        "text_strong": text,
        "text_soft": mix_hex(text, surface, 0.16),
        "muted": mix_hex(text, surface, 0.38),
        # `--muted2` / `--text-dim` is used for small informational text
        # (timestamps, chain markers, footer, phase detail). At 0.66 the light
        # theme measured 2.17:1 and the dark themes 2.88-2.92:1; these ratios
        # keep every atmosphere >= 4.5:1 on both the card and control surfaces.
        "muted2": mix_hex(text, surface, 0.36 if light else 0.42),
        "on_accent": "#0b1220" if relative_luminance(accent) >= 0.30 else "#f8fafc",
        "ambient": bool(prefs.get("ambient", True)),
        "compact": bool(prefs.get("compact", False)),
        "hover_sidebar": bool(prefs.get("hover_sidebar", True)),
        "card": surface,
        "card_border": "rgba(148,163,184,0.28)" if light else "rgba(148,163,184,0.16)",
        "control": control,
        "control_hover": control_hover,
        "control_border": "rgba(148,163,184,0.35)" if light else "rgba(148,163,184,0.20)",
        "chart_bg": chart_bg,
        "chart_grid": "rgba(71,85,105,0.12)" if light else "rgba(148,163,184,0.08)",
        "chart_axis": "#f1f5f9" if light else "rgba(15,23,42,0.75)",
        "shadow_rgb": "148,163,184" if light else "2,6,23",
        "backdrop_rgb": "15,23,42" if light else "2,6,23",
        "semantic": semantic,
    }
    theme["contrast"] = round(contrast_ratio(text, bg), 2)
    theme["saved_themes"] = prefs.get("saved_themes") or {}
    theme["names"] = theme_names(prefs)
    theme["rgb"] = {
        "bg": hex_to_rgb(bg),
        "surface": hex_to_rgb(surface),
        "accent": hex_to_rgb(accent),
        "glow": hex_to_rgb(glow),
        "text": hex_to_rgb(text),
    }
    return theme


def theme_css_vars(theme: dict | None = None) -> str:
    """`:root { --... }` string embedded in the page <head>."""
    t = theme or active_theme()
    light = t.get("mode") == "light"
    semantic = t.get("semantic") or {}
    lines = [
        f"--bg: {t['bg']};",
        f"--bg-rgb: {t['rgb']['bg']};",
        f"--surface: {t['surface']};",
        f"--surface-rgb: {t['rgb']['surface']};",
        f"--surface-2: {t['surface2']};",
        f"--panel: {t['panel']};",
        f"--accent: {t['accent']};",
        f"--accent-rgb: {t['rgb']['accent']};",
        f"--accent-2: {t['accent2']};",
        f"--accent-3: {t['accent3']};",
        f"--glow: {t['glow']};",
        f"--glow-rgb: {t['rgb']['glow']};",
        f"--text: {t['text']};",
        f"--text-strong: {t['text_strong']};",
        f"--text-soft: {t['text_soft']};",
        f"--muted: {t['muted']};",
        f"--muted2: {t['muted2']};",
        f"--on-accent: {t['on_accent']};",
        # Terminal design tokens
        f"--text-main: {t['text']};",
        f"--text-muted: {t['muted']};",
        f"--text-dim: {t['muted2']};",
        f"--card-bg: {t['card']};",
        f"--card-border: {t['card_border']};",
        f"--control-bg: {t['control']};",
        f"--control-hover: {t['control_hover']};",
        f"--control-border: {t['control_border']};",
        f"--chart-bg: {t['chart_bg']};",
        f"--chart-grid: {t['chart_grid']};",
        f"--chart-axis-bg: {t['chart_axis']};",
        f"--chart-border: rgba(var(--accent-rgb), {0.32 if light else 0.22});",
        f"--pos: {semantic.get('green', '#10b981')};",
        f"--pos-soft: {semantic.get('green_soft', '#34d399')};",
        f"--neg: {semantic.get('red', '#f43f5e')};",
        f"--neg-soft: {semantic.get('red_soft', '#fb7185')};",
        f"--warn: {semantic.get('amber', '#f59e0b')};",
        f"--warn-soft: {semantic.get('amber_soft', '#fbbf24')};",
        f"--violet: {semantic.get('purple', '#a855f7')};",
        f"--violet-soft: {semantic.get('purple_soft', '#c084fc')};",
        f"--info: {semantic.get('sky', '#38bdf8')};",
        f"--shadow-rgb: {t['shadow_rgb']};",
        f"--backdrop-rgb: {t['backdrop_rgb']};",
        f"--grid-dot: rgba(var(--accent-rgb), {0.10 if light else 0.055});",
        f"--aurora-1: rgba(var(--accent-rgb), {0.08 if light else 0.08});",
        f"--aurora-2: rgba(var(--glow-rgb), {0.06 if light else 0.08});",
    ]
    return ":root{" + "".join(lines) + "}"


# ── Mutations used by the studio API ───────────────────────────────────


def _current_palette() -> dict:
    prefs = load_ui_prefs()
    return {key: prefs[key] for key in ("preset", "bg", "surface", "accent", "glow", "text", "ambient", "compact", "hover_sidebar", "saved_themes")}


def set_palette(payload: dict, *, preset: str | None = None) -> dict:
    """Apply a palette patch and persist it. Edits promote to 'Custom'."""
    prefs = load_ui_prefs()
    bg = clean_hex(payload.get("bg"), prefs["bg"])
    prefs["bg"] = bg
    prefs["surface"] = clean_hex(payload.get("surface"), surface_for(bg))
    prefs["accent"] = clean_hex(payload.get("accent"), prefs["accent"])
    prefs["glow"] = clean_hex(payload.get("glow"), prefs["accent"])
    prefs["text"] = clean_hex(payload.get("text"), prefs["text"])
    if preset is not None:
        prefs["preset"] = preset
    elif any(key in payload for key in ("bg", "surface", "accent", "glow", "text")):
        prefs["preset"] = CUSTOM_THEME
    for key in ("ambient", "compact", "hover_sidebar"):
        if key in payload:
            prefs[key] = bool(payload[key])
    save_ui_prefs(prefs)
    return active_theme()


def apply_named_theme(name: str) -> dict:
    spec = theme_spec_for(name)
    prefs = load_ui_prefs()
    if name == CUSTOM_THEME:
        prefs["preset"] = CUSTOM_THEME
    elif spec:
        for key in ("bg", "surface", "accent", "glow", "text"):
            prefs[key] = spec[key]
        prefs["preset"] = name
    save_ui_prefs(prefs)
    return active_theme()


def save_current_theme(name: str) -> tuple[bool, str]:
    name = str(name or "").strip()[:30]
    if not name:
        return False, "Give the theme a name first."
    if name in THEME_PRESETS or name == CUSTOM_THEME:
        return False, f"“{name}” is a reserved palette name. Pick another name."
    prefs = load_ui_prefs()
    prefs["saved_themes"] = dict(prefs.get("saved_themes") or {})
    prefs["saved_themes"][name] = {
        key: prefs[key] for key in ("bg", "surface", "accent", "glow", "text")
    }
    prefs["preset"] = name
    save_ui_prefs(prefs)
    return True, f"Saved “{name}”."


def delete_saved_theme(name: str) -> tuple[bool, str]:
    prefs = load_ui_prefs()
    saved = dict(prefs.get("saved_themes") or {})
    if name not in saved:
        return False, f"“{name}” is not a saved theme."
    saved.pop(name, None)
    prefs["saved_themes"] = saved
    if prefs.get("preset") == name:
        prefs["preset"] = CUSTOM_THEME
    save_ui_prefs(prefs)
    return True, f"Deleted “{name}”."


def reset_theme() -> dict:
    spec = THEME_PRESETS["Midnight Terminal"]
    prefs = load_ui_prefs()
    prefs.update(
        {
            "preset": "Midnight Terminal",
            "bg": spec["bg"],
            "surface": spec["surface"],
            "accent": spec["accent"],
            "glow": spec["glow"],
            "text": spec["text"],
            "ambient": True,
            "compact": False,
            "hover_sidebar": True,
        }
    )
    save_ui_prefs(prefs)
    return active_theme()


def export_palette() -> dict:
    prefs = load_ui_prefs()
    return {key: prefs[key] for key in ("bg", "surface", "accent", "glow", "text")}


__all__ = [
    "THEME_PRESETS",
    "CUSTOM_THEME",
    "THEME_DEFAULTS",
    "ATMOSPHERE_PRESETS",
    "ATMOSPHERE_LABELS",
    "load_ui_prefs",
    "save_ui_prefs",
    "active_theme",
    "theme_css_vars",
    "theme_names",
    "theme_spec_for",
    "set_palette",
    "apply_named_theme",
    "save_current_theme",
    "delete_saved_theme",
    "reset_theme",
    "export_palette",
    "contrast_ratio",
    "hex_to_rgb",
]
