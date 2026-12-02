# atrimukherjee.github.io

Minimalist academic site for Atri Mukherjee. A single Python script (`build.py`) renders Jinja2 templates and one
`style.css` into plain HTML in `dist/`. No JavaScript, trackers, cookies or CDN calls.

## Run locally

```sh
pip install -r requirements.txt
python build.py --no-fetch      # build from the data/ already in the repo
python -m http.server -d dist   # preview at http://localhost:8000
```

To refresh from Zotero and GitHub as well, set `ZOTERO_API_KEY` (read-only), `ZOTERO_LIBRARY_ID` and
`ZOTERO_LIBRARY_TYPE` (`user` or `group`), then run `python build.py`.

## Where things live

| Path | What |
|---|---|
| `content/` | Hand-written text: `bio.md`, `cv.yml`, `interests.yml`, `byomkesh.md`, `images.yml` |
| `config.yml` | Site details and the Zotero mapping (collection and tag names, counts, filters) |
| `data/` | Generated JSON (Zotero, GitHub). The committed copy is the "last good" fallback; do not edit by hand |
| `templates/`, `static/` | Page templates, CSS, images |

## Weekly build

`.github/workflows/deploy.yml` runs on Mondays 06:00 UTC, on manual dispatch and on every push to `main`. It installs
the requirements, runs `build.py` with the Zotero secrets, and deploys `dist/` with the official Pages actions. Nothing is
committed back, so the history only contains your own commits. If Zotero or GitHub cannot be reached, the build keeps the
`data/*.json` in the repository and still deploys.

## Setup

1. Create the repo `atrimukherjee.github.io` and push.
2. Add secrets `ZOTERO_API_KEY`, `ZOTERO_LIBRARY_ID`, `ZOTERO_LIBRARY_TYPE`.
3. Settings, Pages, Source: **GitHub Actions**.

## Licence

Code: MIT (`LICENSE`). Text and images keep their own rights and credits (`CREDITS.md`).
