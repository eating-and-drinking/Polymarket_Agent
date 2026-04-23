#!/usr/bin/env python3
"""
Detect files exceeding size limits.
Usage: python scripts/detect_large_files.py [directory] [max_lines]
Default max_lines: 500
"""

import sys
from pathlib import Path
from typing import List, Tuple


def check_large_files(target: Path, max_lines: int = 500) -> List[Tuple[int, Path]]:
    violations = []
    for filepath in target.rglob("*.py"):
        # Skip __pycache__
        if "__pycache__" in str(filepath):
            continue
        with open(filepath, 'r', encoding='utf-8') as f:
            line_count = len(f.readlines())
        if line_count > max_lines:
            violations.append((line_count, filepath))
    return sorted(violations, reverse=True)


def main():
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("app")
    max_lines = int(sys.argv[2]) if len(sys.argv) > 2 else 500

    print(f"Scanning {target} for files > {max_lines} lines...")
    print("=" * 60)

    violations = check_large_files(target, max_lines)

    if not violations:
        print("No violations found!")
        return 0

    for lines, filepath in violations:
        print(f"  {lines:4d} lines: {filepath}")

    print("=" * 60)
    print(f"Total: {len(violations)} files exceeding {max_lines} lines")
    return 1


if __name__ == "__main__":
    sys.exit(main())