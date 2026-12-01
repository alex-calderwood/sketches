"""Small toolkit for querying and tagging my Zotero library.

Reads go through the local API (offline, no key, fast, read-only).
Writes go through the Web API (needs a write-enabled key).

Zero dependencies — stdlib only, so it runs in any python env.
Config is read from .env (ZOTERO_USER_ID, ZOTERO_API_KEY).
Never deletes anything: tag writes only ever append.
"""

import html
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

_HERE = Path(__file__).parent
LOCAL_BASE = "http://localhost:23119/api"
WEB_BASE = "https://api.zotero.org"


def _load_env():
    """Minimal .env loader (KEY=VALUE lines), with .zotero_key fallback."""
    env = {}
    dotenv = _HERE / ".env"
    if dotenv.exists():
        for line in dotenv.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    if "ZOTERO_API_KEY" not in env and (_HERE / ".zotero_key").exists():
        env["ZOTERO_API_KEY"] = (_HERE / ".zotero_key").read_text().strip()
    return env


_ENV = _load_env()
USER_ID = _ENV.get("ZOTERO_USER_ID", "9402010")
API_KEY = _ENV.get("ZOTERO_API_KEY")


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req) as r:
        return r.read(), dict(r.headers)


def search(query, qmode="titleCreatorYear"):
    """Top-level items matching a quicksearch, via the local API."""
    qs = urllib.parse.urlencode({"q": query, "qmode": qmode})
    body, _ = _get(f"{LOCAL_BASE}/users/0/items/top?{qs}")
    return json.loads(body)


def summarize(item):
    d = item["data"]
    tags = [t["tag"] for t in d.get("tags", [])]
    year = (d.get("date") or "")[:4]
    return f'{item["key"]}  [{d.get("itemType")}]  {d.get("title")} ({year})  tags={tags}'


def add_tag(item_key, tag):
    """Append a tag to one item via the Web API. Never removes existing tags."""
    if not API_KEY:
        raise SystemExit("No API key: set ZOTERO_API_KEY in .env")
    headers = {"Zotero-API-Key": API_KEY, "Zotero-API-Version": "3"}

    # read current item + its version
    body, _ = _get(f"{WEB_BASE}/users/{USER_ID}/items/{item_key}", headers)
    item = json.loads(body)
    version = item["version"]
    existing = [t["tag"] for t in item["data"].get("tags", [])]
    if tag in existing:
        return f"{item_key}: already has '{tag}'"

    # PATCH only the tags field, guarded by the item version
    patch = json.dumps({"tags": [{"tag": t} for t in existing + [tag]]}).encode()
    req = urllib.request.Request(
        f"{WEB_BASE}/users/{USER_ID}/items/{item_key}",
        data=patch,
        method="PATCH",
        headers={**headers, "If-Unmodified-Since-Version": str(version),
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as r:
        if r.status == 204:
            return f"{item_key}: added '{tag}' (now {existing + [tag]})"
        return f"{item_key}: unexpected status {r.status}"


def set_fields(item_key, changes):
    """Correct/fill fields on an item via the Web API.

    Read-modify-write of the full data object (needed when changing itemType),
    version-guarded. Only the keys in `changes` are altered; everything else is
    preserved. Never deletes fields.
    """
    if not API_KEY:
        raise SystemExit("No API key: set ZOTERO_API_KEY in .env")
    headers = {"Zotero-API-Key": API_KEY, "Zotero-API-Version": "3"}
    body, _ = _get(f"{WEB_BASE}/users/{USER_ID}/items/{item_key}", headers)
    item = json.loads(body)
    version = item["version"]
    data = dict(item["data"])
    data.update(changes)
    payload = json.dumps(data).encode()
    req = urllib.request.Request(
        f"{WEB_BASE}/users/{USER_ID}/items/{item_key}",
        data=payload,
        method="PATCH",
        headers={**headers, "If-Unmodified-Since-Version": str(version),
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as r:
        return f"{item_key}: updated {sorted(changes)} (status {r.status})"


def _library_version(headers):
    _, h = _get(f"{WEB_BASE}/users/{USER_ID}/items?limit=1", headers)
    for k, v in h.items():
        if k.lower() == "last-modified-version":
            return v
    return "0"


def create_items(item_datas):
    """Create new items via the Web API. `item_datas` is a list of data dicts
    (each needs at least itemType + fields). Returns {index: new_key}. Additive."""
    if not API_KEY:
        raise SystemExit("No API key: set ZOTERO_API_KEY in .env")
    headers = {"Zotero-API-Key": API_KEY, "Zotero-API-Version": "3"}
    version = _library_version(headers)
    payload = json.dumps(item_datas).encode()
    req = urllib.request.Request(
        f"{WEB_BASE}/users/{USER_ID}/items",
        data=payload,
        method="POST",
        headers={**headers, "Content-Type": "application/json",
                 "If-Unmodified-Since-Version": version},
    )
    with urllib.request.urlopen(req) as r:
        result = json.loads(r.read())
    created = {i: obj["key"] for i, obj in result.get("successful", {}).items()}
    if result.get("failed"):
        created["_failed"] = result["failed"]
    return created


def export_tag(tag, style="modern-language-association"):
    """All items with `tag`, each with its MLA in-text citation and full
    works-cited entry, via the Web API (authoritative — no local-sync lag)."""
    if not API_KEY:
        raise SystemExit("No API key: set ZOTERO_API_KEY in .env")
    headers = {"Zotero-API-Key": API_KEY, "Zotero-API-Version": "3"}
    qs = urllib.parse.urlencode({
        "tag": tag, "include": "citation,bib,data",
        "style": style, "limit": 100, "itemType": "-attachment",
    })
    body, _ = _get(f"{WEB_BASE}/users/{USER_ID}/items?{qs}", headers)
    items = json.loads(body)
    out = []
    for it in items:
        out.append({
            "key": it["key"],
            "title": it["data"].get("title", ""),
            "citation": _clean(it.get("citation", "")),
            "bib": _clean(it.get("bib", "")),
        })
    return out


def _clean(s):
    """Strip the HTML wrapper the API returns, leaving plain text."""
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


if __name__ == "__main__":
    import sys

    cmd, *rest = sys.argv[1:] or [""]
    if cmd == "search":
        for it in search(" ".join(rest)):
            print(summarize(it))
    elif cmd == "bib":
        tag = rest[0] if rest else "elc2026"
        for e in export_tag(tag):
            print(f"\n[{e['key']}] {e['title']}")
            print(f"  in-text: {e['citation']}")
            print(f"  works-cited: {e['bib']}")
    elif cmd == "tag" and len(rest) >= 2:
        *keys, tag = rest
        for k in keys:
            print(add_tag(k, tag))
    else:
        print("usage:\n  python zot.py search <query>\n"
              "  python zot.py tag <itemKey> [<itemKey> ...] <tag>")
