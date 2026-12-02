#!/usr/bin/env python3
"""Build the static site into dist/.

Zotero data (needs ZOTERO_API_KEY, ZOTERO_LIBRARY_ID, optional ZOTERO_LIBRARY_TYPE) and GitHub
repository facts are refreshed into data/*.json. If a source is unreachable the last good JSON is kept.
"""
import datetime as dt
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

import markdown
import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DIST = ROOT / "dist"


def load_yaml(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_json(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(name, obj):
    DATA.mkdir(exist_ok=True)
    (DATA / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- Zotero

def norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def year_of(date):
    m = re.search(r"(1[5-9]\d\d|20\d\d)", date or "")
    return m.group(1) if m else ""


def fmt_creator(c):
    """Return (display 'Last, F. M.', is_me_candidate_last, first)."""
    if "name" in c and not c.get("lastName"):
        return c["name"], c["name"], ""
    last, first = c.get("lastName", ""), c.get("firstName", "")
    initials = " ".join(p[0] + "." for p in re.split(r"[\s-]+", first.strip()) if p)
    return (f"{last}, {initials}".strip(", "), last, first)


def is_me(last, first, cfg):
    me = cfg["my_name"]
    return last.lower() == me["last"].lower() and first.strip()[:1].upper() == me["first_initial"].upper()


def normalise(item, cfg):
    d = item["data"]
    authors = []
    for c in d.get("creators", []):
        if c.get("creatorType") not in (None, "author", "contributor", "editor"):
            continue
        text, last, first = fmt_creator(c)
        authors.append({"name": text, "me": is_me(last, first, cfg)})
    doi = (d.get("DOI") or "").strip()
    url = d.get("url") or ""
    out = {
        "key": item.get("key", d.get("key", "")),
        "type": d.get("itemType", ""),
        "title": (d.get("title") or "").strip(),
        "authors": authors,
        "year": year_of(d.get("date", "")),
        "venue": d.get("publicationTitle") or d.get("proceedingsTitle") or d.get("conferenceName")
                 or d.get("university") or d.get("publisher") or "",
        "doi": doi,
        "url": f"https://doi.org/{doi}" if doi else url,
        "added": d.get("dateAdded", ""),
        "tags": [t.get("tag", "") for t in d.get("tags", [])],
        "collections": d.get("collections", []),
    }
    if cfg.get("show_abstracts") and d.get("abstractNote"):
        out["abstract"] = d["abstractNote"]
    return out


def dedupe(items):
    best = {}
    for it in items:
        k = norm_title(it["title"])
        score = (bool(it["doi"]), len(it["authors"]), bool(it["venue"]))
        if k not in best or score > best[k][0]:
            best[k] = (score, it)
    kept = {id(v[1]) for v in best.values()}
    return [it for it in items if id(it) in kept]


def process_zotero(raw_items, collections, cfg, now=None):
    """Pure function: raw API items -> publications, reading, interests."""
    now = now or dt.datetime.now(dt.timezone.utc)
    name_to_key = {c["data"]["name"].lower(): c["key"] for c in collections}
    items = [normalise(i, cfg) for i in raw_items
             if i["data"].get("itemType") not in ("attachment", "note", "annotation")]
    pc = cfg["publications"]
    pub_col = name_to_key.get(pc["collection"].lower())

    def mine(it):
        if pub_col and pub_col in it["collections"]:
            return True
        if pc.get("tag") and pc["tag"] in it["tags"]:
            return True
        return bool(pc.get("match_author") and any(a["me"] for a in it["authors"]))

    own = dedupe([i for i in items if mine(i) and i["type"] in pc["types"]])
    own.sort(key=lambda i: (i["year"], i["added"]), reverse=True)
    publications = []
    for itype, heading in pc["types"].items():
        group = [i for i in own if i["type"] == itype]
        if group:
            publications.append({"heading": heading, "items": [
                {k: v for k, v in i.items() if k not in ("collections", "added", "tags")}
                | {"pdf": i["url"] if pc.get("open_access_tag") in i["tags"] and i["url"].endswith(".pdf") else ""}
                for i in group]})

    rc = cfg["reading"]
    own_titles = {norm_title(i["title"]) for i in own}
    public = [i for i in items if rc["private_tag"] not in i["tags"]]
    cur_col = name_to_key.get(rc["current_collection"].lower())
    current = [i for i in public if (cur_col and cur_col in i["collections"]) or rc["current_tag"] in i["tags"]]
    recent = [i for i in public if i["type"] not in rc["exclude_types"]
              and not (rc["exclude_own"] and norm_title(i["title"]) in own_titles)]
    recent = dedupe(recent)
    recent.sort(key=lambda i: i["added"], reverse=True)

    def slim(i):
        return {k: i[k] for k in ("title", "authors", "year", "venue", "url") if k in i}

    reading = {"current": [slim(i) for i in dedupe(current)],
               "recent": [slim(i) for i in recent[: rc["recent_count"]]]}

    ic = cfg["interests"]
    cutoff = now - dt.timedelta(days=30 * ic["months"])
    counts = {}
    for i in public:
        try:
            added = dt.datetime.fromisoformat(i["added"].replace("Z", "+00:00"))
        except ValueError:
            continue
        if added < cutoff:
            continue
        for t in set(i["tags"]):
            if t in ic["exclude_tags"] or any(p in t for p in ic["exclude_patterns"]):
                continue
            counts[t.lower()] = counts.get(t.lower(), 0) + 1
    ranked = sorted(((n, t) for t, n in counts.items() if n >= ic["min_count"]), key=lambda x: (-x[0], x[1]))
    interests = [t for _, t in ranked[: ic["count"]]]
    return publications, reading, interests


def refresh_zotero(cfg):
    key = os.environ.get("ZOTERO_API_KEY")
    lib = os.environ.get("ZOTERO_LIBRARY_ID")
    if not (key and lib):
        raise RuntimeError("ZOTERO_API_KEY / ZOTERO_LIBRARY_ID not set")
    from pyzotero import zotero  # imported here so the build still works without it
    z = zotero.Zotero(lib, os.environ.get("ZOTERO_LIBRARY_TYPE", "user"), key)
    raw = z.everything(z.top())
    collections = z.everything(z.collections())
    pubs, reading, interests = process_zotero(raw, collections, cfg)
    save_json("publications.json", {"groups": pubs})
    save_json("reading.json", reading)
    save_json("interests.json", {"tags": interests})


# ---------------------------------------------------------------- GitHub

def http_json(url):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "academic-site-build"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def refresh_github(cfg):
    repo = cfg["byomkesh_repo"]
    base = f"https://api.github.com/repos/{repo}"
    info = http_json(base)
    commits = http_json(f"{base}/commits?per_page=1")
    try:
        rel = http_json(f"{base}/releases/latest")
        release = {"tag": rel.get("tag_name"), "date": (rel.get("published_at") or "")[:10]}
    except urllib.error.HTTPError:
        release = None
    version = ""
    try:
        with urllib.request.urlopen(f"https://raw.githubusercontent.com/{repo}/{info['default_branch']}/DESCRIPTION", timeout=20) as r:
            m = re.search(r"^Version:\s*(\S+)", r.read().decode("utf-8"), re.M)
            version = m.group(1) if m else ""
    except (urllib.error.URLError, OSError):
        pass
    save_json("byomkesh.json", {
        "repo_url": info["html_url"],
        "license": (info.get("license") or {}).get("spdx_id", ""),
        "version": version,
        "release": release,
        "latest_commit_date": commits[0]["commit"]["committer"]["date"][:10],
    })


def safe(label, fn, *args):
    try:
        fn(*args)
        print(f"[ok]   {label} refreshed")
    except Exception as exc:  # network, auth, missing package, API change: keep last good data
        print(f"[warn] {label} not refreshed ({exc.__class__.__name__}: {exc}); keeping last good data/*.json")


# ---------------------------------------------------------------- render

def build_date():
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    d = dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc) if epoch else dt.datetime.now(dt.timezone.utc)
    return d.date().isoformat()


def render():
    cfg = load_yaml(ROOT / "config.yml")
    site = cfg["site"]
    interests = load_yaml(ROOT / "content/interests.yml")
    cv = load_yaml(ROOT / "content/cv.yml")
    images = load_yaml(ROOT / "content/images.yml")
    md = markdown.Markdown(extensions=["fenced_code"])
    bio = md.convert((ROOT / "content/bio.md").read_text(encoding="utf-8"))
    byo_text = (ROOT / "content/byomkesh.md").read_text(encoding="utf-8")
    byo_sections = []
    for chunk in re.split(r"(?m)^## ", byo_text):
        if chunk.strip():
            head, _, body = chunk.partition("\n")
            byo_sections.append((head.strip(), markdown.markdown(body, extensions=["fenced_code"])))

    pubs = load_json("publications.json", {"groups": []})["groups"]
    # merge hand-written extras unless Zotero already has the title
    have = {norm_title(i["title"]) for g in pubs for i in g["items"]}
    for extra in interests.get("extra_publications", []):
        if norm_title(extra["title"]) in have:
            continue
        heading = cfg["zotero"]["publications"]["types"].get(
            {"thesis": "thesis", "journal": "journalArticle"}.get(extra["type"], extra["type"]), "Other")
        item = {"title": extra["title"], "authors": [{"name": a.strip(), "me": "Mukherjee" in a} for a in [extra["authors"]]],
                "year": extra["year"], "venue": extra["venue"], "doi": "", "url": "", "pdf": "", "type": extra["type"]}
        for g in pubs:
            if g["heading"] == heading:
                g["items"].append(item)
                break
        else:
            pubs.append({"heading": heading, "items": [item]})
    order = list(cfg["zotero"]["publications"]["types"].values())
    pubs.sort(key=lambda g: order.index(g["heading"]) if g["heading"] in order else 99)

    reading = load_json("reading.json", {"current": [], "recent": []})
    tags = load_json("interests.json", {"tags": []})["tags"]
    byo = load_json("byomkesh.json", {})
    latest_pub = next((i for g in pubs for i in g["items"]), None)
    updated = build_date()

    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]),
                      trim_blocks=True, lstrip_blocks=True)
    ctx = dict(site=site, nav=[("Research", "research/"), ("Reading", "reading/"), ("Byomkesh", "byomkesh/"), ("Info", "info/")],
               updated=updated, images=images, bio=bio, interests=interests, cv=cv, pubs=pubs, reading=reading,
               tags=tags, byo=byo, byo_sections=byo_sections, latest_pub=latest_pub, base_url=site["url"].rstrip("/"))
    pages = {
        "index.html": ("home.html", dict(path="", pageno=1, label=site["name"], title=site["name"], description=site["description"])),
        "research/index.html": ("research.html", dict(path="research/", pageno=2, label="Research", title="Research", description="Research interests, INEQNEWS project, publications and presentations.")),
        "reading/index.html": ("reading.html", dict(path="reading/", pageno=3, label="Reading", title="Reading", description="What I am reading, from my Zotero library.")),
        "byomkesh/index.html": ("byomkesh.html", dict(path="byomkesh/", pageno=4, label="byomkesh", title="Byomkesh", description="byomkesh, an R package that collects news article text for research.")),
        "info/index.html": ("info.html", dict(path="info/", pageno=5, label="Info", title="Info", description="Education, experience, awards, teaching, service, skills and contact.")),
    }
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir()
    for out, (tpl, extra) in pages.items():
        depth = out.count("/")
        html = env.get_template(tpl).render(root="../" * depth or "./", **ctx, **extra)
        (DIST / out).parent.mkdir(parents=True, exist_ok=True)
        (DIST / out).write_text(html, encoding="utf-8")
    shutil.copytree(ROOT / "static", DIST, dirs_exist_ok=True)
    urls = "".join(f"  <url><loc>{ctx['base_url']}/{p['path']}</loc><lastmod>{updated}</lastmod></url>\n" for _, p in pages.values())
    (DIST / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n", encoding="utf-8")
    (DIST / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {ctx['base_url']}/sitemap.xml\n", encoding="utf-8")
    (DIST / ".nojekyll").write_text("", encoding="utf-8")
    print(f"[ok]   built {len(pages)} pages into {DIST.relative_to(ROOT)}/ (last updated {updated})")


def main():
    cfg = load_yaml(ROOT / "config.yml")
    if "--no-fetch" not in sys.argv:
        safe("Zotero", refresh_zotero, cfg["zotero"])
        safe("GitHub", refresh_github, cfg["github"])
    render()


if __name__ == "__main__":
    main()
