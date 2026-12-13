"""Never repeat the name of a private repository in generated text, caches or logs."""
import json


def mentions(text, names):
    low = str(text).lower()
    return any(n in low for n in names)


def redact(prop, names):
    """Drop any proposal part that mentions a private repository. Returns (prop, notes)."""
    notes = []
    if not names:
        return prop, notes
    for key in ("description", "summary"):
        if prop.get(key) and mentions(prop[key], names):
            prop[key] = "" if key == "summary" else None
            notes.append(f"dropped {key}: mentions a private repository")
    keep = [f for f in prop.get("faq", []) if not mentions(json.dumps(f), names)]
    if len(keep) != len(prop.get("faq", [])):
        notes.append("dropped FAQ items that mention a private repository")
    prop["faq"] = keep
    prop["topics"] = [t for t in prop.get("topics", []) if not mentions(t, names)]
    return prop, notes


def scrub(cache, log, names):
    """Remove cached model outputs and README previews that mention a private repository. Returns counts."""
    n = 0
    for k in [k for k, v in cache.items() if mentions(json.dumps(v), names)]:
        del cache[k]
        n += 1
    m = 0
    for e in log:
        r = e.get("readme") or {}
        if r.get("preview") and mentions(r["preview"], names):
            r["preview"] = "(removed: mentioned a private repository)"
            m += 1
    return n, m
