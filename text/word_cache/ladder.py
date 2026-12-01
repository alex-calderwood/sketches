#!/usr/bin/env python3
"""
Word ladders by edge-growth: each word in a chain is the one below it with a
single letter added to the left or right end.

    o
    no      (o + n on the left)
    now     (no + w on the right)
    snow    (now + s on the left)

Built bottom-up: level 1 is every 1-letter word; a length-L word is kept when
dropping its first OR last char yields a word kept at level L-1. Each level is
printed and appended to ladder_output.txt (flushed per level) so you can Ctrl-C
at any point and keep what's been written.

Usage:
    python ladder.py            # run until no new words (or Ctrl-C)
    python ladder.py 8          # stop after level 8
"""

import functools
import sqlite3
import sys

from lookup import DEFAULT_DB_PATH

# Origins to exclude from the dictionary (empty list = keep everything).
DISALLOW_ORIGINS = []

# Words to drop entirely (never a chain member or stepping stone).
STOPLIST = set("su ru sy v e f k l m q p w x v ia bb tr ob z ae cw abc ecc eccl icc ce bce acce ecce oa cp jc xvy lxvy clxvy xxxvy avy vdusy sy ssy olym mly faly xiy ys iy twppy nim kier imy ims dro nne nn nner nn nner aronners nursl rrs rsy rs kie ki ppy ue gueds hagued lly iby helvy ses osses ws snowse wser bbe bber chowseds ing upraisese iinger iinged whe wann viiiinger viiiering iiiering iiering viiiering xxxviiiering iiieringiiester iering iiinged ga ugand ri".split())

# Extra always-allowed words: common single-letter shortenings / homophones.yammeringe
# Added regardless of origin or stoplist; shown with source "start".
STARTLIST = {
    "a",  # a
    "b",  # be
    "c",  # see
    "i",  # I / eye
    "n",  # and / in
    "o",  # oh / owe
    "r",  # are
    "u",  # you
    "y",  # why
    "oro",

}

OUTPUT_PATH = "ladder_output.txt"


def load_words_by_length() -> dict[int, set[str]]:
    conn = sqlite3.connect(DEFAULT_DB_PATH)
    try:
        if DISALLOW_ORIGINS:
            qs = ",".join("?" * len(DISALLOW_ORIGINS))
            rows = conn.execute(
                f"SELECT word FROM all_words WHERE origin NOT IN ({qs})",
                DISALLOW_ORIGINS,
            )
        else:
            rows = conn.execute("SELECT word FROM all_words")
        by_len: dict[int, set[str]] = {}
        for (word,) in rows:
            if not word:
                continue
            w = word.strip().lower()
            if w and w not in STOPLIST:
                by_len.setdefault(len(w), set()).add(w)
        for w in STARTLIST:
            by_len.setdefault(len(w), set()).add(w)
        return by_len
    finally:
        conn.close()


def main() -> None:
    max_level = int(sys.argv[1]) if len(sys.argv) > 1 else None

    print("loading words...", flush=True)
    by_len = load_words_by_length()
    print(f"loaded {sum(len(s) for s in by_len.values())} words", flush=True)

    # chains[word] = every path (list of words) from a 1-letter seed up to `word`
    chains = {w: [[w]] for w in by_len.get(1, set())}

    with open(OUTPUT_PATH, "w") as out:
        level = 1
        write_level(out, level, chains)

        while chains and (max_level is None or level < max_level):
            level += 1
            next_chains: dict[str, list[list[str]]] = {}
            for w in by_len.get(level, set()):
                # both ends: drop-left (w[1:]) and drop-right (w[:-1])
                paths = []
                for sub in (w[1:], w[:-1]):
                    if sub in chains:
                        paths.extend(p + [w] for p in chains[sub])
                if paths:
                    next_chains[w] = paths
            if not next_chains:
                print(f"level {level}: no new words, stopping", flush=True)
                break
            chains = next_chains
            write_level(out, level, chains)


def render_chain(chain: list[str], show_origin: bool = True) -> str:
    """Stack each word at the column where it sits inside the final word.

        o
       no
       now    -> printed as:    o
      snow                      no
                                 now
                                snow
    """
    width = len(chain[-1])
    offsets = [0] * len(chain)
    for i in range(len(chain) - 2, -1, -1):
        # left-add: child = X + parent  -> parent shifts one column right
        offsets[i] = offsets[i + 1] + (1 if chain[i + 1][1:] == chain[i] else 0)
    return "\n".join(
        (" " * off + word).ljust(width) + ("\t" + origin_of(word) if show_origin else "")
        for word, off in zip(chain, offsets)
    )


_origin_conn = None


@functools.lru_cache(maxsize=None)
def origin_of(word: str) -> str:
    if word in STARTLIST:
        return "start"
    global _origin_conn
    if _origin_conn is None:
        _origin_conn = sqlite3.connect(DEFAULT_DB_PATH)
    row = _origin_conn.execute(
        "SELECT origin FROM all_words WHERE word = ? LIMIT 1", (word,)
    ).fetchone()
    return row[0] if row and row[0] else ""


def write_level(out, level: int, chains: dict[str, list[list[str]]]) -> None:
    n_paths = sum(len(p) for p in chains.values())
    header = f"=== level {level} ({len(chains)} words, {n_paths} paths) ==="
    print(header, flush=True)
    out.write(header + "\n")
    for word in sorted(chains):
        for chain in chains[word]:
            block = render_chain(chain)
            print(block + "\n", flush=True)
            out.write(block + "\n\n")
    out.flush()


if __name__ == "__main__":
    main()
