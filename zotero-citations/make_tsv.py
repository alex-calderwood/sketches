"""Write mapping.tsv: one row per citation site in essay.txt, ordered so the
work you still need to do floats to the top and finished citations sink.

Columns: action | marker (Ctrl-F in doc) | in_text_MLA | works_cited_MLA | zotero_key

action values, in priority order:
  INSERT      still a `CITE` placeholder in the doc — paste the parenthetical
  FIX         a parenthetical is in the doc but wrong (typo, missing short title)
  DONE        already correctly placed in the doc
"""

import zot

BIB = {e["key"]: e for e in zot.export_tag("elc2026")}


def wc(*keys):
    return "  ||  ".join(BIB[k]["bib"] for k in keys if k in BIB) or "(see note)"


# Each row: (action, marker, in_text_MLA, works_cited_or_note, keys)
ROWS = [
    # ---- DONE: now correct in the doc (last round of placeholders resolved) ----
    ("DONE", "(Morris and Swiss) — 'essays from 2006 New Media Poetics anthology'",
     "(Morris and Swiss)", wc("ZCCQA3UU"), "ZCCQA3UU"),
    ("DONE", "(Parrish, \"Desire (under)lines\") — 'tortured syntax', 2nd reference",
     '(Parrish, "Desire (under)lines")', wc("GP8TI5HA"), "GP8TI5HA"),
    ("DONE", "(Flower and Hayes) — 'HCI autonomous writing interface research'",
     "(Flower and Hayes)", wc("5WS3FG7K"), "5WS3FG7K"),
    ("DONE", "(Hermansson and Saar) — 'emergent in a relational field'",
     "(Hermansson and Saar)", wc("2F8IGXZ2"), "2F8IGXZ2"),
    ("DONE", "(Parrish, New Interfaces) — 'avant garde interfaces for textual expression'",
     "(Parrish, New Interfaces)", wc("IDFAQ6R4"), "IDFAQ6R4"),
    ("DONE", "(Juliff and Cox; Staten) — typo 'atornd' fixed",
     "(Juliff and Cox; Staten)", wc("96IEHPL4", "XCN8TSZ6"), "96IEHPL4 XCN8TSZ6"),

    # ---- DONE: already correct in the doc ----
    ("DONE", "(Kirschenbaum) — 'hunt for the perfect draft'", "(Kirschenbaum)", wc("N7WAYV22"), "N7WAYV22"),
    ("DONE", "(Malpass)", "(Malpass)", wc("ZYS752LI"), "ZYS752LI"),
    ("DONE", "(Tanaka 269)", "(Tanaka 269)", wc("D42MG54U"), "D42MG54U"),
    ("DONE", "(Wardrip-Fruin) — 'textual instruments'", "(Wardrip-Fruin)", wc("FD5DCL8K"), "FD5DCL8K"),
    ("DONE", "(Kirschenbaum; Heim; Tenen; Hayles, \"Virtual Bodies\") — group cite",
     '(Kirschenbaum; Heim; Tenen; Hayles, "Virtual Bodies")',
     wc("N7WAYV22", "D4JRUHCE", "43AK56AN", "HSJLSI9R"), "N7WAYV22 D4JRUHCE 43AK56AN HSJLSI9R"),
    ("DONE", "(Li et al.) — 'creativity support tools'", "(Li et al.)", wc("5MM2AFU5"), "5MM2AFU5"),
    ("DONE", "(Hayles, \"Time of Digital Poetry\") — inline + block quote",
     '(Hayles, "Time of Digital Poetry")', wc("V5BJLQSC"), "V5BJLQSC"),
    ("DONE", "(Reed) — 'taxonomy of its gameplay forms'", "(Reed)", wc("LJ38Q2GB"), "LJ38Q2GB"),
    ("DONE", "(Eburne and Epstein) — 'The notion of poetry as a game...'", "(Eburne and Epstein)", wc("GZUNYI4M"), "GZUNYI4M"),
    ("DONE", "(Ardam) — abecedarian", "(Ardam)", wc("6V95R29L"), "6V95R29L"),
    ("DONE", "(Stefans 159) — 'truly cybernetic'", "(Stefans 159)", wc("KP5SDLER"), "KP5SDLER"),
    ("DONE", "(Kreminski) — 'Computational Poetry is Lost Poetry'", "(Kreminski)", wc("NU2CUPUK"), "NU2CUPUK"),
    ("DONE", "(Ramsay) — 'non-neutral or value-based readings'", "(Ramsay)", wc("7PH7EIJ4"), "7PH7EIJ4"),
    ("DONE", "(Whalen; Bertram) — 'algorithmically insidious and ambivalent'", "(Whalen; Bertram)", wc("RM3HITTZ", "QHZHWES7"), "RM3HITTZ QHZHWES7"),
    ("DONE", "(Parrish, \"Desire (under)lines\") — spellcheck iconography, 1st reference", '(Parrish, "Desire (under)lines")', wc("GP8TI5HA"), "GP8TI5HA"),
    ("DONE", "(Penny 404) — 'representationalist epistemology' (also the epigraph)", "(Penny 404)", wc("MN39AWBN"), "MN39AWBN"),
    ("DONE", "(Howe and Cayley) — 'The Readers Project'", "(Howe and Cayley)", wc("KM3PAJ2T"), "KM3PAJ2T"),
    ("DONE", "(Robinson) — 'resistive digital writing pedagogy'", "(Robinson)", wc("MFE6ESMA"), "MFE6ESMA"),
    ("DONE", "(Beller) — 'the world computer'", "(Beller)", wc("B3CAWGPP"), "B3CAWGPP"),
    ("DONE", "(Leander and Burriss) — 'semiotic chains'", "(Leander and Burriss)", wc("K5T8ZNEX"), "K5T8ZNEX"),
    ("DONE", "(Hermansson and Saar) — 'classroom experiments...cognitivist models', 1st reference", "(Hermansson and Saar)", wc("2F8IGXZ2"), "2F8IGXZ2"),
    ("DONE", "(Waldrop) — Camp Printing", "(Waldrop)", wc("K6M6PRP7"), "K6M6PRP7"),
    ("DONE", "'Andrejevic's automated subject' (in References)", "(Andrejevic)", wc("YR85LHCD"), "YR85LHCD"),
]


def main():
    header = ["action", "marker", "in_text_MLA", "works_cited_MLA", "zotero_key"]
    out = ["\t".join(header)]
    for action, marker, intext, wc_text, key in ROWS:
        cells = [action, marker, intext, wc_text, key]
        clean = [str(c).replace("\t", " ").replace("\n", " ").strip() for c in cells]
        out.append("\t".join(clean))
    with open("mapping.tsv", "w") as f:
        f.write("\n".join(out) + "\n")
    print(f"wrote {len(ROWS)} rows to mapping.tsv")


if __name__ == "__main__":
    main()
