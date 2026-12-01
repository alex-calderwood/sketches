"""Create the four new sources in Zotero (metadata web-verified), then report keys.
Additive only — no existing items touched."""

import zot

NEW = [
    {
        "itemType": "journalArticle",
        "title": "“Any Means Necessary to Refuse Erasure by Algorithm:” Lillian-Yvonne Bertram’s Travesty Generator",
        "creators": [{"creatorType": "author", "firstName": "Zach", "lastName": "Whalen"}],
        "publicationTitle": "Digital Humanities Quarterly",
        "volume": "17",
        "issue": "2",
        "date": "2023",
        "url": "https://dhq.digitalhumanities.org/vol/17/2/000707/000707.html",
    },
    {
        "itemType": "journalArticle",
        "title": "Nomadic writing in early childhood education",
        "creators": [
            {"creatorType": "author", "firstName": "Carina", "lastName": "Hermansson"},
            {"creatorType": "author", "firstName": "Tomas", "lastName": "Saar"},
        ],
        "publicationTitle": "Journal of Early Childhood Literacy",
        "volume": "17",
        "issue": "3",
        "pages": "426-443",
        "date": "2017",
        "DOI": "10.1177/1468798417712341",
    },
    {
        "itemType": "book",
        "title": "Literary Theory for Robots: How Computers Learned to Write",
        "creators": [{"creatorType": "author", "firstName": "Dennis Yi", "lastName": "Tenen"}],
        "publisher": "W. W. Norton & Company",
        "place": "New York",
        "series": "A Norton Short",
        "date": "2024",
        "ISBN": "9780393882186",
    },
    {
        "itemType": "book",
        "title": "Camp Printing",
        "creators": [{"creatorType": "author", "firstName": "Rosmarie", "lastName": "Waldrop"}],
        "publisher": "Burning Deck",
        "place": "Providence, RI",
        "date": "1970",
    },
]

result = zot.create_items(NEW)
labels = ["Whalen", "Hermansson & Saar", "Tenen", "Waldrop"]
for i, label in enumerate(labels):
    print(f"{label}: {result.get(str(i), '??')}")
if "_failed" in result:
    print("FAILED:", result["_failed"])
