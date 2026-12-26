"""Minimal reader for Stalker 2 game-data CFG files (`Key : struct.begin` ... `struct.end`, `Key = value`).

Returns nested dicts; `[n]` keys stay strings ("[0]"). Read-only, tolerant of unknown syntax.
"""
import re
from pathlib import Path


_BEGIN = re.compile(r"^(.*?)\s*:\s*struct\.begin(?:\s*\{[^{}]*\})?$")


def parse_text(text):
    root = {}
    stack = [root]
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("//"):
            continue
        if line == "struct.end":
            if len(stack) > 1:
                stack.pop()
            continue
        begin = _BEGIN.fullmatch(line)
        if begin or line.endswith("struct.begin"):
            key = begin[1].strip() if begin else line[:-len("struct.begin")].strip()
            node = {}
            stack[-1][key] = node
            stack.append(node)
            continue
        if " = " in line or line.endswith(" ="):
            key, _, value = line.partition("=")
            stack[-1][key.strip()] = value.strip()
    return root


def parse_file(path):
    return parse_text(Path(path).read_text(encoding="utf-8-sig", errors="replace"))


def items(node):
    """Values of an indexed struct ([0], [1], ...) in index order."""
    if not isinstance(node, dict):
        return []
    keyed = [(int(k[1:-1]), v) for k, v in node.items() if k.startswith("[") and k.endswith("]") and k[1:-1].isdigit()]
    return [v for _, v in sorted(keyed)]
