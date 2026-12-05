import json


def extract_rows(data):
    """Find a list of records in an API response. Returns (rows, columns); only scalar columns."""
    items = None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("results", "items", "data", "rows"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
        if items is None:
            lists = [v for v in data.values() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)]
            if len(lists) == 1:
                items = lists[0]
    if items is None:
        return [], []
    rows = [r for r in items if isinstance(r, dict)]
    columns = []
    for row in rows[:50]:
        for key, value in row.items():
            if key not in columns and not isinstance(value, (dict, list)):
                columns.append(key)
    return rows, columns[:12]


def cell_text(value, limit=200):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.6g}"
    text = json.dumps(value, default=str) if isinstance(value, (dict, list)) else str(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def pretty_json(data, limit=20000):
    text = json.dumps(data, indent=2, default=str)
    return text if len(text) <= limit else text[:limit] + "\n... (truncated)"


def to_table(data):
    rows, columns = extract_rows(data)
    if rows:
        return rows, columns
    if isinstance(data, dict) and data:
        return [{"field": k, "value": cell_text(v)} for k, v in data.items()], ["field", "value"]
    return [], []


def shape_connections(data):
    out = []
    for conn in (data or {}).get("results", []):
        account = conn.get("account") or {}
        out.append({
            "id": conn.get("id"), "label": conn.get("label"), "mode": conn.get("mode"),
            "status": account.get("status"), "equity": account.get("equity"),
            "buying_power": account.get("buying_power"), "last_synced": conn.get("last_synced"),
            "drift": len(conn.get("drift") or []), "error": conn.get("last_error"),
        })
    return out


def reply_text(data):
    if isinstance(data, dict):
        for key in ("reply", "response", "answer", "text", "message", "content"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return pretty_json(data)