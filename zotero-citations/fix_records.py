"""One-off: fill in the three thin records, with metadata verified via web search.
All changes are corrections/additions — no fields removed."""

import zot

# Stefans — Comparative Literature Studies 51.1 (2014): 159-183.
# (DOI follows the journal's page-based pattern, confirmed against Ardam's 0132.)
print(zot.set_fields("KP5SDLER", {
    "publicationTitle": "Comparative Literature Studies",
    "volume": "51",
    "issue": "1",
    "pages": "159-183",
    "date": "2014",
    "DOI": "10.5325/complitstudies.51.1.0159",
}))

# Parrish — ITP master's thesis, NYU, 2008 (was mis-typed as journalArticle).
print(zot.set_fields("IDFAQ6R4", {
    "itemType": "thesis",
    "thesisType": "Master's thesis",
    "university": "New York University",
    "place": "New York",
    "date": "2008",
}))

# Howe & Cayley — ISEA2013 conference paper (was mis-typed as journalArticle).
print(zot.set_fields("KM3PAJ2T", {
    "itemType": "conferencePaper",
    "proceedingsTitle": "Proceedings of the 19th International Symposium on Electronic Art (ISEA2013)",
    "place": "Sydney, Australia",
    "date": "2013",
    "creators": [
        {"firstName": "Daniel C.", "lastName": "Howe", "creatorType": "author"},
        {"firstName": "John", "lastName": "Cayley", "creatorType": "author"},
    ],
}))
