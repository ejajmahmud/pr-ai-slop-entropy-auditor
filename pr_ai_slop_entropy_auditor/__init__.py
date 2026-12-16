"""PR AI-Slop Entropy Auditor: AST analyzer for hallucinated imports, clones, wrappers, and hollow tests."""
from .core import (
    SlopAuditorError,
    SlopFinding,
    SlopReport,
    audit_python_sources,
    normalized_ast_hash,
)

__version__ = "0.1.0"
__all__ = [
    "SlopAuditorError",
    "SlopFinding",
    "SlopReport",
    "audit_python_sources",
    "normalized_ast_hash",
]
