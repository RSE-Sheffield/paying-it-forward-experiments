"""Build a candidate pool of articles for each (domain, year) cell, to draw PDFs from.

For each of the 4 OpenAlex domains x each year 2017-2026, pick --per-group open and
--per-group closed articles, all from different journals within the cell, spread across
the domain's fields (and, for closed, across the five publishers). Every candidate gets a
rank within its cell (open and closed alternate), so papers can be tried in order until
enough PDFs are obtained.

Frame: type article, primary location in a CWTS core source (is_core), English, has a DOI,
retracted/withdrawn works excluded (API default).
  open   = is_oa:true, any publisher
  closed = is_oa:false and published by Elsevier, Springer Nature, Wiley,
           Taylor & Francis (Informa) or IEEE (publisher lineage, so imprints count)

Each (cell, group) draws a seeded random sample of --sample works from the API, then picks
from it in sample order, preferring the least-used field (and publisher) not yet in the cell.

Writes candidates.csv and pull.json (the parameters) to out_dir, by default this dataset's source/.

Usage:
  python3 factors/datasets/trial3-100papers/scripts/build_candidates.py [out_dir] [--per-group 10] [--sample 200] [--seed 20261203]
Set OPENALEX_API_KEY to use your own API budget (optional).
"""
import argparse
import csv
import json
import os
import pathlib
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date

DATASET = pathlib.Path(__file__).resolve().parents[1]
API = "https://api.openalex.org/works"
YEARS = range(2017, 2027)
DOMAINS = {"1": "Life Sciences", "2": "Social Sciences", "3": "Physical Sciences", "4": "Health Sciences"}
CLOSED_PUBLISHERS = {
    "P4310320990": "Elsevier",
    "P4310319965": "Springer Nature",
    "P4310320595": "Wiley",
    "P4310320449": "Taylor & Francis (Informa)",
    "P4310319808": "IEEE",
}
# No has_abstract filter: Elsevier withholds abstracts from OpenAlex, so requiring one
# drops almost every Elsevier article (18 of 342k closed Elsevier articles from 2020 have one).
BASE_FILTER = "type:article,primary_location.source.is_core:true,language:en,has_doi:true"
GROUP_FILTER = {
    "open": "is_oa:true",
    "closed": "is_oa:false,primary_location.source.publisher_lineage:" + "|".join(CLOSED_PUBLISHERS),
}
SELECT = ("id,doi,title,publication_year,publication_date,primary_location,primary_topic,"
          "open_access,best_oa_location,has_content,cited_by_count,referenced_works_count,biblio")
COLUMNS = [
    "domain", "year", "rank_in_cell", "access_group", "rank_in_group",
    "openalex_id", "doi", "title", "publication_date",
    "journal", "journal_id", "issn_l", "publisher", "closed_publisher_group",
    "field", "subfield", "oa_status", "is_oa", "license",
    "openalex_pdf", "openalex_content_url", "oa_pdf_url", "oa_url", "landing_page_url",
    "cited_by_count", "referenced_works_count", "page_span", "sample_position",
]


def fetch_sample(filt, n, seed, key):
    params = {"filter": filt, "sample": n, "seed": seed, "per_page": min(n, 200), "select": SELECT}
    if key:
        params["api_key"] = key
    out, page = [], 1
    while len(out) < n:
        params["page"] = page
        url = API + "?" + urllib.parse.urlencode(params)
        for attempt in range(5):
            try:
                with urllib.request.urlopen(url, timeout=60) as r:
                    d = json.load(r)
                break
            except Exception as e:  # rate limit or network: back off and retry
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)
        results = d.get("results", [])
        if not results:
            break
        out.extend(results)
        page += 1
    return out[:n]


def page_span(biblio) -> int | str:
    """Number of pages from OpenAlex's biblio first_page/last_page, or "" if they are missing
    or not plain page numbers (e.g. article numbers like e0123)."""
    b = biblio or {}
    try:
        first, last = int(b.get("first_page")), int(b.get("last_page"))
    except (TypeError, ValueError):
        return ""
    return last - first + 1 if last >= first else ""


def short(oa_id):
    return (oa_id or "").rsplit("/", 1)[-1]


def to_row(w, domain, year, group, pos):
    loc = w.get("primary_location") or {}
    src = loc.get("source") or {}
    topic = w.get("primary_topic") or {}
    oa = w.get("open_access") or {}
    best = w.get("best_oa_location") or {}
    lineage = {short(p) for p in src.get("host_organization_lineage") or []}
    closed_pub = next((name for pid, name in CLOSED_PUBLISHERS.items() if pid in lineage), "")
    has_pdf = bool((w.get("has_content") or {}).get("pdf"))
    wid = short(w["id"])
    return {
        "domain": domain, "year": year, "access_group": group,
        "openalex_id": wid, "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
        "title": " ".join((w.get("title") or "").split()),
        "publication_date": w.get("publication_date"),
        "journal": src.get("display_name"), "journal_id": short(src.get("id")),
        "issn_l": src.get("issn_l"), "publisher": src.get("host_organization_name"),
        "closed_publisher_group": closed_pub,
        "field": (topic.get("field") or {}).get("display_name"),
        "subfield": (topic.get("subfield") or {}).get("display_name"),
        "oa_status": oa.get("oa_status"), "is_oa": oa.get("is_oa"),
        "license": best.get("license") or loc.get("license"),
        "openalex_pdf": has_pdf,
        "openalex_content_url": f"https://content.openalex.org/works/{wid}.pdf" if has_pdf else "",
        "oa_pdf_url": best.get("pdf_url") or "", "oa_url": oa.get("oa_url") or "",
        "landing_page_url": loc.get("landing_page_url") or "",
        "cited_by_count": w.get("cited_by_count"),
        "referenced_works_count": w.get("referenced_works_count"), "page_span": page_span(w.get("biblio")),
        "sample_position": pos,
    }


def pick(pool, k, used_journals, field_counts, pub_counts=None):
    """Pick k rows in sample order, preferring the least-used publisher (if pub_counts is
    given), then the least-used field, from journals not yet used in the cell."""
    by_publisher = pub_counts is not None
    pub_counts = pub_counts if by_publisher else Counter()
    chosen = []
    remaining = [r for r in pool if r["journal_id"] and r["journal_id"] not in used_journals]
    while len(chosen) < k and remaining:
        best = min(remaining, key=lambda r: (
            pub_counts[r["closed_publisher_group"]] if by_publisher else 0,
            field_counts[r["field"]], r["sample_position"]))
        chosen.append(best)
        used_journals.add(best["journal_id"])
        field_counts[best["field"]] += 1
        pub_counts[best["closed_publisher_group"]] += 1
        remaining = [r for r in remaining if r["journal_id"] not in used_journals]
    return chosen


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out_dir", type=pathlib.Path, nargs="?", default=DATASET / "source")
    ap.add_argument("--per-group", type=int, default=10)
    ap.add_argument("--sample", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20261203)
    a = ap.parse_args()
    key = os.environ.get("OPENALEX_API_KEY")
    a.out_dir.mkdir(parents=True, exist_ok=True)

    rows, shortfalls = [], []
    for did, dname in DOMAINS.items():
        for year in YEARS:
            pools = {}
            for group, gfilt in GROUP_FILTER.items():
                filt = f"{BASE_FILTER},publication_year:{year},primary_topic.domain.id:{did},{gfilt}"
                works = fetch_sample(filt, a.sample, a.seed, key)
                pools[group] = [to_row(w, dname, year, group, i) for i, w in enumerate(works)]
            used_journals, field_counts, pub_counts = set(), Counter(), Counter()
            picked = {"open": [], "closed": []}
            for _ in range(a.per_group):  # alternate so neither group takes the best journals
                for group in ("open", "closed"):
                    got = pick([r for r in pools[group] if r not in picked[group]], 1,
                               used_journals, field_counts,
                               pub_counts if group == "closed" else None)
                    picked[group].extend(got)
            for group in ("open", "closed"):
                for i, r in enumerate(picked[group], 1):
                    r["rank_in_group"] = i
                if len(picked[group]) < a.per_group:
                    shortfalls.append(f"{dname} {year} {group}: {len(picked[group])}")
            ordered = [r for pair in zip(picked["open"], picked["closed"]) for r in pair]
            ordered += picked["open"][len(picked["closed"]):] + picked["closed"][len(picked["open"]):]
            for i, r in enumerate(ordered, 1):
                r["rank_in_cell"] = i
            rows.extend(ordered)
            print(f"{dname:17s} {year}: {len(picked['open'])} open, {len(picked['closed'])} closed")

    with open(a.out_dir / "candidates.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    (a.out_dir / "pull.json").write_text(json.dumps({
        "built": date.today().isoformat(),
        "command": f"python3 factors/datasets/trial3-100papers/scripts/build_candidates.py {a.out_dir} --per-group {a.per_group} "
                   f"--sample {a.sample} --seed {a.seed}",
        "base_filter": BASE_FILTER, "group_filters": GROUP_FILTER,
        "closed_publishers": CLOSED_PUBLISHERS, "domains": DOMAINS, "years": list(YEARS),
        "rows": len(rows), "shortfalls": shortfalls,
    }, indent=1) + "\n")
    print(f"{len(rows)} rows -> {a.out_dir / 'candidates.csv'}")
    if shortfalls:
        print("Shortfalls:", *shortfalls, sep="\n  ")


if __name__ == "__main__":
    main()
