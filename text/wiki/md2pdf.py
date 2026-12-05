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
Render modes (`renders:`) give `from:` and `to:` settings; a chapter using
one interpolates paragraph by paragraph, from `from` at its first
paragraph to `to` at its last. TeX breaks lines and pages as usual; a
paragraph that crosses a page keeps its width, and its lines are moved
sideways at shipout so inner/outer land on the right side of each page.
Line spacing is exact (lines may touch or overlap), down to 0, which
prints every line on top of the last.

FORMATTING.md (next to this script) is a cheatsheet of the markdown it reads.
In any markdown file, %% comments %% and <!-- comments --> are left out.
A preface (`preface:` in book.yaml) is plain prose: blank lines separate
paragraphs, `## Heading` / `### Heading` become headings, and lines
starting with `>` a block quote.

Usage:
    python md2pdf.py                   # build from book.yaml
    python md2pdf.py other-book.yaml   # a different control file
    python md2pdf.py --tex-only        # just write the LaTeX project (e.g. for Overleaf)
    python md2pdf.py --no-punct        # don't add trailing periods

Each build writes out/<book title>_<n>/: the PDF plus a self-contained LaTeX
project (main.tex, style/, chapters/), ready to upload to Overleaf. Each
chapter file has a style block (colors, fonts) above its paragraphs, and
can be swapped into another build's folder. Compiles with LuaLaTeX.

The look of the book (fonts, page layout, headings, title page, preface)
lives in templates/ next to this script; edit those files to change every
future build. Lines starting with %% there are notes that builds leave out.
"""

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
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
PUNCT_TAG = re.compile(r'[ \t]*#(?:no)?punct([^\w\s\x12\x13]*)(?!\w)', re.I)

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


def parse_chapter(path, section_name, add_punct):
    """Reads one chapter's markdown into (chapter name, paragraphs).

    The clips under its `# Clips` heading (blank lines between them) are
    cleaned up, their tags carried out, and periods added; then #br splits
    them into paragraphs (see split_paragraphs for their shape)."""
    text = strip_comments(path.read_text(encoding='utf-8'))
    source = extract_section(text, section_name)
    if source is None:
        print("warning: no '# %s' heading in %s; using whole file"
              % (section_name, path.name))
        source = text
    phrases = []
    for chunk in re.split(r'\n\s*\n', source):
        chunk = CLIP_COMMENT.split(chunk, 1)[0].rstrip()
        chunk = BREAK_TAG.sub(BREAK, chunk)
        chunk = SPACE_TAG.sub(SPACE, chunk)
        # the last tag wins: '' = no punctuation, else that mark
        tags = [m.group(1) for m in PUNCT_TAG.finditer(chunk)]
        chunk = PUNCT_TAG.sub('', chunk)
        # a tag alone on its line shouldn't leave an empty line behind
        chunk = re.sub(r'\n[ \t]*(?=\n)', '', chunk).strip()
        s = strip_markdown(chunk)
        if is_noise(s):
            continue
        # punctuation goes before any trailing #/n / #br breaks
        body = s.rstrip(BREAK + SPACE + '\n ')
        tail = s[len(body):]
        if body:
            if tags:
                if tags[-1]:
                    body += added(tags[-1])
            elif add_punct:
                body = punctuate(body)
        phrases.append(body + tail)
    return extract_title(text, path), split_paragraphs(phrases)


def has_text(s):
    """Tells whether a clip has anything besides breaks and whitespace."""
    return bool(s.strip(BREAK + SPACE + '\n '))


def split_paragraphs(phrases):
    """Splits the clips into paragraphs at each #br.

    Each paragraph is a list of (clip text, continues). continues is True
    for the part of a clip after a #br inside it, so that part keeps the
    clip's color and font. Paragraphs with no text (from #br #br, or a
    #br at the very start) are dropped."""
    paras = [[]]
    for s in phrases:
        colored = False   # has an earlier part of this clip been set?
        for j, piece in enumerate(s.split(SPACE)):
            if j:
                paras.append([])
            piece = piece.strip('\n ')
            if piece:
                paras[-1].append((piece, colored and has_text(piece)))
                colored = colored or has_text(piece)
    return [p for p in paras if any(has_text(c) for c, _ in p)]


# a markdown heading line in the preface: its #s and its text
HEADING_LINE = re.compile(r'^[ \t]*(#{1,6})[ \t]+(.+?)[ \t#]*$')


def parse_prose(path):
    """Reads a plain-prose file like the preface into (name, blocks).

    Each block is (kind, text), kind being 'para', 'section' (## heading),
    'subsection' (### or deeper) or 'quote' (lines starting with >). The
    body is the `# Body` section if there is one, otherwise everything
    outside a `# Title` section. Blank lines separate paragraphs; nothing
    is colored or punctuated."""
    text = strip_comments(path.read_text(encoding='utf-8'))
    body = extract_section(text, 'Body')
    if body is None:
        body = re.sub(r'^#\s*Title\s*$.*?(?=^#[ \t]|\Z)', '', text,
                      flags=re.M | re.S | re.I)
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
        print('warning: templates/%s: unknown placeholder(s) %s left as is'
              % (name, ', '.join(left)))
    return text


def plain(s):
    """Strips the internal emphasis/punctuation/break markers from text,
    for comments and file names."""
    return re.sub(r'[\x02\x03\x0e\x0f\x10\x11\x12\x13]', '', s).replace('\n', ' ')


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
              '% installed font name; a count of 0 keeps the book\'s font.']
    lines += ['\\palettefont{%sfont}{%d}{%s}' % (prefix, i, latex_escape(f))
              for i, f in enumerate(fonts)]
    lines.append('\\usefontpalette{%sfont}{%d}' % (prefix, len(fonts)))
    return lines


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


# what a render's from:/to: may set (margins: inner/outer only)
RENDER_KEYS = ('line_spacing', 'paragraph_space', 'margins')


def render_ends(render, base, context):
    """Works out a render's from: and to: paragraph settings, each as
    {inner, outer (in), spacing, space (pt)}.

    Values from: leaves unset come from base (the chapter's own), and
    values to: leaves unset come from from:. No render means from and to
    are both base. Settings a render can't change get a warning."""
    ends, prev = [], base
    for key in ('from', 'to'):
        s = render.get(key) or {}
        for k in s:
            if k not in RENDER_KEYS:
                print('warning: %s: render setting %r is not used'
                      % (context, k))
        m = as_settings(s.get('margins'))
        for k in m:
            if k not in ('inner', 'outer'):
                print('warning: %s: renders change margins.inner/outer only; '
                      'margins.%s ignored (for space between paragraphs '
                      'use paragraph_space)' % (context, k))
        end = {'inner': parse_size(m['inner']) if m.get('inner') else prev['inner'],
               'outer': parse_size(m['outer']) if m.get('outer') else prev['outer'],
               'spacing': (parse_spacing(s['line_spacing'], context)
                           if 'line_spacing' in s else prev['spacing']),
               'space': (parse_space(s['paragraph_space'])
                         if 'paragraph_space' in s else prev['space'])}
        ends.append(end)
        prev = end
    return ends


def build_tex(cfg, chapters):
    """Writes the whole LaTeX project, as {relative path: file text}.

    chapters is a list of dicts {name, paras, palette, render, punct, ...}
    (or {name, prose} for the preface). Each chapter becomes one file in
    chapters/; the style files come from templates/."""
    margins = as_settings(cfg.get('margins'))
    outer_in = parse_size(margins.get('outer', '0.6in'))
    inner_in = (parse_size(margins['inner']) if margins.get('inner')
                else 2 * outer_in)
    top_in = parse_size(margins.get('top', '0.85in'))
    bottom_in = parse_size(margins.get('bottom', '0.9in'))
    spacing = parse_spacing(cfg.get('line_spacing', 1.3), 'book.yaml')
    para_space = parse_space(cfg.get('paragraph_space', 1))
    pace = float(cfg.get('fill', 1.0))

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
            files[path] = '\n'.join(head + [
                STYLE_RULE,
                '% Plain prose in the body text color. Its layout and headings',
                '% are \\beginpreface / \\prosesection etc. in style/chapters.tex.']
                + own_margins(ch) + [
                '', CONTENT_RULE,
                '\\beginpreface{%s}' % esc_name, body, '\\finishpreface', ''])
            continue

        # Writes a chapter: its colors and fonts, then each paragraph as a
        # clippara carrying its own line spacing, margins and space above.
        # Without a render every paragraph gets the chapter's own settings
        # (its margins, the book's line_spacing and paragraph_space); with
        # one, paragraph i of n sits fraction t = i/(n-1) of the way from
        # from: to to: (fill: speeds that up or slows it down).
        colors = palette_block(slug(ch['name'], letters_only=True),
                               ch['palette'], ch.get('punct'), ch.get('fonts'))
        inner, outer, _, _ = chapter_margins(ch)
        base = {'inner': inner, 'outer': outer,
                'spacing': spacing, 'space': para_space}
        frm, to = render_ends(ch.get('render') or {}, base, plain(ch['name']))
        paras = ch['paras']
        n = len(paras)
        body = []
        for i, para in enumerate(paras):
            t = min(1.0, pace * i / (n - 1.0)) if n > 1 else 0.0
            v = {k: lerp(frm[k], to[k], t) for k in frm}
            if PAPER_W - v['inner'] - v['outer'] < MIN_WIDTH_IN - 1e-6:
                sys.exit('%s: paragraph %d margins leave <%gin of text width'
                         % (plain(ch['name']), i + 1, MIN_WIDTH_IN))
            # space above: paragraph_space as a fixed distance, the same at
            # any line spacing; none above the first paragraph (it sits
            # under the title)
            space = v['space'] if i else 0.0
            body.append('\\begin{clippara}{%.4f}{%.4fin}{%.4fin}{%.2fpt}'
                        '%%  %d of %d'
                        % (v['spacing'], v['inner'], v['outer'],
                           space, i + 1, n))
            body += [clip_tex(p, cont) for p, cont in para]
            body += ['\\end{clippara}', '']

        # a note in the style block on reading and editing those settings
        how = ('Interpolated by the "%s" render, first paragraph to last.'
               % ch['render_name'] if ch.get('render_name') else
               "All at the chapter's own settings.")
        para_note = [
            '% Each paragraph (split at #br) opens with',
            '%   \\begin{clippara}{line spacing}{inner margin}{outer margin}'
            '{space above}',
            '% ' + how + ' Edit any of them by',
            '% hand; line spacing 1 = single, 0 = every line printed on top of',
            '% the last (the lowest it goes).']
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
        HEADING_FONT=('\\newfontfamily\\headingfont{%s}'
                      % latex_escape(str(cfg['heading_font']))
                      if cfg.get('heading_font') else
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
    print('compiling with %s ...' % ENGINE)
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
        rows.append((plain(ch['name']), clips, paras, words, pages))

    def cell(v):
        return '-' if v is None else str(v)

    width = min(32, max([len(r[0]) for r in rows] + [5]))
    line = '  %-*s %6s %11s %7s %6s'
    print()
    print(line % (width, '', 'clips', 'paragraphs', 'words', 'pages'))
    for name, *nums in rows:
        if len(name) > width:
            name = name[:width - 1] + '…'
        print(line % ((width, name) + tuple(cell(v) for v in nums)))
    totals = ['total']
    for col in range(1, 5):
        vals = [r[col] for r in rows if r[col] is not None]
        totals.append(sum(vals) if vals else None)
    print(line % ((width,) + tuple(cell(v) for v in totals)))
    if total_pages:
        print('  the PDF: %d pages (with the title page and any blank pages)'
              % total_pages)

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

    # The named font palettes; a chapter picks one with fonts:.
    font_palettes = cfg.get('font_palettes') or {}

    def resolve_fonts(spec, context):
        """Looks up a chapter's fonts: (a font palette name, or a list of
        font names given right there) as a list of font names, or None."""
        if spec is None:
            return None
        if isinstance(spec, str):
            if spec not in font_palettes:
                sys.exit('unknown font palette %r for %s (have: %s)'
                         % (spec, context, ', '.join(font_palettes) or 'none'))
            spec = font_palettes[spec]
        if isinstance(spec, str):
            spec = [spec]
        return [str(f) for f in spec]

    # The named renders, each a from: and a to: (either may be empty).
    renders = {}
    for item in cfg.get('renders') or []:
        item = as_settings(item)
        if not item.get('name'):
            sys.exit('render entry needs a name: %r' % (item,))
        renders[item['name']] = {'from': item.get('from') or {},
                                 'to': item.get('to') or {}}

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
                                        'fonts', 'render', 'margins'))):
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
        name, paras = parse_prose(path)
        chapters.append({'name': name, 'prose': paras, 'source': str(pfile),
                         'margins': as_settings(pentry.get('margins'))})
        print('preface: %s  (%d paragraphs)' % (name, len(paras)))
    for entry in entries:
        path = (args.config.parent / Path(str(entry['file'])).expanduser())
        if not path.is_file():
            sys.exit('chapter not found: %s' % path)
        name, paras = parse_chapter(path, section_name, add_punct)
        if not paras:
            print('warning: no phrases in %s; skipping' % path.name)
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
        chapters.append({'name': name, 'paras': paras,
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
                         'margins': as_settings(entry.get('margins'))})
        print('chapter: %s  (%d clips in %d paragraphs, %d colors%s%s)'
              % (name, sum(1 for p in paras for c, cont in p
                             if has_text(c) and not cont),
                 len(paras), len(pal),
                 ', %d fonts' % len(fonts) if fonts else '',
                 ', render: %s' % entry['render'] if entry.get('render') else ''))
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
    files = build_tex(cfg, chapters)
    for rel, text in files.items():
        p = proj_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')
    print('wrote %s/ (%s + %d chapter files)'
          % (proj_dir, MAIN_TEX,
             sum(1 for r in files if r.startswith('chapters/'))))
    if args.tex_only:
        print_summary(chapters)
        return
    aux, total_pages = compile_pdf(proj_dir, out_pdf)
    print('wrote %s' % out_pdf)
    print_summary(chapters, aux, total_pages)


if __name__ == '__main__':
    main()
