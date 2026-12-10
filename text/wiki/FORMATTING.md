# Formatting cheatsheet (md2pdf.py)

## Chapter clips (under `# Clips`)

| Write | Get |
|---|---|
| blank line | starts a new clip (new color) |
| single line break, or `#/n` | line break inside the clip |
| `#br` | new paragraph (anywhere in a clip, or on its own) |
| `*text*` or `_text_` | *italic* |
| `**text**` | **bold** |
| `[text](url)`, `[[page\|text]]` (inside a clip) | just the text |
| `[[Note#Heading]]` on a line of its own (or `![[...]]`) | that part of the note, put in right there, as Obsidian embeds it (see below) |
| `#punct` or `#nopunct` | no period added |
| `#punct…`, `#nopunct?!` | that mark instead of the period |
| `#//` | the rest of the clip is ignored |
| `## Heading`, `### Heading` (a clip of its own) | a bold heading, as in the preface; it starts a new paragraph and sits right above it (a `##` also starts a new page) |

Colors and fonts per clip come from the chapter's `color:`, `punctuation:`
and `fonts:` in book.yaml.

### Embeds

A link alone on its line brings in the text it points to, and its clips,
`#br`s, `#controlpoint`s and tags work as if they'd been written there:

| Write | Brings in |
|---|---|
| `[[Hatch Unordered Clips#Opening 1]]` | what's under `## Opening 1` (or any level), down to the next heading as big or bigger, without the heading itself |
| `[[Note#Part#Opening 1]]` | `Opening 1` under `Part` |
| `[[Note#^abc123]]` | the block marked `^abc123` |
| `[[Note]]` | the note's `# Clips` section, or the whole note if it has none |

The note is found by name as in Obsidian: beside the chapter, then
anywhere under the book's folder (`folder/Note` narrows it down). A
link it can't follow is left out, with a warning in the build. Links in
the embedded text are followed too. A link inside a sentence is still
just its text, and `![[picture.png]]` is still left out.

Each paragraph has its own line spacing, margins and space above. A
chapter's `render:` steps them from paragraph to paragraph; otherwise
they're the book's `line_spacing:` / `paragraph_space:` and the chapter's
margins. A clip split by `#br` keeps one color across both paragraphs.
`paragraph_space` is a fixed distance that doesn't change with line
spacing; a render can step it from paragraph to paragraph.

## Control points (a line of their own, anywhere in a paragraph)

| Write | Get |
|---|---|
| `#controlpoint` | the render's next control point, where it sits |
| `#controlpoint alpha` | the same, titled "alpha" (the title shows in the build's printout and `--debug`) |
| `#lines` | this paragraph changes line by line, on toward where the next paragraph starts |
| `#nolines` | this paragraph keeps one setting (in a `by_line: true` render) |

The settings live in book.yaml, as the chapter render's
`control_points:` list:

```yaml
  - name: hatching
    by_line: true
    control_points:
      - line_spacing: 0.01              # start: before the first clip
        margins: {inner: 0.6in, outer: 0.6in}
      - line_spacing: 0.3               # the 1st #controlpoint
        ease: x^2
      - line_spacing: 2                 # the 2nd #controlpoint
        paragraph_space: 6pt
      - line_spacing: 1.05              # end: after the last clip
```

The first entry is always the start (before the chapter's first clip)
and the last the end (after its last clip), so those need no
`#controlpoint`. The entries in between go to the chapter's
`#controlpoint` lines, in order: a chapter with n of them wants n + 2
entries. Each build prints a table per chapter: every control point's
number, its title, where it sits (paragraph, how far in) and what it
sets, the md's count against book.yaml's, and `!!` beside a
`#controlpoint` with no entry or an entry with no `#controlpoint`.

The path runs from one control point to the next along the ease. Before
a paragraph's first clip a `#controlpoint` pins the first line; after
its last clip, the last line; in between, the line where that much of
the paragraph's text has gone by (put it after the clip you want it
on). You only see the in-between points and the end point in a
paragraph that changes line by line; one that keeps a single setting
takes its value at its first line. They let one paragraph end on one
value and the next start on another:

```
...the last clip of this paragraph

#controlpoint thin

#br

#controlpoint wide

the first clip of the next paragraph...
```

Without a control point at its end, a line-by-line paragraph's lines
run on to wherever the next paragraph starts.

A control point can set: `line_spacing` (or `spacing`),
`paragraph_space` (or `space`), `margins` (`inner:` / `outer:` under
it, or one size for both), `inner`, `outer`, and `ease`. Values as
elsewhere in book.yaml: line spacing a number, paragraph space in lines
(`1`) or a size (`6pt`, `-6pt`), margins a size (`0.2in`, `5mm`). A
setting a control point leaves out keeps following its path (to the
next point that sets it); one no point sets stays at the book's /
chapter's own value.

An `ease:` on a control point shapes the path from there on (the
render's own `ease:`, else linear, until then). An ease is a name
(linear, ease_in, ease_out, ease_in_out, cubic, cubic_out,
cubic_in_out, sine, sqrt, expo, there_and_back, jump) or a formula in
`x`, which runs 0 → 1 across the stretch: `x^2`, `3x^2 - 2x^3`,
`sqrt(x)`, `x if x < 0.5 else 1`. It's rescaled to start at the first
setting and end at the next, so `x^2 + 3` is the same as `x^2`. One that
ends where it began (`sin(pi*x)`) heads out toward the next setting and
comes back.

`#set` and `#nudge` are gone: the build leaves their lines out, with a
warning.

To see what each paragraph got, build with `--debug` (every setting) or
`--debug line_spacing inner` (just those): each paragraph is labeled in
purple, as `#controlpoint alpha (3)  line_spacing 1.05  inner 2.1in ...`,
just above its first line.

A period is added automatically unless the clip already ends in
`. , ; : ! ? - — – …` (closing quotes don't count).

## Preface

Its body is in `font:` under `preface:` in book.yaml (else the book's
font); its title and headings, like every chapter title and `##`
heading, are in `heading_font:`.

| Write | Get |
|---|---|
| blank line | new paragraph |
| `## Heading`, `### Heading` | bold heading |
| `> text` | indented quote |

## Any file

| Write | Get |
|---|---|
| `%% … %%` or `<!-- … -->` | left out, can span lines |
| `# Heading` (with a space) | a section, e.g. `# Title`, `# Clips`, `# Body` |

A line starting with `#` and no space (`#//`, `#/n`, `#punct`) is a tag,
not a heading.
