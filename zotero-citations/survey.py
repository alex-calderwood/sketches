"""One-off: search the local library for every author/title cited in essay.txt,
so the candidates can be eyeballed and disambiguated. Read-only."""

import zot

QUERIES = [
    "Penny Making Sense",
    "Tanaka",
    "Wardrip-Fruin",
    "Heim",
    "Hayles digital poetry",
    "Beyond the artifact",
    "Parrish",
    "Juliff",
    "Techne Theory",
    "Poetry Games",
    "New Media Poetics",
    "Ardam",
    "Stefans Terrible Engines",
    "Kreminski",
    "Ramsay",
    "Cayley Readers Project",
    "Robinson writing",
    "Andrejevic",
    "Beller world computer",
    "Leander",
    "Waldrop",
    "Aaron Reed",
    "Glazier",
]

for q in QUERIES:
    print(f"\n### {q}")
    try:
        hits = zot.search(q, qmode="everything")
    except Exception as e:
        print(f"  ERROR: {e}")
        continue
    if not hits:
        print("  (no hits)")
    for it in hits[:6]:
        print("  " + zot.summarize(it))
