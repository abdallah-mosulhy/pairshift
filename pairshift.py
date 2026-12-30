"""Compare literal CSV and pandas-inferred inner join pairs without expanding the join."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import pandas as pd


@dataclass
class Table:
    literal: list[tuple]
    inferred: list[tuple]
    dtypes: list[str]


def _scalar(value):
    if pd.isna(value):
        return None  # pandas matches missing keys to one another
    return value.item() if hasattr(value, "item") else value


def _snapshot(path, keys, delimiter):
    if len(delimiter) != 1 or delimiter in '\r\n\0"' or not delimiter.isascii():
        raise ValueError(
            "expected one ASCII delimiter other than quote, newline or NUL"
        )
    # A single local snapshot keeps both interpretations aligned.
    text = Path(path).read_bytes().decode("utf-8-sig")
    if "\0" in text:
        raise ValueError("NUL bytes can truncate CSV fields")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    header = next(reader, [])
    if not header or "" in header or len(set(header)) != len(header):
        raise ValueError("expected a nonempty header with unique, named columns")
    if not set(keys).issubset(header):
        raise ValueError("a requested key is missing from the CSV header")
    positions = [header.index(key) for key in keys]
    raw = []
    for record, row in enumerate(reader, 1):
        if len(row) != len(header):
            raise ValueError(f"blank or non-rectangular CSV data record {record}")
        raw.append(tuple(row[i] for i in positions))
    return text, raw


def _frame(text, delimiter, columns, size):
    frame = pd.read_csv(
        io.StringIO(text, newline=""),
        usecols=columns,
        sep=delimiter,
        low_memory=False,
        engine="c",
        skip_blank_lines=False,
    )
    if len(frame) != size:
        raise ValueError("CSV readers disagree on record count")
    return frame


def read_with_literal_keys(path, *, keys, delimiter=","):
    """Load a DataFrame preserving selected CSV key fields exactly as strings."""
    columns = [keys] if isinstance(keys, str) else list(keys)
    if not columns or len(set(columns)) != len(columns):
        raise ValueError("expected distinct key columns")
    text, raw = _snapshot(path, columns, delimiter)
    frame = _frame(text, delimiter, None, len(raw))
    for i, name in enumerate(columns):
        frame[name] = pd.Series(
            [row[i] for row in raw], index=frame.index, dtype=object
        )
    return frame


def _read(path, keys, delimiter):
    text, raw = _snapshot(path, keys, delimiter)
    frame = _frame(text, delimiter, keys, len(raw))[keys]
    inferred = [
        tuple(map(_scalar, row)) for row in frame.itertuples(index=False, name=None)
    ]
    return Table(raw, inferred, [str(t) for t in frame.dtypes])


def _check_types(left, right):
    if not left.literal or not right.literal:
        return
    for i, (a, b) in enumerate(zip(left.dtypes, right.dtypes)):
        if a == b:
            continue
        # Avoid claiming a match where a mixed numeric join could round an integer.
        if {a, b} <= {"int64", "uint64", "float64"} and all(
            abs(row[i]) <= 2**53
            for table in (left, right)
            for row in table.inferred
            if isinstance(row[i], int)
        ):
            continue
        raise ValueError(
            f"incompatible or unsupported key {i + 1} dtypes ({a} vs {b}). "
            "For literal IDs, read both sides with dtype=str, keep_default_na=False."
        )


def _index(primary, secondary):
    # Each distinct pair stores its frequency and first record number.
    groups = defaultdict(dict)
    for number, (key, other) in enumerate(zip(primary, secondary), 1):
        entry = groups[key].setdefault(other, [0, number])
        entry[0] += 1
    return groups


def _counts(left, right, limit):
    """Pair count by primary key, and examples that disagree on secondary."""
    total = shared = 0
    witnesses = []
    for key, a in left.items():
        b = right.get(key)
        if not b:
            continue
        block = sum(n for n, _ in a.values()) * sum(n for n, _ in b.values())
        overlap = sum(n * b[k][0] for k, (n, _) in a.items() if k in b)
        total += block
        shared += overlap
        if block == overlap or not limit:
            continue
        # A single unlike pair is enough. Never iterate a Cartesian product.
        x, y = next(iter(a)), next(iter(b))
        if x == y:
            if len(a) > 1:
                x = next(k for k in a if k != y)
            else:
                y = next(k for k in b if k != x)
        witnesses.append((block - overlap, a[x][1], b[y][1]))
    witnesses.sort(key=lambda w: (-w[0], w[1], w[2]))
    return total, shared, witnesses[:limit]


def _display(values):
    # JSON has no infinity literal.
    return [
        repr(v) if isinstance(v, float) and not math.isfinite(v) else v for v in values
    ]


def audit(
    left, right, *, keys, right_keys=None, delimiter=",", limit=3, show_keys=False
):
    """Return counts and witnesses for inner joins on one or more ordered keys."""
    if isinstance(keys, str):
        keys = [keys]
    if isinstance(right_keys, str):
        right_keys = [right_keys]
    lk = list(keys)
    rk = list(lk if right_keys is None else right_keys)
    if not lk or len(lk) != len(rk) or any(len(set(k)) != len(k) for k in (lk, rk)):
        raise ValueError("provide equal numbers of distinct key columns on each side")
    if limit < 0:
        raise ValueError("example limit must be nonnegative")
    a, b = _read(left, lk, delimiter), _read(right, rk, delimiter)
    _check_types(a, b)
    literal, shared, lost = _counts(
        _index(a.literal, a.inferred), _index(b.literal, b.inferred), limit
    )
    inferred, common, added = _counts(
        _index(a.inferred, a.literal), _index(b.inferred, b.literal), limit
    )
    if shared != common:
        raise RuntimeError("pair count consistency check failed")

    def example(w):
        size, i, j = w
        result = {"group_difference": size, "left_record": i, "right_record": j}
        for label, table, index in [("left", a, i - 1), ("right", b, j - 1)]:
            if show_keys:
                result[label + "_literal"] = table.literal[index]
                result[label + "_inferred"] = _display(table.inferred[index])
        return result

    return {
        "pandas_version": pd.__version__,
        "left_records": len(a.literal),
        "right_records": len(b.literal),
        "left_dtypes": a.dtypes,
        "right_dtypes": b.dtypes,
        "literal_pairs": literal,
        "inferred_pairs": inferred,
        "shared_pairs": shared,
        "added_pairs": inferred - shared,
        "lost_pairs": literal - shared,
        "added_examples": list(map(example, added)),
        "lost_examples": list(map(example, lost)),
    }


def summary(report):
    r = report
    lines = [
        f"Pairshift  |  pandas {r['pandas_version']}  |  {r['left_records']:,} x {r['right_records']:,} records",
        f"Key types   {', '.join(r['left_dtypes'])}  /  {', '.join(r['right_dtypes'])}",
        f"Literal pairs     {r['literal_pairs']:,}",
        f"Inferred pairs    {r['inferred_pairs']:,}",
        f"Shared {r['shared_pairs']:,}    Added {r['added_pairs']:,}    Lost {r['lost_pairs']:,}",
    ]
    for kind in ("added", "lost"):
        for row in r[kind + "_examples"]:
            lines.append(
                f"  {kind} group of {row['group_difference']:,}  |  left #{row['left_record']} x right #{row['right_record']}"
            )
            if "left_literal" in row:
                for side in ("left", "right"):
                    lines.append(
                        f"    {side:5} {json.dumps(row[side + '_literal'])} -> {json.dumps(row[side + '_inferred'])}"
                    )
    if r["added_pairs"] or r["lost_pairs"]:
        lines.append(
            "If keys are literal IDs, use pairshift.read_with_literal_keys on both inputs."
        )
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("left")
    p.add_argument("right")
    p.add_argument(
        "--on",
        action="append",
        required=True,
        help="key column, repeat for composite keys",
    )
    p.add_argument(
        "--right-on", action="append", help="matching columns in right CSV, in order"
    )
    p.add_argument("--delimiter", default=",")
    p.add_argument("--limit", type=int, default=3, help="example groups per direction")
    p.add_argument(
        "--show-keys", action="store_true", help="include actual key values in examples"
    )
    p.add_argument("--json", action="store_true")
    p.add_argument("--check", action="store_true", help="exit 1 if any pairs changed")
    args = p.parse_args(argv)
    try:
        result = audit(
            args.left,
            args.right,
            keys=args.on,
            right_keys=args.right_on,
            delimiter=args.delimiter,
            limit=args.limit,
            show_keys=args.show_keys,
        )
    except (OSError, ValueError, csv.Error, OverflowError) as exc:
        print(f"pairshift: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, allow_nan=False) if args.json else summary(result))
    return int(args.check and bool(result["added_pairs"] or result["lost_pairs"]))


if __name__ == "__main__":
    raise SystemExit(main())
