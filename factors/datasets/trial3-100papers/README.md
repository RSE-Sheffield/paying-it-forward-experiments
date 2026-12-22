# Trial 3: 100 papers across domains, years and access

The aim is 100 peer-reviewed articles from 2017–2026, spread evenly over the 4 OpenAlex
domains and 10 years, and mixing open-access and closed (subscription) papers.

A second, separate set of 100 papers from the same candidate pool is in
[`trial3-batch2-100papers`](../trial3-batch2-100papers/README.md). It excludes this batch's papers
and uses the opposite checkerboard, so the two batches together have 5 papers in every cell.
A third set, [`trial3-batch3-100papers`](../trial3-batch3-100papers/README.md), excludes both and
is almost all open papers, because the pool's downloadable closed candidates have run out.

## Design

- **Frame:** OpenAlex works with all of these:
  - `type:article`
  - primary location in a CWTS core source (`primary_location.source.is_core:true`), the proxy for peer review
  - English
  - a DOI
- **Cells:** 4 domains × 10 years make 40 cells. Each cell takes 2 or 3 papers, in a checkerboard pattern, so that each domain gets 25 papers and each year gets 10.
- **Open vs closed:** a 3-paper cell takes 2 open and 1 closed paper; a 2-paper cell takes 1 open and 1 closed. Overall that is 60 open and 40 closed, close to the 62% open-access share in this frame.
  - **Open** is `is_oa:true`, from any publisher.
  - **Closed** is `is_oa:false` at Elsevier, Springer Nature, Wiley, Taylor & Francis (Informa) or IEEE. Imprints count, because the filter uses publisher lineage.
- **Diversity:** within a cell, no two candidates share a journal. Candidates are spread across the domain's fields, and closed candidates are also spread across the five publishers.

## Files

| Path | What it is |
|---|---|
| `scripts/build_candidates.py` | Draws the candidate pool from the OpenAlex API |
| `scripts/enrich_candidates.py` | Adds `referenced_works_count` and `page_span` to an existing pool, without changing its rows |
| `source/candidates.csv` | The pool: 20 ranked candidates per cell (10 open, 10 closed), 800 rows |
| `source/pull.json` | The filters, seed and command that built the pool, and when it was enriched |
| `config.yaml` | Which routes and publishers to try, journals to exclude, backfill, non-research filters |
| `scripts/collect_pdfs.py` | Picks papers from the pool and downloads their PDFs |
| `papers.csv` | The selected papers (written by `collect_pdfs.py`) |
| `source/attempts.csv` | Every download attempt, added to on each run |
| `content/pdfs/<openalex_id>.pdf` | The PDFs; gitignored, because they are not redistributable |

## Reproducing it

Run all commands from the repo root.

### 1. Candidate pool

This step needs only the Python standard library. Setting `OPENALEX_API_KEY` is optional; it uses your own OpenAlex budget.

```
python3 factors/datasets/trial3-100papers/scripts/build_candidates.py
```

For each cell and access group, the script draws a seeded random sample of 200 works with `sample=200&seed=20261203`. It then picks 10 from that sample in order, preferring a field (and, for closed papers, a publisher) not yet used in the cell, and skipping any journal already in the cell.

`rank_in_cell` alternates open and closed. `rank_in_group` orders candidates within each group.

OpenAlex data changes over time, so a rebuild may not match the committed `source/candidates.csv` exactly. Treat the committed file as the record. The 2026-12-03 build had no shortfalls.

There is no `has_abstract` filter. Elsevier withholds abstracts from OpenAlex, so requiring one would drop almost every Elsevier article.

**Enrichment.** The committed pool was built before `build_candidates.py` recorded `referenced_works_count` and `page_span`, which the non-research filter needs. Those two columns were added on 2026-12-11 with:

```
python3 factors/datasets/trial3-100papers/scripts/enrich_candidates.py
```

This fetches only those two fields by work ID; every other column, and the rows and ranks, stay as drawn. `pull.json` records the date under `enriched`. A fresh build writes both columns itself.

### 2. Settings: `config.yaml`

| Setting | What it does |
|---|---|
| `routes` | Where to look for each PDF, in order: `openalex`, `publisher`, `oa_url` |
| `publishers.<name>.closed` | Whether to use that publisher's closed papers, fetched through its API. When it is `false`, the publisher's closed candidates are skipped and the cell moves to its next closed candidate. |
| `publishers.<name>.open` | Whether to also try that publisher's API for its open-access papers, when the routes before `publisher` (e.g. OpenAlex) have no PDF. When it is `false`, its open papers are still used, but only through the other routes. |
| `publishers.<name>.keys` | The `.secrets` entries that publisher's API needs |
| `exclude_journals` | Journals never to use, open or closed: OpenAlex source IDs (`S…`) or ISSN-L |
| `backfill` | When `true` (the default), a cell that cannot get its closed paper fills the slot with its next open candidate, and vice versa, so every cell still gets its 2 or 3 papers |
| `non_research.skip_unreferenced` | Before download, skip candidates that OpenAlex lists with no references and at most `max_pages` pages (or no page range): mostly news, editorials and conference abstracts |
| `non_research.max_pages` | The page limit for that rule (3). Longer papers with no references are kept, because their references are usually just missing from OpenAlex |
| `exclude_papers` | `papers.csv` files (relative to the config file) whose papers are never picked; batch 2 lists this batch's |
| `checkerboard` | `standard` (the default, this batch) or `flipped` (batch 2): which cells take 3 papers and which take 2 |
| `non_research.first_page_label` | After download, look for an article-type label such as "EDITORIAL" or "NEWS & REPORTS" at the top of the PDF's first page. `reject` skips the candidate, `flag` keeps it and records the label in `papers.csv`, `off` does no check |

The current config follows the key tests of 2026-12-11 (see [Publisher APIs](#publisher-apis)):
- **Wiley:** on for both closed and open papers.
- **Elsevier:** on for open papers only. Its API returns gold and hybrid open-access PDFs, but refuses closed papers.
- **Springer Nature, Taylor & Francis and IEEE:** off.

Turning a publisher's `closed` setting off changes which closed papers are sampled. Its `open` setting changes which open papers can be downloaded. Either way, record the config used alongside the PDFs. `config.yaml` holds no secrets and is committed.

### 3. PDFs

```

   # plan and cost only
uv run python factors/datasets/trial3-100papers/scripts/collect_pdfs.py
```

[How PDF collection works](#how-pdf-collection-works) below sets out the logic step by step.

Use `--config <file>` to try a different config without editing this one.

**Progress output.** The script prints:
- one line as each cell starts and one when it finishes, with the running total, OpenAlex spend and elapsed time;
- one line per candidate it tries (✓ or ✗), with the reason each ✗ failed;
- a summary at the end.

Waits for rate limits are announced, so a pause does not look like a hang. You can change how much it prints:
- `-v` also shows why each route had no PDF.
- `-q` shows only warnings, such as short cells, and the summary.
- `--log-file run.log` also writes the full `-v` log to a file.

Every download request is appended to `source/attempts.csv` as it happens. After Ctrl-C, a rerun picks up where it stopped.

**OpenAlex budget:** a free OpenAlex API key comes with $1 of usage a day. At $0.01 per PDF, that is 100 PDFs a day. Without a key, every user on the same IP address shares $0.10 a day, about 10 PDFs.
- The 60 open PDFs cost $0.60. With backfill on, the 40 closed slots are also filled from OpenAlex until the publisher APIs work: that is 100 PDFs, or $1.00, the whole daily budget. If anything else uses the key that day, the run stops early and finishes the next day.
- Building the candidate pool costs almost nothing: about 80 API list calls at $0.0001 each.

If OpenAlex refuses a download because the budget has run out, the script stops and keeps everything downloaded so far. Run it again the next day and it continues from where it stopped.

To add a PDF you downloaded by hand, for example through University of Sheffield access, save it as `content/pdfs/<openalex_id>.pdf` and rerun. It counts like any other.

API keys are read from `.secrets` in the repo root, one `KEY=VALUE` per line.

## How PDF collection works

`scripts/collect_pdfs.py` works through the 40 cells one at a time. In each cell it walks down the ranked candidates, tries to get a PDF for each, and stops once the cell's quota is met.

```text
Load config.yaml + source/candidates.csv
Drop candidates the config rules out (excluded journals, closed papers from publishers that are off)
│
└─ For each cell (Life Sciences 2017 … Health Sciences 2026), quota 3 (2 open + 1 closed) or 2 (1 + 1)
   │
   ├─ For each group (open, then closed), candidates in rank_in_group order:
   │   │
   │   ├─ Pass 1: PDF already in content/pdfs/?  ── yes ──> take it (no request)
   │   │
   │   └─ Pass 2: for each remaining candidate, until the quota is met:
   │        └─ For each route in config order (openalex → publisher → oa_url):
   │             ├─ route not available (no PDF in OpenAlex, publisher off, no key, …) ──> next route
   │             ├─ request ──> valid PDF?  ── yes ──> save to content/pdfs/, take it, next candidate
   │             │                          └─ no (HTML page, HTTP error) ──> next route
   │             └─ OpenAlex budget used up ──> STOP the run (everything downloaded so far is kept)
   │           all routes failed ──> next candidate
   │
   ├─ Group still short?  backfill on  ──> fill from the other group, same two passes
   │                      backfill off ──> leave the cell short
   │
   └─ Log the cell: n/quota, running total, OpenAlex spend

All cells done ──> write papers.csv (route, sha256, title_match)
```

### 1. Setup

- **Config:** `config.yaml` is read and checked. A misspelt publisher, an unknown route or a non-true/false value stops the script before anything is downloaded.
- **Cells:** `source/candidates.csv` is grouped into the 40 domain × year cells.
- **Quotas:** each cell gets one of two quotas:
  - 3 papers (2 open + 1 closed) when the domain's position plus the year is even;
  - otherwise 2 papers (1 open + 1 closed).

  The domain positions are Life 0, Social 1, Physical 2 and Health 3. This makes the checkerboard: 25 papers per domain, 10 per year, 60 open and 40 closed.
- **Filtering:** three kinds of candidate are dropped:
  - any candidate from a journal in `exclude_journals`;
  - a closed candidate whose publisher has `closed: false` (its open papers stay);
  - with `non_research.skip_unreferenced`, a candidate with `referenced_works_count` 0 and a `page_span` of at most `max_pages`, or none. With `-v`, each one is listed.

  On the 2026-12-11 pool this drops 26 of the 800 candidates as likely non-research. Examples are news items, a *Lancet* profile, columns, a botanical naming proposal and conference abstracts. 8 longer papers with no references (4–27 pages) are kept.
- **History:** `source/attempts.csv` is read to find which route each existing PDF came from. Keys are loaded from `.secrets`, except in a dry run.

### 2. Filling a cell

The open group is filled first, then the closed group. Each group makes two passes over its candidates in `rank_in_group` order:

1. **Already downloaded.** Any candidate with a valid PDF in `content/pdfs/` is taken, best rank first, until the quota is met. Nothing is requested. Its route comes from `attempts.csv`; a PDF with no download record there is labelled `manual`. With `first_page_label: reject`, a PDF on disk whose first page carries a non-research label is not taken, and its candidate is not downloaded again.
2. **Download.** If the quota is still not met, the script walks the remaining candidates in rank order and tries to download each one (step 3). It takes each success and stops at the quota.

If a group is still short:
- **With `backfill: true` (the default):** the shortfall is made up from the other group's remaining candidates, best rank first, in the same two passes, and marked in `filled_for`. In practice this means that when none of a cell's closed candidates can be downloaded, the cell takes its next open candidate instead. The summary at the end says how many slots were backfilled.
- **With `backfill: false`:** the cell is left short and listed in the end-of-run summary.

Closed candidates are always tried before any backfill. So once a publisher API works, a rerun gives each closed slot back to a closed paper. The open PDF that had filled the slot stays in `content/pdfs/` but is no longer selected.

### 3. Getting one candidate's PDF

Each route in `routes` is tried in order. The first valid PDF wins, and the rest are not tried.

| Route | Skipped without a request when… | Otherwise |
|---|---|---|
| `openalex` | OpenAlex has no PDF (`openalex_pdf` is false) | Downloads `content.openalex.org/works/<id>.pdf` with `OPENALEX_API_KEY`, at $0.01 each |
| `publisher` | the paper is not from one of the five publishers, its publisher is off for the paper's group (`closed: false` or `open: false`), or a key in `keys` is missing from `.secrets` | Calls the publisher's function in `PUBLISHER_FETCHERS`; a publisher with none fails as "not written yet" |
| `oa_url` | there is no `oa_pdf_url` | Downloads the free OA link |

What happens to each response:
- **Valid:** the download goes to a temporary file. It counts only if it is at least 1 kB, starts with `%PDF-` and ends with `%%EOF`. A valid file is moved to `content/pdfs/<openalex_id>.pdf`.
- **Non-research label** (with `first_page_label: reject`): if the first page of a valid PDF has a label such as "EDITORIAL", "NEWS & REPORTS", "Opinion", "Comment" or "Cover Profile" within its first 10 lines, the candidate is rejected and the cell moves on.
  - **Matching:** the label must be a whole line, so body text and "Correspondence:" lines do not count.
  - **Not treated as labels:** "Letter" (*Nature*'s research Letters), "Review", "Case report" and "Abstract".
  - **Record:** the PDF stays on disk, so it is not paid for again, and the label goes in the `attempts.csv` note.
- **Not a PDF**, such as an HTML login page, or an HTTP error: the response is discarded and the next route is tried.
- **All routes fail:** the candidate fails, and the cell moves on to its next-ranked candidate.
- **Requests:** each request made is appended to `source/attempts.csv` straight away. Requests are spaced by `--delay` (1 s).
- **Rate limits:** on HTTP 429 the script waits 5 s, then 15 s, then 45 s before giving up.
- **Budget:** if OpenAlex refuses with HTTP 402, or still returns 429 after those retries, the daily budget is taken to be used up. The run stops, keeping everything downloaded so far.

### 4. Finishing

When every cell is done, `papers.csv` is written: one row per selected paper, in cell order and `rank_in_cell` within a cell. Each row has the candidate's metadata plus:
- `route`, and `filled_for` for backfilled papers;
- `pdf_path`, `bytes` and `sha256`;
- `title_match`, the share of title words found in the PDF's first two pages. PDFs below 0.6 are listed for checking by hand;
- `first_page_label`, any non-research label on the first page (empty unless `first_page_label` is `flag`, since `reject` never selects such papers). Labelled papers are listed at the end.

If the run was interrupted (Ctrl-C) or stopped by the budget, `papers.csv` is left as it was. The next run rebuilds it from the PDFs on disk.

### What this means for the sample

- **Availability shapes the sample.** Ranks are random, but a candidate is used only if its PDF can be got. A cell's paper is therefore the best-ranked candidate that is available, not simply the best-ranked one. Open papers without an OpenAlex PDF are passed over, and so are closed papers until the publisher APIs exist.
- **Earlier picks are kept.** Because PDFs on disk count first, a rerun keeps what it already has, even if a better-ranked candidate has since become available. To redraw a cell, delete its PDFs and rerun.
- **The config changes the sample.** Turning a publisher or route on or off changes which candidates can be picked, so keep the config used with each set of PDFs.
- **Non-research items are filtered, not perfectly.**
  - **What is missed:** an editorial with references and no label, a short news item with references, or a conference abstract without a label.
  - **What is wrongly dropped:** a real but short paper whose references OpenAlex is missing.
  - **Reviews, protocols and case reports are kept.** Decide separately whether they belong in the sample.

## Publisher APIs

Each publisher's fetch function is listed in `PUBLISHER_FETCHERS` in `scripts/collect_pdfs.py`. A publisher without a function raises "not written yet", and its candidates fall through to the next candidate or to backfill.

| Publisher | Function | Status |
|---|---|---|
| Elsevier | `fetch_elsevier` | Written. Open papers: gold and hybrid work, bronze and green refused. Closed papers: refused (see below). On for open papers only. |
| Springer Nature | — | Not written |
| Wiley | `fetch_wiley` | Written and working for open papers (gold, hybrid, bronze, green) and closed ones. On for both. |
| Taylor & Francis | — | Not written; off in config |
| IEEE | — | Not written; off in config. The key works for the Xplore metadata API. Open papers' full text comes from the Open Access API as JSON text, not a PDF. Closed papers are refused. |

**Key tests, 2026-12-11, university network.** We tried open papers of each OA type and closed papers from the candidate pool:

| Publisher | Open | Closed |
|---|---|---|
| Wiley | 4 of 4 | 3 of 3 |
| Elsevier | 2 of 4 (gold, hybrid) | 0 of 3 |
| IEEE | 1 of 1, as text only | 0 of 3 |

### Elsevier

Docs: [text mining](https://dev.elsevier.com/tecdoc_text_mining.html) and the [Article Retrieval API spec](https://dev.elsevier.com/documentation/ArticleRetrievalAPI.wadl).

- **Request:** `GET https://api.elsevier.com/content/article/doi/<doi>` with `Accept: application/pdf` and the key in the `X-ELS-APIKey` header (`ELSEVIER_API_KEY`). A redirect to the PDF is followed, and the key is sent only to `api.elsevier.com`.
- **Access:** Elsevier grants access by the caller's IP address, so the script must run on a subscribing institution's network. Off campus, an institutional token in the `X-ELS-Insttoken` header (`ELSEVIER_INSTTOKEN` in `.secrets`, optional) stands in for the network. Proxies are not supported.
- **Accepted:** only a full PDF. Without access to a paper, Elsevier returns HTTP 200 with just its first page and the header `X-ELS-Status: WARNING - Response limited to first page because requestor not entitled to resource`. The docs don't say this, but the 2026-12-04 tests showed it. The script rejects such responses by that header and, as a backstop, rejects any one-page PDF. `amsRedirect` is left off, so an author manuscript is never substituted.
- **Errors:**
  - **401** (bad key), the **weekly quota** being used up (429 with `X-ELS-Status: QUOTA_EXCEEDED`), or **429 still after retries:** Elsevier is switched off for the rest of the run, and the log says why.
  - **403:** that paper fails, with Elsevier's status recorded in the note.
- **Limits:** a 50,000-request weekly quota (unlimited for text-mining keys) and 10 requests a second.

**Tested 2026-12-04:**
- **Open papers work.** The key downloads open-access Elsevier PDFs; a hybrid article came back as a full 6-page PDF.
- **Closed papers are refused**, even for metadata only, with `403 AUTHENTICATION_ERROR: Requestor configuration settings insufficient for access to this resource`.
- **What that means:** Elsevier does not see the requests as coming from a subscriber. To fix it, do one of these:
  - run on the University of Sheffield network or VPN;
  - get an institutional token from the library or Elsevier API support, and add `ELSEVIER_INSTTOKEN=` to `.secrets`;
  - check that the API key is registered to the institution and enabled for full text (new keys have no full-text access until Elsevier verifies the institution's entitlement).

  After 5 such refusals with no successes, the script logs a warning saying this.

  More tests on the university network:
  - **Scopus Abstract Retrieval** with the same key: HTTP 200.
  - **ScienceDirect:** every request variant the [Full Text Retrieval spec](https://dev.elsevier.com/documentation/FullTextRetrievalAPI.wadl) allows was tried: key as header or `apiKey` parameter; PDF, JSON `FULL` and `ENTITLED` views, text and first-page PNG; IP only, without a key. All failed.
  - **9 closed articles** across journals and years: 7 gave `AUTHENTICATION_ERROR`, and 2 (*Journal of World Business*, *Geoforum*) gave first-page previews ("requestor not entitled").
  - **Browser check:** opening https://doi.org/10.1016/j.annepidem.2017.02.004 on the same network offers the PDF for purchase.

  The spec says retrieval "require[s] authentication with an API key that has a verified ScienceDirect/API entitlement … An API key alone does not grant retrieval access." **Conclusion:** this network and key are not entitled to Elsevier subscription content. The next step is to ask the library whether Sheffield subscribes to ScienceDirect and how text-mining access is arranged, e.g. an institutional token.

### Wiley

Wiley's own TDM page refuses automated reads, so this follows Wiley's official client, [WileyLabs/tdm-client](https://github.com/WileyLabs/tdm-client), and a live test.

- **Request:** `GET https://api.wiley.com/onlinelibrary/tdm/v1/articles/<doi>`, with the DOI fully URL-encoded (including the slash) and the token in the `Wiley-TDM-Client-Token` header (`WILEY_TDM_TOKEN`).
- **Redirect:** the API answers with a 302 to a one-off download URL on `alm.wiley.com`. The script follows it without the token, so the token goes only to `api.wiley.com`.
- **Access:** by IP address only. The script must run on the university network, not off campus or in the cloud. After 5 refusals (403) with no successes, the log says so.
- **Rate limit:** 60 requests per 10 minutes, reported in the `CR-TDM-Rate-Limit-*` response headers. When the window is used up, the script logs the wait, sleeps until the reset time Wiley gives, and continues.
- **Errors:**
  - **401** (token rejected), or **429 even after the reset:** Wiley is switched off for the rest of the run.
  - **403** (no access) or **404** (DOI unknown to Wiley): that paper fails.

**Tested 2026-12-04 on the university network:** 6 of 6 closed Wiley candidates came back as complete PDFs of 2–17 pages, with title matches of 0.86–1.0. An invented DOI gave a clean 404.

## Status (2026-12-04)

- **Candidate pool:** built.
- **Open papers:** OpenAlex holds a PDF for 319 of the 400 open candidates, enough to fill all 60 open slots.
- **Closed papers:** none of the 400 closed candidates has an OpenAlex PDF, so the closed slots depend on the publisher APIs.
  - **Wiley:** works.
  - **Elsevier:** refuses closed papers from this network.
  - **Springer Nature:** not written yet.

  A cell whose closed candidates are all refused or unsupported is backfilled with an open paper. A rerun swaps closed papers back in as more publishers start working.
- **Not yet in place:**
  - `papers.csv` and the PDFs;
  - a `dataset.yaml`, which makes the dataset usable with `pif`. Add it once `papers.csv` exists, because `pif` lists every folder that has a `dataset.yaml` and requires a `papers.csv`.
