SITE_ANALYTICS_MAX_CODE_LENGTH = 10000


def normalize_site_analytics(value):
    if not isinstance(value, dict):
        return {"enabled": False, "code": ""}
    enabled = value.get("enabled", False)
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() in ("1", "true", "yes", "on")
    else:
        enabled = bool(enabled)
    code = value.get("code", "")
    if not isinstance(code, str):
        code = ""
    code = code.replace("\x00", "").strip()[:SITE_ANALYTICS_MAX_CODE_LENGTH]
    return {"enabled": enabled, "code": code}


def public_site_analytics(value):
    data = normalize_site_analytics(value)
    if not data["enabled"]:
        data["code"] = ""
    return data
