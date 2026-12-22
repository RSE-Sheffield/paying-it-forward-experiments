# Trial 3, batch 3: a third 100 papers from the same pool

This is a third set of 100 papers for trial 3. It shares no papers with
[batch 1](../trial3-100papers/README.md) or [batch 2](../trial3-batch2-100papers/README.md).
It uses the same candidate pool, routes and filters, and no new candidates were drawn.

## Design

It is the same as [batch 2](../trial3-batch2-100papers/README.md#design), except that
`exclude_papers` lists both earlier batches' `papers.csv`.

- **Checkerboard: flipped**, as in batch 2. Batch 3 on its own has 25 papers per domain and
  10 per year. With the remaining pool this fills every cell; the standard checkerboard would
  leave Health Sciences 2017 one paper short.
- **All three batches together:** 75 papers per domain and 30 per year. Cells are no longer
  equal: those that are flipped have 8 papers and the others 7. A fourth batch on the standard
  checkerboard would make every cell 10.

## Closed papers: expect very few

Batches 1 and 2 used 74 of the pool's Wiley closed candidates, the only closed papers that can
be downloaded. After the non-research filter, 7 usable ones are left, in 7 cells. Every other
closed slot is backfilled with an open paper (`filled_for=closed` in `papers.csv`), so expect
about **93 open and 7 closed** papers, not 60 and 40. Keep this in mind when comparing batch 3
with batches 1 and 2, or pooling them, since open and closed shares differ.

If the Springer Nature or Taylor & Francis APIs start working, turn them on in `config.yaml` and
rerun. The pool has about 80 unused closed candidates from each, so those slots would go back
to closed papers.

## Files

As in batch 2: `config.yaml`, `papers.csv`, `source/attempts.csv`, `source/run-*.log`,
`content/pdfs/` (gitignored), and `dataset.yaml` once `papers.csv` exists. The pool and
scripts are batch 1's.

## Reproducing it

Run from the repo root, on the university network (for Wiley):

```
uv run python factors/datasets/trial3-100papers/scripts/collect_pdfs.py \
    factors/datasets/trial3-100papers/source/candidates.csv \
    factors/datasets/trial3-batch3-100papers \
    --config factors/datasets/trial3-batch3-100papers/config.yaml \
    --log-file factors/datasets/trial3-batch3-100papers/source/run-<date>.log
```

**Cost:** about 93–100 OpenAlex PDFs at $0.01 each, close to the whole $1 daily budget. If the
budget runs out, the run stops; rerun the next day and it continues.
