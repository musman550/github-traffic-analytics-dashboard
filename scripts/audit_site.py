"""Pre-publish audit: fails the workflow if the generated site is malformed or inconsistent.
Checks: strict HTML parse, duplicate ids, internal links, JSON-LD validity and required properties, unique titles and
descriptions, heading order, title/description length, sitemap targets, no private-repo markers in published data."""
import collections, html5lib, json, os, re, sys
from html.parser import HTMLParser

REQUIRED = {"Article": ["headline", "datePublished", "author"], "TechArticle": ["headline", "datePublished", "author"],
            "FAQPage": ["mainEntity"], "Dataset": ["name", "description"], "WebPage": ["url", "name"], "WebSite": ["url", "name"],
            "Organization": ["name"], "BreadcrumbList": ["itemListElement"], "ItemList": ["itemListElement"],
            "SoftwareSourceCode": ["codeRepository"], "WebApplication": ["name", "applicationCategory"]}


class P(HTMLParser):
    def __init__(s):
        super().__init__(); s.ids = []; s.links = []; s.noalt = 0; s.h1 = 0; s.levels = []
    def handle_starttag(s, t, a):
        a = dict(a)
        if "id" in a: s.ids.append(a["id"])
        if t == "a" and a.get("href"): s.links.append(a["href"])
        if t == "img" and "alt" not in a: s.noalt += 1
        if re.fullmatch(r"h[1-6]", t):
            s.levels.append(int(t[1]))
            if t == "h1": s.h1 += 1


def audit(root, base):
    errs = []

    def target(link):
        if not link.startswith(base): return True
        path = link[len(base):].split("#")[0].split("?")[0]
        t = os.path.join(root, path)
        if os.path.isdir(t) or path == "" or path.endswith("/"): t = os.path.join(t, "index.html")
        return os.path.exists(t)

    pages = [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs if f.endswith(".html")]
    titles, descs, n = collections.Counter(), collections.Counter(), 0
    for p in pages:
        rel = os.path.relpath(p, root)
        txt = open(p, encoding="utf-8").read()
        if txt.lstrip().startswith("google-site-verification:"):  # Search Console ownership file, not a page
            continue
        n += 1
        if len(txt.encode()) > 1_000_000:
            errs.append(f"{rel}: page is {len(txt.encode()) // 1024} KB (budget 1000 KB)")
        try:
            html5lib.HTMLParser(strict=True).parse(txt)
        except Exception as e:
            errs.append(f"{rel}: HTML parse error {str(e)[:100]}")
        q = P(); q.feed(txt)
        if q.h1 != 1: errs.append(f"{rel}: {q.h1} h1 tags")
        for i in {i for i in q.ids if q.ids.count(i) > 1}: errs.append(f"{rel}: duplicate id {i}")
        if q.noalt: errs.append(f"{rel}: {q.noalt} images without alt")
        for a, b in zip(q.levels, q.levels[1:]):
            if b > a + 1:
                errs.append(f"{rel}: heading level jumps from h{a} to h{b}")
                break
        for l in q.links:
            if not target(l): errs.append(f"{rel}: broken internal link {l}")
        for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', txt, re.S):
            try:
                d = json.loads(m.group(1))
            except Exception as e:
                errs.append(f"{rel}: invalid JSON-LD ({e})"); continue
            for node in (d["@graph"] if "@graph" in d else [d]):
                ty = node.get("@type"); ty = ty[0] if isinstance(ty, list) else ty
                miss = [k for k in REQUIRED.get(ty, []) if k not in node]
                if miss: errs.append(f"{rel}: JSON-LD {ty} is missing {miss}")
        t = re.search(r"<title>(.*?)</title>", txt); d = re.search(r'name="description" content="(.*?)"', txt)
        if not t or len(t.group(1)) > 80: errs.append(f"{rel}: title missing or over 80 chars")
        if rel != "404.html":
            if not d or not 50 <= len(d.group(1)) <= 165: errs.append(f"{rel}: description length {len(d.group(1)) if d else 0}")
            titles[t.group(1) if t else ""] += 1
            descs[d.group(1) if d else ""] += 1
    errs += [f"duplicate title: {k[:60]}" for k, c in titles.items() if c > 1]
    errs += [f"duplicate description: {k[:60]}" for k, c in descs.items() if c > 1]
    sm = open(os.path.join(root, "sitemap.xml")).read()
    for u in re.findall(r"<loc>(.*?)</loc>", sm):
        if not target(u): errs.append(f"sitemap: missing target {u}")
    for f in ("summary.json", "repos.json", "series.json", "sources.json"):
        raw = open(os.path.join(root, "data", f)).read()
        if re.search(r'private-[0-9a-f]{6}"', raw) or '"private":true' in raw.replace(" ", ""):
            errs.append(f"data/{f}: private-repo marker found")
    s = json.load(open(os.path.join(root, "data", "summary.json")))
    if not s["repos"] or s["totals"]["repos"] != len(s["repos"]): errs.append("summary: repo count mismatch")
    return n, errs


if __name__ == "__main__":
    root = sys.argv[1] if len(sys.argv) > 1 else "docs"
    n, errs = audit(root, json.load(open("config/config.json"))["site_url"])
    print(f"audited {n} pages, {len(errs)} problem(s)")
    for e in errs: print(" -", e)
    sys.exit(1 if errs else 0)
