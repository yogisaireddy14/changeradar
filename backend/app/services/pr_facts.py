"""PR-specific evidence extraction.

Every fact produced here is derived from *this* pull/merge request: the base-branch
and PR-head versions of each changed file plus the unified diff. Facts carry the
file, symbol and line they came from so that every downstream statement (summary,
impact, risk signal, test, release recommendation) can cite them.

Nothing here is a template: a fact exists only if it was observed in the PR.
Non-Python parsing is lexical; facts say so via ``analysis_kind``.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath

from app.services.code_structure import extract_structure, is_source_file

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


@dataclass
class Fact:
    kind: str
    file: str
    detail: str
    symbol: str | None = None
    line: int | None = None
    data: dict = field(default_factory=dict)
    id: str = ""

    def dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- symbols
_CONST = re.compile(r"(?:static\s+final|const|final)\s+(?:[\w<>]+\s+)?([A-Z][A-Z0-9_]+)\s*=\s*(\"[^\"]*\"|'[^']*'|\d+)\s*;?")
_JS_ROUTE = re.compile(r"(?:app|router)\.(get|post|put|patch|delete)\s*\(\s*['\"`]([^'\"`]+)")
# Inline route registrations: Go Gin/Echo/chi (r.GET("/x", func...)) and ASP.NET Core minimal APIs (app.MapGet("/x", ...)).
_GO_ROUTE = re.compile(r"\b\w+\.(GET|POST|PUT|PATCH|DELETE|Get|Post|Put|Patch|Delete)\(\s*\"([^\"]+)\"")
_CS_ROUTE = re.compile(r"\.Map(Get|Post|Put|Patch|Delete)\(\s*\"([^\"]+)\"")


def _inline_routes(path: str, source: str) -> list[tuple[str, str, int]]:
    ext = PurePosixPath(path).suffix.lower()
    pattern = _GO_ROUTE if ext == ".go" else _CS_ROUTE if ext == ".cs" else None
    if pattern is None or not source:
        return []
    return [(m.group(1).upper(), m.group(2), source[:m.start()].count("\n") + 1) for m in pattern.finditer(source)]


def _inline_constants(source: str) -> str:
    """Replace NAME constants by their literal values so constant inlining is not a semantic change."""
    consts = {m.group(1): m.group(2).replace("'", '"') for m in _CONST.finditer(source)}
    out = _CONST.sub("", source)
    for name, value in consts.items():
        out = re.sub(rf"\b{name}\b", value, out)
    return out


def _symbol_table(source: str, path: str) -> list[dict]:
    """Ordered code units: {name, line (declaration), start (first annotation line)}.

    JS/TS route registrations are units too (``POST /login/ handler``) because Express
    handlers are frequently inline arrow functions with no symbol of their own.
    """
    if not source:
        return []
    struct = extract_structure(path, source)
    lines = source.splitlines()
    units = [
        {"name": s["name"], "line": s["line"]}
        for s in struct["symbols"]
        if s.get("line") and s["kind"] not in {"class", "interface", "struct", "enum", "trait"}
    ]
    if PurePosixPath(path).suffix.lower() in {".js", ".jsx", ".ts", ".tsx"}:
        for m in _JS_ROUTE.finditer(source):
            units.append({"name": f"{m.group(1).upper()} {m.group(2)} handler", "line": source[:m.start()].count("\n") + 1})
    for method, route, line in _inline_routes(path, source):  # inline Go/C# handlers are units of their own
        units.append({"name": f"{method} {route} handler", "line": line})
        units = [u for u in units if not (u["name"] == "main" and u["line"] < line and PurePosixPath(path).suffix.lower() == ".go")] or units
    units = list({(u["name"], u["line"]): u for u in units}.values())  # several patterns can match one declaration
    units.sort(key=lambda u: u["line"])
    counts: dict[str, int] = {}
    declaration_lines = {u["line"] for u in units}
    for u in units:
        start = u["line"] - 1
        # walk back over annotation-only lines; a line that declares another unit (one-line methods) is not ours
        while start > 0 and lines[start - 1].strip().startswith(("@", "#[", "[")) and start not in declaration_lines:
            start -= 1
        u["start"] = start + 1
        counts[u["name"]] = counts.get(u["name"], 0) + 1
        if counts[u["name"]] > 1:  # overloads: key by ordinal so line shifts do not look like add/remove
            u["name"] = f"{u['name']}#{counts[u['name']]}"
    return units


def _symbol_bodies(source: str, path: str) -> dict[str, str]:
    """Map unit name -> normalized body (constants inlined, comments and whitespace removed)."""
    units = _symbol_table(source, path)
    if not units:
        return {}
    lines = source.splitlines()
    bodies: dict[str, str] = {}
    for i, u in enumerate(units):
        end = units[i + 1]["start"] - 1 if i + 1 < len(units) else len(lines)
        text = "\n".join(lines[u["start"] - 1:end])
        text = re.sub(r"(?m)//[^\n]*|^\s*#[^\n]*", "", text)
        bodies[u["name"]] = re.sub(r"\s+", "", _inline_constants(text) if source else text)
    # Constants live outside units; inline them using the whole file.
    consts = {m.group(1): m.group(2).replace("'", '"') for m in _CONST.finditer(source)}
    for name, body in bodies.items():
        for c, v in consts.items():
            body = re.sub(rf"\b{c}\b", re.sub(r"\s+", "", v), body)
        bodies[name] = body
    return bodies


def _symbol_lines(source: str, path: str) -> dict[str, int]:
    """Unit name -> first line (including annotations), used for attributing diff lines."""
    return {u["name"]: u["start"] for u in _symbol_table(source, path)}


# --------------------------------------------------------------------------- routes
_JAVA_CLASS_PREFIX = re.compile(r"@RequestMapping\s*\(\s*(?:value\s*=\s*|path\s*=\s*)?['\"]([^'\"]+)['\"]\s*\)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+)?(?:final\s+)?class\b")
_EXPRESS_PREFIX = re.compile(r"app\.use\s*\(\s*['\"`]([^'\"`]+)['\"`]\s*,\s*(\w+)")
_FASTAPI_PREFIX = re.compile(r"APIRouter\s*\([^)]*prefix\s*=\s*['\"]([^'\"]+)['\"]")


def _join(prefix: str, route: str) -> str:
    if not prefix:
        return route or "/"
    return "/" + "/".join(p.strip("/") for p in (prefix, route) if p and p.strip("/"))


def routes_with_handlers(path: str, source: str) -> list[dict]:
    """Endpoints with full path (class/router prefix applied) and handler symbol."""
    if not source:
        return []
    ext = PurePosixPath(path).suffix.lower()
    prefix = ""
    if ext in {".java", ".kt"}:
        m = _JAVA_CLASS_PREFIX.search(source)
        prefix = m.group(1) if m else ""
    elif ext == ".py":
        m = _FASTAPI_PREFIX.search(source)
        prefix = m.group(1) if m else ""
    struct = extract_structure(path, source)
    symbols = sorted([s for s in struct["symbols"] if s.get("line")], key=lambda s: s["line"])
    lines = source.splitlines()
    out = []
    for ref in struct["api_references"]:
        if ref["method"] == "ANY" and ext in {".java", ".kt"} and prefix and ref["path"] == prefix:
            continue  # class-level mapping, not an endpoint
        handler = None
        table = re.search(rf"['\"`]{ref['method']}\s+{re.escape(ref['path'])}['\"`]\s*:\s*([A-Za-z_$][\w$]*)", lines[ref["line"] - 1]) if ref["line"] <= len(lines) else None
        if table:
            handler, middleware = table.group(1), []
        elif ext in {".js", ".jsx", ".ts", ".tsx"}:
            # Express: last identifier/arrow on the registration line(s) is the handler.
            seg = "\n".join(lines[ref["line"] - 1: ref["line"] + 2])
            names = re.findall(r",\s*([A-Za-z_$][\w$]*)\s*(?=[,)])", seg)
            handler = names[-1] if names and not re.search(r"\basync\b|=>", seg.split(",")[-1][:30]) else "inline handler"
            middleware = names[:-1] if handler != "inline handler" else names
        else:
            middleware = []
            nxt = next((s for s in symbols if s["line"] >= ref["line"] and s["kind"] in {"method", "function", "func"}), None)
            handler = nxt["name"] if nxt else None
        out.append({
            "method": ref["method"], "path": _join(prefix, ref["path"]), "raw_path": ref["path"],
            "line": ref["line"], "handler": handler, "middleware": middleware,
        })
    if not out:
        for method, route, line in _inline_routes(path, source):
            out.append({"method": method, "path": route, "raw_path": route, "line": line, "handler": f"{method} {route} handler", "middleware": []})
    return out


# --------------------------------------------------------------------------- line level
_CALL_PATTERNS = [
    (r"\.uri\s*\(\s*([^)]+)\)", "http_client_uri"),
    (r"(?:restTemplate|webClient|restClient)\.\w+\s*\(\s*([^,)]+)", "spring_http_client"),
    (r"\bfetch\s*\(\s*([^,)]+)", "fetch"),
    (r"\baxios\.(?:get|post|put|patch|delete)\s*\(\s*([^,)]+)", "axios"),
    (r"\b(?:requests|httpx|client)\.(?:get|post|put|patch|delete)\s*\(\s*([^,)]+)", "python_http"),
    # Service-client helpers, e.g. call(SERVICE, "payment-service", "POST", "/api/payments/charge", {...})
    (r"\b\w+\s*\([^()]*?['\"`](/api/[^'\"`\s]+)['\"`]", "http_helper"),
]
_CONFIG_PATTERNS = [
    (r"@Value\s*\(\s*\"\$\{([^}:]+)(?::([^}]*))?\}\"", "spring_property"),
    (r"process\.env\.([A-Z0-9_]+)", "env"),
    (r"(?:os\.getenv|os\.environ\.get|System\.getenv)\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]", "env"),
    (r"os\.environ\[['\"]([A-Za-z0-9_]+)['\"]\]", "env"),
]
_STATUS_PATTERNS = [
    (r"\.status\s*\(\s*(\d{3})\s*\)", "explicit_status"),
    (r"HttpStatus\.([A-Z_]+)", "spring_status"),
    (r"status_code\s*=\s*(\d{3})", "python_status"),
    (r"ResponseEntity\.(badRequest|notFound|ok|status|unprocessableEntity|internalServerError)\b", "spring_response_entity"),
    (r"return\s*\[\s*(\d{3})\s*,", "tuple_status"),
]
_EXCEPTION_PATTERNS = [
    (r"throw\s+new\s+([A-Z]\w*(?:Exception|Error))\s*\(\s*(?:\"([^\"]*)\")?", "throw"),
    (r"raise\s+([A-Z]\w*(?:Exception|Error))\s*\(\s*(?:status_code\s*=\s*(\d{3}))?", "raise"),
]
_SECRET_LITERAL = re.compile(r"""(?:jwt\.(sign|verify)|sign|verify)\s*\([^)]*?,\s*(['"][^'"]{4,}['"]|process\.env\.\w+|os\.getenv\([^)]*\)|\w+)""")


def _diff_lines(patch: str) -> list[tuple[str, int | None, str]]:
    """(sign, head_line_number, text) for every +/- line of a unified diff."""
    out, new_ln = [], 0
    for raw in (patch or "").splitlines():
        if raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            new_ln = int(m.group(1)) - 1 if m else 0
            continue
        if raw.startswith(("+++", "---", "diff --git", "index ")):
            continue
        if raw.startswith("+"):
            new_ln += 1
            out.append(("+", new_ln, raw[1:]))
        elif raw.startswith("-"):
            out.append(("-", None, raw[1:]))
        else:
            new_ln += 1
    return out


def _enclosing(symbol_lines: dict[str, int], line: int | None) -> str | None:
    if not line:
        return None
    best = None
    for name, ln in symbol_lines.items():
        if ln <= line and (best is None or ln > symbol_lines[best]):
            best = name
    return best


def _clean_call_target(expr: str) -> str:
    expr = expr.strip()
    parts = re.findall(r"['\"`]([^'\"`]*)['\"`]|([A-Za-z_][\w.]*)", expr)
    out = []
    for lit, ident in parts:
        if lit:
            out.append(lit)
        elif ident:
            out.append("{" + ident + "}")
    return "".join(out) or expr[:120]


def _request_fields(text: str) -> list[str]:
    fields = re.findall(r"""(?:payload|body|request|req|data|dto)\.get\(\s*['"]([\w-]+)['"]""", text)
    fields += re.findall(r"""request\.body\.([A-Za-z_]\w*)|req\.body\.([A-Za-z_]\w*)""", text)
    fields += re.findall(r"""(?<![\w.])body\.([A-Za-z_]\w*)""", text)
    fields += re.findall(r"""(?<![\w.])(?:req|payload)\.([a-z_]\w*)(?=\s*(?:[),;=!<>]|$))""", text)
    for group in re.findall(r"const\s*\{([^}]+)\}\s*=\s*(?:request|req)\.body", text):
        fields += [f.strip().split(":")[0] for f in group.split(",")]
    flat = []
    for f in fields:
        if isinstance(f, tuple):
            flat += [x for x in f if x]
        elif f:
            flat.append(f)
    return list(dict.fromkeys(f for f in flat if f))


def _split_top_level(args: str) -> list[str]:
    parts, depth, cur, quote = [], 0, "", None
    for ch in args:
        if quote:
            cur += ch
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
            continue
        cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _response_fields(text: str) -> list[str]:
    keys = []
    for m in re.finditer(r"Map\.of\(", text):
        args = _split_top_level(text[m.end():])
        keys += [a.strip('"') for a in args[0::2] if re.fullmatch(r'"[\w-]+"', a)]
    for blob in re.findall(r"\.(?:send|json)\s*\(\s*\{([^}]*)\}", text, re.S):
        keys += [k.strip().split(":")[0].strip() for k in blob.split(",") if k.strip()]
    # Python dict literals returned from handlers, Go gin.H{...}, C# anonymous objects new { a = .., b }
    for blob in re.findall(r"return\s*\{([^{}]*)\}", text) + re.findall(r"gin\.H\{([^{}]*)\}", text):
        keys += [k.strip().strip("\"'") for k in re.findall(r"[\"']([\w-]+)[\"']\s*:", blob)]
    for blob in re.findall(r"new\s*\{([^{}]*)\}", text):
        keys += [part.split("=")[0].strip() for part in blob.split(",") if part.strip()]
    return list(dict.fromkeys(k for k in keys if re.fullmatch(r"[\w-]+", k)))


def _describe_unit_change(old: str, new: str) -> dict:
    """Concrete differences between two versions of one handler: response fields, literals, status codes."""
    old_fields, new_fields = _response_fields(old), _response_fields(new)
    def lit(t: str) -> set[str]:
        templates = re.findall(r"`([^`]{2,160})`", t)
        rest = re.sub(r"`[^`]*`", "``", t)
        found = {a or b for a, b in re.findall(r"\"([^\"\n]{2,120})\"|'([^'\n]{2,120})'", rest)}
        return found | {re.sub(r"\$\{[^}]*\}", "${…}", x) for x in templates}
    old_lits = lit(old) - set(old_fields)
    new_lits = lit(new) - set(new_fields)
    old_status = set(re.findall(r"status\(\s*(\d{3})|HttpStatus\.([A-Z_]+)", old))
    new_status = set(re.findall(r"status\(\s*(\d{3})|HttpStatus\.([A-Z_]+)", new))
    parts, data = [], {}
    added_f = [f for f in new_fields if f not in old_fields]
    removed_f = [f for f in old_fields if f not in new_fields]
    if added_f:
        parts.append("adds response field(s) " + ", ".join(added_f))
        data["response_fields_added"] = added_f
    if removed_f:
        parts.append("removes response field(s) " + ", ".join(removed_f))
        data["response_fields_removed"] = removed_f
    gone, came = sorted(old_lits - new_lits), sorted(new_lits - old_lits)
    if len(gone) == 1 and len(came) == 1:
        parts.append(f"value '{gone[0]}' → '{came[0]}'")
        data["value_changes"] = [{"from": gone[0], "to": came[0]}]
    else:
        if came:
            parts.append("new literal(s) " + ", ".join(f"'{c}'" for c in came[:4]))
            data["literals_added"] = came[:8]
        if gone:
            parts.append("drops literal(s) " + ", ".join(f"'{g}'" for g in gone[:4]))
            data["literals_removed"] = gone[:8]
    req_added = [f for f in _request_fields(new) if f not in _request_fields(old)]
    if req_added:
        parts.append("now reads request field(s) " + ", ".join(req_added))
        data["request_fields_added"] = req_added
    st_new = sorted({a or b for a, b in new_status} - {a or b for a, b in old_status})
    if st_new:
        parts.append("new status code(s) " + ", ".join(st_new))
        data["status_codes_added"] = st_new
    return {"text": "; ".join(parts), "data": data}


def _handler_text(source: str, symbol_lines: dict[str, int], handler: str | None) -> str:
    if not source or not handler or handler not in symbol_lines:
        return ""
    lines = source.splitlines()
    start = symbol_lines[handler] - 1
    following = sorted(ln for ln in symbol_lines.values() if ln > symbol_lines[handler])
    end = following[0] - 1 if following else len(lines)
    return "\n".join(lines[start:end])


_DESTRUCTIVE_SQL = re.compile(r"\b(RENAME\s+(?:COLUMN\s+)?\w+\s+TO\s+\w+|RENAME\s+TO\s+\w+|DROP\s+(?:COLUMN|TABLE)\s+(?:IF\s+EXISTS\s+)?\w+|"
                              r"ALTER\s+COLUMN\s+\w+\s+(?:TYPE\s+\w+|SET\s+NOT\s+NULL)|ADD\s+COLUMN\s+\w+\s+[\w(),]+\s+NOT\s+NULL(?!\s+DEFAULT))", re.I)
_ADDITIVE_SQL = re.compile(r"\b(CREATE\s+(?:UNIQUE\s+)?INDEX(?:\s+CONCURRENTLY)?(?:\s+IF\s+NOT\s+EXISTS)?\s+\w+|ADD\s+COLUMN\s+\w+|CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+\w+|CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+\w+)", re.I)


def _migration_facts(path: str, patch: str | None) -> list[Fact]:
    """Database migrations: destructive operations (rename/drop/type change/NOT NULL without default) vs additive ones."""
    if not patch or not (path.lower().endswith((".sql", ".cypher")) or "/migrations/" in f"/{path.lower()}"):
        return []
    added = "\n".join(t for s, _, t in _diff_lines(patch) if s == "+")
    out = []
    for m in _DESTRUCTIVE_SQL.finditer(added):
        out.append(Fact("migration_destructive", path, f"Destructive schema change in {path}: `{m.group(1)}` — running code that uses the old shape breaks",
                        data={"operation": m.group(1)[:120]}))
    if not out:
        for m in _ADDITIVE_SQL.finditer(added):
            out.append(Fact("migration_additive", path, f"Additive schema change in {path}: `{m.group(1)}`", data={"operation": m.group(1)[:120]}))
    return out


def _schema_facts(path: str, patch: str | None, base: str | None, head: str | None) -> list[Fact]:
    """JSON Schema contracts (integration events): removed, newly required and added properties."""
    if not path.endswith(".json") or not (base or head):
        return []
    try:
        before, after = json.loads(base or "{}"), json.loads(head or "{}")
    except ValueError:
        return []
    if not isinstance(before, dict) or not isinstance(after, dict) or not ("properties" in before or "properties" in after):
        return []
    name = after.get("title") or before.get("title") or PurePosixPath(path).stem
    old_p, new_p = set(before.get("properties", {})), set(after.get("properties", {}))
    out = []
    removed, added = sorted(old_p - new_p), sorted(new_p - old_p)
    required = sorted(set(after.get("required", [])) - set(before.get("required", [])))
    if removed:
        out.append(Fact("event_field_removed", path, f"{name} schema no longer has {', '.join(f'`{x}`' for x in removed)}" + (f" (added {', '.join(added)})" if added else ""),
                        data={"event": name, "fields": removed, "added": added}))
    if required:
        out.append(Fact("event_field_required", path, f"{name} schema now requires {', '.join(f'`{x}`' for x in required)}", data={"event": name, "fields": required}))
    if added and not removed:
        out.append(Fact("event_field_added", path, f"{name} schema adds optional {', '.join(f'`{x}`' for x in added)}", data={"event": name, "fields": added}))
    return out


# --------------------------------------------------------------------------- per file
def file_facts(path: str, status: str, patch: str | None, base_source: str | None, head_source: str | None) -> list[Fact]:
    facts: list[Fact] = []
    lang_kind = "python_ast" if path.endswith(".py") else "lexical_candidate"
    if not is_source_file(path):
        facts.extend(_schema_facts(path, patch, base_source, head_source))
        facts.extend(_migration_facts(path, patch))
        if patch and not facts:
            added = sum(1 for s, _, _ in _diff_lines(patch) if s == "+")
            removed = sum(1 for s, _, _ in _diff_lines(patch) if s == "-")
            facts.append(Fact("non_source_change", path, f"{path}: +{added}/-{removed} lines in a non-source file", data={"added": added, "removed": removed}))
        return facts

    base_routes = {(r["method"], r["path"]): r for r in routes_with_handlers(path, base_source or "")}
    head_routes = {(r["method"], r["path"]): r for r in routes_with_handlers(path, head_source or "")}
    head_lines = _symbol_lines(head_source or "", path)
    base_lines = _symbol_lines(base_source or "", path)

    for key, r in head_routes.items():
        if key not in base_routes:
            text = _handler_text(head_source or "", head_lines, r["handler"]) if r["handler"] != "inline handler" else ""
            facts.append(Fact("endpoint_added", path, f"Adds {key[0]} {key[1]}" + (f" handled by `{r['handler']}`" if r["handler"] else ""),
                              symbol=r["handler"], line=r["line"],
                              data={"method": key[0], "path": key[1], "request_fields": _request_fields(text), "response_fields": _response_fields(text),
                                    "middleware": r.get("middleware", []), "analysis_kind": lang_kind}))
    for key, r in base_routes.items():
        if key not in head_routes and head_source is not None:
            facts.append(Fact("endpoint_removed", path, f"Removes {key[0]} {key[1]}" + (f" (handler `{r['handler']}`)" if r["handler"] else ""),
                              symbol=r["handler"], line=r["line"], data={"method": key[0], "path": key[1], "analysis_kind": lang_kind}))

    base_bodies, head_bodies = _symbol_bodies(base_source or "", path), _symbol_bodies(head_source or "", path)
    route_handlers = {r["handler"] for r in head_routes.values()} | {r["handler"] for r in base_routes.values()}
    js_units = {f"{m} {p} handler" for (m, p) in set(head_routes) | set(base_routes)}
    route_handlers |= {u for u in js_units}
    for key, r in head_routes.items():
        if key not in base_routes:
            continue
        unit = r["handler"] if r["handler"] not in (None, "inline handler") else f"{key[0]} {base_routes[key]['raw_path']} handler"
        if unit not in head_bodies:
            unit = f"{key[0]} {r['raw_path']} handler"
        if unit in head_bodies and unit in base_bodies and head_bodies[unit] != base_bodies[unit]:
            text = _handler_text(head_source or "", head_lines, unit)
            old_text = _handler_text(_inline_constants(base_source or ""), _symbol_lines(_inline_constants(base_source or ""), path), unit)
            inlined_head = _inline_constants(head_source or "")
            new_text = _handler_text(inlined_head, _symbol_lines(inlined_head, path), unit)
            changes = _describe_unit_change(old_text, new_text)
            facts.append(Fact("endpoint_modified", path, f"Changes {key[0]} {key[1]}" + (f" (`{r['handler']}`)" if r["handler"] not in (None, "inline handler") else "")
                              + (f": {changes['text']}" if changes["text"] else ""),
                              symbol=unit, line=r["line"],
                              data={"method": key[0], "path": key[1], "request_fields": _request_fields(text), "response_fields": _response_fields(text),
                                    "middleware": r.get("middleware", []), "analysis_kind": lang_kind, **changes["data"]}))
    if base_source is not None and head_source is not None:
        for name, body in head_bodies.items():
            if name not in base_bodies and name not in route_handlers:
                facts.append(Fact("symbol_added", path, f"Adds `{name}`", symbol=name, line=head_lines.get(name), data={"analysis_kind": lang_kind}))
            elif name in base_bodies and base_bodies[name] != body and name not in route_handlers:
                facts.append(Fact("symbol_modified", path, f"Changes the body of `{name}`", symbol=name, line=head_lines.get(name), data={"analysis_kind": lang_kind}))
        for name in base_bodies:
            if name not in head_bodies and name not in route_handlers:
                facts.append(Fact("symbol_removed", path, f"Removes `{name}`", symbol=name, line=base_lines.get(name), data={"analysis_kind": lang_kind}))
        unchanged_reformatted = [n for n in head_bodies if n in base_bodies and base_bodies[n] == head_bodies[n]]
        if unchanged_reformatted and patch and any(s == "-" for s, _, t in _diff_lines(patch) if any(n in t for n in unchanged_reformatted)):
            facts.append(Fact("formatting_only", path, "Reformatted without semantic change: " + ", ".join(f"`{n}`" for n in unchanged_reformatted[:8]),
                              data={"symbols": unchanged_reformatted[:20]}))

    # Line-level facts from added/removed diff lines; skip units whose body is unchanged
    # (whitespace/reformatting/constant inlining only) so they cannot produce false findings.
    unchanged_units = {n for n in head_bodies if n in base_bodies and head_bodies[n] == base_bodies[n]}
    lines = _diff_lines(patch or "")
    lines = [x for x in lines if x[0] == "-" or _enclosing(head_lines, x[1]) not in unchanged_units]
    added_text = "\n".join(t for s, _, t in lines if s == "+")
    removed_text = "\n".join(t for s, _, t in lines if s == "-")
    seen_calls = set()
    route_decl = re.compile(r"@\w+\.(get|post|put|patch|delete|route)\s*\(|\b(?:app|router)\.(get|post|put|patch|delete|use)\s*\(|Mapping\s*\(|['\"`](GET|POST|PUT|PATCH|DELETE)\s+/")
    removed_lines = [t for s_, _, t in lines if s_ == "-"]
    keys_of = lambda t: set(re.findall(r"""['"]([A-Za-z_]\w*)['"]\s*:""", t))  # noqa: E731
    for sign, ln, text in lines:
        if sign != "+":
            continue
        enclosing = _enclosing(head_lines, ln)
        for pattern, client in _CALL_PATTERNS:
            if client == "http_helper" and (route_decl.search(text) or _GO_ROUTE.search(text) or _CS_ROUTE.search(text)):
                continue
            for m in re.finditer(pattern, text):
                target = m.group(1) if client == "http_helper" else _clean_call_target(m.group(1))
                if not re.search(r"/|\{|http", target) or (target, enclosing) in seen_calls:
                    continue
                seen_calls.add((target, enclosing))
                route_literal = m.group(1).strip().strip("'\"`")
                before = next((t for t in removed_lines if route_literal and route_literal in t), None)
                if before is not None:
                    added_keys = sorted(keys_of(text) - keys_of(before))
                    removed_keys = sorted(keys_of(before) - keys_of(text))
                    if added_keys or removed_keys:
                        facts.append(Fact("outbound_payload_changed", path,
                                          f"`{enclosing or 'top-level'}` call to {target} now " + "; ".join(
                                              ([f"sends {', '.join(added_keys)}"] if added_keys else []) + ([f"no longer sends {', '.join(removed_keys)}"] if removed_keys else [])),
                                          symbol=enclosing, line=ln, data={"route": route_literal if route_literal.startswith("/") else None, "target": target,
                                                                           "keys_added": added_keys, "keys_removed": removed_keys, "client": client}))
                    continue
                window = "\n".join((head_source or "").splitlines()[max(0, (ln or 1) - 4):(ln or 1) + 1])
                vm = re.search(r"\.(get|post|put|patch|delete)\s*\(\s*\)", window, re.I) or re.search(r"\b(?:axios|requests|httpx|client)\.(get|post|put|patch|delete)", window, re.I)
                verb = vm.group(1).upper() if vm else None
                facts.append(Fact("outbound_call_added", path, f"`{enclosing or 'top-level'}` calls {target} via {client}", symbol=enclosing, line=ln,
                                  data={"target": target, "route": (re.search(r"(/[\w\-/{}.]+)$", target) or re.search(r"(/[\w\-/{}.]+)", target) or [None, None])[1],
                                        "client": client, "method_hint": verb}))
        for pattern, kind in _EXCEPTION_PATTERNS:
            for m in re.finditer(pattern, text):
                msg = m.group(2) if m.lastindex and m.lastindex >= 2 else None
                # Message may continue on next line(s).
                if not msg and ln is not None:
                    idx = next((i for i, x in enumerate(lines) if x[1] == ln), None)
                    if idx is not None:
                        nxt = " ".join(x[2] for x in lines[idx + 1: idx + 3])
                        mm = re.search(r"\"([^\"]+)\"", nxt)
                        msg = mm.group(1) if mm else None
                facts.append(Fact("error_path_added", path, f"`{enclosing or 'top-level'}` raises {m.group(1)}" + (f" (\"{msg}\")" if msg else ""),
                                  symbol=enclosing, line=ln, data={"exception": m.group(1), "message": msg}))
        for pattern, kind in _STATUS_PATTERNS:
            for m in re.finditer(pattern, text):
                facts.append(Fact("status_code_added", path, f"`{enclosing or 'top-level'}` returns {m.group(1)}", symbol=enclosing, line=ln, data={"status": m.group(1)}))
    for pattern, kind in _CONFIG_PATTERNS:
        before = {m.group(1): (m.group(2) if m.lastindex and m.lastindex >= 2 else None) for m in re.finditer(pattern, removed_text)}
        after = {m.group(1): (m.group(2) if m.lastindex and m.lastindex >= 2 else None) for m in re.finditer(pattern, added_text)}
        for key, default in after.items():
            if key not in before:
                ln = next((l for s, l, t in lines if s == "+" and key in t), None)
                facts.append(Fact("config_read_added", path, f"Reads configuration `{key}`" + (f" (default `{default}`)" if default else ""), line=ln,
                                  symbol=_enclosing(head_lines, ln), data={"key": key, "default": default, "source": kind}))
        for key in before:
            if key not in after:
                facts.append(Fact("config_read_removed", path, f"Stops reading configuration `{key}`", data={"key": key, "source": kind}))
    for m in re.finditer(r"""['"]([A-Za-z0-9_\-]{6,})['"]""", removed_text):
        lit = m.group(1)
        if re.search(r"SECRET|TOKEN|PASSWORD|KEY", lit, re.I) and lit not in added_text:
            facts.append(Fact("hardcoded_secret_removed", path, f"Removes hard-coded secret literal `{lit[:3]}…` from changed lines", data={"literal_hash": hashlib.sha256(lit.encode()).hexdigest()[:12]}))
    for imp in set(re.findall(r"(?m)^\s*import\s+([\w.*]+)", added_text)) - set(re.findall(r"(?m)^\s*import\s+([\w.*]+)", removed_text)):
        facts.append(Fact("import_added", path, f"Imports `{imp}`", data={"import": imp}))
    for imp in set(re.findall(r"(?m)^\s*import\s+([\w.*]+)", removed_text)) - set(re.findall(r"(?m)^\s*import\s+([\w.*]+)", added_text)):
        if head_source is None or imp not in head_source:
            facts.append(Fact("import_removed", path, f"Removes import `{imp}`", data={"import": imp}))

    # Validation guards: added `if (...)` whose block returns an error / throws.
    for i, (sign, ln, text) in enumerate(lines):
        if sign == "+" and re.match(r"\s*if\s*[\(\s]", text):
            cond = text.strip()
            j = i
            while j + 1 < len(lines) and lines[j + 1][0] == "+" and not re.search(r"[{:]\s*$", lines[j][2]) and j - i < 4:
                j += 1
                cond += " " + lines[j][2].strip()
            block = " ".join(t for _, _, t in lines[j + 1: j + 5])
            if re.search(r"throw|raise|status\(\s*4\d\d|return\s+response\.status|HTTPException|badRequest|return\s*\[\s*4\d\d", block):
                condition = re.sub(r"^if\s*", "", cond).rstrip("{: ")[:160]
                facts.append(Fact("validation_added", path, f"`{_enclosing(head_lines, ln) or 'top-level'}` rejects when {condition}",
                                  symbol=_enclosing(head_lines, ln), line=ln, data={"condition": cond[:300]}))

    # Inline required-field guards (one-line handlers, ternaries): containsKey/ContainsKey, !req.body.x, "x" not in, Go comma-ok.
    seen_lines = {f.line for f in facts if f.kind == "validation_added"}
    req = re.compile(r"!\s*\w+\.(?:containsKey|ContainsKey|has|hasOwnProperty)\(\s*\"(\w+)\"|!\s*req\.body\.(\w+)|[\"'](\w+)[\"']\s+not\s+in\s+[\w.]+|"
                     r"_,\s*ok\s*:=\s*\w+\[\"(\w+)\"\];\s*!ok")
    for i, (sign, ln, text) in enumerate(lines):
        if sign != "+" or ln in seen_lines:
            continue
        m = req.search(text)
        if not m:
            continue
        window = " ".join(t for _, _, t in lines[i: i + 4])
        if re.search(r"throw|raise|status\(\s*4\d\d|HTTPException|UnprocessableEntity|BadRequest|\b4(00|22)\b|UNPROCESSABLE|BAD_REQUEST", window):
            field = next(g for g in m.groups() if g)
            facts.append(Fact("validation_added", path, f"`{_enclosing(head_lines, ln) or 'top-level'}` now requires `{field}` (requests without it are rejected)",
                              symbol=_enclosing(head_lines, ln), line=ln, data={"condition": text.strip()[:300], "required_field": field}))

    # Exception-handler coverage: Spring maps uncaught exceptions to 500 unless handled.
    if head_source and path.endswith((".java", ".kt")):
        handled = set(re.findall(r"@ExceptionHandler\s*\(\s*\{?\s*([\w.,\s]+?)\.class", head_source))
        handled_flat = {h.strip().split(".")[-1] for group in handled for h in group.split(",")}
        base_handled = set()
        if base_source:
            for group in re.findall(r"@ExceptionHandler\s*\(\s*\{?\s*([\w.,\s]+?)\.class", base_source):
                base_handled |= {h.strip().split(".")[-1] for h in group.split(",")}
        for exc in sorted(base_handled - handled_flat):
            facts.append(Fact("exception_handler_removed", path, f"Removes the @ExceptionHandler for {exc}; it now propagates to Spring's default error handling (HTTP 500)",
                              data={"exception": exc}))
        mapping = {}
        for m in re.finditer(r"@ExceptionHandler\s*\(\s*\{?\s*([\w.,\s]+?)\.class[^)]*\)\s*(?:@\w+\s*)*@ResponseStatus\s*\(\s*(?:code\s*=\s*|value\s*=\s*)?HttpStatus\.([A-Z_]+)", head_source):
            for exc in m.group(1).split(","):
                mapping[exc.strip().split(".")[-1]] = m.group(2)
        for m in re.finditer(r"@ResponseStatus\s*\(\s*(?:code\s*=\s*|value\s*=\s*)?HttpStatus\.([A-Z_]+)\s*\)\s*(?:@\w+\s*)*@ExceptionHandler\s*\(\s*\{?\s*([\w.,\s]+?)\.class", head_source):
            for exc in m.group(2).split(","):
                mapping[exc.strip().split(".")[-1]] = m.group(1)
        for f in facts:
            if f.kind == "error_path_added" and f.data["exception"] in mapping:
                f.data["http_status"] = mapping[f.data["exception"]]
                f.detail += f" → HTTP {mapping[f.data['exception']]} via @ExceptionHandler"
        if re.search(r"RestClient|RestTemplate|WebClient", head_source):
            calls = [f for f in facts if f.kind == "outbound_call_added"]
            if calls and not re.search(r"RestClientException|RestClientResponseException|WebClientResponseException|HttpClientErrorException|ResourceAccessException|catch\s*\(", head_source):
                for c in calls:
                    facts.append(Fact("unguarded_outbound_call", path,
                                      f"`{c.symbol}` call to {c.data['route'] or c.data['target']} has no handling for downstream 4xx/5xx/timeout "
                                      f"(no catch block or RestClientException handler in this file); provider failures surface as HTTP 500",
                                      symbol=c.symbol, line=c.line, data={"route": c.data.get("route")}))
            if calls and not re.search(r"(?i)timeout|requestFactory|connectTimeout|readTimeout", head_source):
                for c in calls:
                    facts.append(Fact("no_timeout_configured", path, f"`{c.symbol}` call to {c.data['route'] or c.data['target']} uses a client with no timeout configured in this file",
                                      symbol=c.symbol, line=c.line, data={"route": c.data.get("route")}))
        thrown = {f.data["exception"] for f in facts if f.kind == "error_path_added"}
        for exc in sorted(thrown - handled_flat):
            raisers = sorted({f.symbol for f in facts if f.kind == "error_path_added" and f.data["exception"] == exc and f.symbol})
            facts.append(Fact("unhandled_exception", path,
                              f"{exc} raised in {', '.join(f'`{r}`' for r in raisers) or 'changed code'} has no @ExceptionHandler in this controller; "
                              "unless a global @ControllerAdvice exists, callers receive HTTP 500 rather than a 4xx",
                              data={"exception": exc, "raised_in": raisers}))

    # Token signing vs verification secret consistency within the PR-head file.
    if head_source:
        uses = [(m.group(1) or "", m.group(2)) for m in _SECRET_LITERAL.finditer(head_source)]
        signs = {src for kind, src in uses if kind == "sign"}
        verifies = {src for kind, src in uses if kind == "verify"}
        if signs and verifies and signs.isdisjoint(verifies):
            def show(s):
                return s if not s.startswith(("'", '"')) else "a string literal"
            facts.append(Fact("secret_mismatch", path,
                              f"jwt.sign uses {', '.join(sorted(show(s) for s in signs))} but jwt.verify uses {', '.join(sorted(show(s) for s in verifies))}; tokens issued after this change may fail verification",
                              data={"sign_sources": sorted(show(s) for s in signs), "verify_sources": sorted(show(s) for s in verifies)}))
    return facts


# --------------------------------------------------------------------------- PR level
def collect_pr_facts(changed_files: list[dict]) -> list[dict]:
    """changed_files: dicts with path, status, patch, base_source, head_source."""
    facts: list[Fact] = []
    for item in changed_files:
        facts.extend(file_facts(item["path"], item.get("status", "modified"), item.get("patch"), item.get("base_source"), item.get("head_source")))
    for i, f in enumerate(facts, 1):
        f.id = f"F{i}"
    return [f.dict() for f in facts]


def resolve_call_targets(facts: list[dict], route_index: dict[str, list[dict]]) -> list[dict]:
    """Attach which component/file declares each called route on the target branch.

    route_index: route path -> [{component, file, method}] built from the repository.
    Produces 'call_target_resolved' or 'call_target_missing' facts.
    """
    out = []
    n = len(facts)
    for f in facts:
        if f["kind"] != "outbound_call_added" or not f["data"].get("route"):
            continue
        route = f["data"]["route"]
        matches = route_index.get(route) or [v for k, vs in route_index.items() for v in vs if _route_match(k, route)]
        n += 1
        if matches:
            m = matches[0]
            out.append({"id": f"F{n}", "kind": "call_target_resolved", "file": f["file"], "symbol": f["symbol"], "line": f["line"],
                        "detail": f"{route} (called by `{f['symbol']}`) is declared by {m['component']} in {m['file']} on the target branch",
                        "data": {"route": route, "provider_component": m["component"], "provider_file": m["file"], "provider_method": m.get("method")}})
        else:
            out.append({"id": f"F{n}", "kind": "call_target_missing", "file": f["file"], "symbol": f["symbol"], "line": f["line"],
                        "detail": f"{route} (called by `{f['symbol']}`) is not declared anywhere on the target branch; the provider change must ship first or this call fails",
                        "data": {"route": route}})
    return out


def _route_match(declared: str, called: str) -> bool:
    rx = "^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(declared.rstrip("/"))) + "/?$"
    return bool(re.match(rx, called.rstrip("/") or "/"))


# --------------------------------------------------------------------------- grounding
def fact_tokens(facts: list[dict], changed_paths: list[str]) -> set[str]:
    tokens: set[str] = set()
    for p in changed_paths:
        tokens.add(p.lower())
        tokens.add(PurePosixPath(p).name.lower())
        tokens.add(PurePosixPath(p).stem.lower())
    for f in facts:
        if f.get("symbol") and len(f["symbol"]) > 2 and f["symbol"] not in {"top-level", "inline handler"}:
            tokens.add(f["symbol"].lower())
        d = f.get("data", {})
        for key in ("path", "route", "key", "exception", "target"):
            v = d.get(key)
            if v and len(str(v)) > 3:
                tokens.add(str(v).lower())
        for key in ("request_fields", "response_fields"):
            tokens.update(x.lower() for x in d.get(key, []) if len(x) > 4)
    return {t for t in tokens if t and t not in GENERIC_TOKENS}


# Words too common to prove an output statement is about this particular PR.
GENERIC_TOKENS = {
    "java", "main", "index", "app", "src", "service", "status", "timestamp", "message", "error", "errors", "data",
    "result", "name", "description", "payload", "request", "response", "value", "type", "test", "tests", "config",
    "handler", "controller", "server", "client", "model", "utils", "helper", "health", "info", "default",
}


def is_grounded(text: str, tokens: set[str]) -> bool:
    low = (text or "").lower()
    return any(t in low for t in tokens)


def ground_items(items: list[str], tokens: set[str]) -> tuple[list[str], list[str]]:
    kept, dropped = [], []
    for item in items:
        (kept if is_grounded(str(item), tokens) else dropped).append(item)
    return kept, dropped
