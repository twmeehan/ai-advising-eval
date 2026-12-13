# ECE Graduate Handbook — AI Advising Evaluation Benchmark

A multi-agent pipeline that turns the 2026 Rutgers ECE Graduate Student Handbook into a verified
question/answer benchmark for an AI advising assistant, plus the curated benchmark it produced.

```
benchmark/ece_grad_handbook_benchmark.jsonl   the benchmark (question, answer, key points, evidence, labels)
benchmark/ece_grad_handbook_benchmark.xlsx    same, in the sheet layout of the earlier evaluation_dataset.xlsx
benchmark/ece_grad_handbook_benchmark.csv
benchmark/REPORT.md                            how this set was produced and what the checks found
benchmark/questions.md                         readable list of the questions and answers (no references)
benchmark/OLD_QUESTIONS_REVIEW.md              what the reviewers flagged in the previous question set
pipeline/                                      the generation pipeline (standard library only)
scripts/                                       handbook extraction, import of the old question bank
data/handbook.txt, handbook_pages.json         extracted handbook text
data/old_questions.jsonl                       previously used evaluation questions (novelty screen)
runs/v1/items.json                             full audit trail for every candidate (all versions, all reviews)
```

## Pipeline

```
                 ┌────────────────────────── coverage plan: 20 handbook areas × quota ─────────────────────────┐
                 ▼                                                                                              │
 Generator (opus) ──► quote check ──► Blind Solver (sonnet) ──► Fact-Checker (opus) ─┐                          │
   sees old + existing   (code)        answers without seeing     adjudicates ref vs  ├─► all pass ─► Novelty   │
   questions to avoid                  the reference              solver vs handbook  │              Reviewer   │
                                       Quality Reviewer (sonnet) ─────────────────────┘              (sonnet)   │
                                              │ revise                                                   │      │
                                              ▼                                                          ▼      │
                                       Reviser (opus) ──► back through the whole review team      select per    │
                                       (max 2 revisions, else rejected)                           area quota    │
                                                                                                         ▼      │
                                                                               Final Auditor (fable) ──► final  │
                                                                                 fail → rejected, fix → reviser │
                                                                                 shortfall → next round ────────┘
```

| Agent | What it does |
|---|---|
| **Generator** | Writes candidates for one handbook area at a time, with a prescribed mix of question types and difficulty. It is shown the old question bank and everything already produced for that area (including rejected items and why) so it looks for untested facts. |
| **Quote check** (code) | Every evidence quote must appear verbatim in the handbook PDF text; page numbers are corrected automatically, missing quotes force a revision. |
| **Blind Solver** | Answers each question from the handbook *without* the reference answer. Disagreement with the reference exposes wrong answers and ambiguous questions. |
| **Fact-Checker** | Re-derives the answer, checks every claim and key point, searches the rest of the handbook for conflicting or qualifying passages, and adjudicates against the blind solver. |
| **Quality Reviewer** | Judges the item as a benchmark question: unambiguous, self-contained, realistic, not trivia, not leading, gradeable; corrects type/difficulty labels. |
| **Reviser** | Applies reviewer feedback; the revised item is reviewed again from scratch. |
| **Novelty Reviewer** | Rejects candidates that test the same fact with the same answer as an old question or another item in the pool (TF-IDF neighbours + the full old set in context). |
| **Final Auditor** | A different model does a last independent solve-then-compare on every selected item. Only items it passes unchanged are published. |

Agents are one-shot, tool-less `claude -p` calls (no API key needed; uses the Claude Code login). The
handbook sits in a shared system prompt so it is prompt-cached. Every call is cached on disk, so a run
can be interrupted and resumed.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt      # only needed for PDF/xlsx handling
.venv/bin/python scripts/extract_handbook.py                             # PDF -> data/handbook.txt
.venv/bin/python scripts/import_old_questions.py [old.xlsx ...]          # old question bank -> data/old_questions.jsonl

caffeinate -i .venv/bin/python -m pipeline.run run --run-dir runs/v2 --target 100   # resumable
.venv/bin/python -m pipeline.run harden --run-dir runs/v2                    # optional: extra round of hard, cross-cutting questions
.venv/bin/python -m pipeline.run status --run-dir runs/v2
.venv/bin/python -m pipeline.run export --run-dir runs/v2 --out benchmark
```

`export` curates the published set from everything that passed the final audit (area quotas, harder items
preferred, at most 30% easy). `scripts/review_old_questions.py` runs the reviewers over an existing question
spreadsheet without changing it. `--smoke` runs a 4-question version over two areas. Coverage areas, quotas, type mix and the model in each
seat are constants at the top of `pipeline/run.py`; all agent instructions are in `pipeline/prompts.py`.
To generate a fresh set later that does not overlap this one, add this benchmark to
`data/old_questions.jsonl` and run with a new `--run-dir`.

## Use the benchmark

Each line of the JSONL has `question`, `answer` (reference), `key_points` (what a response must contain),
`evidence` (verbatim quotes with page numbers), `question_type`, `difficulty`, `area`, `persona`.

Question types: `direct`, `scenario`, `multi_hop`, `procedural`, `numeric`, and `unanswerable` (the handbook
does not say — the correct behaviour is to say so and point to the right office, not to invent an answer).

```bash
# grade your system's answers: JSONL with {"id": "ECE26-001", "response": "..."} per line
.venv/bin/python -m pipeline.evaluate grade --predictions my_system.jsonl

# reference baselines
.venv/bin/python -m pipeline.evaluate answer --mode closed --model haiku    # no handbook
.venv/bin/python -m pipeline.evaluate answer --mode open   --model haiku    # whole handbook in context
```

The judge marks a response `correct` when it conveys every key point and contradicts nothing, `partial`
when it conveys some, `incorrect` otherwise.
