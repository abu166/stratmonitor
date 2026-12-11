import ast
from collections import Counter
from pathlib import Path
import re

roots = ("apps", "config", "deploy")
files = [file for root in roots for file in Path(root).rglob("*.py")]
other_files = [file for root in ("templates", "frontend") for file in Path(root).rglob("*") if file.suffix in (".html", ".js")]
references = Counter()
large = []
names = []
long_lines = []
branches = (ast.If, ast.IfExp, ast.For, ast.While, ast.With, ast.ExceptHandler, ast.match_case)
for file in files + other_files:
    source = file.read_text()
    references.update(re.findall(r"\b\w+\b", source))
    if file.suffix != ".py":
        continue
    tree = ast.parse(source)
    if "migrations" in file.parts or "tests" in file.parts:
        continue
    long_lines.extend((file, idx, len(line)) for idx, line in enumerate(source.splitlines(), 1) if len(line) > 120)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            if not node.name.startswith("__"):
                names.append((file, node.lineno, node.name))
        if not isinstance(node, ast.FunctionDef):
            continue
        branch_count = sum(isinstance(item, branches) for item in ast.walk(node))
        def depth(item):
            return int(isinstance(item, branches)) + max((depth(child) for child in ast.iter_child_nodes(item)), default=0)
        lines = node.end_lineno - node.lineno + 1
        if lines > 60 or depth(node) >= 4:
            large.append((lines, depth(node), branch_count, file, node.lineno, node.name))
print("Functions sorted by length, with nesting and branch-node counts")
for lines, nesting, count, file, line, name in sorted(large, reverse=True):
    print(f"{lines:3} lines, depth {nesting}, branches {count:2}  {file}:{line} {name}")
print(f"Lines over 120: {len(long_lines)}")
print("Single lexical reference (framework and dynamic callbacks need manual review)")
for file, line, name in names:
    if references[name] == 1:
        print(f"{file}:{line} {name}")
