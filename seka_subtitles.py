#!/usr/bin/env python3
"""Offline SRT quality checker and conservative line wrapper. Python 3.10+."""
import argparse
import codecs
from dataclasses import dataclass
import html
import json
import math
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile

VERSION = "0.1.0"
STAMP = r"([0-9]{2,6}):([0-5][0-9]):([0-5][0-9]),([0-9]{3})"
TIMES = re.compile(r"^[ \t]*" + STAMP + r"[ \t]+-->[ \t]+" + STAMP + r"[ \t]*$")
MARKUP = re.compile(r"</?(?:b|i|u|font)(?:\s[^<>]*)?>", re.I)
BREAKS = re.compile(r"(\r\n|\r|\n)")
SIZE_LIMIT = 32 * 1024 * 1024


class Problem(ValueError):
    def __init__(self, code, message, line=None):
        super().__init__(message)
        self.code, self.line = code, line


@dataclass
class Cue:
    number: int
    start: int
    end: int
    heading: int
    body: tuple


@dataclass(frozen=True)
class Rules:
    max_chars: int = 42
    max_lines: int = 2
    max_cps: float = 18.0
    min_ms: int = 750
    max_ms: int = 7000
    min_gap_ms: int = 80


def millis(values):
    h, m, s, ms = map(int, values)
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def visible(text):
    return html.unescape(MARKUP.sub("", text))


def width(text):
    # An explicit, reproducible measure, not glyph or pixel width.
    return len(visible(text).strip())


def parse(data):
    """Retain original row terminators, spelling, BOM and numbering for output."""
    bom = data.startswith(codecs.BOM_UTF8)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as err:
        raise Problem("encoding", "Expected UTF-8. Export or convert the SRT to UTF-8.") from err
    if "\0" in text:
        raise Problem("encoding", "NUL byte found; expected plain UTF-8 SRT.")
    tokens = BREAKS.split(text)
    rows = list(zip(tokens[0::2], tokens[1::2] + [""]))
    blocks, block = [], []
    for i, (line, _) in enumerate(rows):
        if line.strip(" \t"):
            block.append(i)
        elif block:
            blocks.append(block)
            block = []
    if block:
        blocks.append(block)
    if not blocks:
        raise Problem("empty_file", "No subtitle cues found.")
    cues = []
    for block in blocks:
        i = block[0]
        label = rows[i][0].strip(" \t")
        if not re.fullmatch(r"[0-9]{1,9}", label):
            raise Problem("invalid_index", "Expected a numeric cue index (1–9 digits).", i + 1)
        if len(block) < 2:
            raise Problem("missing_timing", "Cue has no timing line.", i + 1)
        j = block[1]
        match = TIMES.fullmatch(rows[j][0])
        if not match:
            raise Problem("invalid_timing", "Expected HH:MM:SS,mmm --> HH:MM:SS,mmm (minutes and seconds 00–59).", j + 1)
        start, end = millis(match.groups()[:4]), millis(match.groups()[4:])
        if end <= start:
            raise Problem("invalid_duration", "End must be strictly later than start.", j + 1)
        if len(block) < 3:
            raise Problem("empty_cue", "Cue has no subtitle text.", j + 1)
        for k in block[2:]:
            if re.match(r"^\s*[0-9]+:[^\n]*-->", rows[k][0]):
                raise Problem("unexpected_timing", "Timing inside cue text; check for a missing blank separator.", k + 1)
        cues.append(Cue(int(label), start, end, i, tuple(block[2:])))
    return rows, cues, bom


def audit(rows, cues, rules):
    issues = []

    def note(cue, code, message, row=None, **details):
        issues.append(dict(code=code, cue=cue.number, line=(cue.heading if row is None else row) + 1,
                           message=message, **details))

    for order, cue in enumerate(cues):
        if cue.number != order + 1:
            note(cue, "numbering", f"Expected cue number {order+1}; found {cue.number}.", expected=order+1)
        if order and cue.start < cues[order-1].start:
            note(cue, "out_of_order", "Start time precedes the preceding cue in file order.")
        duration = cue.end - cue.start
        if duration < rules.min_ms or duration > rules.max_ms:
            note(cue, "duration", f"Duration {duration} ms is outside {rules.min_ms}–{rules.max_ms} ms.", duration_ms=duration)
        if len(cue.body) > rules.max_lines:
            note(cue, "line_count", f"{len(cue.body)} lines; target is at most {rules.max_lines}.", count=len(cue.body))
        plain = []
        for index in cue.body:
            line = rows[index][0]
            n = width(line)
            if n > rules.max_chars:
                note(cue, "line_length", f"{n} characters; target is at most {rules.max_chars}.", row=index, count=n)
            plain.append(visible(line).strip())
        count = len(" ".join(plain))
        if count*1000 > rules.max_cps*duration:
            note(cue, "reading_speed", f"{count*1000/duration:.1f} characters/s; target ≤ {rules.max_cps:g}.",
                 cps=round(count*1000/duration, 2))
    # Compare to the still-active cue with the furthest end (also catches nesting).
    active = None
    for cue in sorted(cues, key=lambda c: (c.start, c.heading)):
        if active is not None:
            gap = cue.start - active.end
            if gap < 0:
                note(cue, "overlap", f"Overlaps cue {active.number}.", related_cue=active.number,
                     overlap_ms=min(active.end, cue.end)-cue.start)
            elif gap < rules.min_gap_ms:
                note(cue, "short_gap", f"Gap after cue {active.number} is {gap} ms; target ≥ {rules.min_gap_ms} ms.",
                     related_cue=active.number, gap_ms=gap)
        if active is None or cue.end > active.end:
            active = cue
    return sorted(issues, key=lambda i: (i["line"], i["code"]))


def wrapped(text, width_limit):
    # Do not relocate styling or split a URL, emoji sequence, NBSP or long word.
    if width(text) <= width_limit or any(x in text for x in "<>{}"):
        return [text]
    tokens = re.split(r"([ \t]+)", text)
    lines, current = [], tokens[0]
    for space, word in zip(tokens[1::2], tokens[2::2]):
        if current.strip(" \t") and word and width(current+space+word) > width_limit:
            lines.append(current)
            current = word
        else:
            current += space + word
    return lines + [current]


def rewrap(rows, cues, limit, max_lines):
    changes, edits = {}, 0
    default_eol = next((end for _, end in rows if end), "\n")
    for cue in cues:
        candidates = [(r, wrapped(rows[r][0], limit)) for r in cue.body]
        # Avoid turning a two-line dialogue or bilingual entry into three lines.
        if sum(len(lines) for _, lines in candidates) > max_lines:
            continue
        for i, lines in candidates:
            if len(lines) > 1:
                changes[i] = (rows[i][1] or default_eol).join(lines)
                edits += len(lines)-1
    result = "".join(changes.get(i, line) + end for i, (line, end) in enumerate(rows))
    return result, edits


def publish(path, data):
    # Atomic, never overwrite: link fails even if the destination appeared mid-run.
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".seka-", delete=False) as f:
            tmp = f.name
            f.write(data)
        os.link(tmp, path)
    finally:
        if tmp:
            os.unlink(tmp)


def run(args):
    rules = Rules(args.max_chars, args.max_lines, args.max_cps, args.min_ms, args.max_ms, args.min_gap_ms)
    if (rules.max_chars < 1 or rules.max_lines < 1 or not math.isfinite(rules.max_cps)
            or rules.max_cps <= 0 or rules.min_ms < 0 or rules.max_ms < 1
            or rules.min_ms > rules.max_ms or rules.min_gap_ms < 0):
        raise Problem("invalid_rules", "Check thresholds: positive limits, nonnegative minimums, min-ms ≤ max-ms.")
    with args.file.open("rb") as f:
        data = f.read(SIZE_LIMIT+1)
    if len(data) > SIZE_LIMIT:
        raise Problem("too_large", "Input exceeds the 32 MiB limit.")
    rows, cues, bom = parse(data)
    result = {"schema_version": 1, "tool_version": VERSION, "input": str(args.file), "cues": len(cues),
              "rules": dict(vars(rules))}
    if args.command == "fix":
        output = args.output or args.file.with_name(args.file.stem + ".fixed.srt")
        if os.path.lexists(output):
            raise Problem("output_exists", f"Will not overwrite {output}. Choose a new --output path.")
        content, edits = rewrap(rows, cues, rules.max_chars, rules.max_lines)
        outdata = (codecs.BOM_UTF8 if bom else b"") + content.encode("utf-8")
        rows, cues, _ = parse(outdata)
        publish(output, outdata)
        result.update(output=str(output), line_breaks_added=edits)
    issues = audit(rows, cues, rules)
    result.update(status="review" if issues else "clean", issues=issues)
    return result, int(bool(issues))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("check", "fix"):
        s = sub.add_parser(name, aliases=["inspect"] if name=="check" else [],
                           help="Check subtitle timing and readability." if name=="check" else "Conservatively wrap long plain lines in a NEW file.")
        s.add_argument("file", type=Path)
        s.add_argument("--json", action="store_true", help="Output a machine-readable report.")
        for key, default, typ in (("max-chars",42,int), ("max-lines",2,int), ("max-cps",18.,float),
                                  ("min-ms",750,int), ("max-ms",7000,int), ("min-gap-ms",80,int)):
            s.add_argument("--"+key, default=default, type=typ, help=f"Editorial threshold (default: {default}).")
        if name == "fix":
            s.add_argument("-o","--output",type=Path,help="New output file (default: INPUT.fixed.srt).")
    args = p.parse_args(argv)
    try:
        result, status = run(args)
    except (Problem, OSError) as err:
        result = {"schema_version": 1, "tool_version": VERSION, "input": str(args.file), "status": "error",
                  "error": {"code": getattr(err, "code", "io_error"), "message": str(err), "line": getattr(err, "line", None)}}
        status = 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    elif status == 2:
        error = result["error"]
        location = f" (line {error['line']})" if error["line"] is not None else ""
        print(f"Error [{error['code']}]{location}: {error['message']}", file=sys.stderr)
    else:
        if "output" in result:
            print(f"Wrote {result['output']}; added {result['line_breaks_added']} line break(s).")
        print(f"{result['cues']} cue(s); {len(result['issues'])} finding(s).")
        for item in result["issues"]:
            print(f"  Line {item['line']}, cue {item['cue']} [{item['code']}]: {item['message']}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
