"""
Subword search: find words containing a substring and rank them by how many
times it occurs.

    python subwords.py ll               # words with the most "ll"s
    python subwords.py ll --top 50      # show more
    python subwords.py ll --min 2       # only words with >= 2 occurrences
    python subwords.py ll --overlap     # count overlapping matches (lll -> 2)
    python subwords.py ll --by density  # rank by occurrences per letter
    python subwords.py ll ss --all      # several subwords at once

Default word list is <repo>/text/wordlist/wl.txt (one word per line).
Matching is case-insensitive; the word list is deduplicated after lowercasing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

TEXT_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_WORDLIST = TEXT_DIR / "wordlist" / "wl.txt"


def load_words(path: Path | str = DEFAULT_WORDLIST) -> list[str]:
    """Lowercased, deduplicated words from a one-per-line file."""
    seen: set[str] = set()
    words: list[str] = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            w = line.strip().lower()
            if w and w not in seen:
                seen.add(w)
                words.append(w)
    return words


def count_occurrences(word: str, sub: str, overlap: bool = False) -> int:
    if not overlap:
        return word.count(sub)
    n = 0
    i = word.find(sub)
    while i != -1:
        n += 1
        i = word.find(sub, i + 1)
    return n


def rank(
    words: list[str],
    sub: str,
    *,
    min_count: int = 1,
    overlap: bool = False,
    by: str = "count",
) -> list[tuple[str, int]]:
    """(word, occurrences) pairs sorted best-first.

    by="count"   : most occurrences first; ties broken by shorter word, then alpha
    by="density" : occurrences per letter first; ties broken by count, then alpha
    """
    sub = sub.lower()
    hits = []
    for w in words:
        c = count_occurrences(w, sub, overlap)
        if c >= min_count:
            hits.append((w, c))
    if by == "density":
        hits.sort(key=lambda wc: (-wc[1] / len(wc[0]), -wc[1], wc[0]))
    else:
        hits.sort(key=lambda wc: (-wc[1], len(wc[0]), wc[0]))
    return hits


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    p.add_argument("subwords", nargs="+", help="substring(s) to search for")
    p.add_argument("--wordlist", type=Path, default=DEFAULT_WORDLIST)
    p.add_argument("--top", type=int, default=25, help="rows to show (default 25)")
    p.add_argument("--all", action="store_true", help="show every match")
    p.add_argument("--min", dest="min_count", type=int, default=1,
                   help="minimum occurrences to include (default 1)")
    p.add_argument("--overlap", action="store_true", help="count overlapping matches")
    p.add_argument("--by", choices=("count", "density"), default="count")
    args = p.parse_args(argv)

    if not args.wordlist.exists():
        print(f"word list not found: {args.wordlist}", file=sys.stderr)
        return 1
    words = load_words(args.wordlist)

    for sub in args.subwords:
        hits = rank(words, sub, min_count=args.min_count, overlap=args.overlap, by=args.by)
        shown = hits if args.all else hits[: args.top]
        print(f"# '{sub}': {len(hits)} words with >= {args.min_count} occurrence(s)"
              f"  (showing {len(shown)}, ranked by {args.by})")
        for w, c in shown:
            print(f"{c:>3}  {w}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
