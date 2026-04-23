#!/usr/bin/env python3
"""
Detect import statements inside function definitions.
Usage: python scripts/detect_import_violations.py [directory]
"""

import ast
import sys
from pathlib import Path
from typing import List, Tuple


class ImportInFunctionVisitor(ast.NodeVisitor):
    def __init__(self, filepath: str):
        self.filepath = filepath
        self.violations: List[Tuple[int, str]] = []
        self.in_function = 0

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.in_function += 1
        for stmt in node.body:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                self.violations.append((
                    stmt.lineno,
                    f"Import found inside function '{node.name}': {ast.unparse(stmt)}"
                ))
        self.generic_visit(node)
        self.in_function -= 1

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)  # type: ignore


def check_file(filepath: Path) -> List[Tuple[int, str]]:
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            tree = ast.parse(f.read(), filename=str(filepath))
        visitor = ImportInFunctionVisitor(str(filepath))
        visitor.visit(tree)
        return visitor.violations
    except Exception as e:
        return [(0, f"Parse error: {e}")]


def main():
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("app")
    print(f"Scanning {target} for import violations...")
    print("=" * 60)

    all_violations = []
    for filepath in target.rglob("*.py"):
        violations = check_file(filepath)
        if violations:
            all_violations.append((filepath, violations))

    if not all_violations:
        print("No violations found!")
        return 0

    for filepath, violations in all_violations:
        print(f"\n{filepath}:")
        for lineno, msg in violations:
            print(f"  Line {lineno}: {msg}")

    print("=" * 60)
    print(f"Total: {len(all_violations)} files with violations")
    return 1


if __name__ == "__main__":
    sys.exit(main())
