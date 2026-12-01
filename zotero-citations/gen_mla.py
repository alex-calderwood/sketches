"""Regenerate works_cited_mla.md from the current `elc2026` tag set.
Pulls live MLA from Zotero so the file never drifts from the library.

Two small cosmetic cleanups are applied to work around sparse/odd Zotero fields
(documented in CLEANUPS); fix them at the source in Zotero and they become no-ops.
"""

import zot

CLEANUPS = {
    # Howe's title is stored in ALL CAPS in Zotero
    "READING, WRITING, RESISTING: LITERARY APPROPRIATION IN THE READERS PROJECT":
        "Reading, Writing, Resisting: Literary Appropriation in The Readers Project",
    # Stefans' libraryCatalog="Zotero" leaks in as a spurious database label
    ". Zotero, http": ". http",
}

HEADER = '''# Works Cited (MLA) — items tagged `elc2026`

Auto-generated from your Zotero: `python gen_mla.py`. Do not hand-edit — re-run instead.

> ⚠️ Same author, multiple works: you cite **two Hayles**. Use a short title —
> `(Hayles, "Time of Digital Poetry")` vs. `(Hayles, "Virtual Bodies")`.
> Add page numbers when quoting directly, e.g. `(Tanaka 269)`, `(Penny 404)`, `(Stefans 159)`.
>
> ⚠️ Multiple works in one parenthetical use **semicolons**, not commas:
> - `(Kirschenbaum; Heim; Tenen; Hayles, "Virtual Bodies")`
> - `(Juliff and Cox; Staten)`
> - `(Whalen; Bertram)`
>
> Note: Binder is tagged but not cited in the essay text — prune from the list if unused.
'''


def clean(s):
    for a, b in CLEANUPS.items():
        s = s.replace(a, b)
    return s


def main():
    items = [e for e in zot.export_tag("elc2026") if e["bib"]]
    for e in items:
        e["bib"] = clean(e["bib"])
    items.sort(key=lambda e: e["bib"].lower())

    out = [HEADER, "\n## In-text citations (quick paste)\n"]
    for e in items:
        out.append(f"- {e['citation']}  —  *{e['title']}*")

    out.append("\n---\n\n## Works Cited\n")
    for e in items:
        out.append(e["bib"] + "\n")

    with open("works_cited_mla.md", "w") as f:
        f.write("\n".join(out) + "\n")
    print(f"wrote {len(items)} entries to works_cited_mla.md")


if __name__ == "__main__":
    main()
