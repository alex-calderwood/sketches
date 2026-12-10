#!/usr/bin/env python
"""Reassociates clips with the Wikipedia pages they came from.

Reads a clips file (blank lines between clips, as md2pdf reads them),
searches English Wikipedia for each clip as an exact phrase, and writes
a copy of the file with `#// url: <url>` appended inside each clip --
`#//` comments out the rest of a clip, so the build ignores the line.

When a clip's full text isn't found (words may have been trimmed out of
the middle), the search hones down: sentences first, then the stretches
between commas and parentheses, then shorter and shorter word windows,
until something matches.

    python find_sources.py "data/Hatch Unordered Clips.md"

Writes `data/Hatch Unordered Clips (sourced).md` unless -o says where.
A clip that already carries a `#// url:` line is left as it is, so the
output of one run can be edited and run again.
"""

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from md2pdf import (strip_comments, strip_markdown, BREAK_TAG, SPACE_TAG,
                    PUNCT_TAG, SETTING_TAG, LINES_TAG, CLIP_COMMENT)

API = 'https://en.wikipedia.org/w/api.php'
USER_AGENT = 'clip-source-finder/0.1 (personal script)'
PAUSE = 0.4          # seconds between API calls
MAX_TRIES = 14       # phrase candidates per clip
SENTINELS = dict.fromkeys(map(ord, '\x02\x03\x0e\x0f\x12\x13'), ' ')

# footnote refs like [[d]](https://...#cite_note-16) and the rendered
# [citation needed] furniture; strip_markdown would leave crumbs of them
FOOTNOTE = re.compile(r'\[\[[^\]]{1,6}\]\]\((?:\\.|[^()])*\)')
CITE_NEEDED = re.compile(
    r'\[\s*_?\s*\[citation needed\]\((?:\\.|"[^"]*"|[^()])*\)\s*_?\s*\]',
    re.I)
HEADING_LINE = re.compile(r'^[ \t]*#{1,6}[ \t]')


def clip_words(chunk):
    """The searchable words of a clip: markdown, tags, headings and
    footnotes gone, quotes straightened."""
    s = CLIP_COMMENT.split(strip_comments(chunk), 1)[0]
    s = '\n'.join(l for l in s.splitlines() if not HEADING_LINE.match(l))
    s = CITE_NEEDED.sub(' ', s)
    s = FOOTNOTE.sub(' ', s)
    for tag in (BREAK_TAG, SPACE_TAG, PUNCT_TAG, LINES_TAG):
        s = tag.sub(' ', s)
    s = SETTING_TAG.sub(' ', s)
    s = strip_markdown(s).translate(SENTINELS)
    # curly quotes back to plain; drop the double ones (they'd end the
    # quoted phrase in the query), keep apostrophes inside words
    s = s.replace('‘', "'").replace('’', "'")
    s = re.sub(r'["“”~]', ' ', s)
    return s.split()


def candidates(words):
    """Phrases to try, longest and most faithful first, honing down for
    clips that had words trimmed out of them."""
    text = ' '.join(words)
    seen, out = set(), []

    def add(phrase_words):
        p = ' '.join(phrase_words).strip(' ,;:').strip()
        key = re.sub(r'[^\w\s]', '', p).lower().split()
        key = ' '.join(key)
        if key and key not in seen:
            seen.add(key)
            out.append(p)

    if len(words) <= 30:
        add(words)
    # sentences, longest first
    sentences = [s.split() for s in re.split(r'(?<=[.?!])\s+', text)]
    for s in sorted(sentences, key=len, reverse=True):
        add(s[:30])
    # stretches between commas / parens / semicolons: these dodge the
    # spot where a parenthetical was cut out
    segments = [s.split() for s in re.split(r'[,;:()—]|\.\s', text)]
    for s in sorted(segments, key=len, reverse=True):
        if len(s) >= 4:
            add(s)
    # sliding windows, wide to narrow
    for n in (10, 7, 5, 4):
        if len(words) <= n:
            continue
        for start in range(0, len(words) - n + 1, max(2, n // 2)):
            add(words[start:start + n])
    return out[:MAX_TRIES]


def search(phrase, tries=3):
    """One exact-phrase query; (totalhits, [titles])."""
    query = urllib.parse.urlencode({
        'action': 'query', 'list': 'search', 'format': 'json',
        'srsearch': '"%s"' % phrase, 'srlimit': 3, 'srnamespace': 0})
    req = urllib.request.Request('%s?%s' % (API, query),
                                 headers={'User-Agent': USER_AGENT})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)['query']
            return (data['searchinfo']['totalhits'],
                    [hit['title'] for hit in data['search']])
        except Exception as e:
            if attempt == tries - 1:
                raise
            print('  (retrying after %s)' % e, file=sys.stderr)
            time.sleep(2 * (attempt + 1))


def page_url(title):
    return ('https://en.wikipedia.org/wiki/'
            + urllib.parse.quote(title.replace(' ', '_'), safe="()'!,"))


def find_source(words, cache):
    """(url, note) for a clip, or (None, note). Cached by text, so a
    clip pasted twice is only searched once."""
    key = ' '.join(words).lower()
    if key in cache:
        return cache[key]
    result = (None, 'nothing matched')
    for i, phrase in enumerate(candidates(words)):
        time.sleep(PAUSE)
        hits, titles = search(phrase)
        if hits and titles:
            exact = i == 0 and len(phrase.split()) == len(words)
            note = '%d hit%s%s via "%s"' % (
                hits, '' if hits == 1 else 's',
                '' if exact else ' (honed to %d/%d words)'
                % (len(phrase.split()), len(words)),
                phrase if len(phrase) <= 60 else phrase[:57] + '...')
            if hits > 1:
                note += '; also: ' + ', '.join(titles[1:])
            result = (page_url(titles[0]), note)
            break
    cache[key] = result
    return result


def main():
    ap = argparse.ArgumentParser(
        description='Annotate each clip with the Wikipedia page it came '
                    'from, as a #// url: line.')
    ap.add_argument('input', nargs='?',
                    default='data/Hatch Unordered Clips.md',
                    help='clips file (default: %(default)s)')
    ap.add_argument('-o', '--output',
                    help='where to write (default: "<input> (sourced).md")')
    args = ap.parse_args()

    path = Path(args.input)
    out_path = (Path(args.output) if args.output
                else path.with_name('%s (sourced)%s' % (path.stem, path.suffix)))
    text = path.read_text(encoding='utf-8')

    # split like parse_chapter does, but keep the separators so the file
    # comes back out exactly as it went in
    pieces = re.split(r'(\n\s*\n)', text)
    cache, found, searched = {}, 0, 0
    out = []
    for i, piece in enumerate(pieces):
        out.append(piece)
        if i % 2 or '#// url:' in piece:
            continue                      # a separator, or already done
        words = clip_words(piece)
        if not words:
            continue                      # heading or empty
        searched += 1
        preview = ' '.join(words)[:58]
        print('%-60s' % (preview + ' ...' if len(preview) == 58 else preview),
              end=' ', flush=True, file=sys.stderr)
        url, note = find_source(words, cache)
        if url:
            found += 1
            out[-1] = piece.rstrip('\n') + '\n#// url: %s' % url
            print('-> %s\n   %s' % (url, note), file=sys.stderr)
        else:
            out[-1] = piece.rstrip('\n') + '\n#// url: not found'
            print('-> NOT FOUND', file=sys.stderr)

    out_path.write_text(''.join(out), encoding='utf-8')
    print('\n%d of %d clips matched -> %s' % (found, searched, out_path),
          file=sys.stderr)


if __name__ == '__main__':
    main()
