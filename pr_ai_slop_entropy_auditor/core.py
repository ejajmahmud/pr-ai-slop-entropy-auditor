"""Core Python AST auditor for AI-generated PR slop patterns and structural duplication."""
import ast
import hashlib
import os
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple


class SlopAuditorError(ValueError):
    """Raised on empty inputs or invalid threshold parameters."""


# Fallback stdlib names for Python 3.9 where sys.stdlib_module_names may not exist
_FALLBACK_STDLIB: Set[str] = {
    "abc", "argparse", "ast", "asyncio", "base64", "bisect", "builtins",
    "collections", "contextlib", "copy", "csv", "ctypes", "dataclasses",
    "datetime", "decimal", "difflib", "enum", "errno", "fnmatch", "functools",
    "gc", "glob", "gzip", "hashlib", "heapq", "hmac", "html", "http",
    "importlib", "inspect", "io", "itertools", "json", "logging", "math",
    "mimetypes", "multiprocessing", "numbers", "operator", "os", "pathlib",
    "pickle", "platform", "pprint", "queue", "random", "re", "secrets",
    "shlex", "shutil", "signal", "socket", "sqlite3", "ssl", "statistics",
    "string", "struct", "subprocess", "sys", "tempfile", "textwrap",
    "threading", "time", "timeit", "traceback", "types", "typing",
    "unittest", "urllib", "uuid", "warnings", "weakref", "xml", "zipfile", "zlib",
}

STDLIB_MODULES: Set[str] = set(getattr(sys, "stdlib_module_names", _FALLBACK_STDLIB)) | _FALLBACK_STDLIB


@dataclass(frozen=True)
class SlopFinding:
    """Single AI-slop code quality finding."""

    kind: str
    severity: str
    file_path: str
    line: int
    symbol: str
    detail: str
    penalty: int


@dataclass(frozen=True)
class SlopReport:
    """Aggregate PR slop audit report with entropy metrics and approval status."""

    approved: bool
    slop_score: int
    duplication_ratio: float
    total_functions: int
    findings: List[SlopFinding] = field(default_factory=list)


class _AlphaNormalizer(ast.NodeTransformer):
    """Canonicalize variable and argument names so renamed clones produce identical AST dumps."""

    def __init__(self) -> None:
        self._map: Dict[str, str] = {}

    def _alias(self, name: str) -> str:
        if name not in self._map:
            self._map[name] = f"v{len(self._map)}"
        return self._map[name]

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        node.name = "fn"
        if (
            node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            node.body = node.body[1:] or [ast.Pass()]
        self.generic_visit(node)
        return node

    def visit_arg(self, node: ast.arg) -> ast.AST:
        node.arg = self._alias(node.arg)
        node.annotation = None
        return node

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if node.id not in {"True", "False", "None"}:
            node.id = self._alias(node.id)
        return node


def normalized_ast_hash(func_node: ast.FunctionDef) -> Tuple[str, int]:
    """Compute alpha-renamed SHA-256 hash and AST node count for a function."""
    cloned = ast.fix_missing_locations(ast.parse(ast.unparse(func_node))).body[0]
    assert isinstance(cloned, ast.FunctionDef)
    norm = _AlphaNormalizer().visit(cloned)
    dumped = ast.dump(norm, annotate_fields=True, include_attributes=False)
    node_count = sum(1 for _ in ast.walk(norm))
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest(), node_count


def _strip_leading_docstring(body: List[ast.stmt]) -> List[ast.stmt]:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return body


def _is_trivial_passthrough(func_node: ast.FunctionDef) -> Optional[str]:
    stmts = _strip_leading_docstring(func_node.body)
    if len(stmts) != 1:
        return None
    stmt = stmts[0]
    if not isinstance(stmt, ast.Return) or not isinstance(stmt.value, ast.Call):
        return None
    call = stmt.value
    if isinstance(call.func, ast.Name):
        callee = call.func.id
    elif isinstance(call.func, ast.Attribute):
        callee = call.func.attr
    else:
        return None
    # Check that args merely forward function parameters without transformation
    param_names = [a.arg for a in func_node.args.args if a.arg not in {"self", "cls"}]
    arg_names = [a.id for a in call.args if isinstance(a, ast.Name)]
    if len(call.args) == len(arg_names) and not call.keywords and set(arg_names).issubset(set(param_names)):
        return callee
    return None


def _has_test_assertion(func_node: ast.FunctionDef) -> bool:
    for node in ast.walk(func_node):
        if isinstance(node, ast.Assert):
            return True
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and (
                node.func.attr.startswith("assert") or node.func.attr == "raises"
            ):
                return True
            if isinstance(node.func, ast.Name) and node.func.id.startswith("assert"):
                return True
    return False


def _local_module_roots(file_paths: Sequence[str]) -> Set[str]:
    roots: Set[str] = set()
    for p in file_paths:
        norm = os.path.normpath(p).replace("\\", "/")
        parts = [seg for seg in norm.split("/") if seg and seg != "."]
        if not parts:
            continue
        stem = parts[-1].rsplit(".", 1)[0]
        roots.add(stem)
        if len(parts) > 1:
            roots.add(parts[0])
            roots.add(parts[-2])
    return roots


def audit_python_sources(
    sources: Dict[str, str],
    allowed_packages: Sequence[str] = (),
    max_slop_score: int = 25,
) -> SlopReport:
    """Audit Python PR source files for AI-slop defects and structural AST duplication."""
    if not sources:
        raise SlopAuditorError("sources dictionary cannot be empty")
    if max_slop_score < 0:
        raise SlopAuditorError("max_slop_score must be >= 0")

    allowed = STDLIB_MODULES | set(allowed_packages) | _local_module_roots(list(sources.keys()))
    findings: List[SlopFinding] = []
    hash_buckets: Dict[str, List[Tuple[str, int, str, int]]] = {}
    total_functions = 0

    for path, code in sorted(sources.items()):
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(code, filename=path)
        except SyntaxError as exc:
            findings.append(
                SlopFinding(
                    kind="syntax_error",
                    severity="error",
                    file_path=path,
                    line=exc.lineno or 1,
                    symbol="<module>",
                    detail=f"SyntaxError: {exc.msg}",
                    penalty=40,
                )
            )
            continue

        is_test_file = os.path.basename(path).startswith("test_") or "/tests/" in path.replace("\\", "/")

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in allowed:
                        findings.append(
                            SlopFinding(
                                kind="hallucinated_import",
                                severity="error",
                                file_path=path,
                                line=node.lineno,
                                symbol=alias.name,
                                detail=f"Unknown/unapproved module import {alias.name!r}",
                                penalty=25,
                            )
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    if top not in allowed:
                        findings.append(
                            SlopFinding(
                                kind="hallucinated_import",
                                severity="error",
                                file_path=path,
                                line=node.lineno,
                                symbol=node.module,
                                detail=f"Unknown/unapproved from-import {node.module!r}",
                                penalty=25,
                            )
                        )
            elif isinstance(node, ast.ExceptHandler):
                if len(node.body) == 1 and (
                    isinstance(node.body[0], ast.Pass)
                    or (isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and node.body[0].value.value is Ellipsis)
                ):
                    findings.append(
                        SlopFinding(
                            kind="suppressed_exception",
                            severity="warning",
                            file_path=path,
                            line=node.lineno,
                            symbol="except",
                            detail="Exception swallowed silently with pass/ellipsis",
                            penalty=15,
                        )
                    )
            elif isinstance(node, ast.FunctionDef):
                total_functions += 1
                if (is_test_file or node.name.startswith("test_")) and node.name.startswith("test_"):
                    if not _has_test_assertion(node):
                        findings.append(
                            SlopFinding(
                                kind="assertion_less_test",
                                severity="error",
                                file_path=path,
                                line=node.lineno,
                                symbol=node.name,
                                detail=f"Test {node.name} executes without any assert or raises check",
                                penalty=25,
                            )
                        )
                else:
                    callee = _is_trivial_passthrough(node)
                    if callee is not None:
                        findings.append(
                            SlopFinding(
                                kind="trivial_passthrough_wrapper",
                                severity="warning",
                                file_path=path,
                                line=node.lineno,
                                symbol=node.name,
                                detail=f"Trivial wrapper {node.name} forwards directly to {callee}",
                                penalty=10,
                            )
                        )

                sig_hash, ast_nodes = normalized_ast_hash(node)
                if ast_nodes >= 12:
                    hash_buckets.setdefault(sig_hash, []).append((path, node.lineno, node.name, ast_nodes))

    duplicated_funcs = 0
    for sig_hash, group in sorted(hash_buckets.items()):
        if len(group) > 1:
            duplicated_funcs += len(group) - 1
            first_path, _, first_name, _ = group[0]
            for dup_path, dup_line, dup_name, _ in group[1:]:
                findings.append(
                    SlopFinding(
                        kind="duplicated_helper_logic",
                        severity="warning",
                        file_path=dup_path,
                        line=dup_line,
                        symbol=dup_name,
                        detail=f"Structurally identical AST to {first_name} in {first_path}",
                        penalty=15,
                    )
                )

    slop_score = min(100, sum(f.penalty for f in findings))
    dup_ratio = (duplicated_funcs / total_functions) if total_functions > 0 else 0.0
    return SlopReport(
        approved=slop_score <= max_slop_score,
        slop_score=slop_score,
        duplication_ratio=round(dup_ratio, 4),
        total_functions=total_functions,
        findings=findings,
    )
