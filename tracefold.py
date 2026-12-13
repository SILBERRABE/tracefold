"""Turn a noisy CI log into a byte-bounded failure report with source line numbers."""
from __future__ import annotations

import argparse
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys

ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
TIMESTAMP = re.compile(r"^\s*\[?(?:\d{4}-\d\d-\d\d[T ])?\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:\d\d)?\]?\s+")
SECRET = re.compile(
    r"""(?ix)(["']?(?:password|passwd|api[_-]?key|(?:access[_-]?)?token|secret|authorization)["']?"""
    r"""\s*[:=]\s*)(?:bearer\s+|basic\s+)?(?:"[^"]*"|'[^']*'|[^\s,;]+)"""
)
BEARER = re.compile(r"(?i)\bbearer\s+[^\s,;]+")
FATAL = re.compile(r"\b(?:fatal|panic(?:ked)?|segmentation fault|out of memory|oomkilled)\b", re.I)
ERROR = re.compile(
    r"(?:\b(?:error|failed|failure|exception|assertion failed|traceback|uncaught|fail)\b"
    r"|\b\w+(?:Error|Exception)\b|^not ok\b|^E\s{3,})", re.I)
WARNING = re.compile(r"\bwarn(?:ing)?\b", re.I)
ZERO = re.compile(r"\b0\s+(?:errors?|failures?|failed|warnings?)\b", re.I)
MAX_LINE = 16384


def clean(line: str) -> str:
    line = CONTROL.sub("", ANSI.sub("", line)).expandtabs(2).strip()
    return BEARER.sub("Bearer [redacted]", SECRET.sub(r"\1[redacted]", line))


def classify(line: str, warnings: bool) -> str | None:
    plain = ZERO.sub("", TIMESTAMP.sub("", line))
    if FATAL.search(plain):
        return "fatal"
    if ERROR.search(plain):
        return "error"
    if warnings and WARNING.search(plain):
        return "warning"
    return None


def clip(line: str, limit: int) -> str:
    data = line.encode()
    if len(data) <= limit:
        return line
    return data[:limit - 3].decode(errors="ignore") + "…"


@dataclass
class Group:
    kind: str
    first: int
    last: int
    message: str
    occurrences: int = 1
    before: list = field(default_factory=list)
    after: list = field(default_factory=list)


@dataclass
class Scan:
    groups: dict[str, Group] = field(default_factory=dict)
    lines: int = 0
    size: int = 0
    matches: int = 0
    overflow: int = 0
    long_lines: int = 0


def read_lines(stream, scan):
    # Drain arbitrarily long physical lines without allocating a full line.
    while raw := stream.readline(MAX_LINE + 1):
        scan.size += len(raw)
        scan.lines += 1
        cut = len(raw) > MAX_LINE
        if cut:
            scan.long_lines += 1
            chunk = raw
            while not chunk.endswith(b"\n"):
                chunk = stream.readline(MAX_LINE)
                scan.size += len(chunk)
                if not chunk:
                    break
        line = clean(raw[:MAX_LINE].decode("utf-8", errors="replace"))
        yield scan.lines, line + ("…" if cut else "")


def scan_log(stream, context=2, warnings=False, max_groups=512):
    scan = Scan()
    previous = deque(maxlen=context)
    pending = deque()
    for number, line in read_lines(stream, scan):
        excerpt = (number, clip(line, 512))
        for group in pending:
            group.after.append(excerpt)
        while pending and len(pending[0].after) >= context:
            pending.popleft()
        kind = classify(line, warnings)
        if kind:
            key = TIMESTAMP.sub("", line)
            scan.matches += 1
            if key in scan.groups:
                group = scan.groups[key]
                group.occurrences += 1
                group.last = number
            elif len(scan.groups) < max_groups:
                group = Group(kind, number, number, clip(key, 2048), before=list(previous))
                scan.groups[key] = group
                if context:
                    pending.append(group)
            else:
                scan.overflow += 1
        previous.append(excerpt)
    return scan


def encode(item) -> str:
    return json.dumps(item, ensure_ascii=False, separators=(",", ":"))


def group_text(group, status, width, radius, as_json):
    message = clip(group.message, width)
    before = group.before[-radius:] if radius else []
    after = group.after[:radius]
    if as_json:
        return encode(dict(status=status, kind=group.kind, first=group.first,
                           last=group.last, count=group.occurrences, message=message,
                           before=before, after=after))
    header = f"{status} {group.kind.upper()} x{group.occurrences} L{group.first}..{group.last}"
    lines = [header, *(f"  {n} | {t}" for n, t in before),
             f"> {group.first} | {message}", *(f"  {n} | {t}" for n, t in after)]
    return "\n".join(lines)


def render(scan, budget=4096, as_json=False, baseline=None):
    if budget < 256:
        raise ValueError("budget must be at least 256 bytes")
    ranked = []
    for key, group in scan.groups.items():
        if baseline is None:
            status = "seen"
        elif key in baseline.groups:
            status = "known"
        else:
            status = "unknown" if baseline.overflow else "new"
        ranked.append((group, status))
    ranked.sort(key=lambda pair: (pair[1] == "known",
                {"fatal": 0, "error": 1, "warning": 2}[pair[0].kind],
                -pair[0].occurrences, pair[0].first))

    def envelope(parts):
        omitted = len(ranked) - len(parts)
        partial = bool(baseline and baseline.overflow)
        if as_json:
            meta = dict(lines=scan.lines, bytes=scan.size, matches=scan.matches,
                        groups=len(ranked), omitted=omitted, overflow=scan.overflow,
                        long_lines=scan.long_lines, baseline_partial=partial)
            return (encode(meta)[:-1] + ',"items":[' + ",".join(parts) + "]}\n").encode()
        header = (f"{scan.lines} lines | {scan.size} bytes | {scan.matches} hits | "
                  f"{len(ranked)} groups | {omitted} omitted | {scan.overflow} untracked | "
                  f"{scan.long_lines} long lines")
        if partial:
            header += " | partial baseline"
        return ("\n\n".join([header, *parts]) + "\n").encode()

    # Reserve a short headline for as many distinct groups as possible.
    remaining = budget - len(envelope([]))
    if remaining < 0:
        raise ValueError("budget cannot fit report metadata")
    keep, parts = [], []
    separator = 1 if as_json else 2
    for group, status in ranked:
        part = group_text(group, status, 64, 0, as_json)
        cost = len(part.encode()) + (separator if parts or not as_json else 0)
        if cost <= remaining:
            parts.append(part)
            keep.append((group, status))
            remaining -= cost

    # Spend the rest on fuller messages, then grow context one ring at a time.
    radius = max((max(len(g.before), len(g.after)) for g, _ in keep), default=0)
    widths = [64] * len(keep)
    for i, (group, status) in enumerate(keep):
        low, high = 65, len(group.message.encode())
        room = remaining + len(parts[i].encode())
        while low <= high:
            width = (low + high) // 2
            trial = group_text(group, status, width, 0, as_json)
            if len(trial.encode()) <= room:
                widths[i], parts[i], low = width, trial, width + 1
            else:
                high = width - 1
        remaining = room - len(parts[i].encode())
    for level in range(1, radius + 1):
        for i, (group, status) in enumerate(keep):
            part = group_text(group, status, widths[i], level, as_json)
            extra = len(part.encode()) - len(parts[i].encode())
            if extra <= remaining:
                remaining -= extra
                parts[i] = part
    return envelope(parts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", nargs="?", default="-", help="UTF-8 log file, default stdin")
    parser.add_argument("--baseline", type=Path, help="label messages found in this earlier log")
    parser.add_argument("--bytes", type=int, default=4096, help="maximum output bytes including newline")
    parser.add_argument("--context", type=int, default=2, help="lines on each side of first match (0..10)")
    parser.add_argument("--max-groups", type=int, default=512, help="retained signatures per file (1..5000)")
    parser.add_argument("--warnings", action="store_true", help="include warning lines")
    parser.add_argument("--json", action="store_true", help="emit one UTF-8 JSON object")
    args = parser.parse_args(argv)
    if not 0 <= args.context <= 10 or not 1 <= args.max_groups <= 5000 or args.bytes < 256:
        parser.error("expected --context 0..10, --max-groups 1..5000 and --bytes >= 256")
    baseline = None
    try:
        if args.baseline:
            with args.baseline.open("rb") as src:
                baseline = scan_log(src, 0, args.warnings, args.max_groups)
        with (nullcontext(sys.stdin.buffer) if args.log == "-" else open(args.log, "rb")) as src:
            scan = scan_log(src, args.context, args.warnings, args.max_groups)
        sys.stdout.buffer.write(render(scan, args.bytes, args.json, baseline))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
