"""Add columns that build_candidates.py now writes to an existing candidates.csv, without
changing which candidates it holds or their ranks.

The pool committed on 2026-12-03 was built before build_candidates.py recorded
referenced_works_count and page_span, which collect_pdfs.py uses to skip likely
non-research items (news, editorials, conference abstracts). This fetches just those fields
from OpenAlex by work ID and fills them in. Every other column is left as it was, so the pool
stays the record of the original draw. The date is recorded in pull.json under "enriched".

Usage (from the repo root; standard library only):
  python3 factors/datasets/trial3-100papers/scripts/enrich_candidates.py [source_dir]
Set OPENALEX_API_KEY to use your own API budget (optional). About 16 list calls for 800 rows.
"""
import argparse
import csv
import json
import os
import pathlib
import time
import urllib.parse
import urllib.request
from datetime import date

from build_candidates import API, COLUMNS, DATASET, page_span, short

NEW_COLUMNS = ["referenced_works_count", "page_span"]
BATCH = 50  # IDs per OpenAlex list call


def fetch(ids: list[str], key: str | None) -> dict[str, dict]:
    params = {"filter": "openalex:" + "|".join(ids), "per_page": BATCH,
              "select": "id,referenced_works_count,biblio"}
    if key:
        params["api_key"] = key
    url = API + "?" + urllib.parse.urlencode(params)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return {short(w["id"]): w for w in json.load(r)["results"]}
        except Exception:  # rate limit or network: back off and retry
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)
    return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source_dir", type=pathlib.Path, nargs="?", default=DATASET / "source")
    a = ap.parse_args()
    path = a.source_dir / "candidates.csv"
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    key = os.environ.get("OPENALEX_API_KEY")

    ids = [r["openalex_id"] for r in rows]
    works: dict[str, dict] = {}
    for i in range(0, len(ids), BATCH):
        works.update(fetch(ids[i:i + BATCH], key))
        time.sleep(0.2)
    missing = [i for i in ids if i not in works]
    if missing:
        raise SystemExit(f"OpenAlex returned no record for {len(missing)} candidate(s), e.g. {missing[:5]}; "
                         "nothing written.")

    for r in rows:
        w = works[r["openalex_id"]]
        r["referenced_works_count"] = w.get("referenced_works_count")
        r["page_span"] = page_span(w.get("biblio"))
    columns = COLUMNS + [c for c in rows[0] if c not in COLUMNS]  # keep any extra columns at the end
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)

    pull = a.source_dir / "pull.json"
    if pull.exists():
        meta = json.loads(pull.read_text())
        meta["enriched"] = {"date": date.today().isoformat(), "columns": NEW_COLUMNS,
                            "command": "python3 factors/datasets/trial3-100papers/scripts/enrich_candidates.py"}
        pull.write_text(json.dumps(meta, indent=1) + "\n")

    zero = sum(1 for r in rows if r["referenced_works_count"] == 0)
    known = sum(1 for r in rows if r["page_span"] != "")
    print(f"{len(rows)} rows -> {path}: {zero} with no references; page span known for {known}")


if __name__ == "__main__":
    main()
