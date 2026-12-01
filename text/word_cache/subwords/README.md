# Subwords

Find words containing a substring and rank them by how many times it occurs.
Stdlib only; reads `text/wordlist/wl.txt` by default.

# Usage

    python subwords.py ll                 # words with the most "ll"s
    python subwords.py ll --top 50
    python subwords.py ll --min 2         # only words with 2+ occurrences
    python subwords.py ll --overlap       # "lll" counts as 2 instead of 1
    python subwords.py ll --by density    # rank by occurrences per letter
    python subwords.py ll ss tt --all     # several subwords, every match
    python subwords.py ll --wordlist ../../wordlist/scowl.txt

Ranking by `count` breaks ties by shorter word, then alphabetically.
