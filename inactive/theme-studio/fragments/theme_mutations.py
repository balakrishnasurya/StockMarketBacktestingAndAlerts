# Extracted from services/theme.py — Theme Studio palette mutations.
# Restore into services/theme.py at the [inactive:studio-mutations] anchor and
# re-add set_palette/save_current_theme/delete_saved_theme/reset_theme/
# export_palette to __all__.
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
