"""Bounded language-aware source structure extraction.

Python uses its standard AST. Other languages use conservative lexical patterns;
these results are structural hints, not compiler-verified call graphs.
"""
from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath

SOURCE_EXTENSIONS = {
    ".py", ".java", ".js", ".jsx", ".ts", ".tsx", ".go", ".cs", ".kt",
    ".rb", ".php", ".scala", ".rs", ".swift",
}
SKIP_PARTS = {".git", "node_modules", "vendor", "dist", "build", ".next", "target", "__pycache__"}


def is_source_file(path: str) -> bool:
    p = PurePosixPath(path)
    return p.suffix.lower() in SOURCE_EXTENSIONS and not any(part in SKIP_PARTS for part in p.parts)


def _python_structure(source: str):
    symbols, imports, calls = [], [], []
    try:
        tree = ast.parse(source[:150000])
    except (SyntaxError, ValueError):
        return symbols, imports, calls
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            symbols.append({
                "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                "name": node.name, "line": getattr(node, "lineno", None),
            })
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.append(ast.unparse(node)[:300])
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else (
                func.attr if isinstance(func, ast.Attribute) else None
            )
            if name:
                calls.append({"name": name, "line": getattr(node, "lineno", None)})
    return symbols, imports, calls


def _extract_api_references(source: str) -> list[dict]:
    """Extract route declarations as candidates; this does not resolve routing."""
    references = []
    patterns = [
        (r"@(Get|Post|Put|Patch|Delete|Options|Head)Mapping\s*\(\s*['\"]([^'\"]+)", "annotation"),
        (r"@RequestMapping\s*\(\s*['\"]([^'\"]+)", "request_mapping"),
        (r"(?:app|router)\.(get|post|put|patch|delete|options|head)\s*\(\s*['\"`]([^'\"`]+)", "express_or_decorator"),
        (r"http\.HandleFunc\s*\(\s*['\"]([^'\"]+)", "go_handler"),
        (r"\[Http(Get|Post|Put|Patch|Delete)\s*\(\s*['\"]?([^'\")\]]*)", "dotnet_attribute"),
        # Route tables such as {"POST /api/payments/charge": chargePayment} (Node http routers).
        (r"['\"`](GET|POST|PUT|PATCH|DELETE)\s+(/[^'\"`\s]*)['\"`]\s*:\s*[A-Za-z_$]", "route_table"),
    ]
    for pattern, kind in patterns:
        for match in re.finditer(pattern, source, re.I):
            groups = match.groups()
            if kind in {"request_mapping", "go_handler"}:
                method, route = "ANY", groups[0]
            elif kind == "dotnet_attribute":
                method, route = groups[0].upper(), groups[1] or ""
            else:
                method, route = groups[0].upper(), groups[1]
            references.append({
                "method": method, "path": route,
                "line": source[:match.start()].count("\n") + 1,
                "analysis_kind": "lexical_candidate",
            })

    flask_pattern = r"@(?:\w+\.)?route\s*\(\s*['\"]([^'\"]+)['\"](?:\s*,\s*methods\s*=\s*\[([^\]]+)\])?"
    for match in re.finditer(flask_pattern, source, re.I):
        methods = re.findall(r"['\"](GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)['\"]", match.group(2) or "GET", re.I)
        for method in methods or ["GET"]:
            references.append({
                "method": method.upper(), "path": match.group(1),
                "line": source[:match.start()].count("\n") + 1,
                "analysis_kind": "lexical_candidate",
            })
    return list({(item["method"], item["path"], item["line"]): item for item in references}.values())[:200]


def extract_structure(path: str, source: str) -> dict:
    ext = PurePosixPath(path).suffix.lower()
    text = source[:150000]
    if ext == ".py":
        symbols, imports, calls = _python_structure(text)
    else:
        symbols, imports, calls = [], [], []
        patterns = [
            ("class", r"\bclass\s+([A-Za-z_$][\w$]*)"),
            ("interface", r"\binterface\s+([A-Za-z_$][\w$]*)"),
            ("enum", r"\benum\s+([A-Za-z_$][\w$]*)"),
            ("function", r"\bfunction\s+([A-Za-z_$][\w$]*)"),
            ("function", r"\b(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)"),
            ("method", r"\b(?:public|private|protected|static|async|export|override|func)\s+(?:[\w<>\[\],.?]+\s+)+([A-Za-z_$][\w$]*)\s*\("),
            ("func", r"\bfunc\s+(?:\([^)]*\)\s*)?([A-Za-z_][\w]*)\s*\("),
            ("struct", r"\bstruct\s+([A-Za-z_][\w]*)"),
            # Go declares named structs/interfaces as `type Name struct{}`.
            ("struct", r"\btype\s+([A-Za-z_][\w]*)\s+struct\b"),
            ("interface", r"\btype\s+([A-Za-z_][\w]*)\s+interface\b"),
            ("trait", r"\btrait\s+([A-Za-z_][\w]*)"),
        ]
        for kind, pattern in patterns:
            for match in re.finditer(pattern, text):
                symbols.append({
                    "kind": kind, "name": match.group(1),
                    "line": text[:match.start()].count("\n") + 1,
                })
        import_patterns = [
            r"(?m)^\s*(?:import|from)\s+([^;\n]+)",
            r"(?m)^\s*using\s+([A-Za-z_][\w.]*)\s*;",
            r'(?m)^\s*#include\s+[<"]([^>"]+)',
            r"""(?m)^\s*require\s*\(?\s*['"]([^'"]+)['"]""",
            r"(?m)^\s*use\s+([^;]+);",
            r"(?m)^\s*(?:const|let|var)\s+(?:\{[^}]+\}|[\w$]+)\s*=\s*require\(\s*['\"]([^'\"]+)['\"]\s*\)",
        ]
        for pattern in import_patterns:
            imports.extend(match.group(1).strip()[:300] for match in re.finditer(pattern, text))
        for match in re.finditer(r"\b([A-Za-z_$][\w$]*)\s*\(", text):
            name = match.group(1)
            if name not in {"if", "for", "while", "switch", "catch", "function", "return"}:
                calls.append({"name": name, "line": text[:match.start()].count("\n") + 1})
    unique_imports = list(dict.fromkeys(imports))
    unique_calls = list({(c["name"], c["line"]): c for c in calls}.values())
    return {
        "path": path,
        "language": ext.lstrip("."),
        "symbols": symbols[:200],
        "imports": unique_imports[:150],
        "calls": unique_calls[:300],
        "api_references": _extract_api_references(text),
        "line_count": source.count("\n") + 1,
        "analysis_kind": "python_ast" if ext == ".py" else "lexical_candidate_extraction",
        "resolution_status": "syntax_tree" if ext == ".py" else "unresolved_candidates",
    }
