#!/usr/bin/env python
"""Build a chapbook PDF from markdown chapter files, via LaTeX.

The control file (book.yaml, next to this script) holds the book title,
font, color palettes, render modes, and the list of chapter markdown
files. Each chapter contributes the text under its `# Clips` heading:
phrases are split on blank lines, cleaned of markdown/link syntax,
compacted into one paragraph, and set each in its own color, cycling
through the chapter's palette. A chapter's name comes from its `# Title`
heading (else the filename) and appears as a running header.

Render modes (`renders:`) may give `from:` and `to:` margin settings; a
chapter using one interpolates spread by spread from `from` on its first
pages to `to` on its last, facing pages mirroring each other. This is
done the LaTeX way: the chapter stays one flowing paragraph (TeX breaks
lines and pages, so pages fill to the bottom and break mid-sentence) and
a computed \\parshape steps the line width once per page. The text height
is locked to a whole number of lines so those steps land on page
boundaries, and an interpolated chapter's heading gets its own page so
its text starts at a page top. Only margins.inner/outer interpolate.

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
chapter file has a style block (colors, page plan) above its content, and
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

# page + typesetting constants
PAPER_W, PAPER_H = 5.5, 8.5   # inches
PT_PER_IN = 72.27
FONT_BASELINE_PT = 13.6       # 11pt body text baseline (before line_spacing)
TOPSKIP_PT = 10.0             # set explicitly in the preamble to match
AVG_CHAR_PT = 5.3             # rough average glyph+space width at 11pt
MIN_WIDTH_IN = 0.1            # narrowest text column allowed; below ~0.5in most
                              # words stick out past the column into the margin

# The book compiles with LuaLaTeX (per-line leading, fontspec fonts);
# where macOS tends to hide it.
ENGINE = 'lualatex'
EXTRA_BIN_DIRS = ["/Library/TeX/texbin", "/opt/homebrew/bin", "/usr/local/bin"]

# The LaTeX (and Lua) the build writes comes from templates/ next to this
# script: edit those files to change how every future build looks.
TEMPLATE_DIR = Path(__file__).resolve().parent / 'templates'
LUA_NAME = 'chapbook-leading.lua'   # per-line leading module (LuaLaTeX)

# Closing quotes don't count as an ending: punctuate() looks past them, so
# a clip ending .” gets no extra period, but one ending in a bare ” does
# (the period goes after the quote).
CLOSING_QUOTES = '"\'”’'

# Acceptable phrase endings (before any closing quotes); anything else
# gets a period appended.
GOOD_ENDINGS = ('.', ';', ',', ':', '!', '?', '-', '—', '–', '…',
                '"', '\u201d', "'", '\u2019')

# Clip tags (anywhere in a clip; removed from the text). #punct and
# #nopunct are interchangeable:
#   #punct / #nopunct      -> no punctuation added to this clip
#   #punct… / #nopunct?!   -> end the clip with that mark instead of a
#                             period (added even if it already ends in one)
# Added punctuation sits between \x10 ... \x11 so it can take the
# punctuation_palette color.
PUNCT_TAG = re.compile(r'[ \t]*#(?:no)?punct([^\w\s\x12\x13]*)(?!\w)', re.I)

# Clip comment: #// drops everything after it, to the end of the clip.
# Tags after it are dropped too.
CLIP_COMMENT = re.compile(r'#//')

# Clip break: #/n forces a line break at that spot (like a single newline
# in the clip). It travels as \x12 until written out as \newline; a clip
# of nothing but #/n just breaks the line between its neighbors.
BREAK_TAG = re.compile(r'[ \t]*#/n[ \t]*', re.I)
BREAK = '\x12'

# Clip space: #br ends the line and leaves a blank line after it (written
# out as \clipspace, defined in templates/chapters.tex). Travels as \x13.
SPACE_TAG = re.compile(r'[ \t]*#br\b[ \t]*', re.I)
SPACE = '\x13'


def added(mark):
    return '\x10%s\x11' % mark

# ---------------------------------------------------------------- cleaning


def strip_markdown(chunk):
    """Reduce a markdown fragment to plain prose. Links keep their text; URLs go."""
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
    """True for chunks that are only rules/punctuation/leftover furniture."""
    return not s or re.fullmatch(r'[-*_=\s.,;:]+', s) is not None


def punctuate(s):
    # look past trailing emphasis sentinels and closing quotes when
    # judging the ending
    end = s.rstrip('\x02\x03\x0e\x0f' + CLOSING_QUOTES)
    return s if end.endswith(GOOD_ENDINGS) else s + added('.')


def latex_escape(s):
    s = s.replace('\\', '\x00')
    for ch, rep in (('{', r'\{'), ('}', r'\}'), ('&', r'\&'), ('%', r'\%'),
                    ('$', r'\$'), ('#', r'\#'), ('_', r'\_'),
                    ('~', r'\textasciitilde{}'), ('^', r'\textasciicircum{}')):
        s = s.replace(ch, rep)
    return s.replace('\x00', r'\textbackslash{}')


def emph_tex(s):
    """Expand the emphasis sentinels placed by strip_markdown into LaTeX.

    Call on latex_escape()d text headed into the document."""
    for ch, rep in (('\x02', r'\textbf{'), ('\x03', '}'),
                    ('\x0e', r'\textit{'), ('\x0f', '}')):
        s = s.replace(ch, rep)
    return s

# ---------------------------------------------------------------- chapters


def strip_comments(text):
    """Drop Obsidian %% comments %% and HTML <!-- comments --> (may span
    lines). A comment filling its own line(s) leaves no blank line behind."""
    text = re.sub(r'^[ \t]*(%%.*?%%|<!--.*?-->)[ \t]*\n', '', text,
                  flags=re.S | re.M)
    return re.sub(r'%%.*?%%|<!--.*?-->', '', text, flags=re.S)


def extract_section(text, name):
    """Return the body under the `# name` heading, up to the next H1 (or EOF)."""
    m = re.search(r'^#\s*%s\s*$' % re.escape(name), text, flags=re.M | re.I)
    if not m:
        return None
    rest = text[m.end():]
    # an H1 is "# " -- a # followed by a space, as in Obsidian -- so lines
    # starting with a tag (#//, #/n, #punct, ...) don't end the section
    nxt = re.search(r'^#[ \t]', rest, flags=re.M)
    return rest[:nxt.start()] if nxt else rest


def extract_title(text, path):
    """The text under a `# Title` heading if there is one, else the filename."""
    section = extract_section(text, 'Title')
    if section:
        for chunk in re.split(r'\n\s*\n', section):
            s = strip_markdown(chunk)
            if not is_noise(s):
                return s
    return path.stem


def parse_chapter(path, section_name, add_punct):
    """Return (chapter name, [phrases]) for one markdown file."""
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
        body = s.rstrip(BREAK + SPACE)
        tail = s[len(body):]
        if body:
            if tags:
                if tags[-1]:
                    body += added(tags[-1])
            elif add_punct:
                body = punctuate(body)
        phrases.append(body + tail)
    return extract_title(text, path), phrases


HEADING_LINE = re.compile(r'^[ \t]*(#{1,6})[ \t]+(.+?)[ \t#]*$')


def parse_prose(path):
    """Return (name, [(kind, text)]) for a plain-prose file like the preface.

    The body is the `# Body` section if there is one, otherwise everything
    outside a `# Title` section. Blank lines separate paragraphs; nothing
    is colored or punctuated. kind is 'para', 'section' (## heading),
    'subsection' (### or deeper) or 'quote' (lines starting with >)."""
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
    """Normalize yaml settings: a list of one-key mappings acts as a mapping."""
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
    """'0.6in' / '15mm' / '40pt' -> inches (bare numbers are inches)."""
    m = re.fullmatch(r'\s*(-?[\d.]+)\s*(in|cm|mm|pt)?\s*', str(value))
    if not m:
        sys.exit('bad size: %r' % (value,))
    per_in = {'in': 1.0, 'cm': 2.54, 'mm': 25.4, 'pt': PT_PER_IN}
    return float(m.group(1)) / per_in[m.group(2) or 'in']


def hex_color(value):
    h = str(value).lstrip('#').strip().upper()
    if not re.fullmatch(r'[0-9A-F]{6}', h):
        sys.exit('bad palette color %r (want hex like "#29527A")' % value)
    return h


def lerp(a, b, t):
    return a + (b - a) * t


def spread_t(page, total):
    """Interpolation position for a chapter page (0-based, starting on a
    verso): steps once per spread, so facing pages mirror each other."""
    npairs = (total + 1) // 2
    return min(1.0, (page // 2) / (npairs - 1.0)) if npairs > 1 else 0.0

# ---------------------------------------------------------------- document


# ---------------------------------------------------------------- tex project
#
# The output folder is a self-contained LaTeX project (Overleaf-ready):
#   main.tex                    book order + front matter
#   style/book.tex              page, fonts, spacing, running heads, title page
#   style/chapters.tex          chapter macros: headings, colors, preface,
#                               page plans
#   style/chapbook-leading.lua  per-line leading (LuaLaTeX)
#   chapters/NN-name.tex        per chapter: style block, then content block
# The first four come from templates/ (main.tex and book.tex with their
# <<KEY>>s filled from book.yaml); the chapter files are generated here and
# call the macros defined in templates/chapters.tex.
# Chapter files carry everything they need (colors, geometry, page plan),
# so one can be swapped in from another build's folder.

MAIN_TEX = 'main.tex'
STYLE_RULE = '% ' + '-' * 62 + ' style'
CONTENT_RULE = '% ' + '-' * 60 + ' content'

# how each kind of preface block (from parse_prose) is written out
PROSE_TEX = {
    'para': '%s',
    'section': '\\prosesection{%s}',          # ## Heading
    'subsection': '\\prosesubsection{%s}',    # ### Heading (and deeper)
    'quote': '\\begin{prosequote}\n%s\n\\end{prosequote}',   # > quote
}


def template(name, **values):
    """A file from templates/, with its %% note lines dropped and its
    <<KEY>> placeholders filled (LaTeX is too brace-heavy for format())."""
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
    """Text with the internal emphasis/punctuation sentinels removed."""
    return re.sub(r'[\x02\x03\x0e\x0f\x10\x11\x12\x13]', '', s).replace('\n', ' ')


def slug(name, letters_only=False):
    s = plain(name).lower()
    if letters_only:   # for color names, which xcolor parses
        return re.sub(r'[^a-z]', '', s) or 'chapter'
    return re.sub(r'[^a-z0-9]+', '-', s).strip('-') or 'chapter'


def phrase_tex(p):
    """One clip as LaTeX: escaped, emphasis expanded, added punctuation
    wrapped in \\addedpunct, single newlines as forced line breaks."""
    tex = emph_tex(latex_escape(p))
    tex = re.sub('\x10(.*?)\x11',
                 lambda m: '\\addedpunct{%s}' % m.group(1), tex)
    return (tex.replace('\n', '\\newline\n')
               .replace(BREAK, '\\newline\n')
               .replace(SPACE, '\\clipspace\n'))


def clip_tex(p):
    """A clip as a \\phrase; a clip of nothing but #/n / #br breaks is just
    the breaks (so it takes no color from the palette). After a trailing
    break, a % keeps the next clip from starting its line with a space."""
    tex = (phrase_tex(p).rstrip('\n') if not p.strip(BREAK + SPACE)
           else '\\phrase{%s}' % phrase_tex(p))
    return tex + ('%' if p.endswith((BREAK, SPACE)) else '')


def palette_block(prefix, palette, punct, fonts=None):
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


def lines_on_page(textheight_pt, baseline_pt, extra_top_pt=0.0):
    return max(1, int((textheight_pt - TOPSKIP_PT - extra_top_pt)
                      / baseline_pt) + 1)


def estimate_pages(phrases, frm, to, textheight_pt, pace, base_top):
    """First-pass guess at a chapter's page count (refined by recompiling
    against the real count read back from the .aux file)."""
    total_chars = sum(len(p) + 1 for p in phrases)
    total = 1
    for _ in range(8):
        consumed, pages = 0.0, 0
        while consumed < total_chars:
            t = spread_t(pages, total)
            width = PAPER_W - lerp(frm['inner'], to['inner'], t) \
                            - lerp(frm['outer'], to['outer'], t)
            if width < MIN_WIDTH_IN - 1e-6:
                sys.exit('interpolated margins leave <%gin of text width'
                         % MIN_WIDTH_IN)
            baseline = FONT_BASELINE_PT * lerp(frm['spacing'], to['spacing'], t)
            extra = (lerp(frm['top'], to['top'], t) - base_top) * PT_PER_IN
            chars_per_line = width * PT_PER_IN / AVG_CHAR_PT
            consumed += chars_per_line * lines_on_page(
                textheight_pt, baseline, extra) * pace
            pages += 1
        if pages == total:
            break
        total = pages
    return total


def build_tex(cfg, chapters, totals=None):
    """chapters: list of dicts {name, phrases, palette, render, punct, ...}
    (or {name, prose} for the preface).
    totals: per-chapter page counts planned from a previous pass (or None).
    Returns ({relative path: file text} for the LaTeX project,
    planned page counts per chapter)."""
    planned = [None] * len(chapters)
    margins = as_settings(cfg.get('margins'))
    outer_in = parse_size(margins.get('outer', '0.6in'))
    inner_in = (parse_size(margins['inner']) if margins.get('inner')
                else 2 * outer_in)
    top_in = parse_size(margins.get('top', '0.85in'))
    bottom_in = parse_size(margins.get('bottom', '0.9in'))
    spacing = float(cfg.get('line_spacing', 1.3))
    pace = float(cfg.get('fill', 1.0))

    # lock the text height to a whole number of lines, so the parshape's
    # per-page width steps land exactly on page boundaries
    baseline_pt = FONT_BASELINE_PT * spacing
    avail_pt = (PAPER_H - top_in - bottom_in) * PT_PER_IN
    lines_per_page = int((avail_pt - TOPSKIP_PT) / baseline_pt) + 1
    textheight_pt = TOPSKIP_PT + (lines_per_page - 1) * baseline_pt + 2.0

    def own_margins(ch):
        """Style-block lines giving a flowing chapter its own margins
        (from its `margins:` in book.yaml; unset sides keep the book's)."""
        m = ch.get('margins') or {}
        if not m:
            return []
        inner = parse_size(m['inner']) if m.get('inner') else inner_in
        outer = parse_size(m['outer']) if m.get('outer') else outer_in
        top = parse_size(m['top']) if m.get('top') else top_in
        bottom = parse_size(m['bottom']) if m.get('bottom') else bottom_in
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
            # plain prose (the preface): real paragraphs and headings in the
            # body text color; their look is set in style/chapters.tex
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

        colors = palette_block(slug(ch['name'], letters_only=True),
                               ch['palette'], ch.get('punct'), ch.get('fonts'))
        body = '\n'.join(clip_tex(p) for p in ch['phrases'])
        render = ch.get('render') or {}
        frm_s, to_s = render.get('from') or {}, render.get('to') or {}

        if not frm_s and not to_s:
            # plain flow at the book's default settings
            files[path] = '\n'.join(head + [STYLE_RULE] + colors
                                    + own_margins(ch) + [
                '', CONTENT_RULE,
                '\\beginchapter{%s}' % esc_name, body, '\\finishchapter', ''])
            continue

        if ch.get('margins'):
            print('warning: %s has a render; its margins: setting is ignored '
                  '(set margins in the render instead)' % plain(ch['name']))
        for s in (frm_s, to_s):
            for key in as_settings(s.get('margins')):
                if key not in ('inner', 'outer', 'top'):
                    print("warning: can't interpolate margins.%s; ignored" % key)

        fm = as_settings(frm_s.get('margins'))
        frm = {'inner': parse_size(fm['inner']) if fm.get('inner') else inner_in,
               'outer': parse_size(fm['outer']) if fm.get('outer') else outer_in,
               'top': parse_size(fm['top']) if fm.get('top') else top_in,
               'spacing': float(frm_s.get('line_spacing', spacing))}
        tm = as_settings(to_s.get('margins'))
        to = {'inner': parse_size(tm['inner']) if tm.get('inner') else frm['inner'],
              'outer': parse_size(tm['outer']) if tm.get('outer') else frm['outer'],
              'top': parse_size(tm['top']) if tm.get('top') else frm['top'],
              'spacing': float(to_s.get('line_spacing', frm['spacing']))}
        use_lua = (frm['spacing'] != to['spacing']
                   or frm['top'] != to['top'])

        # the chapter's own page geometry: its top is the lowest top the
        # render reaches (Lua offsets can only push lines further down)
        # (always written out, so the chapter file stands on its own even
        # in a book with different margins)
        geo_top = min(frm['top'], to['top'])
        th_pt = (textheight_pt if geo_top == top_in
                 else (PAPER_H - geo_top - bottom_in) * PT_PER_IN)
        # the header hangs headsep above the text body, so shifting the
        # body top would drag the header along; adjust headsep so the
        # header stays at the book's position on the paper
        headsep_pt = 16.0 - (top_in - geo_top) * PT_PER_IN
        geo = ('twoside,inner=%gin,outer=%gin,top=%gin,textheight=%.3fpt,'
               'headheight=14pt,headsep=%.3fpt'
               % (inner_in, outer_in, geo_top, th_pt, headsep_pt))

        total = totals[idx] if totals else None
        if not total:
            total = estimate_pages(ch['phrases'], frm, to,
                                   th_pt, pace, geo_top)
        planned[idx] = total
        print('  %s: %d pages (%d spreads)%s'
              % (re.sub(r'[\x02\x03\x0e\x0f]', '', ch['name']),
                 total, (total + 1) // 2,
                 '' if totals and totals[idx] else ' (estimate)'))

        # parshape: one (indent, width) pair per line; the chapter's text
        # starts at the top of a verso page, so page parity is known.
        # verso left edge sits at the outer margin, recto at the inner.
        # When line spacing varies, pages hold different line counts, and
        # the Lua module gives each line its page's leading.
        shape_rows, lead_rows, n_total = [], [], 0
        for p in range(total):
            t = spread_t(p, total)
            m_inner = lerp(frm['inner'], to['inner'], t)
            m_outer = lerp(frm['outer'], to['outer'], t)
            indent = (m_outer - outer_in) if p % 2 == 0 else (m_inner - inner_in)
            width = PAPER_W - m_inner - m_outer
            if width < MIN_WIDTH_IN - 1e-6:
                sys.exit('interpolated margins leave <%gin of text width'
                         % MIN_WIDTH_IN)
            baseline = FONT_BASELINE_PT * lerp(frm['spacing'], to['spacing'], t)
            extra = (lerp(frm['top'], to['top'], t) - geo_top) * PT_PER_IN
            n_lines = lines_on_page(th_pt, baseline, extra)
            n_total += n_lines
            shape_rows.append('  %s  %% page %d: %d lines' % (
                ' '.join(['%.4fin %.4fin' % (indent, width)] * n_lines),
                p + 1, n_lines))
            lead_rows.append('  {%d,%.4f,%.4f}' % (n_lines, baseline, extra))
        # TeX reuses the last pair for any lines past the plan

        plan = ['%% Page plan for the "%s" render, computed by md2pdf.py for'
                % (ch.get('render_name') or 'interpolated'),
                '%% exactly this text (%d pages). Regenerate it rather than'
                % total,
                '% hand-editing if the text changes much.',
                '\\chaptergeometry{%s}' % geo]
        if not use_lua:
            plan.append('\\chapterspacing{%g}' % frm['spacing'])
        plan += ['% one (indent width) pair per line, one page per row',
                 '\\chapterparshape{%d' % n_total] + shape_rows + ['}']
        if use_lua:
            plan += ['% per page: {lines, baseline pt, extra top pt} (LuaLaTeX)',
                     '\\chapterleading{', ',\n'.join(lead_rows), '}']

        files[path] = '\n'.join(head + [STYLE_RULE] + colors + [''] + plan + [
            '', CONTENT_RULE,
            '\\beginrenderedchapter{%s}' % esc_name, body,
            '\\finishrenderedchapter', ''])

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
    return files, planned

# ---------------------------------------------------------------- compiling


def find_engine():
    path = shutil.which(ENGINE)
    if path:
        return path
    for d in EXTRA_BIN_DIRS:
        cand = Path(d) / ENGINE
        if cand.is_file():
            return str(cand)
    return None


def compile_pdf(proj_dir, out_pdf):
    """Compile the project's main.tex with LuaLaTeX (in a scratch copy, so
    build clutter stays out of the folder); returns the .aux contents (for
    reading label pages back)."""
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
        return aux.read_text(encoding='utf-8', errors='replace') \
            if aux.is_file() else ''

# ---------------------------------------------------------------- main


def main():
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

    # named palettes, plus an optional book-wide default under "palette"
    palettes = cfg.get('palettes') or {}

    def resolve_palette(spec, context):
        if spec is None:
            spec = cfg.get('palette') or DEFAULT_PALETTE
        if isinstance(spec, str):
            if spec not in palettes:
                sys.exit('unknown palette %r for %s (have: %s)'
                         % (spec, context, ', '.join(palettes) or 'none'))
            spec = palettes[spec]
        return [hex_color(c) for c in spec]

    # color for added punctuation, keyed by the chapter's palette name,
    # falling back to "default"; with neither it keeps the phrase's color
    punct_palettes = (cfg.get('punctuation_palette')
                      or cfg.get('punctuation_palettes') or {})
    if isinstance(punct_palettes, list):   # "- name: [...]" list form
        punct_palettes = {k: v for item in punct_palettes
                          if isinstance(item, dict) for k, v in item.items()}

    def resolve_punct(spec, context):
        # a chapter's punctuation: names a punctuation_palette entry (or
        # lists colors); without one it uses the "default" entry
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

    # named font palettes; a chapter picks one with fonts: (a name, or a
    # list of font names given right there)
    font_palettes = cfg.get('font_palettes') or {}

    def resolve_fonts(spec, context):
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

    # named render modes
    renders = {}
    for item in cfg.get('renders') or []:
        item = as_settings(item)
        if not item.get('name'):
            sys.exit('render entry needs a name: %r' % (item,))
        renders[item['name']] = {'from': item.get('from') or {},
                                 'to': item.get('to') or {}}

    # chapter entries: a bare path, or {file: ..., color: ..., render: ...};
    # a lone {color: ...} / {render: ...} item attaches to the chapter above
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

    chapters = []
    # optional preface: plain paragraphs before the first chapter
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
        name, phrases = parse_chapter(path, section_name, add_punct)
        if not phrases:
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
        chapters.append({'name': name, 'phrases': phrases,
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
        print('chapter: %s  (%d phrases, %d colors%s%s)'
              % (name, len(phrases), len(pal),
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

    def write_project(files):
        for rel, text in files.items():
            p = proj_dir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding='utf-8')
        print('wrote %s/ (%s + %d chapter files)'
              % (proj_dir, MAIN_TEX,
                 sum(1 for r in files if r.startswith('chapters/'))))

    # multi-pass build: the first pass plans interpolated chapters from an
    # estimate; later passes replan from the actual page spans the labels
    # recorded in the .aux. The update is damped (step halfway toward the
    # actual) because plan and actual push in opposite directions -- a
    # longer plan stays wide longer, so the text takes fewer pages, and
    # vice versa -- which makes a naive update oscillate.
    interpolated = [bool(ch.get('render') and (ch['render']['from']
                                               or ch['render']['to']))
                    for ch in chapters]
    totals = None
    tried = set()
    best_plan, best_score = None, None
    converged = False
    for pass_no in range(1, 9):
        files, planned = build_tex(cfg, chapters, totals)
        write_project(files)
        if args.tex_only:
            return
        aux = compile_pdf(proj_dir, out_pdf)
        if not any(interpolated):
            converged = True
            break
        # chapters are numbered 1.. in book order by \stepcounter{chapbookchapter}
        labels = {(int(n), which): page for n, which, page in re.findall(
            r'\\newlabel\{chapbook-(\d+)-(start|end)\}\{\{[^{}]*\}\{(\d+)\}',
            aux)}
        actuals = []
        for i, used in enumerate(interpolated):
            s, e = labels.get((i + 1, 'start')), labels.get((i + 1, 'end'))
            actuals.append(int(e) - int(s) + 1 if used and s and e else None)
        deltas = [(p, a) for p, a in zip(planned, actuals) if a is not None]
        score = sum(abs(p - a) for p, a in deltas)
        if best_score is None or score < best_score:
            best_score, best_plan = score, list(planned)
        if all(abs(p - a) <= 1 for p, a in deltas):
            converged = True
            break
        print('pass %d: planned %s, actual %s; replanning ...'
              % (pass_no, [p for p, _ in deltas], [a for _, a in deltas]))
        totals = [None if a is None else max(1, (p + a + 1) // 2)
                  for p, a in zip(planned, actuals)]
        key = tuple(totals)
        if key in tried:
            # no integer plan satisfies every chapter: the counts cycle.
            break
        tried.add(key)
    if not converged:
        if best_plan is not None and best_plan != planned:
            print('plan is cycling; settling on the closest plan %s'
                  % [p for p in best_plan if p])
            files, planned = build_tex(cfg, chapters, best_plan)
            write_project(files)
            compile_pdf(proj_dir, out_pdf)
        print('note: the page plan cannot settle exactly; the final spread '
              'lands within a page or two of the "to" settings')
    print('wrote %s' % out_pdf)


if __name__ == '__main__':
    main()
