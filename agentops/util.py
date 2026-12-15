import csv
import json
import re

FENCE = chr(96) * 3


def money(v):
    try:
        return "$" + format(float(v), ",.2f")
    except (TypeError, ValueError):
        return str(v)


def template_vars(rec):
    """Record fields plus a few derived helpers that templates and prompts can use."""
    out = dict(rec)
    name = rec.get("name", "")
    out["first"] = name.split(" ")[0] if name else ""
    for k in ("balance", "order_total"):
        if k in rec and rec[k] != "":
            out[k + "_fmt"] = money(rec[k])
    return out


_FIELD_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def fill(text, rec):
    """Replace {name} with the record field or helper of that name; unknown names become empty.

    Only plain names are substituted: no attribute access, indexing or format specs."""
    values = template_vars(rec)
    return _FIELD_RE.sub(lambda m: str(values.get(m.group(1), "")), text or "")


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def flags_of(rec):
    return {f.strip().lower() for f in (rec.get("flags") or "").split(";") if f.strip()}


def when_ok(cond, rec):
    """Tiny condition language used by rules, escalation triggers and templates.

    cond keys: field + one of equals / not_equals / in / gt / lt / contains_any.
    A list of conditions means all must hold. None means always.
    """
    if not cond:
        return True
    if isinstance(cond, list):
        return all(when_ok(c, rec) for c in cond)
    field = cond.get("field")
    val = rec.get(field, "")
    sval = str(val).strip().lower()
    if "equals" in cond:
        return sval == str(cond["equals"]).lower()
    if "not_equals" in cond:
        return sval != str(cond["not_equals"]).lower()
    if "in" in cond:
        return sval in [str(x).lower() for x in cond["in"]]
    if "gt" in cond or "lt" in cond:
        try:
            num = float(val)
        except (TypeError, ValueError):
            return False
        if "gt" in cond and not num > float(cond["gt"]):
            return False
        if "lt" in cond and not num < float(cond["lt"]):
            return False
        return True
    if "contains_any" in cond:
        if field == "flags":
            return bool(flags_of(rec) & {x.lower() for x in cond["contains_any"]})
        return any(str(x).lower() in sval for x in cond["contains_any"])
    raise ValueError("unknown condition: %r" % (cond,))


def parse_json_reply(text):
    """Pull the first JSON object out of a model reply (handles code fences)."""
    if text is None:
        raise ValueError("empty reply")
    t = text.strip().replace(FENCE + "json", "").replace(FENCE, "")
    start = t.find("{")
    end = t.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in reply")
    return json.loads(t[start : end + 1])


def summarize(rec, keys, limit=180):
    parts = []
    for k in keys:
        if rec.get(k, "") != "":
            parts.append("%s=%s" % (k, rec[k]))
    s = ", ".join(parts)
    return s if len(s) <= limit else s[: limit - 1] + "…"
