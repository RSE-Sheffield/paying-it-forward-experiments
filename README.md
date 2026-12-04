# paying-it-forward

**How are research outputs changing in the age of AI?**

This project aims to build a metric or set of criteria that describes whether a piece of research generates new research artefacts and what kind of artefacts are produced.

For this project, we have limited the scope to only software and data. Arguably, there are many types of research artefact such as a new theoretical methodology, hardware or protocols.

![Research Output Taxonomy](pif_image_generation/typology.png)

Each paper is classified into one of nine categories: software generated / used /
none (S1–S3) crossed with data generated / used / none (D1–D3). The definitions
are in [`factors/criteria/`](factors/criteria/).

## Experiments

An experiment is an attempt to classify a dataset of papers into one of the nine categories based on the current version of the criteria, prompt and reviewer.

### How experiments are organised

An **experiment** is one combination of five versioned factors, which are kept
together under `factors/`. A **run** is one pass of an experiment over its
dataset, and repeat runs are how consistency is measured.

| Factor | Lives in | Example ids |
|---|---|---|
| Dataset — which papers, and where their content is | `factors/datasets/<id>/` | `spike0-pmc30`, `trial2-openalex30` |
| Criteria — the definitions papers are classified against | `factors/criteria/<id>/criteria.md` | `v1`, `v2` |
| Prompt — the instructions given to a model | `factors/prompts/<id>/` (`system.md`, `task.md`) | `v1` |
| Input — what of each paper the reviewer reads | `factors/inputs/<id>.yaml` | `fulltext` (the default), `abstract-only` |
| Reviewer — a model with its settings, or a person | `factors/reviewers/<id>.yaml` | `gemma4-12b`, `sonnet5`, `human-matt` |

Results live under `experiments/`, one folder per experiment:

```
experiments/<dataset>/criteria-<id>__prompt-<id>__<input>__<reviewer>/
    experiment.json        factor ids and their fingerprints
    run-01/
        run.json           when, which commit, how far it got, failures, content fingerprints
        judgements.jsonl   one line per paper: category, reasoning, tokens/time or minutes
        source.xlsx        (human runs) the review sheet the run was imported from
        transcripts/       (agent runs) each paper's Claude Code session; gitignored
    run-02/ ...
```

**Versions are fixed once used.** Every factor has a fingerprint over everything
in it that can change a result (descriptions and a dataset's build notes can still be edited). An
experiment pins the fingerprints it was created with, and running or importing
into it after one of its factors has changed is refused. To change the criteria,
copy `factors/criteria/v2/` to `factors/criteria/v3/` and edit that. `uv run pif check` verifies
every experiment against the registries.

Model settings belong to the reviewer, so `sonnet5` and a hypothetical
`sonnet5-effort-low` are two reviewers that can be compared like any other pair.

The code is one package, `pif/`, used by everything else:

| Module | Does |
|---|---|
| `registry.py` | loads and fingerprints the five factors |
| `store.py` | reads and writes experiments and runs; loads everything as DataFrames |
| `runner.py`, `providers.py`, `prompting.py` | run a model reviewer (Ollama, Anthropic, a System One model through Ollama, or Claude Code as an agent) |
| `human.py` | export a review sheet for a person; import it back as a run |
| `metrics.py` | consensus, agreement, Cohen's and Fleiss' kappa — shared by the dashboard and the analysis |
| `content.py` | build a dataset's text from its PDFs |
| `highlight/` | highlight evidence with rule sets, find an agent's quoted highlights, compare them, draw both on the PDFs |
| `cli.py` | the `pif` command |

`uv run pytest` tests the pipeline (resuming, the fixed-version check, review
sheets, the metrics) against a tiny throwaway registry.

### Setup

```
uv sync
```

Create `.secrets` in the repo root (gitignored) with what you need:

```
ANTHROPIC_API_KEY=sk-ant-...
OLLAMA_HOST=http://localhost:11434   # optional; this is the default
```

The model a reviewer uses is in its `factors/reviewers/*.yaml` file, not in `.secrets`.
For Ollama, pull the model (`ollama pull gemma4:12b`) and make sure the server is
running.

Paper content is not committed. Each `dataset.yaml` says how to rebuild it:

```
uv run python factors/datasets/spike0-pmc30/scripts/build_content.py   # after spikes/spike0/fetch_corpus.py and download_pdfs.py
uv run pif dataset extract-text trial2-openalex30               # text from the downloaded PDFs
```

### Running models

```
uv run pif run --dataset trial2-openalex30 --criteria v2 --prompt v1 --reviewer gemma4-12b sonnet5 --repeats 5
```

- `--input` defaults to `fulltext`; pass `--input abstract-only` (or both) to change it.
- Any factor given several ids makes a grid: the command above is two experiments,
  one per reviewer.
- `--dry-run` lists each experiment, how many runs it has, and what would be started.
- `--repeats N` makes sure each experiment has N runs. Unfinished runs (interrupted,
  or papers whose request failed) are resumed first, judging only the missing
  papers. Rerunning a command after a crash, or raising `--repeats`, does only the
  outstanding work.
- `--limit N` is a trial run on the first N papers. It goes to `experiments/_scratch/`
  (gitignored), so it never mixes with real results.
- Every request is one paper with no shared context, and each judgement is written
  as soon as it arrives.

Reviewer settings: Ollama accepts `num_ctx`, `timeout_s`, `temperature`, `seed`,
`top_p` and `top_k`. Anthropic accepts `max_tokens`, `timeout_s`, `effort`,
`thinking` and `tool_choice`. The Messages API has rejected temperature and the
other sampling parameters since 2026-10-21, and newer Claude models need
`tool_choice: auto`. System One models accept `timeout_s` and `keep_alive`. Claude Code
accepts `tools`, `effort`, `timeout_s`, `max_budget_usd` and `backend`.

### Claude Code (agentic) reviewers

A `provider: claude-code` reviewer such as `claude-code-sonnet5` runs Claude Code headless
(`claude -p`) once per paper. It can use tools over several turns before it answers, so
comparing it with `sonnet5` (one Messages API call) tests an agentic approach against
simple inference.

```
uv run pif run --dataset trial2-openalex30 --criteria v3 --prompt v1 --input fulltext fulltext-file --reviewer claude-code-sonnet5 --repeats 5
```

The two inputs make two experiments. With `fulltext-file` the agent has to open and search
the paper itself: this is the agentic condition. With `fulltext` it gets the paper in its
message, as `sonnet5` does. That control separates the effect of the Claude Code harness from
the effect of exploring the paper. To run only the agentic condition, pass `--input fulltext-file`.

- With `--input fulltext-file`, the paper's extracted text is a file, `paper.txt`, in the
  agent's working folder, and the message says where to find it. An input that names
  `{file}` in its template works this way (`paper.pdf` for a PDF body). Only Claude Code
  reviewers can be given one: other models are skipped in a grid. With the ordinary
  `fulltext` input, the agent gets the text in its message, like `sonnet5`.
- **Isolation.** Each paper's session runs in a new temporary folder holding only that paper,
  with `--restricted` (file tools confined to the folder, nothing that runs code, your
  settings ignored), `--strict-mcp-config` (no MCP servers, so no Google Drive or Sheets) and
  `--no-session-persistence`. Earlier judgements, review sheets and `~/.claude` are out of
  reach. Every session's init event is checked: an unexpected or missing tool, an MCP server
  or an extra directory fails the paper rather than recording a judgement.
- `tools` defaults to `[Read, Grep, Glob]`. `WebSearch` and `WebFetch` may be added. A tool
  that runs code, such as Bash, is refused because it could read outside the folder. prompt
  `v1` tells the model to use only the paper, so a web-enabled reviewer needs a new prompt
  version.
- The system prompt is appended to Claude Code's own, which explains its tools, and the answer
  comes back through `--json-schema`.
- Each judgement also records `num_turns`, `tool_calls` (e.g. `{"Read": 3, "Grep": 1}`),
  `cost_usd`, the `models` used, the `claude_code_version` and `permission_denials` (any read
  the agent tried outside its folder, which should be empty). Token counts are totals over
  all turns, including cache reads. The full session is in `transcripts/<paper_id>.jsonl`,
  which is gitignored because it holds the paper text the agent read.
- **Billing.** It uses the account `claude` is logged in to, or the API if
  `ANTHROPIC_API_KEY` is set in the environment (the key in `.secrets` is not passed on).
  Variables from a parent Claude Code session are removed, so `pif run` behaves the same
  whether it is started from a shell or inside Claude Code.

#### Local models in Claude Code

`backend: ollama` runs a local model in the same harness, with the same tools and isolation:
Claude Code sends every request to Ollama's Anthropic-compatible API (at `OLLAMA_HOST`)
instead of Anthropic, and no Anthropic credentials are passed on. `claude-code-gemma4-12b` is
Gemma 4 12B this way, so with `gemma4-12b`, `sonnet5` and `claude-code-sonnet5` it makes a 2×2
of model × agentic or not.

```
ollama create gemma4:12b-256k -f factors/reviewers/modelfiles/gemma4-12b-256k.Modelfile   # once
uv run pif run --dataset trial2-openalex30 --criteria v3 --prompt v1 --input fulltext fulltext-file --reviewer claude-code-gemma4-12b --repeats 5
```

- That API can't set the context length per request, so the reviewer's model is a variant with
  `num_ctx` set in a Modelfile, kept in `factors/reviewers/modelfiles/`. Without it, Ollama
  uses its default context and silently drops whatever doesn't fit. `run.json` records the
  `num_ctx` and the weights' digest the run used.
- `effort` and `max_budget_usd` have no effect on an Ollama model, so they are refused.
  `cost_usd` is left empty, because Claude Code doesn't know the model's price.

### System One models

A System One (decision) model such as `nimble-9b` writes no text. It is asked one
question whose options are the nine categories and gives a probability for each; the
most probable is the category.

```
uv run pif run --dataset spike0-pmc30 --criteria v2 --prompt systemone-v1 --input abstract-only --reviewer nimble-9b
```

- Each judgement keeps all nine `probabilities` and the model's `confidence` (how
  concentrated the probabilities are, not the chance it is right). Its `reasoning` lists
  the top three, e.g. `S3D2 0.571 · S3D3 0.416 · S2D2 0.005 (confidence 0.517)`.
- Its context is fixed at 8k tokens, so it reads metadata and the abstract only. An input
  with a body, such as `fulltext`, is skipped in a grid and refused on its own. A dataset
  with no abstracts (trial2-openalex30's extracted text has none) gives it the title,
  journal and year alone.
- Use the `systemone-v1` prompt: `v1` without the request for JSON and reasoning. The
  system prompt becomes the question's instructions and the user message the state it
  judges.
- It is deterministic, so repeat runs give the same probabilities. Ollama ignores sampling
  settings on this endpoint, so the reviewer file refuses them.
- Reviewer files use `provider: ollama-systemone`. Pull the model with `ollama pull nimble:9b`.

### Human reviewers

```
uv run pif human export --dataset trial2-openalex30 --criteria v2 --prompt v1 --reviewer human-matt
# ... the reviewer fills in category, reasoning and minutes for each paper ...
uv run pif human import review-trial2-openalex30-criteria-v2-human-matt.xlsx
```

- The sheet has a category drop-down, the task and criteria text, and a hidden sheet
  that records which experiment it belongs to.
- On import, the sheet is checked and stored as the next run, with the sheet kept
  beside the judgements.
- A second sheet for the same experiment is a repeat pass, `run-02`.
- `--dry-run` checks a sheet without writing anything. `--allow-incomplete` accepts
  papers left blank.
- A sheet made some other way can be imported by naming the experiment with the five
  factor flags.

To add a reviewer, create `factors/reviewers/human-<name>.yaml` with `kind: human` and `name:`.

A person's codes revised after seeing other judgements are a new reviewer, not a
repeat run, because runs are repeats under the same conditions:
`human-<name>-plus-ai-review` after an AI review of them, `human-<name>-plus-peer-review`
for a second round made with the other reviewers' codes and reasoning in view.
`human-group-consensus` is the code the reviewers then agreed on together. The
dashboard groups reviewers by these id endings.

### Adding a version of something

- **Criteria or prompt:** add `factors/criteria/<new id>/criteria.md` or `factors/prompts/<new id>/`.
  `system.md` uses `{task}` and `{criteria}` placeholders.
- **Dataset:** add `factors/datasets/<id>/` containing:
  - `dataset.yaml`: title, description, provenance and content sources
  - `papers.csv`: committed; `paper_id` is the first column
  - `scripts/`: how it was drawn
  - `source/`: the raw draw files
  - `content/`: gitignored

  Content sources are JSONL text (`{paper_id, abstract, text}`) or per-paper PDFs.
  A different text extraction method is a new content source, read by its own input.
- **Input:** add `factors/inputs/<id>.yaml` with `body` (a content source name or `none`)
  and a `template` for the message. The placeholders are `papers.csv` columns plus
  `{abstract}` and `{text}`, or `{file}` to give the body as a file to an agent.
- **Reviewer:** add `factors/reviewers/<id>.yaml`.

## Highlighting evidence: rules vs an agent

This experiment asks how close a long list of deterministic keyword rules gets to the passages an
agent highlights when it classifies a paper. Both highlight the same text, the pdftotext output
an agent reads as `paper.txt`, so they can be compared directly.

**Evidence labels.** Each highlight has one of five labels, fixed in `pif/highlight/__init__.py`
in the same way the category codes are fixed:

| Label | Evidence for |
|---|---|
| `software-generated` | S1 |
| `software-used` | S2 |
| `software-utility` | S3. Generic tools such as Excel, SPSS or plotting software. |
| `data-generated` | D1 |
| `data-used` | D2 |

### 1. The rules

Rules live in `factors/rules/<id>/rules.yaml`. `v1` is a broad starter set of 51 rules. Each
rule has an id, a label, and one of the following:

- `regex`
- `phrase`: literal text, matched at word boundaries.
- `phrases`: a list of literal phrases.

In a phrase, a space or hyphen between words matches either one or a line break, and `simulat*`
matches any word ending. Two optional settings narrow a rule:

- `unless` drops a hit when the sentence it is in matches a regex.
- `skip_references` ignores the reference list. It is on by default.

The header of `rules.yaml` documents the full format.

```
uv run pif highlight rules --dataset trial2-openalex30 --rules v1 --pdfs
```

This writes `highlights/trial2-openalex30/rules-v1/`:

- `hits.csv`: every hit with its page and sentence.
- `per_rule.csv`: hit counts per rule. Rules that found nothing are listed on screen.
- `pdfs/`: each paper with its rule hits highlighted. Each annotation names its rule. These PDFs
  are gitignored.

The run takes a few seconds, so write rules in a loop: edit, rerun, look. The comparison stores
a fingerprint of the rule set it was made with, but unlike the five experiment factors a rule
set isn't frozen once used. To keep a version as it is, copy it to `v2` before changing it.

### 2. The agent's highlights

Prompt `highlight-v1` is prompt `v1` plus one extra instruction: as well as classifying the
paper, quote each passage the classification rests on, exactly as written, with its label. The
`schema.json` in the prompt's folder adds the `highlights` field to the answer, and each
judgement stores it. The agent is an ordinary experiment:

```
uv run pif run --dataset trial2-openalex30 --criteria v3 --prompt highlight-v1 --input fulltext-file --reviewer claude-code-sonnet5 --repeats 3
```

Its categories appear in the dashboard like any other experiment's, so you can also check
whether asking for highlights changes the classification compared with `prompt-v1`. Repeat runs
measure how consistent the agent is with itself, which is the ceiling the rules can be expected
to reach.

### 3. The comparison

```
uv run pif highlight compare --rules v1 --dataset trial2-openalex30 --criteria v3 --prompt highlight-v1 --input fulltext-file --reviewer claude-code-sonnet5 --pdfs
```

The comparison works as follows:

- **Finding the quotes.** Each agent quote is looked for in the text, first exactly, then
  ignoring punctuation and spacing, then as pieces either side of a "...". Quotes that can't be
  found are listed rather than guessed at.
- **Unit of comparison.** Agreement is measured on sentences: a method marks a sentence if any
  of its highlights overlaps it. Rule hits are a few words and agent highlights about a
  sentence, so comparing characters would mostly measure that difference in length.
- **Scores.** With the agent as the reference, the scores are precision (rule-marked sentences
  the agent also marked), recall (agent sentences the rules also marked), F1, Jaccard and
  Cohen's kappa. They are pooled over papers, for any label and for each label, per agent run.

The report goes to `highlights/<dataset>/compare/rules-<id>__vs__<experiment>/`:

| File | What it holds |
|---|---|
| `summary.md` | The headline table, also printed on screen. |
| `overall.csv`, `per_paper.csv` | Scores per run and per label, and per paper. |
| `per_rule.csv` | For each rule, how often the agent marked its hits' sentences, with the same label and with any label. Use it to tighten or drop rules. |
| `missed_by_rules.csv` | Agent highlights that no rule with the same label touched. Use it as a source of new rules. |
| `rules_only.csv` | Rule hits the agent didn't mark, from the first run. |
| `label_confusion.csv` | Rule label against agent label where both marked a sentence. |
| `agent_consistency.csv` | Each pair of agent runs scored against each other. |
| `unlocated_quotes.csv` | Agent quotes that couldn't be found in the text. |
| `pdfs/` | Rule hits highlighted in yellow and the first run's agent highlights underlined in red (with `--overlay`, the second agent's in green). Click a mark to see its label and rule. Each annotation's author (`rules v1`, `agent claude-code-sonnet5 run-01`) lets a PDF viewer filter by source. |

Pass `--runs` to compare against particular runs, `--pdf-run` to choose the run drawn in the
PDFs, and `--scratch` to read a `--limit` trial from `experiments/_scratch/`.

### 4. A second agent: every mention of software and data

Prompt `highlight-mentions-v1` classifies the paper the same way but asks the agent to
highlight every sentence that mentions software or data, not only the evidence, using the same
five labels. Run it like `highlight-v1`, then add it to a comparison with `--overlay`:

```
uv run pif run --dataset trial2-openalex30 --criteria v3 --prompt highlight-mentions-v1 --input fulltext-file --reviewer claude-code-sonnet5
uv run pif highlight compare --rules v2 --dataset trial2-openalex30 --criteria v3 --prompt highlight-v1 --input fulltext-file --reviewer claude-code-sonnet5 --overlay highlight-mentions-v1 --pdfs
```

The overlay is the experiment with the same factors and that prompt, its first run unless you
pass `--overlay-run`. The report folder name ends in `__plus__prompt-highlight-mentions-v1`
and gains:

| File | What it holds |
|---|---|
| `overlay.csv` | The rules scored against the mentions agent, and the mentions agent scored against the evidence agent. The recall of the second comparison is the share of evidence sentences that are also mentions. |
| `overlay_missed_by_rules.csv` | Mentions that no rule with the same label touched. |
| `overlay_unlocated_quotes.csv` | Mention quotes that couldn't be found in the text. |
| `per_rule.csv` | Two extra columns: how often each rule's hits fall in a sentence the mentions agent marked. |
| `pdfs/` | A third layer: the mentions agent's highlights in green. |

### 5. One agent run's highlights on the PDFs

To look at a single run without rules, `highlight pdfs` draws its highlights coloured by kind:
software labels in blue and data labels in orange. Each annotation's note gives the exact label.

```
uv run pif run --dataset trial2-openalex30 --criteria v3 --prompt highlight-mentions-v1 --input fulltext --reviewer gemma4-12b-nothink
uv run pif highlight pdfs --dataset trial2-openalex30 --criteria v3 --prompt highlight-mentions-v1 --input fulltext --reviewer gemma4-12b-nothink
```

This writes `highlights/<dataset>/agent/<experiment>__<run>/`, containing `pdfs/`,
`unlocated_quotes.csv` and `meta.json`, which holds counts by label. Use `--run` to pick a run
other than the first.

## Results dashboard

```
uv run pif dashboard
```

A Streamlit app that reads `experiments/` directly, so there is nothing to rebuild:
refresh after a run. See [`dashboard/README.md`](dashboard/README.md).

