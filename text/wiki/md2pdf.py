#!/usr/bin/env python
"""Build a chapbook PDF from markdown chapter files, via LaTeX.

The control file (book.yaml, next to this script) holds the book title,
font, color palettes, render modes, and the list of chapter markdown
files. Each chapter contributes the text under its `# Clips` heading:
clips are split on blank lines, cleaned of markdown/link syntax, run
together, and set each in its own color, cycling through the chapter's
palette. A chapter's name comes from its `# Title` heading (else the
filename) and appears as a running header.

`#br` in the clips splits a chapter into paragraphs; each is a real LaTeX
paragraph with its own line spacing, inner/outer margins and space above.
Render modes (`renders:`) give a list of `control_points:`, each setting
any of line spacing, paragraph space, inner/outer margins and ease. A
`#controlpoint` line in the markdown places the next one in the list
where it sits, and the settings are interpolated from control point to
control point (a chapter with no #controlpoint lines spreads them evenly,
first paragraph to last). TeX breaks lines and pages as usual; a
paragraph that crosses a page keeps its width, and its lines are moved
sideways at shipout so inner/outer land on the right side of each page.
Line spacing is exact (lines may touch or overlap), down to 0, which
prints every line on top of the last.

An `ease:` bends the path between control points (a named curve like
cubic, or a formula in x like x^2 + 3): the render's is the default, and
a control point's own holds from there on. A paragraph can also change
line by line, its lines moving
on toward the next paragraph's settings (#lines, or `by_line: true` in
the render for every paragraph); the line breaking for those happens in
style/chapbook-paragraphs.lua.

FORMATTING.md (next to this script) is a cheatsheet of the markdown it reads.
In any markdown file, %% comments %% and <!-- comments --> are left out,
and a [[Note#Heading]] link on a line of its own is replaced by that part
of the note, as an Obsidian embed (see expand_embeds).
A preface (`preface:` in book.yaml) is plain prose: blank lines separate
paragraphs, `## Heading` / `### Heading` become headings, and lines
starting with `>` a block quote.

Usage:
    python md2pdf.py                   # build from book.yaml
    python md2pdf.py other-book.yaml   # a different control file
    python md2pdf.py --tex-only        # just write the LaTeX project (e.g. for Overleaf)
    python md2pdf.py --no-punct        # don't add trailing periods
    python md2pdf.py --debug           # label each paragraph with its settings
    python md2pdf.py --debug line_spacing inner   # ...just these ones

Each build writes out/<book title>_<n>/: the PDF plus a self-contained LaTeX
project (main.tex, style/, chapters/), ready to upload to Overleaf. Each
chapter file has a style block (colors, fonts) above its paragraphs, and
can be swapped into another build's folder. Compiles with LuaLaTeX.

The look of the book (fonts, page layout, headings, title page, preface)
lives in templates/ next to this script; edit those files to change every
future build. Lines starting with %% there are notes that builds leave out.
"""

import argparse
import ast
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import zipfile
from pathlib import Path

# ---------------------------------------------------------------- defaults

DEFAULT_PALETTE = [
    '#295285',  # ink blue
    '#B24C29',  # rust
    '#2E6B42',  # forest
    '#733878',  # plum
    '#997014',  # ochre
    '#1A737A',  # teal
    '#8C2640',  # wine
    '#4D5466',  # slate
]

# Page and type measurements the layout is worked out from.
PAPER_W, PAPER_H = 5.5, 8.5   # inches
PT_PER_IN = 72.27
FONT_BASELINE_PT = 13.6       # single spacing for 11pt type (line_spacing 1);
                              # \chapbook@base in templates/chapters.tex matches
TOPSKIP_PT = 10.0             # set explicitly in the preamble to match
MIN_WIDTH_IN = 0.1            # narrowest text column allowed; below ~0.5in most
                              # words stick out past the column into the margin

# The book compiles with LuaLaTeX (fontspec fonts, paragraph placement);
# EXTRA_BIN_DIRS is where macOS tends to hide it.
ENGINE = 'lualatex'
EXTRA_BIN_DIRS = ["/Library/TeX/texbin", "/opt/homebrew/bin", "/usr/local/bin"]

# The LaTeX (and Lua) the build writes comes from templates/ next to this
# script: edit those files to change how every future build looks.
TEMPLATE_DIR = Path(__file__).resolve().parent / 'templates'
LUA_NAME = 'chapbook-paragraphs.lua'   # places paragraph lines on the page

# Closing quotes that punctuate() looks past when judging how a clip ends:
# a clip ending .” gets no extra period, but one ending in a bare ” does
# (the period goes after the quote).
CLOSING_QUOTES = '"\'”’'

# Endings that count as punctuated (judged before any closing quotes); a
# clip ending in anything else gets a period added.
GOOD_ENDINGS = ('.', ';', ',', ':', '!', '?', '-', '—', '–', '…',
                '"', '\u201d', "'", '\u2019')

# The clip tags. Each can sit anywhere in a clip and is removed from the
# text; the build reads them one by one in parse_chapter.

# #punct / #nopunct (interchangeable) set how a clip ends:
#   #punct alone      -> no punctuation added to this clip
#   #punct… / #punct?! -> end the clip with that mark instead of a period
#                        (added even if it already ends in one)
PUNCT_TAG = re.compile(r'[ \t]*#(?:no)?punct([^\w\s\x12\x13\U000F0000-\U000FFFFD]*)'
                       r'(?!\w)', re.I)

# #// comments out the rest of the clip, tags included.
CLIP_COMMENT = re.compile(r'#//')

# #/n breaks the line at that spot (like a single newline in the clip).
# It travels as \x12 until written out as \newline; a clip of nothing but
# #/n just breaks the line between its neighbors.
BREAK_TAG = re.compile(r'[ \t]*#/n[ \t]*', re.I)
BREAK = '\x12'

# #br ends the paragraph there (anywhere in a clip, or as a clip of its
# own). Each paragraph gets its own spacing and margins, stepped along by
# a render. It travels as \x13 until split_paragraphs splits on it.
SPACE_TAG = re.compile(r'[ \t]*#br\b[ \t]*', re.I)
SPACE = '\x13'

# #controlpoint places the render's next control point where it sits; the
# rest of its line is its title (#controlpoint alpha), shown in the
# build's printout; #lines / #nolines make its paragraph change line by
# line, or not. Each
# travels as one private-use character (MARK_BASE + its number) until
# split_paragraphs sees which paragraph holds it. #set and #nudge are gone
# (control points took their place): their lines are left out, with a
# warning.
CONTROL_TAG = re.compile(r'#control_?point\b[ \t]*([^\n\x12\x13]*)', re.I)
OLD_SET_TAG = re.compile(r'#(?:set|nudge)\b[ \t]*[^\n\x12\x13]*', re.I)
LINES_TAG = re.compile(r'#(no)?lines(?![\w\[/])', re.I)
MARK_BASE = 0xF0000
MARK = '[\U000F0000-\U000FFFFD]'

# A clip that is just a `## Heading` (or ### and deeper) line prints as a
# heading, as in the preface, above the paragraph it starts. It travels
# as \x16 + its level (2 or 3) + its text.
HEADING_CLIP = re.compile(r'(#{2,6})[ \t]+([^\n\x12\x13]+?)[ \t#]*')
HEAD = '\x16'

# the end of a clip that punctuation goes in front of: trailing #/n and
# #br breaks, whitespace and tag markers
TAIL = re.compile('[\x12\x13\n \U000F0000-\U000FFFFD]*\\Z')


# ---------------------------------------------------------------- the printout
#
# The build prints in sections rather than as it goes: fonts, control
# points and warnings are gathered here while the chapters are read and
# the LaTeX written, and print_report shows them before LaTeX runs; the
# chapter table (print_summary) comes last.

WARNINGS = []         # (where, message): where is a file name, or ''
CONTROL_TABLES = []   # (heading, all matched, verdict, rows) per rendered chapter
FONT_NOTES = {}       # font name -> the folder or .zip its files came from,
                      # or None (no files found: it must be installed)
FONT_PLACES = []      # the folders and .zips font files were looked for in
STYLED = sys.stdout.isatty()   # bold and colors only on a terminal
BOLD, DIM, RED, GREEN, YELLOW = '1', '2', '31', '32', '33'


def warn(where, message):
    """Notes a problem for the printout's warnings section; where is the
    file (or setting) it's about."""
    WARNINGS.append((str(where or ''), message))


def styled(text, code):
    """Text in a terminal style (BOLD, DIM, RED...), or as is when the
    output isn't a terminal."""
    return '\033[%sm%s\033[0m' % (code, text) if STYLED and text and code else text


def short_path(p):
    """A path as the printout shows it: relative to the folder the build
    runs from if that's close by, else from ~."""
    p = Path(p).resolve()
    rel = os.path.relpath(p)
    if rel.count('..') <= 2:
        return rel
    try:
        return '~/' + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


def section(title):
    """Starts a section of the printout."""
    print()
    print(styled(title, BOLD))


def print_report():
    """Prints the fonts, control points and warnings gathered so far."""
    if FONT_NOTES:
        # two kinds: fonts whose files were found, which the build copies
        # into its own fonts/ folder (so it also builds on Overleaf), and
        # fonts with no files found, which LuaLaTeX has to find installed
        section('fonts')
        groups = {}
        for name, src in FONT_NOTES.items():
            groups.setdefault(src, []).append(name)
        bundled = [(', '.join(names), 'from ' + short_path(src))
                   for src, names in groups.items() if src]
        if bundled:
            print('  bundled ' + styled("(copied into the build's fonts/ folder)",
                                        DIM))
            width = max(len(names) for names, _ in bundled)
            for names, src in bundled:
                print('    %s  %s' % (names.ljust(width), styled(src, DIM)))
        if None in groups:
            looked = (' in ' + ' or '.join(short_path(s) for s in FONT_PLACES)
                      if FONT_PLACES else '')
            print('  from this computer ' + styled(
                '(no font files for them%s, so LuaLaTeX uses the installed '
                'font, and stops if there isn\'t one)' % looked, DIM))
            print('    ' + ', '.join(groups[None]))
    if CONTROL_TABLES:
        section('control points')
        for k, (heading, ok, verdict, rows) in enumerate(CONTROL_TABLES):
            if k:
                print()
            print('  %s   %s' % (styled(heading, BOLD),
                                 styled(('✓ ' if ok else '✗ ') + verdict,
                                        GREEN if ok else RED)))
            widths = [max(len(r[c]) for r in rows) for c in range(3)]
            for no, title, where, desc, flag in rows:
                line = '  %s  %s  %s  ' % (styled(no.rjust(widths[0] + 2), DIM),
                                           title.ljust(widths[1]),
                                           styled(where.ljust(widths[2]),
                                                  RED if flag else DIM))
                print(line + styled(desc, RED if flag == 'missing' else
                                    DIM if flag else ''))
    if WARNINGS:
        section('warnings (%d)' % len(WARNINGS))
        width = min(28, max(len(where) for where, _ in WARNINGS))
        cols = shutil.get_terminal_size((100, 20)).columns
        for where, message in WARNINGS:
            lines = textwrap.wrap(message, max(40, cols - width - 4)) or ['']
            print('  %s  %s' % (styled(where.ljust(width), YELLOW), lines[0]))
            for more in lines[1:]:
                print('  %s  %s' % (' ' * width, more))


def added(mark):
    """Marks punctuation the build added (between \\x10 ... \\x11), so it
    can later be wrapped in \\addedpunct and take the punctuation_palette
    color."""
    return '\x10%s\x11' % mark

# ---------------------------------------------------------------- cleaning


def strip_markdown(chunk):
    """Turns a markdown fragment into plain prose: links keep their text,
    URLs and images go, emphasis becomes sentinel characters, and
    straight quotes become curly ones."""
    s = chunk
    # images (obsidian embeds and standard markdown) disappear entirely
    s = re.sub(r'!\[\[[^\]]*\]\]', '', s)
    s = re.sub(r'!\[[^\]]*\]\((?:\\.|[^()])*\)', '', s)
    # wikilinks: [[target|label]] -> label, [[target]] -> target
    s = re.sub(r'\[\[([^\]|]+)\|([^\]]+)\]\]', r'\2', s)
    s = re.sub(r'\[\[([^\]]+)\]\]', r'\1', s)
    # markdown links: [text](url "title") -> text
    # urls may contain \( \); quoted titles may contain bare parens
    s = re.sub(r'\[([^\]]+)\]\((?:\\.|"[^"]*"|[^()])*\)', r'\1', s)
    # bare urls go away
    s = re.sub(r'https?://\S+', '', s)
    # strikethrough markers drop, text stays; *italic* / **bold** become
    # sentinel chars so they survive latex_escape (expanded in emph_tex)
    s = re.sub(r'~~(.+?)~~', r'\1', s, flags=re.S)
    s = re.sub(r'\*\*(.+?)\*\*', '\x02\\1\x03', s, flags=re.S)
    s = re.sub(r'\*([^*\n]+)\*', '\x0e\\1\x0f', s)
    s = re.sub(r'(?<![\w\\])_([^_\n]+)_(?!\w)', '\x0e\\1\x0f', s)
    # heading / blockquote / list furniture at line starts
    s = re.sub(r'^\s*#{1,6}\s*', '', s, flags=re.M)
    s = re.sub(r'^\s*>\s?', '', s, flags=re.M)
    s = re.sub(r'^\s*[-*+]\s+', '', s, flags=re.M)
    # compact whitespace, but keep single newlines: they become forced
    # line breaks in the PDF (blank lines still split phrases upstream)
    s = re.sub(r'[ \t]+', ' ', s)
    s = re.sub(r' *\n *', '\n', s).strip()
    # straight quotes -> curly (LaTeX sets a straight " as a right quote)
    s = re.sub(r'(^|[\s(\[{\u2013\u2014-])"', '\\1\u201c', s)
    s = s.replace('"', '\u201d')
    s = re.sub(r"(^|[\s(\[{\u2013\u2014-])'", '\\1\u2018', s)
    s = s.replace("'", '\u2019')
    return s


def is_noise(s):
    """Tells whether a chunk is only rules, punctuation or leftover
    markdown furniture, with no words worth printing."""
    return not s or re.fullmatch(r'[-*_=\s.,;:]+', s) is not None


def punctuate(s):
    """Adds a period to a clip that doesn't already end in punctuation,
    looking past trailing emphasis and closing quotes to judge."""
    end = s.rstrip('\x02\x03\x0e\x0f' + CLOSING_QUOTES)
    return s if end.endswith(GOOD_ENDINGS) else s + added('.')


def latex_escape(s):
    """Escapes the characters LaTeX treats as commands (\\ { } & % $ # _ ~ ^)
    so they print as themselves."""
    s = s.replace('\\', '\x00')
    for ch, rep in (('{', r'\{'), ('}', r'\}'), ('&', r'\&'), ('%', r'\%'),
                    ('$', r'\$'), ('#', r'\#'), ('_', r'\_'),
                    ('~', r'\textasciitilde{}'), ('^', r'\textasciicircum{}')):
        s = s.replace(ch, rep)
    return s.replace('\x00', r'\textbackslash{}')


def emph_tex(s):
    """Turns the emphasis sentinels from strip_markdown into \\textbf /
    \\textit. Run it after latex_escape, on text headed into the book."""
    for ch, rep in (('\x02', r'\textbf{'), ('\x03', '}'),
                    ('\x0e', r'\textit{'), ('\x0f', '}')):
        s = s.replace(ch, rep)
    return s

# ---------------------------------------------------------------- chapters


def strip_comments(text):
    """Removes Obsidian %% comments %% and HTML <!-- comments -->, which may
    span lines. A comment filling its own line(s) leaves no blank line
    behind, so it can't split a clip in two."""
    text = re.sub(r'^[ \t]*(%%.*?%%|<!--.*?-->)[ \t]*\n', '', text,
                  flags=re.S | re.M)
    return re.sub(r'%%.*?%%|<!--.*?-->', '', text, flags=re.S)


def extract_section(text, name):
    """Finds the text under the `# name` heading, up to the next H1 (or the
    end of the file); None if there's no such heading."""
    m = re.search(r'^#\s*%s\s*$' % re.escape(name), text, flags=re.M | re.I)
    if not m:
        return None
    rest = text[m.end():]
    # an H1 is "# " -- a # followed by a space, as in Obsidian -- so lines
    # starting with a tag (#//, #/n, #punct, ...) don't end the section
    nxt = re.search(r'^#[ \t]', rest, flags=re.M)
    return rest[:nxt.start()] if nxt else rest


def extract_title(text, path):
    """Finds a chapter's name: the text under its `# Title` heading if it
    has one, else the filename."""
    section = extract_section(text, 'Title')
    if section:
        for chunk in re.split(r'\n\s*\n', section):
            s = strip_markdown(chunk)
            if not is_noise(s):
                return s
    return path.stem

# ---------------------------------------------------------------- embeds

# An Obsidian link on a line of its own -- [[Note]], [[Note#Heading]],
# [[Note#Heading#Subheading]], [[Note#^block]], with or without the ! of
# an embed, and with any |label -- is replaced by that part of the note,
# as Obsidian shows an embed. A link inside a sentence stays a link (just
# its text), and ![[picture.png]] is still left out.
EMBED_LINE = re.compile(r'^[ \t]*!?\[\[([^\]\n]+)\]\][ \t]*$', re.M)
EMBED_DEPTH = 8          # embeds within embeds, this many deep at most
OTHER_FILE = re.compile(r'\.(?!md\Z)[A-Za-z][A-Za-z0-9]{0,4}\Z', re.I)


def find_note(name, roots):
    """Finds the markdown file a link names (Note, or folder/Note), as
    Obsidian does: right in one of the roots, else anywhere under them
    (the shortest path wins); None if there's none."""
    rel = Path(name if name.lower().endswith('.md') else name + '.md')
    for root in roots:
        if (root / rel).is_file():
            return root / rel
    want = [p.lower() for p in rel.parts]
    hits = set()
    for root in roots:
        for p in root.rglob('*.md'):
            if [q.lower() for q in p.parts[-len(want):]] == want and p.is_file():
                hits.add(p.resolve())
    return min(hits, key=lambda p: (len(p.parts), str(p))) if hits else None


def heading_key(s):
    """A heading as a link names it: no emphasis or brackets, any case."""
    return ' '.join(re.sub(r'[*_`~\[\]]', '', s).split()).lower()


def heading_section(text, heading):
    """The text under a heading (not the heading line itself), down to the
    next heading of the same level or higher; None if there's no such
    heading."""
    for m in re.finditer(r'^(#{1,6})[ \t]+(.+?)[ \t#]*$', text, flags=re.M):
        if heading_key(m.group(2)) == heading_key(heading):
            rest = text[m.end():]
            nxt = re.search(r'^#{1,%d}[ \t]' % len(m.group(1)), rest, flags=re.M)
            return rest[:nxt.start()] if nxt else rest
    return None


def block_of(text, ident):
    """The block (paragraph, list, quote) marked ^ident: the one ending in
    it, or the one just above a line holding only it; None if none is."""
    chunks = re.split(r'\n\s*\n', text)
    mark = re.compile(r'(?:\A|[ \t\n])\^%s[ \t]*\Z' % re.escape(ident))
    for k, chunk in enumerate(chunks):
        chunk = chunk.rstrip()
        m = mark.search(chunk)
        if m:
            block = chunk[:m.start()].rstrip()
            return block if block.strip() or not k else chunks[k - 1]
    return None


def note_part(text, sub, section_name):
    """The part of a note a link asks for: under #Heading (#A#B for B
    under A), the ^block, or with neither, its `# section_name` section if
    it has one (a chapter embeds another's clips), else all of it."""
    if not sub:
        text = re.sub(r'\A---[ \t]*\n.*?\n---[ \t]*(?:\n|\Z)', '', text, flags=re.S)
        part = extract_section(text, section_name)
        return text if part is None else part
    for piece in sub.split('#'):
        piece = piece.strip()
        if piece.startswith('^'):
            text = block_of(text, piece[1:])
        elif piece:
            text = heading_section(text, piece)
        if text is None:
            return None
    return text


def expand_embeds(text, path, roots, section_name, seen=()):
    """Replaces each link on a line of its own (EMBED_LINE) with the text
    it names, set off by blank lines so it splits into clips like any
    other; links in what it brings in are followed too. path is the file
    the text is from, roots the folders notes are looked for in. A link
    that can't be followed is left out, with a warning."""
    def embed(m):
        target = m.group(1).split('|', 1)[0].strip()
        name, _, sub = target.partition('#')
        name = name.strip()
        if OTHER_FILE.search(name):
            return m.group(0)        # a picture or other file
        link = '[[%s]]' % target
        note = find_note(name, roots) if name else path
        if note is None:
            warn(path.name, '%s left out: no note named "%s" (looked in %s)'
                 % (link, name, ', '.join(short_path(r) for r in roots)))
            return ''
        key = (Path(note).resolve(), sub.strip().lower())
        if key in seen or len(seen) >= EMBED_DEPTH:
            warn(path.name, '%s left out: it embeds itself' % link)
            return ''
        part = note_part(strip_comments(note.read_text(encoding='utf-8')),
                         sub, section_name)
        if part is None:
            warn(path.name, '%s left out: no heading "%s" in %s'
                 % (link, sub, note.name))
            return ''
        part = expand_embeds(part, note, roots, section_name, seen + (key,))
        return '\n\n' + part.strip('\n') + '\n\n'
    return EMBED_LINE.sub(embed, text)


def note_roots(path, roots):
    """The folders to look for linked notes in: the file's own, then the
    ones given (each once)."""
    out = []
    for r in [path.parent] + list(roots or []):
        r = Path(r).resolve()
        if r not in out:
            out.append(r)
    return out


def parse_chapter(path, section_name, add_punct, roots=None):
    """Reads one chapter's markdown into (chapter name, paragraphs, tags).

    The clips under its `# Clips` heading (blank lines between them) are
    cleaned up, their tags carried out, and periods added; then #br splits
    them into paragraphs (see split_paragraphs for their shape, and for
    the tags: each paragraph's #controlpoint / #lines). A [[Note#Heading]]
    line brings in that part of another note first (expand_embeds),
    looked for beside the chapter and under the folders in roots."""
    text = strip_comments(path.read_text(encoding='utf-8'))
    source = extract_section(text, section_name)
    if source is None:
        warn(path.name, 'no "# %s" heading, so the whole file is used'
             % section_name)
        source = text
    source = expand_embeds(source, path, note_roots(path, roots), section_name)
    phrases, marks = [], []
    controls = [0]     # #controlpoints so far: each takes the next point
    old_sets = []

    def keep(tag):
        """Sets a settings tag aside, leaving a marker in its place."""
        marks.append(tag)
        return chr(MARK_BASE + len(marks) - 1)

    def control(m):
        controls[0] += 1
        return keep({'control': controls[0] - 1,
                     'title': strip_markdown(m.group(1)).strip()})

    def old_set(m):
        old_sets.append(m.group().strip())
        return ''

    for chunk in re.split(r'\n\s*\n', source):
        chunk = CLIP_COMMENT.split(chunk, 1)[0].rstrip()
        chunk = BREAK_TAG.sub(BREAK, chunk)
        chunk = SPACE_TAG.sub(SPACE, chunk)
        # tags come out before the markdown is cleaned (an old #set's
        # underscores or *s would read as italics)
        chunk = OLD_SET_TAG.sub(old_set, chunk)
        chunk = CONTROL_TAG.sub(control, chunk)
        chunk = LINES_TAG.sub(lambda m: keep({'lines': not m.group(1)}), chunk)
        # a ## heading (any tags beside it go to the paragraph it starts)
        h = HEADING_CLIP.fullmatch(re.sub(MARK, '', chunk).strip())
        if h:
            title = strip_markdown(h.group(2))
            if not is_noise(title):
                phrases.append(HEAD + str(min(len(h.group(1)), 3)) + title)
            phrases.append(''.join(re.findall(MARK, chunk)))
            continue
        # the last tag wins: '' = no punctuation, else that mark
        tags = [m.group(1) for m in PUNCT_TAG.finditer(chunk)]
        chunk = PUNCT_TAG.sub('', chunk)
        # a tag alone on its line shouldn't leave an empty line behind
        chunk = re.sub(r'\n[ \t]*(?=\n)', '', chunk).strip()
        s = strip_markdown(chunk)
        if is_noise(re.sub(MARK, '', s)):
            # a clip of nothing but settings tags is kept for the tags
            s = ''.join(re.findall(MARK, s))
            if not s:
                continue
        # punctuation goes before any trailing #/n / #br breaks and tags
        body = s[:TAIL.search(s).start()]
        tail = s[len(body):]
        if body:
            if tags:
                if tags[-1]:
                    body += added(tags[-1])
            elif add_punct:
                body = punctuate(body)
        phrases.append(body + tail)
    if old_sets:
        warn(path.name, '%d #set / #nudge line%s left out (e.g. "%s"): they\'re '
             'gone; put a #controlpoint there and its settings in the '
             'render\'s control_points: in book.yaml'
             % (len(old_sets), '' if len(old_sets) == 1 else 's', old_sets[0]))
    paras, tags = split_paragraphs(phrases, marks, path.name)
    return extract_title(text, path), paras, tags


def has_text(s):
    """Tells whether a clip has anything besides breaks and whitespace."""
    return bool(s.strip(BREAK + SPACE + '\n '))


def glyph_count(s):
    """Counts the printed characters in a piece of clip (no spaces or
    markers): how far along its paragraph a tag sits is measured in
    these, as the Lua helper measures its lines in glyphs."""
    return len(re.sub(r'\s', '', plain(s.replace(BREAK, ' '))))


def take_marks(piece, found, before):
    """Takes the tag markers out of a piece of clip, adding [number,
    characters before it in the paragraph] for each to found (before
    is the count up to this piece). A line holding nothing but tags goes
    with them, so a tag on its own line doesn't leave a line break
    behind."""
    for m in re.finditer(MARK, piece):
        found.append([ord(m.group()) - MARK_BASE,
                      before + glyph_count(piece[:m.start()])])
    piece = re.sub(r'(?m)^ *(?:%s *)+(?:\n|\Z)' % MARK, '', piece)
    return re.sub(' ?' + MARK, '', piece)


def merge_tags(found):
    """Combines the settings tags found in one paragraph, given as (tag,
    place) pairs, into {points, lines}. place runs from 0 (before any of
    its text: the first line) to 1 (after all of it: the last line);
    points is [(place, [(number, title)])] in order, one per place a
    #controlpoint sits (number counts them through the chapter, from 0;
    title is the rest of its line, maybe ''). Where two #lines tags meet,
    the later wins."""
    tag = {'points': {}, 'lines': None}
    for t, place in found:
        if t.get('control') is not None:
            tag['points'].setdefault(place, []).append((t['control'], t['title']))
        if t.get('lines') is not None:
            tag['lines'] = t['lines']
    tag['points'] = sorted(tag['points'].items())
    return tag


def split_paragraphs(phrases, marks, where=''):
    """Splits the clips into paragraphs at each #br, as (paragraphs, tags)
    (where: the chapter's file name, for warnings).

    Each paragraph is a list of (clip text, continues). continues is True
    for the part of a clip after a #br inside it, so that part keeps the
    clip's color and font. Paragraphs with no text (from #br #br, or a
    #br at the very start) are dropped.

    tags has one entry per paragraph (see merge_tags): the settings tags
    written in it, looked up in marks, each with its place in the
    paragraph's text (the share of its characters before the tag). Tags
    in a dropped paragraph move on to the start of the next one (or, at
    the very end, to the end of the last). A ## heading clip starts a
    paragraph too, and goes in its tags as headings: [(level, text)]."""
    paras, found, chars, heads = [[]], [[]], [0], [[]]

    def new_paragraph():
        paras.append([])
        found.append([])
        chars.append(0)
        heads.append([])

    for s in phrases:
        # a ## heading starts a paragraph (if one has begun) and sits on it
        if s.startswith(HEAD):
            if any(has_text(c) for c, _ in paras[-1]):
                new_paragraph()
            heads[-1].append((int(s[1]), s[2:]))
            continue
        colored = False   # has an earlier part of this clip been set?
        for j, piece in enumerate(s.split(SPACE)):
            if j:
                new_paragraph()
            piece = take_marks(piece, found[-1], chars[-1]).strip('\n ')
            if piece:
                paras[-1].append((piece, colored and has_text(piece)))
                colored = colored or has_text(piece)
                chars[-1] += glyph_count(piece)
    kept, kept_found, kept_heads, carry, carry_heads = [], [], [], [], []
    for p, f, n, hd in zip(paras, found, chars, heads):
        if any(has_text(c) for c, _ in p):
            kept.append(p)
            kept_found.append([(k, 0.0) for k, _ in carry]
                              + [(k, min(1.0, b / float(n or 1))) for k, b in f])
            kept_heads.append(carry_heads + hd)
            carry, carry_heads = [], []
        else:
            carry += f
            carry_heads += hd
    if carry and kept_found:
        kept_found[-1] += [(k, 1.0) for k, _ in carry]
    for _, title in carry_heads:
        warn(where, 'heading "%s" left out: no clips after it' % plain(title))
    tags = [merge_tags([(marks[k], place) for k, place in f]) for f in kept_found]
    for tag, hd in zip(tags, kept_heads):
        tag['headings'] = hd
    return kept, tags


# a markdown heading line in the preface: its #s and its text
HEADING_LINE = re.compile(r'^[ \t]*(#{1,6})[ \t]+(.+?)[ \t#]*$')


def parse_prose(path, roots=None):
    """Reads a plain-prose file like the preface into (name, blocks).

    Each block is (kind, text), kind being 'para', 'section' (## heading),
    'subsection' (### or deeper) or 'quote' (lines starting with >). The
    body is the `# Body` section if there is one, otherwise everything
    outside a `# Title` section. Blank lines separate paragraphs; nothing
    is colored or punctuated. [[Note#Heading]] lines bring in other notes,
    as in a chapter."""
    text = strip_comments(path.read_text(encoding='utf-8'))
    body = extract_section(text, 'Body')
    if body is None:
        body = re.sub(r'^#\s*Title\s*$.*?(?=^#[ \t]|\Z)', '', text,
                      flags=re.M | re.S | re.I)
    body = expand_embeds(body, path, note_roots(path, roots), 'Body')
    blocks = []
    for chunk in re.split(r'\n\s*\n', body):
        lines = chunk.strip('\n').split('\n')
        # a heading may sit directly above its paragraph
        while lines and HEADING_LINE.match(lines[0]):
            m = HEADING_LINE.match(lines.pop(0))
            s = strip_markdown(m.group(2))
            if not is_noise(s):
                blocks.append(('section' if len(m.group(1)) <= 2
                               else 'subsection', s))
        filled = [ln for ln in lines if ln.strip()]
        quote = bool(filled) and all(re.match(r'\s*>', ln) for ln in filled)
        s = strip_markdown('\n'.join(lines))
        if not is_noise(s):
            blocks.append(('quote' if quote else 'para', s))
    return extract_title(text, path), blocks

# ---------------------------------------------------------------- settings


def as_settings(node):
    """Reads yaml settings into plain dicts, so a list of one-key entries
    (`- outer: 0.6in`) works the same as a mapping (`outer: 0.6in`)."""
    if node is None:
        return {}
    if isinstance(node, list):
        merged = {}
        for item in node:
            if not isinstance(item, dict):
                sys.exit('bad settings entry: %r' % (item,))
            merged.update(item)
        node = merged
    if isinstance(node, dict):
        return {k: as_settings(v) if isinstance(v, (list, dict)) else v
                for k, v in node.items()}
    return node


def parse_size(value):
    """Reads a size like 0.6in / 15mm / 40pt as inches (a bare number is
    inches already)."""
    m = re.fullmatch(r'\s*(-?[\d.]+)\s*(in|cm|mm|pt)?\s*', str(value))
    if not m:
        sys.exit('bad size: %r' % (value,))
    per_in = {'in': 1.0, 'cm': 2.54, 'mm': 25.4, 'pt': PT_PER_IN}
    return float(m.group(1)) / per_in[m.group(2) or 'in']


def hex_color(value):
    """Reads a palette color like "#29527A" as the 6 hex digits LaTeX wants."""
    h = str(value).lstrip('#').strip().upper()
    if not re.fullmatch(r'[0-9A-F]{6}', h):
        sys.exit('bad palette color %r (want hex like "#29527A")' % value)
    return h


def parse_spacing(value, context):
    """Reads a line_spacing setting: a multiple of single spacing, as in
    Word (1 = single, 0 = every line printed on top of the last). It
    can't go below 0."""
    s = float(value)
    if s < 0:
        sys.exit('%s: line_spacing %g is below 0 (0 already prints every '
                 'line on top of the last)' % (context, s))
    return s


def parse_space(value):
    """Reads a paragraph_space setting as points: extra space between
    paragraphs, on top of the usual step from one line to the next.

    A bare number counts lines of single spacing (1 = 13.6pt, one blank
    line in single-spaced text), whatever the paragraph's own line
    spacing; anything else is a size like 6pt / 0.2in. Negative pulls
    the next paragraph up over the one before."""
    m = re.fullmatch(r'\s*(-?[\d.]+)\s*(lines?)?\s*', str(value))
    if m:
        return float(m.group(1)) * FONT_BASELINE_PT
    return parse_size(value) * PT_PER_IN


def lerp(a, b, t):
    """The value a fraction t of the way from a to b."""
    return a + (b - a) * t


# ---------------------------------------------------------------- easing
#
# An ease bends the path from one setting to the next. It's a formula in
# x, where x runs 0 -> 1 from the start of a stretch to its end. The
# formula is rescaled so that it starts at the first setting and ends at
# the second: x^2 + 3 is the same curve as x^2. A formula that ends
# where it started (like sin(pi*x)) isn't rescaled; it heads out toward
# the second setting (1 = all the way there) and comes back.

EASES = {
    'linear': 'x',
    'ease_in': 'x^2', 'quadratic': 'x^2',
    'ease_out': '1 - (1-x)^2',
    'ease_in_out': '3x^2 - 2x^3', 'smooth': '3x^2 - 2x^3',
    'cubic': 'x^3', 'cubic_in': 'x^3',
    'cubic_out': '1 - (1-x)^3',
    'cubic_in_out': '4x^3 if x < 0.5 else 1 - (2 - 2x)^3 / 2',
    'sine': '(1 - cos(pi*x)) / 2',
    'sqrt': 'sqrt(x)',
    'expo': '2^(10x - 10)',
    'there_and_back': 'sin(pi*x)',
    'jump': '0 if x < 0.5 else 1',
}

# what an ease formula may use besides x (t means x too)
EASE_NAMES = {name: getattr(math, name) for name in (
    'sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'sinh', 'cosh', 'tanh',
    'exp', 'log', 'log2', 'log10', 'sqrt', 'floor', 'ceil')}
EASE_NAMES.update(abs=abs, min=min, max=max, pow=math.pow,
                  pi=math.pi, e=math.e, tau=math.tau)
EASE_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name,
              ast.Load, ast.Call, ast.IfExp, ast.Compare, ast.BoolOp,
              ast.operator, ast.unaryop, ast.cmpop, ast.boolop)


def linear(u):
    """The straight path, which renders take unless told otherwise."""
    return u


def make_ease(spec, context):
    """Reads an ease (a name from EASES, or a formula in x) as a function
    taking 0 -> 1 to 0 -> 1 (see the note above on rescaling).

    Formulas are written as on paper: ^ for powers, 3x for 3*x,
    x(1 - x), and Python's `a if x < 0.5 else b` for a curve in pieces."""
    text = str(spec).strip()
    formula = EASES.get(re.sub(r'[\s-]+', '_', text.lower()), text)
    where = '%s: ease %r' % (context, text)
    # rewrite it as Python: ^ -> **, and a * wherever one is implied
    src = formula.lower().replace('^', '**')
    implied = r'\s*(?=(?!(?:if|else|and|or|not)\b)[a-z(])'
    src = re.sub(r'(?<![a-z_\d.])(\d*\.?\d+)' + implied, r'\1*', src)  # 3x
    src = re.sub(r'\)' + implied, ')*', src)                 # (1 - x)(1 + x)
    src = re.sub(r'\b([xt])\s*(?=\()', r'\1*', src)          # x(1 - x)
    try:
        tree = ast.parse(src, mode='eval')
    except SyntaxError:
        sys.exit('%s: can\'t read the formula (as Python: %s)' % (where, src))
    # only arithmetic on x, numbers and EASE_NAMES gets through
    for n in ast.walk(tree):
        if (not isinstance(n, EASE_NODES)
                or isinstance(n, ast.Constant)
                and not isinstance(n.value, (int, float))
                or isinstance(n, ast.Call) and not isinstance(n.func, ast.Name)):
            sys.exit('%s: only arithmetic in x is allowed' % where)
        if isinstance(n, ast.Name) and n.id not in EASE_NAMES and n.id not in ('x', 't'):
            sys.exit('%s: unknown name %r (formulas use x; names known: %s)'
                     % (where, n.id, ', '.join(sorted(EASE_NAMES))))
    code = compile(tree, '<ease>', 'eval')

    def raw(x):
        try:
            return float(eval(code, {'__builtins__': {}},
                              dict(EASE_NAMES, x=x, t=x)))
        except (ValueError, ZeroDivisionError, OverflowError, TypeError) as e:
            sys.exit('%s: fails at x = %g (%s)' % (where, x, e))

    f0, f1 = raw(0.0), raw(1.0)
    if abs(f1 - f0) > 1e-9:
        return lambda u: (raw(u) - f0) / (f1 - f0)
    return lambda u: raw(u) - f0


# ---------------------------------------------------------------- control points
#
# A render's control_points: entries each set any of these, plus ease
# (from that point on); see parse_control_point. Names: line_spacing (or
# spacing), paragraph_space (or space), inner, outer, margins (= inner
# and outer); values as elsewhere in book.yaml.

TAG_SETTINGS = {'line_spacing': ('spacing',), 'spacing': ('spacing',),
                'paragraph_space': ('space',), 'space': ('space',),
                'inner': ('inner',), 'outer': ('outer',),
                'margins': ('inner', 'outer'), 'margin': ('inner', 'outer')}


def setting_value(name, value, where):
    """Reads a control point's value for one setting: line spacing as a number,
    paragraph space as in paragraph_space: (points), a margin as a size
    (inches)."""
    try:
        if name == 'spacing':
            return float(value)
        if name == 'space':
            return parse_space(value)
        return parse_size(value)
    except (ValueError, SystemExit):
        sys.exit('%s: bad value %r' % (where, value))


def parse_control_point(node, context):
    """Reads one entry of a render's control_points: as {set: {setting:
    value}, ease, desc}. It may set line_spacing (or spacing),
    paragraph_space (or space), inner, outer, margins (inner: / outer:
    under it, or one size for both) and ease, the ease of the stretch
    that starts there; values as elsewhere in book.yaml. desc is its
    settings as written, for the build's printout."""
    node = as_settings(node)
    if not isinstance(node, dict):
        sys.exit('%s: want settings like line_spacing: 2, got %r' % (context, node))
    point = {'set': {}, 'ease': None, 'desc': ''}
    shown = []
    for key, value in node.items():
        k = str(key).lower()
        where = '%s: %s' % (context, k)
        if isinstance(value, dict):
            shown += ['%s %s' % kv for kv in sorted(value.items())]
        else:
            shown.append('%s %s' % (k, value))
        if k == 'ease':
            point['ease'] = make_ease(value, where)
            continue
        if k not in TAG_SETTINGS:
            warn('book.yaml', '%s: unknown setting "%s" ignored (have: %s, ease)'
                 % (context, k, ', '.join(TAG_SETTINGS)))
            continue
        if k in ('margins', 'margin') and isinstance(value, dict):
            for side, v in value.items():
                if side in ('inner', 'outer'):
                    point['set'][side] = setting_value(side, v, where)
                else:
                    warn('book.yaml', '%s: margins %s ignored (control points '
                         'change inner and outer only)' % (context, side))
            continue
        names = TAG_SETTINGS[k]
        v = setting_value(names[0], value, where)
        if names[0] == 'spacing':
            v = parse_spacing(v, where)
        for n in names:
            point['set'][n] = v
    point['desc'] = ' · '.join(shown) or '(no settings)'
    return point


# ---------------------------------------------------------------- tex project
#
# The output folder is a self-contained LaTeX project (Overleaf-ready):
#   main.tex                    book order + front matter
#   style/book.tex              page, fonts, spacing, running heads, title page
#   style/chapters.tex          chapter macros: headings, colors, preface,
#                               paragraphs
#   style/chapbook-paragraphs.lua  puts paragraph lines on the right side
#                               of each page (LuaLaTeX)
#   chapters/NN-name.tex        per chapter: style block, then content block
# The first four come from templates/ (main.tex and book.tex with their
# <<KEY>>s filled from book.yaml); the chapter files are generated here and
# call the macros defined in templates/chapters.tex.
# Chapter files carry everything they need (colors, geometry, each
# paragraph's settings), so one can be swapped in from another build.

# the project's main file, and the rules dividing a chapter file's style
# block from its content
MAIN_TEX = 'main.tex'
STYLE_RULE = '% ' + '-' * 62 + ' style'
CONTENT_RULE = '% ' + '-' * 60 + ' content'

# the LaTeX each kind of preface block (from parse_prose) is written as
PROSE_TEX = {
    'para': '%s',
    'section': '\\prosesection{%s}',          # ## Heading
    'subsection': '\\prosesubsection{%s}',    # ### Heading (and deeper)
    'quote': '\\begin{prosequote}\n%s\n\\end{prosequote}',   # > quote
}


def template(name, **values):
    """Reads a file from templates/, drops its %% note lines and fills in
    its <<KEY>> placeholders. (<<KEY>> rather than Python's {key}, since
    LaTeX is full of braces.)"""
    path = TEMPLATE_DIR / name
    if not path.is_file():
        sys.exit('missing template: %s' % path)
    text = re.sub(r'(?m)^%%.*\n?', '', path.read_text(encoding='utf-8'))
    for k, v in values.items():
        text = text.replace('<<%s>>' % k, str(v))
    left = sorted(set(re.findall(r'<<([A-Z_]+)>>', text)))
    if left:
        warn('templates/' + name, 'unknown placeholder%s %s left as is'
             % ('' if len(left) == 1 else 's', ', '.join(left)))
    return text


def plain(s):
    """Strips the internal emphasis/punctuation/break markers from text,
    for comments and file names."""
    return re.sub('[\x02\x03\x0e\x0f\x10\x11\x12\x13]|' + MARK, '',
                  s).replace('\n', ' ')


def slug(name, letters_only=False):
    """Turns a chapter name into a file-name piece (letters_only: letters
    alone, for color names, which xcolor parses)."""
    s = plain(name).lower()
    if letters_only:
        return re.sub(r'[^a-z]', '', s) or 'chapter'
    return re.sub(r'[^a-z0-9]+', '-', s).strip('-') or 'chapter'


def phrase_tex(p):
    """Writes a clip's text as LaTeX: escaped, emphasis expanded, added
    punctuation wrapped in \\addedpunct, and single newlines and #/n as
    line breaks."""
    tex = emph_tex(latex_escape(p))
    tex = re.sub('\x10(.*?)\x11',
                 lambda m: '\\addedpunct{%s}' % m.group(1), tex)
    return tex.replace('\n', '\\newline\n').replace(BREAK, '\\newline\n')


def clip_tex(p, cont=False):
    """Wraps a clip in \\phrase, which gives it the next color and font.

    - The rest of a clip after a #br (cont) gets \\phrasecont instead,
      keeping that clip's color and font.
    - A clip of nothing but #/n breaks is written as just the breaks, so
      it uses up no color from the palette.
    - After a trailing break, a % keeps the next clip from starting its
      line with a space."""
    if not has_text(p):
        tex = phrase_tex(p).rstrip('\n')
    else:
        tex = '\\%s{%s}' % ('phrasecont' if cont else 'phrase', phrase_tex(p))
    return tex + ('%' if p.endswith(BREAK) else '')


# the styles a font palette entry can ask for, as LaTeX switches
FONT_STYLES = (('bold', '\\bfseries'), ('italic', '\\itshape'))


def font_entry(item, context):
    """Reads a font palette entry -- `Font Name`, `Font Name: bold`,
    `Font Name: bold italic`, or `Font Name (italic)` -- as (font name,
    its LaTeX style switches, '' for regular)."""
    style = ''
    if isinstance(item, dict) and len(item) == 1:
        (name, style), = item.items()
    else:
        name = str(item)
        m = re.fullmatch(r'(.*?)\s*\(((?:\s*(?:bold|italic|regular)\s*)+)\)\s*',
                         name, flags=re.I)
        if m:
            name, style = m.group(1), m.group(2)
    words = str(style or '').lower().replace(',', ' ').split()
    known = [w for w, _ in FONT_STYLES] + ['regular']
    bad = [w for w in words if w not in known]
    if bad:
        sys.exit('font %r for %s: unknown style %s (have: bold, italic, '
                 'bold italic, regular)' % (name, context, ' '.join(bad)))
    return str(name).strip(), ''.join(tex for w, tex in FONT_STYLES if w in words)


# Font files the build brings along. A palette font that isn't installed
# can come from a folder or a .zip (font_files: in book.yaml; by default
# a fonts/ folder beside book.yaml and any .zip at the top of the git
# repository, such as a Google Fonts download). Its files are copied into
# the project's fonts/ folder and loaded from there, so the project
# still builds on Overleaf. Files are matched by the usual naming,
# Family-Regular.ttf / -Bold / -Italic / -BoldItalic, with the family's
# spaces taken out (Yanone Kaffeesatz -> YanoneKaffeesatz-Regular.ttf);
# variable fonts (Family-VariableFont_wght.ttf) are passed over, since
# LuaTeX picks a weight from them poorly.
FONT_FOLDER = 'fonts'
FONT_SUFFIXES = ('.ttf', '.otf')
FONT_FACES = {'regular': None, 'bold': 'BoldFont', 'italic': 'ItalicFont',
              'bolditalic': 'BoldItalicFont'}


def font_candidates(sources):
    """Lists the font files in the sources (folders, searched all the way
    down, and .zip files, read in place) as (file name, a function giving
    its bytes, where it is from)."""
    out = []

    def usable(name, where):
        return (Path(name).suffix.lower() in FONT_SUFFIXES
                and not name.startswith('._') and '__MACOSX' not in where)

    for src in sources:
        if src.is_dir():
            for p in sorted(src.rglob('*')):
                if usable(p.name, str(p)) and p.is_file():
                    out.append((p.name, p.read_bytes, str(p.parent)))
        elif src.suffix.lower() == '.zip' and src.is_file():
            with zipfile.ZipFile(src) as z:
                members = sorted(z.namelist())
            for member in members:
                name = member.rsplit('/', 1)[-1]
                if usable(name, member):
                    def read(s=src, m=member):
                        with zipfile.ZipFile(s) as z:
                            return z.read(m)
                    out.append((name, read, str(src)))
    return out


def local_font(name, candidates):
    """Finds a font's files among the candidates (see font_candidates) as
    {face: (file name, reader, where from)} for the faces regular, bold,
    italic and bolditalic, or None without a regular one."""
    key = re.sub(r'[^a-z0-9]', '', name.lower())
    faces = {}
    for fname, read, where in candidates:
        family, _, face = Path(fname).stem.partition('-')
        face = face.lower()
        if re.sub(r'[^a-z0-9]', '', family.lower()) == key and face in FONT_FACES:
            faces.setdefault(face, (fname, read, where))
    return faces if 'regular' in faces else None


def font_sources(cfg, config_dir):
    """The folders and .zip files palette fonts are looked for in:
    book.yaml's font_files: (relative to it), else a fonts/ folder beside
    it and the .zip files at the top of its git repository."""
    given = cfg.get('font_files')
    if given:
        return [config_dir / Path(str(g)).expanduser()
                for g in (given if isinstance(given, list) else [given])]
    sources = [config_dir / FONT_FOLDER] + sorted(config_dir.glob('*.zip'))
    for d in [config_dir] + list(config_dir.parents):
        if (d / '.git').exists():
            sources += sorted(d.glob('*.zip'))
            # ...and the zip unpacked: a top-level folder with font files
            # a few levels down (Family/static/Family-Regular.ttf)
            pats = ['*/' * k + '*' + s for k in range(4) for s in FONT_SUFFIXES]
            sources += sorted(sub for sub in d.iterdir()
                              if sub.is_dir() and not sub.name.startswith('.')
                              and any(next(sub.glob(p), None) for p in pats))
            break
    return [s for k, s in enumerate(sources) if s not in sources[:k]]


def palette_block(prefix, palette, punct, fonts=None):
    """Writes a chapter's style-block lines for its clip colors, its
    added-punctuation colors and its clip fonts."""
    punct, fonts = punct or [], fonts or []
    lines = ['% Phrase colors, cycled in order. Edit the hex values freely; if you',
             '% add or remove one, update the count in \\usepalette to match.']
    lines += ['\\definecolor{%sphrase%d}{HTML}{%s}' % (prefix, i, h)
              for i, h in enumerate(palette)]
    lines.append('\\usepalette{%sphrase}{%d}' % (prefix, len(palette)))
    lines += ['% Color of added punctuation (\\addedpunct). A count of 0 keeps',
              "% each mark in its phrase's color."]
    lines += ['\\definecolor{%spunct%d}{HTML}{%s}' % (prefix, i, h)
              for i, h in enumerate(punct)]
    lines.append('\\usepunctpalette{%spunct}{%d}' % (prefix, len(punct)))
    lines += ['% Phrase fonts, cycled in order (separately from the colors). Any',
              '% installed font name; a count of 0 keeps the book\'s font.',
              '% [\\bfseries] / [\\itshape] in front sets it in its bold / italic.']
    for i, (f, style, files) in enumerate(fonts):
        f, opts = fontspec_font(f, files)
        lines.append('\\palettefont%s{%sfont}{%d}{%s}%s'
                     % ('[%s]' % style if style else '', prefix, i, f, opts))
    lines.append('\\usefontpalette{%sfont}{%d}' % (prefix, len(fonts)))
    return lines


def fontspec_font(name, files):
    """A font as fontspec loads it, (font, [options] or ''): by name, or
    if it came from the font files (see local_font) by its regular file,
    with its other faces, from the project's fonts/ folder."""
    if not files:
        return latex_escape(name), ''
    return files['regular'], '[%s]' % ', '.join(
        ['Path=%s/' % FONT_FOLDER]
        + ['%s=%s' % (FONT_FACES[k], files[k])
           for k in ('bold', 'italic', 'bolditalic') if k in files])


def chapter_header(ch):
    """Writes the comment box at the top of a chapter file: its name,
    source file, and the book.yaml settings it uses."""
    rule = '% ' + '=' * 70
    lines = [rule, '% ' + plain(ch['name'])]
    if ch.get('source'):
        lines.append('% source: ' + ch['source'])
    info = []
    if ch.get('palette_name'):
        info.append('color: %s' % ch['palette_name'])
    if ch.get('punct_name'):
        info.append('punctuation: %s' % ch['punct_name'])
    if ch.get('fonts_name'):
        info.append('fonts: %s' % ch['fonts_name'])
    if ch.get('render_name'):
        info.append('render: %s' % ch['render_name'])
    if info:
        lines.append('% ' + '   '.join(info) + '   (as set in book.yaml)')
    return lines + [rule, '']


# the paragraph settings: margins in inches, line spacing as a multiple,
# space above in points; and the ones that can change line by line
SETTING_KEYS = ('inner', 'outer', 'spacing', 'space')
LINE_KEYS = ('spacing', 'inner', 'outer')
LINE_SAMPLES = 9     # evenly spaced points along a line-by-line paragraph
                     # written out, besides its control points (the Lua
                     # helper interpolates between them)
EDGE = 1e-6          # how far short of the next paragraph's start a
                     # paragraph's last line sits, so the two can differ


def place_pos(i, place):
    """The position of a place in paragraph i (0 = its first line, 1 = its
    last line, just short of where paragraph i + 1 starts)."""
    return i + place * (1 - EDGE)


def place_points(cps, tags, end, context, render_name):
    """Places a render's control points (parsed, in book.yaml's order)
    along a chapter, as (points, numbers): points is [(position, point)]
    (see place_pos), numbers maps each #controlpoint tag's number to its
    entry's number in the list (from 1; None for no entry).

    There is always a control point before the first clip (position 0)
    and one after the last (end): the list's first and last entries. The
    entries in between go to the chapter's #controlpoint tags, in order.
    Adds a table of them all to the printout (CONTROL_TABLES), with the
    md's count against book.yaml's, so it's clear what needs to change."""
    marked = sorted(((place_pos(i, place), k, title, i, place)
                     for i, t in enumerate(tags) for place, items in t['points']
                     for k, title in items), key=lambda m: (m[0], m[1]))
    if not cps:
        if marked:
            warn(context, '%d #controlpoint line%s ignored: the chapter has no '
                 'render with control_points:'
                 % (len(marked), '' if len(marked) == 1 else 's'))
        return [], {}
    # rows: (number, title, where it sits, its settings, flag), flag being
    # None, 'missing' (no entry in book.yaml) or 'unused' (no #controlpoint)
    middle = cps[1:-1]
    rows, points, numbers = [], [(0.0, cps[0])], {}
    rows.append(('1', 'start', 'before the first clip', cps[0]['desc'], None))
    for j, (pos, k, title, i, place) in enumerate(marked):
        where = 'paragraph %d, %d%%' % (i + 1, round(place * 100))
        if j < len(middle):
            points.append((pos, middle[j]))
            numbers[k] = j + 2
            rows.append((str(j + 2), title, where, middle[j]['desc'], None))
        else:
            numbers[k] = None
            rows.append(('–', title, where, 'no entry in book.yaml', 'missing'))
    for j in range(len(marked), len(middle)):
        rows.append((str(j + 2), '', 'no #controlpoint', middle[j]['desc'],
                     'unused'))
    if len(cps) > 1:
        points.append((end, cps[-1]))
        rows.append((str(len(cps)), 'end', 'after the last clip',
                     cps[-1]['desc'], None))
    want = len(marked) + 2
    wanted = 'start + %d #controlpoint%s + end' % (len(marked),
                                                 '' if len(marked) == 1 else 's')
    if len(cps) == want:
        verdict = '%d in book.yaml = %s' % (want, wanted)
    elif len(cps) < want:
        verdict = ('the md wants %d (%s), book.yaml has %d: add %d'
                   % (want, wanted, len(cps), want - len(cps)))
    else:
        verdict = ('book.yaml has %d, the md wants %d (%s): %d unused'
                   % (len(cps), want, wanted, len(cps) - want))
    CONTROL_TABLES.append(('%s · %s' % (context, render_name),
                           len(cps) == want, verdict, rows))
    return points, numbers


def settings_path(base, points, ease):
    """Works out a chapter's settings as a function of position, at(pos)
    -> {inner, outer, spacing, space}, where paragraph i starts at
    position i.

    points is [(position, control point)] in order (place_points). Each
    setting runs through the control points that name it (where two
    share a position, the later wins); between two it follows the ease
    in force at the first (the render's, until a control point's own
    ease takes over from there on); before the first and after the last
    it stays put. A setting none of them names stays at base (the
    chapter's own)."""
    eases = sorted([(pos, p['ease']) for pos, p in points if p['ease']],
                   key=lambda e: e[0])
    pins = {}
    for k in SETTING_KEYS:
        pts = {}
        for pos, p in points:
            if k in p['set']:
                pts[pos] = p['set'][k]
        pins[k] = sorted(pts.items()) or [(0.0, base[k])]

    def ease_at(pos):
        cur = ease
        for p, e in eases:
            if p <= pos + 1e-9:
                cur = e
        return cur

    def at(pos):
        v = {}
        for k, pts in pins.items():
            if pos <= pts[0][0]:
                v[k] = pts[0][1]
            elif pos >= pts[-1][0]:
                v[k] = pts[-1][1]
            else:
                for (pa, va), (pb, vb) in zip(pts, pts[1:]):
                    if pa <= pos <= pb:
                        v[k] = lerp(va, vb, ease_at(pa)((pos - pa) / (pb - pa)))
                        break
        return v
    return at


def clamped(v):
    """Keeps line spacing at 0 or above (an ease can overshoot)."""
    return dict(v, spacing=max(0.0, v['spacing']))


def line_samples(at, i, places):
    """Works out a line-by-line paragraph's settings at points from its
    first line (place 0) to its last (place 1): evenly spaced, plus each
    place given (where its control points sit), so those land exactly.
    Each is its settings with 'place' added."""
    places = sorted(set([j / (LINE_SAMPLES - 1.0) for j in range(LINE_SAMPLES)]
                        + list(places)))
    return [dict(clamped(at(place_pos(i, p))), place=p) for p in places]


def thin_samples(samples):
    """Drops line-by-line samples that add nothing: all of them if the
    settings stay the same through the paragraph, all but the ends if
    they change evenly."""
    first, last = samples[0], samples[-1]

    def near(a, b):
        return all(abs(a[k] - b[k]) < 1e-6 for k in LINE_KEYS)
    if all(near(s, first) for s in samples):
        return []
    if all(near(s, {k: lerp(first[k], last[k], s['place']) for k in LINE_KEYS})
           for s in samples):
        return [first, last]
    return samples


def lines_tex(samples):
    """Writes \\clipparalines for a line-by-line paragraph: its settings
    at points from its first line (0) to its last (1), each as
    place: line spacing/inner/outer."""
    items = ['%.4f: %.3f/%.4fin/%.4fin'
             % (s['place'], s['spacing'], s['inner'], s['outer'])
             for s in samples]
    rows = [', '.join(items[j:j + 3]) for j in range(0, len(items), 3)]
    return '\\clipparalines{%s}%%  line by line' % ',\n    '.join(rows)


# what --debug can show, and how each looks (as named in control_points:)
DEBUG_SHOWN = {'spacing': 'line_spacing', 'space': 'paragraph_space',
               'inner': 'inner', 'outer': 'outer'}


def debug_keys(names):
    """Reads --debug's setting names (none = all) as settings, in order."""
    keys = []
    for name in names or list(DEBUG_SHOWN.values()):
        if name.lower() not in TAG_SETTINGS:
            sys.exit('--debug: unknown setting %r (have: %s)'
                     % (name, ', '.join(TAG_SETTINGS)))
        keys += [k for k in TAG_SETTINGS[name.lower()] if k not in keys]
    return keys


def debug_tex(keys, v, space, samples, points=()):
    """Writes the --debug label for a paragraph: the control points that
    sit in it ((entry number in control_points: from 1, title)), its settings run
    together (line_spacing 1.05   inner 2.1in), and for a line-by-line
    paragraph its last line's, in \\clipparadebug, which prints it over
    the paragraph's top."""
    units = {'spacing': '', 'space': 'pt', 'inner': 'in', 'outer': 'in'}

    def num(x, unit=''):
        s = ('%.3f' % x).rstrip('0').rstrip('.')
        return ('0' if s in ('', '-0') else s) + unit

    def show(s, k):
        return '%s %s' % (DEBUG_SHOWN[k], num(s[k], units[k]))
    parts = ['#controlpoint %s%s' % (title or '', ' (%s)' % no if no else ' (no entry)')
             for no, title in points]
    parts += [show(dict(v, space=space), k) for k in keys]
    line_keys = [k for k in keys if k in LINE_KEYS]
    if samples and line_keys:
        parts.append('-> last line: ' + ', '.join(show(samples[-1], k)
                                                  for k in line_keys))
    # \quad between them, since TeX would fold a run of spaces into one
    return '\\clipparadebug{%s}%%' % ' \\quad '.join(latex_escape(p)
                                                    for p in parts)


def build_tex(cfg, chapters, debug=None, heading_font=None):
    """Writes the whole LaTeX project, as {relative path: file text}.

    chapters is a list of dicts {name, paras, tags, palette, render, ...}
    (or {name, prose, font} for the preface). Each chapter becomes one
    file in chapters/; the style files come from templates/. debug is
    --debug's list of setting names (None = no labels, [] = all
    settings). heading_font is heading_font: from book.yaml as (name,
    style, files) (see with_files in main), or None."""
    shown = debug_keys(debug) if debug is not None else []
    margins = as_settings(cfg.get('margins'))
    outer_in = parse_size(margins.get('outer', '0.6in'))
    inner_in = (parse_size(margins['inner']) if margins.get('inner')
                else 2 * outer_in)
    top_in = parse_size(margins.get('top', '0.85in'))
    bottom_in = parse_size(margins.get('bottom', '0.9in'))
    spacing = parse_spacing(cfg.get('line_spacing', 1.3), 'book.yaml')
    para_space = parse_space(cfg.get('paragraph_space', 1))
    pace = float(cfg.get('fill', 1.0))
    if pace <= 0:
        sys.exit('book.yaml: fill must be above 0')

    # lock the text height to a whole number of lines (at the book's line
    # spacing), so full pages of plain text end on a line
    baseline_pt = FONT_BASELINE_PT * (spacing or 1.0)
    avail_pt = (PAPER_H - top_in - bottom_in) * PT_PER_IN
    lines_per_page = int((avail_pt - TOPSKIP_PT) / baseline_pt) + 1
    textheight_pt = TOPSKIP_PT + (lines_per_page - 1) * baseline_pt + 2.0

    def chapter_margins(ch):
        """Works out a chapter's (inner, outer, top, bottom) margins: its
        `margins:` from book.yaml, with unset sides keeping the book's."""
        m = ch.get('margins') or {}
        return (parse_size(m['inner']) if m.get('inner') else inner_in,
                parse_size(m['outer']) if m.get('outer') else outer_in,
                parse_size(m['top']) if m.get('top') else top_in,
                parse_size(m['bottom']) if m.get('bottom') else bottom_in)

    def own_margins(ch):
        """Writes the style-block lines that give a chapter its own page
        margins (none if it has no margins: in book.yaml)."""
        if not ch.get('margins'):
            return []
        inner, outer, top, bottom = chapter_margins(ch)
        if PAPER_W - inner - outer < MIN_WIDTH_IN - 1e-6:
            sys.exit('margins for %s leave <%gin of text width'
                     % (plain(ch['name']), MIN_WIDTH_IN))
        # keep the running head where the book puts it on the paper
        headsep_pt = 16.0 - (top_in - top) * PT_PER_IN
        return ['% This chapter\'s own margins (book.yaml margins: for it).',
                '\\chaptergeometry{twoside,inner=%gin,outer=%gin,top=%gin,'
                'bottom=%gin,headheight=14pt,headsep=%.3fpt}'
                % (inner, outer, top, bottom, headsep_pt)]

    files, inputs = {}, []
    # chapter files are numbered in book order; a preface is 00
    first_no = 0 if chapters and chapters[0].get('prose') is not None else 1
    for idx, ch in enumerate(chapters):
        esc_name = emph_tex(latex_escape(ch['name'].replace('\n', ' ')))
        path = 'chapters/%02d-%s.tex' % (idx + first_no, slug(ch['name']))
        inputs.append('\\input{%s}' % path[:-len('.tex')])
        head = chapter_header(ch)

        if ch.get('prose') is not None:
            # Writes the preface: plain paragraphs and headings in the body
            # text color, styled by \beginpreface etc. in style/chapters.tex.
            body = '\n\n'.join(PROSE_TEX[kind] % emph_tex(latex_escape(s))
                               .replace('\n', '\\newline\n')
                               for kind, s in ch['prose'])
            font = []
            if ch.get('font'):
                name, style, ffiles = ch['font']
                f, opts = fontspec_font(name, ffiles)
                font = ['% Its body text font (preface: font: in book.yaml); the',
                        '% title and headings keep the heading font.',
                        '\\prosefont%s{%s}%s' % ('[%s]' % style if style else '',
                                                 f, opts)]
            files[path] = '\n'.join(head + [
                STYLE_RULE,
                '% Plain prose in the body text color. Its layout and headings',
                '% are \\beginpreface / \\prosesection etc. in style/chapters.tex.']
                + font + own_margins(ch) + [
                '', CONTENT_RULE,
                '\\beginpreface{%s}' % esc_name, body, '\\finishpreface', ''])
            continue

        # Writes a chapter: its colors and fonts, then each paragraph as a
        # clippara carrying its own line spacing, margins and space above.
        # Without a render every paragraph gets the chapter's own settings
        # (its margins, the book's line_spacing and paragraph_space); with
        # one, the settings run through the render's control points, each
        # placed by a #controlpoint tag (or, with none, spread evenly from
        # the first paragraph to the last; fill: speeds that up or slows
        # it down), along the eases (place_points, settings_path).
        colors = palette_block(slug(ch['name'], letters_only=True),
                               ch['palette'], ch.get('punct'), ch.get('fonts'))
        name = plain(ch['name'])
        inner, outer, _, _ = chapter_margins(ch)
        base = {'inner': inner, 'outer': outer,
                'spacing': spacing, 'space': para_space}
        render = ch.get('render') or {}
        by_line = render.get('by_line', False)
        paras, tags = ch['paras'], ch['tags']
        n = len(paras)
        # the end control point lands on the last paragraph's first line,
        # or with by_line on its last line (the end of position n)
        span = n if by_line else n - 1
        points, numbers = place_points(render.get('points') or [], tags,
                                       span / pace, name, ch.get('render_name'))
        at = settings_path(base, points, render.get('ease') or linear)

        def check(v, i):
            if PAPER_W - v['inner'] - v['outer'] < MIN_WIDTH_IN - 1e-6:
                sys.exit('%s: paragraph %d margins leave <%gin of text width'
                         % (name, i + 1, MIN_WIDTH_IN))

        body = []
        for i, para in enumerate(paras):
            tag = tags[i]
            v = clamped(at(i))
            check(v, i)
            # a line-by-line paragraph carries on along the path, through
            # any control points inside it, from its own settings to its
            # last line, just before where the next paragraph starts
            samples = []
            if tag['lines'] if tag['lines'] is not None else by_line:
                samples = line_samples(at, i, [p for p, _ in tag['points']])
                for s in samples:
                    check(s, i)
                samples = thin_samples(samples)
            # space above: paragraph_space as a fixed distance, the same at
            # any line spacing; none above the first paragraph (it sits
            # under the title)
            space = v['space'] if i else 0.0
            # a ## heading goes above, at the paragraph's margins, taking
            # its space above with it (the paragraph then sits right under)
            for level, title in tag['headings']:
                body.append('\\clip%s{%.4fin}{%.4fin}{%.2fpt}{%s}'
                            % ('section' if level <= 2 else 'subsection',
                               v['inner'], v['outer'], space,
                               emph_tex(latex_escape(title))))
                space = 0.0
            if samples:
                body.append(lines_tex(samples))
            body.append('\\begin{clippara}{%.4f}{%.4fin}{%.4fin}{%.2fpt}'
                        '%%  %d of %d'
                        % (v['spacing'], v['inner'], v['outer'],
                           space, i + 1, n))
            if not ch.get('justified', True):
                body.append('\\raggedclips%  justified: false in book.yaml')
            if shown:
                body.append(debug_tex(shown, v, space, samples,
                                      [(numbers.get(k), title)
                                       for _, items in tag['points']
                                       for k, title in items]))
            body += [clip_tex(p, cont) for p, cont in para]
            body += ['\\end{clippara}', '']

        # a note in the style block on reading and editing those settings
        how = ("All at the chapter's own settings." if not ch.get('render_name')
               else 'Interpolated by the "%s" render through its control points%s'
               % (ch['render_name'],
                  ' (ease: %s)' % render['ease_name']
                  if render.get('ease_name') else ''))
        para_note = [
            '% Each paragraph (split at #br) opens with',
            '%   \\begin{clippara}{line spacing}{inner margin}{outer margin}'
            '{space above}',
            '% ' + how + ',',
            '% placed by the #controlpoint tags in the markdown (control_points:',
            '% in book.yaml). Edit any of them by hand; line',
            '% spacing 1 = single, 0 = every line printed on top of the last (the',
            '% lowest it goes). A paragraph that changes line by line has',
            '%   \\clipparalines{place: spacing/inner/outer, ...}',
            '% above it: its settings at places from its first line (0) to its last (1).']
        # a chapter with a render gets its title on a page of its own
        begin = ('beginchapterwithtitlepage' if ch.get('render_name')
                 else 'beginchapter')
        files[path] = '\n'.join(head + [STYLE_RULE] + colors + para_note
                                + own_margins(ch) + [
            '', CONTENT_RULE,
            '\\%s{%s}' % (begin, esc_name), ''] + body + [
            '\\finishchapter', ''])

    # Fills in the style files from templates/.
    files['style/book.tex'] = template(
        'book.tex',
        PW='%g' % PAPER_W, PH='%g' % PAPER_H,
        INNER='%g' % inner_in, OUTER='%g' % outer_in, TOP='%g' % top_in,
        TH='%.3f' % textheight_pt, LINES=lines_per_page, SPACING='%g' % spacing,
        TOPSKIP='%.1f' % TOPSKIP_PT,
        # the main font is always set explicitly, so it picks up the
        # fallback font for missing characters
        FONT='\\setmainfont{%s}' % latex_escape(
            str(cfg.get('font') or 'Latin Modern Roman')),
        FALLBACK=str(cfg.get('fallback_font') or 'FandolSong-Regular.otf'),
        HEADING_FONT=('\\newfontfamily\\headingfamily{%s}%s\n'
                      '\\newcommand{\\headingfont}{\\headingfamily%s}'
                      % (fontspec_font(heading_font[0], heading_font[2])
                         + (heading_font[1],))
                      if heading_font else
                      '\\newcommand{\\headingfont}{}   % same as the body font'),
        ADJ_LEFT='%g' % ((outer_in - inner_in) / 2),
        ADJ_RIGHT='%g' % ((inner_in - outer_in) / 2))
    files['style/chapters.tex'] = template('chapters.tex')
    files['style/' + LUA_NAME] = template(LUA_NAME)
    files['latexmkrc'] = template('latexmkrc')
    files[MAIN_TEX] = template(
        'main.tex',
        PLAIN_TITLE=cfg['title'],
        TITLE=latex_escape(cfg['title']),
        AUTHOR=latex_escape(cfg.get('author') or ''),
        INPUTS='\n'.join(inputs))
    return files

# ---------------------------------------------------------------- compiling


def find_engine():
    """Finds lualatex: on the PATH, or in a usual macOS TeX folder."""
    path = shutil.which(ENGINE)
    if path:
        return path
    for d in EXTRA_BIN_DIRS:
        cand = Path(d) / ENGINE
        if cand.is_file():
            return str(cand)
    return None


def compile_pdf(proj_dir, out_pdf):
    """Compiles the project's main.tex with LuaLaTeX into out_pdf, and
    returns (the .aux file's text, the PDF's page count) for the summary.
    It works in a scratch copy, so LaTeX's clutter (.aux, .log) stays out
    of the project folder."""
    engine = find_engine()
    if engine is None:
        sys.exit('%s not found. Install it with:  brew install --cask mactex\n'
                 'or upload the project folder to Overleaf: %s'
                 % (ENGINE, proj_dir))
    print()
    print(styled('compiling with %s …' % ENGINE, DIM))
    sys.stdout.flush()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / 'book'
        shutil.copytree(proj_dir, work,
                        ignore=shutil.ignore_patterns('*.pdf'))
        work_tex = work / MAIN_TEX
        cmd = [engine, '-interaction=nonstopmode', '-halt-on-error', MAIN_TEX]
        proc = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
        log = (proc.stdout or '')[-3000:] + (proc.stderr or '')[-2000:]
        built = work_tex.with_suffix('.pdf')
        if proc.returncode != 0 or not built.exists():
            sys.exit('%s failed:\n%s' % (ENGINE, log))
        shutil.copy(built, out_pdf)
        aux = work_tex.with_suffix('.aux')
        aux_text = (aux.read_text(encoding='utf-8', errors='replace')
                    if aux.is_file() else '')
        m = re.search(r'Output written on .*?\((\d+) pages?', proc.stdout or '',
                      flags=re.S)
        return aux_text, int(m.group(1)) if m else None

# ---------------------------------------------------------------- summary


def word_count(s):
    """Counts the words in a clip or prose block (a #/n break separates
    words too)."""
    return len(plain(s.replace(BREAK, ' ')).split())


def print_summary(chapters, aux='', total_pages=None):
    """Prints a table of clips, paragraphs, words and pages per chapter,
    with book totals. Pages come from the labels each chapter leaves in
    the .aux file, so they're blank for --tex-only builds."""
    labels = {(int(n), which): int(page) for n, which, page in re.findall(
        r'\\newlabel\{chapbook-(\d+)-(start|end)\}\{\{[^{}]*\}\{(\d+)\}', aux)}
    rows = []
    for i, ch in enumerate(chapters):
        if ch.get('prose') is not None:
            clips = None
            paras = sum(1 for kind, _ in ch['prose'] if kind in ('para', 'quote'))
            words = sum(word_count(s) for _, s in ch['prose'])
        else:
            clips = sum(1 for p in ch['paras'] for c, cont in p
                        if has_text(c) and not cont)
            paras = len(ch['paras'])
            words = sum(word_count(c) for p in ch['paras'] for c, _ in p)
        start, end = labels.get((i + 1, 'start')), labels.get((i + 1, 'end'))
        pages = end - start + 1 if start and end else None
        rows.append((plain(ch['name']), clips, paras, words, pages,
                     ch.get('render_name') or ''))

    def cell(v):
        return '–' if v is None else str(v)

    width = min(32, max([len(r[0]) for r in rows] + [5]))
    line = '  %-*s %6s %11s %7s %6s   %s'
    section('chapters')
    print(styled(line % (width, '', 'clips', 'paragraphs', 'words', 'pages',
                         'render'), DIM))
    for name, *nums, render in rows:
        if len(name) > width:
            name = name[:width - 1] + '…'
        print(line % ((width, name) + tuple(cell(v) for v in nums)
                      + (styled(render, DIM),)))
    totals = ['total']
    for col in range(1, 5):
        vals = [r[col] for r in rows if r[col] is not None]
        totals.append(sum(vals) if vals else None)
    print(styled(line % ((width,) + tuple(cell(v) for v in totals) + ('',)), BOLD))
    if total_pages:
        print(styled('  %d pages in the PDF, with the title page and any blank pages'
                     % total_pages, DIM))

# ---------------------------------------------------------------- main


def main():
    """Reads book.yaml and the chapters it lists, writes the LaTeX project,
    and compiles it."""
    script_dir = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(
        description='markdown chapters -> chapbook PDF (configured by book.yaml)')
    ap.add_argument('config', nargs='?', type=Path,
                    default=script_dir / 'book.yaml',
                    help='YAML control file (default: book.yaml next to this script)')
    ap.add_argument('-o', '--output', type=Path,
                    help='output PDF path (default: out/<book title>_<n>/)')
    ap.add_argument('--no-punct', action='store_true',
                    help="don't append periods to unpunctuated phrases")
    ap.add_argument('--tex-only', action='store_true',
                    help='write the LaTeX project but skip compiling '
                         '(e.g. for Overleaf)')
    ap.add_argument('--debug', nargs='*', metavar='SETTING',
                    help='label every paragraph with its control points and '
                         'settings, in purple: the ones named (line_spacing, '
                         'paragraph_space, inner, outer, margins), or all of '
                         'them if none are named')
    args = ap.parse_args()

    try:
        import yaml
    except ImportError:
        sys.exit('PyYAML is needed to read %s' % args.config)

    if not args.config.is_file():
        sys.exit('no control file: %s' % args.config)
    cfg = yaml.safe_load(args.config.read_text(encoding='utf-8')) or {}
    if not cfg.get('title'):
        sys.exit('%s needs a "title:"' % args.config.name)

    # The named color palettes, plus an optional book-wide default under
    # "palette"; a chapter picks one with color:.
    palettes = cfg.get('palettes') or {}

    def resolve_palette(spec, context):
        """Looks up a chapter's color: (a palette name, or a list of hex
        colors given right there) as a list of colors."""
        if spec is None:
            spec = cfg.get('palette') or DEFAULT_PALETTE
        if isinstance(spec, str):
            if spec not in palettes:
                sys.exit('unknown palette %r for %s (have: %s)'
                         % (spec, context, ', '.join(palettes) or 'none'))
            spec = palettes[spec]
        return [hex_color(c) for c in spec]

    # The named colors for added punctuation; a chapter picks one with
    # punctuation:, and without one gets the "default" entry (or, with no
    # default either, each mark keeps its clip's color).
    punct_palettes = (cfg.get('punctuation_palette')
                      or cfg.get('punctuation_palettes') or {})
    if isinstance(punct_palettes, list):   # "- name: [...]" list form
        punct_palettes = {k: v for item in punct_palettes
                          if isinstance(item, dict) for k, v in item.items()}

    def resolve_punct(spec, context):
        """Looks up a chapter's punctuation: (a punctuation_palette name,
        or colors given right there) as a list of colors, or None."""
        if spec is None:
            spec = punct_palettes.get('default')
        elif isinstance(spec, str) and not spec.startswith('#'):
            if spec not in punct_palettes:
                sys.exit('unknown punctuation palette %r for %s (have: %s)'
                         % (spec, context, ', '.join(punct_palettes) or 'none'))
            spec = punct_palettes[spec]
        if spec is None:
            return None
        if isinstance(spec, str):
            spec = [spec]
        return [hex_color(c) for c in spec]

    # The named font palettes; a chapter picks one with fonts:. A font
    # found in the font files (see FONT_FOLDER) is loaded from its files,
    # which go into the project; others are looked up by name.
    font_palettes = cfg.get('font_palettes') or {}
    candidates = None
    font_copies = {}      # file name -> reader, for the project's fonts/
    found_fonts = {}

    def with_files(name, style):
        """A font as (name, style, {face: file name} or None)."""
        nonlocal candidates
        if name not in found_fonts:
            sources = font_sources(cfg, args.config.parent)
            if candidates is None:
                candidates = font_candidates(sources)
            faces = local_font(name, candidates)
            found_fonts[name] = faces
            FONT_PLACES[:] = [s for s in sources if s.exists()]
            if faces:
                FONT_NOTES[name] = faces['regular'][2]
                for fname, read, _ in faces.values():
                    font_copies[fname] = read
            else:
                FONT_NOTES[name] = None    # it must be installed
                # files with a similar name suggest a misspelled font
                seen = sorted(set(f for f, _, _ in candidates
                                  if re.sub(r'[^a-z0-9]', '', name.lower())[:4]
                                  in re.sub(r'[^a-z0-9]', '', f.lower())))
                if seen:
                    warn('fonts', '%s isn\'t in the font files (so it must be '
                         'installed), but these look close: %s'
                         % (name, ', '.join(seen[:8])))
        faces = found_fonts[name]
        return (name, style, {k: v[0] for k, v in faces.items()} if faces else None)

    def resolve_fonts(spec, context):
        """Looks up a chapter's fonts: (a font palette name, or a list of
        font names given right there) as a list of (font name, style,
        files), or None (see font_entry, with_files)."""
        if spec is None:
            return None
        if isinstance(spec, str):
            if spec not in font_palettes:
                sys.exit('unknown font palette %r for %s (have: %s)'
                         % (spec, context, ', '.join(font_palettes) or 'none'))
            spec = font_palettes[spec]
        if not isinstance(spec, list):
            spec = [spec]
        return [with_files(*font_entry(f, context)) for f in spec]

    # The named renders, each a list of control_points: (the first before
    # a chapter's first clip, the last after its last, the rest at its
    # #controlpoint lines), an optional ease: and by_line:.
    renders = {}
    for raw in cfg.get('renders') or []:
        # control_points: is a list of settings, which as_settings would
        # run together into one
        cps = raw.get('control_points') if isinstance(raw, dict) else None
        item = as_settings({k: v for k, v in raw.items() if k != 'control_points'}
                           if isinstance(raw, dict) else raw)
        if not item.get('name'):
            sys.exit('render entry needs a name: %r' % (item,))
        context = 'render %s' % item['name']
        for k in item:
            if k in ('from', 'to'):
                warn('book.yaml', '%s: %s: is gone; list the settings under '
                     'control_points: instead (the first is the start, the '
                     'last the end)' % (context, k))
            elif k not in ('name', 'ease', 'by_line'):
                warn('book.yaml', '%s: setting "%s" is not used' % (context, k))
        if cps is not None and not isinstance(cps, list):
            sys.exit('%s: control_points: should be a list (- line_spacing: 2 ...)'
                     % context)
        ease = item.get('ease')
        renders[item['name']] = {
            'points': [parse_control_point(p, '%s: control point %d'
                                           % (context, j + 1))
                       for j, p in enumerate(cps or [])],
            'ease': (make_ease(ease, context) if ease is not None else None),
            'ease_name': ease, 'by_line': bool(item.get('by_line', False))}

    # The chapter list. An entry is a bare path or {file: ..., color: ...,
    # render: ...}; a lone {color: ...} / {render: ...} item attaches to
    # the chapter above it.
    entries = []
    for item in cfg.get('chapters') or []:
        if isinstance(item, str):
            entries.append({'file': item})
        elif isinstance(item, dict) and 'file' in item:
            entries.append(dict(item))
        elif isinstance(item, dict) and entries and (
                any(k in item for k in ('color', 'palette', 'punctuation',
                                        'fonts', 'render', 'margins', 'justified'))):
            for k, v in item.items():
                entries[-1].setdefault(k, v)
        else:
            sys.exit('bad chapter entry: %r' % (item,))
    if not entries:
        sys.exit('%s needs a "chapters:" list of markdown files' % args.config.name)

    section_name = cfg.get('section', 'Clips')
    add_punct = bool(cfg.get('punctuate', True)) and not args.no_punct

    # Reads the preface (optional; plain paragraphs before the first
    # chapter), then each chapter with its colors, fonts and render.
    chapters = []
    preface = cfg.get('preface')
    if preface:
        pentry = ({'file': preface} if isinstance(preface, str)
                  else as_settings(preface))
        pfile = pentry.get('file')
        path = args.config.parent / Path(str(pfile)).expanduser()
        if not path.is_file():
            sys.exit('preface not found: %s' % path)
        name, paras = parse_prose(path, [args.config.parent])
        chapters.append({'name': name, 'prose': paras, 'source': str(pfile),
                         'font': (with_files(*font_entry(pentry['font'], 'preface'))
                                  if pentry.get('font') else None),
                         'margins': as_settings(pentry.get('margins'))})
    for entry in entries:
        path = (args.config.parent / Path(str(entry['file'])).expanduser())
        if not path.is_file():
            sys.exit('chapter not found: %s' % path)
        name, paras, tags = parse_chapter(path, section_name, add_punct,
                                          [args.config.parent])
        if not paras:
            warn(path.name, 'left out: no clips in it')
            continue
        render = None
        if entry.get('render'):
            if entry['render'] not in renders:
                sys.exit('unknown render %r for %s (have: %s)'
                         % (entry['render'], path.name,
                            ', '.join(renders) or 'none'))
            render = renders[entry['render']]
        # color: picks the clip colors (palette: is the old spelling)
        color = entry.get('color', entry.get('palette'))
        pal = resolve_palette(color, path.name)
        fonts = resolve_fonts(entry.get('fonts'), path.name)
        punct_spec = entry.get('punctuation')
        chapters.append({'name': name, 'paras': paras, 'tags': tags,
                         'palette': pal, 'render': render,
                         'punct': resolve_punct(punct_spec, path.name),
                         'punct_name': (punct_spec if isinstance(punct_spec, str)
                                        else None),
                         'fonts': fonts,
                         'fonts_name': (entry.get('fonts')
                                        if isinstance(entry.get('fonts'), str)
                                        else None),
                         'source': str(entry['file']),
                         'palette_name': (color if isinstance(color, str)
                                          else None),
                         'render_name': entry.get('render'),
                         'justified': bool(entry.get('justified', True)),
                         'margins': as_settings(entry.get('margins'))})
    if not chapters:
        sys.exit('no chapters with any phrases')

    base = script_dir / 'out'
    safe = re.sub(r'[/\\:]', '-', cfg['title']).strip() or 'book'
    # next number after any existing <title>_N / <title>_0N folder
    taken = [int(m.group(1)) for d in (base.iterdir() if base.is_dir() else [])
             for m in [re.fullmatch(re.escape(safe) + r'_(\d+)', d.name)] if m]
    out_dir = base / ('%s_%02d' % (safe, max(taken, default=0) + 1))
    out_pdf = args.output or out_dir / (safe + '.pdf')
    proj_dir = out_pdf.parent      # the LaTeX project sits beside the PDF
    proj_dir.mkdir(parents=True, exist_ok=True)

    # one pass: every paragraph's settings are known up front
    heading_font = (with_files(*font_entry(cfg['heading_font'], 'heading_font'))
                    if cfg.get('heading_font') else None)
    files = build_tex(cfg, chapters, args.debug, heading_font)
    for rel, text in files.items():
        p = proj_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
    for fname, read in font_copies.items():
        p = proj_dir / FONT_FOLDER / fname
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(read())
    # the printout: what was found along the way, then the build
    print(styled(cfg['title'], BOLD)
          + styled('   %s → %s/' % (short_path(args.config), short_path(proj_dir)),
                   DIM))
    print_report()
    if args.tex_only:
        print_summary(chapters)
        section('LaTeX project')
        print('  %s/' % short_path(proj_dir))
        return
    aux, total_pages = compile_pdf(proj_dir, out_pdf)
    print_summary(chapters, aux, total_pages)
    section('PDF')
    print('  %s' % short_path(out_pdf))


if __name__ == '__main__':
    main()
