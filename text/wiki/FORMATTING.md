# Formatting cheatsheet (md2pdf.py)

## Chapter clips (under `# Clips`)

| Write | Get |
|---|---|
| blank line | starts a new clip (new color) |
| single line break, or `#/n` | line break inside the clip |
| `#br` | new paragraph (anywhere in a clip, or on its own) |
| `*text*` or `_text_` | *italic* |
| `**text**` | **bold** |
| `[text](url)`, `[[page\|text]]` | just the text |
| `#punct` or `#nopunct` | no period added |
| `#punct…`, `#nopunct?!` | that mark instead of the period |
| `#//` | the rest of the clip is ignored |

Colors and fonts per clip come from the chapter's `color:`, `punctuation:`
and `fonts:` in book.yaml.

Each paragraph has its own line spacing, margins and space above. A
chapter's `render:` steps them from paragraph to paragraph; otherwise
they're the book's `line_spacing:` / `paragraph_space:` and the chapter's
margins. A clip split by `#br` keeps one color across both paragraphs.
`paragraph_space` is a fixed distance that doesn't change with line
spacing; a render can step it from paragraph to paragraph.

A period is added automatically unless the clip already ends in
`. , ; : ! ? - — – …` (closing quotes don't count).

## Preface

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
