#!/usr/bin/env python3
"""Write the GitHub Sponsors list into README.md and site/index.html.

Each sponsor gets their avatar and name between the ``<!-- sponsors:start -->``
and ``<!-- sponsors:end -->`` markers. The README links to GitHub's own
avatars; the site keeps a copy in site/img/sponsors/ because it loads nothing
from another origin. Private sponsorships are never listed, and one-time
sponsors stay on the list after their month is over.

Needs a token in GH_TOKEN (the workflow's own token is enough: public
sponsorships are public data). Run from the repository root.
"""

import html
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

LOGIN = "Wyze3306"
SPONSOR_URL = f"https://github.com/sponsors/{LOGIN}"
ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
SITE = ROOT / "site" / "index.html"
AVATARS = ROOT / "site" / "img" / "sponsors"
MARKERS = re.compile(r"(<!-- sponsors:start -->\n)(?:.*?\n)?([ \t]*<!-- sponsors:end -->)", re.S)
README_COLUMNS = 6

QUERY = """
query($login: String!, $after: String) {
  user(login: $login) {
    sponsorshipsAsMaintainer(first: 100, after: $after, activeOnly: false,
                             includePrivate: false,
                             orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        privacyLevel
        sponsorEntity {
          ... on User { login name avatarUrl url }
          ... on Organization { login name avatarUrl url }
        }
      }
    }
  }
}
"""


def graphql(token, variables):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {token}", "User-Agent": "bol-sponsors"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.load(resp)
    if body.get("errors"):
        sys.exit(f"GitHub refused the query: {body['errors']}")
    return body["data"]["user"]["sponsorshipsAsMaintainer"]


def fetch_sponsors(token):
    sponsors, seen, after = [], set(), None
    while True:
        page = graphql(token, {"login": LOGIN, "after": after})
        for node in page["nodes"]:
            who = node.get("sponsorEntity")
            if node.get("privacyLevel") != "PUBLIC" or not who or who["login"] in seen:
                continue
            seen.add(who["login"])
            sponsors.append({
                "login": who["login"],
                "name": who.get("name") or who["login"],
                "avatar": who["avatarUrl"],
                "url": who["url"],
            })
        if not page["pageInfo"]["hasNextPage"]:
            return sponsors
        after = page["pageInfo"]["endCursor"]


def sized(avatar_url, px):
    return avatar_url + ("&" if "?" in avatar_url else "?") + f"s={px}"


def readme_block(sponsors):
    if not sponsors:
        return f"*No sponsors yet. [Be the first!]({SPONSOR_URL}) 💚*"
    rows = []
    for i in range(0, len(sponsors), README_COLUMNS):
        cells = []
        for s in sponsors[i:i + README_COLUMNS]:
            name = html.escape(s["name"])
            cells.append(
                f'<td align="center"><a href="{html.escape(s["url"])}">'
                f'<img src="{html.escape(sized(s["avatar"], 128))}" width="64" height="64" alt="{name}"><br>'
                f"<sub>{name}</sub></a></td>"
            )
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return "<table>\n" + "\n".join(rows) + "\n</table>"


def site_block(sponsors):
    pad = " " * 6
    if not sponsors:
        return f'{pad}<p class="sponsors-empty">No sponsors yet. Be the first!</p>'
    items = []
    for s in sponsors:
        name = html.escape(s["name"])
        items.append(
            f'{pad}  <li><a href="{html.escape(s["url"])}">'
            f'<img src="img/sponsors/{s["login"].lower()}.png" alt="" width="64" height="64" loading="lazy">'
            f"<span>{name}</span></a></li>"
        )
    return f'{pad}<ul class="sponsors">\n' + "\n".join(items) + f"\n{pad}</ul>"


def save_avatars(sponsors):
    AVATARS.mkdir(parents=True, exist_ok=True)
    wanted = {f"{s['login'].lower()}.png" for s in sponsors}
    for old in AVATARS.glob("*.png"):
        if old.name not in wanted:
            old.unlink()
    for s in sponsors:
        req = urllib.request.Request(sized(s["avatar"], 128), headers={"User-Agent": "bol-sponsors"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
        dest = AVATARS / f"{s['login'].lower()}.png"
        if not dest.exists() or dest.read_bytes() != data:
            dest.write_bytes(data)


def replace_block(path, block):
    text = path.read_text(encoding="utf-8")
    new, count = MARKERS.subn(lambda m: m.group(1) + block + "\n" + m.group(2), text)
    if count != 1:
        sys.exit(f"{path.name}: expected one sponsors:start/end pair, found {count}")
    if new != text:
        path.write_text(new, encoding="utf-8")
        print(f"updated {path.relative_to(ROOT)}")


def main():
    token = os.environ.get("GH_TOKEN")
    if not token:
        sys.exit("GH_TOKEN is not set")
    sponsors = fetch_sponsors(token)
    print(f"{len(sponsors)} public sponsor(s)")
    save_avatars(sponsors)
    replace_block(README, readme_block(sponsors))
    replace_block(SITE, site_block(sponsors))


if __name__ == "__main__":
    main()
