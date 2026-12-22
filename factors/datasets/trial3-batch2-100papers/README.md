# Trial 3, batch 2: 100 more papers from the same pool

This is a second set of 100 papers for trial 3. It shares no papers with
[`trial3-100papers`](../trial3-100papers/README.md) (batch 1). It is drawn from the same
candidate pool, with the same frame, filters and download routes. Batch 1 stays as it was, so
experiments already run on it remain valid. Run the same experiment on this dataset to get
results for the next 100 papers.

## Design

Everything follows [batch 1's design](../trial3-100papers/README.md#design), with two changes:

- **Batch 1's papers are excluded.** All 100 papers in `../trial3-100papers/papers.csv` are
  removed from the pool before selection (`exclude_papers` in `config.yaml`).
- **The checkerboard is flipped** (`checkerboard: flipped`). A cell that took 3 papers in batch 1
  takes 2 here, and a cell that took 2 takes 3.
  - **Batch 2 on its own:** 25 papers per domain, 10 per year, 60 open and 40 closed.
  - **Both batches together:** every domain × year cell has 5 papers (3 open and 2 closed), so
    200 papers: 50 per domain, 20 per year, 120 open and 80 closed.

Candidates are still taken in their original `rank_in_group` order. Batch 2's picks are
therefore the best-ranked candidates that batch 1 did not use.

## Files

| Path | What it is |
|---|---|
| `config.yaml` | Batch 1's config, plus `exclude_papers` and `checkerboard: flipped` |
| `papers.csv` | The selected papers (written by `collect_pdfs.py`) |
| `source/attempts.csv` | Every download attempt for this batch, added to on each run |
| `source/run-*.log` | Run logs |
| `content/pdfs/<openalex_id>.pdf` | The PDFs; gitignored |
| `dataset.yaml` | Makes the dataset usable with `pif`; added once `papers.csv` exists |

The candidate pool and scripts are batch 1's, and are not copied here:
`../trial3-100papers/source/candidates.csv` and `../trial3-100papers/scripts/collect_pdfs.py`.

## Reproducing it

Run from the repo root, on the university network (Wiley's API grants access by IP address):

```
# plan only: assumes every OpenAlex PDF works and no publisher API does
uv run python factors/datasets/trial3-100papers/scripts/collect_pdfs.py \
    factors/datasets/trial3-100papers/source/candidates.csv \
    factors/datasets/trial3-batch2-100papers \
    --config factors/datasets/trial3-batch2-100papers/config.yaml --dry-run

# collect
uv run python factors/datasets/trial3-100papers/scripts/collect_pdfs.py \
    factors/datasets/trial3-100papers/source/candidates.csv \
    factors/datasets/trial3-batch2-100papers \
    --config factors/datasets/trial3-batch2-100papers/config.yaml \
    --log-file factors/datasets/trial3-batch2-100papers/source/run-<date>.log
```

[How PDF collection works](../trial3-100papers/README.md#how-pdf-collection-works) in batch 1's
README describes the selection, routes, reruns and checks, and they all apply here unchanged.

**Cost:** about 60–65 OpenAlex PDFs at $0.01 each, about $0.65 of the $1 daily budget, plus
about 40 Wiley requests.

## What to expect for closed papers

As in batch 1, Wiley is the only publisher whose closed papers can be downloaded, so every
closed paper in this batch is from Wiley. Batch 1 used the best-ranked Wiley candidate in each
cell, which leaves fewer behind. After the non-research filter, the pool has:

- **no usable closed candidate** in 4 cells: Life Sciences 2024, Social Sciences 2024, Physical
  Sciences 2022 and Health Sciences 2024;
- **exactly one** in 28 cells;
- **two** in 8 cells.

With `backfill: true`, a cell whose closed candidates all fail takes its next open candidate
instead, marked `filled_for=closed` in `papers.csv`. Expect about 64 open and 36 closed papers,
not 60 and 40.

When the Springer Nature or Taylor & Francis APIs work, turn them on in this `config.yaml` and
rerun. Their closed candidates then take those slots back. The open PDFs that had filled the
slots stay in `content/pdfs/` but are no longer selected.
