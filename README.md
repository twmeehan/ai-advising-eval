# AI Advising Evaluation — question bank

A multi-agent pipeline that reads a program handbook (currently the 2026 Rutgers ECE Graduate Student
Handbook) and keeps writing verified question/answer pairs for testing an AI advising assistant. Questions
live in two banks on disk, and a small web UI shows the pipeline working and lets you make the calls the
agents could not.

## The two banks

| | What it holds | Where |
|---|---|---|
| **Big bank** | Every question ever generated, with its status, every review verdict and its full history. It only grows. | `bank/big/<id>.json` |
| **Final bank** | Questions that passed every check: both reviewers, then the final auditor or you. Clean records, ready to draw a benchmark from. | `bank/final/<id>.json` |

Status of a question in the big bank:

| Status | Meaning |
|---|---|
| `generated` | written, not reviewed yet |
| `in_review` | a reviewer sent it back and it was revised; waiting to be reviewed again |
| `passed` | the fact-checker and the quality reviewer both passed it (within 2 revisions) |
| `needs_human` | the final auditor was unsure; waiting for you in the UI |
| `final` | in the final bank |
| `rejected` | failed review, failed the final audit, or you rejected it |

Everything is written to disk as it happens, so a crash or a stop loses nothing; the next run finishes
whatever was part-way through.

## Pipeline

```
 Generator ─► quote check ─► Blind Solver ─► Fact-Checker ─┐
   (opus)        (code)        (sonnet)        (opus)       ├─► both pass ─► Labeler ─► Final Auditor
                                             Quality Reviewer ┘                (opus)      (fable)
                                               (sonnet)                                       │
                                                  │ revise                          pass ─► final bank
                                                  ▼                                 fail ─► rejected
                                             Reviser (opus) ─► reviewed again     unsure ─► you decide in the UI
                                             (max 2 revisions, else rejected)
```

| Agent | What it does |
|---|---|
| **Generator** | Writes questions with reference answers, key points and handbook quotes. It is shown how many existing questions cite each handbook page and is pointed at the thinnest-covered pages, so coverage spreads without a hand-written list of areas. |
| **Quote check** (code) | Every evidence quote must appear verbatim in the handbook; page numbers are corrected automatically, missing quotes force a revision. |
| **Blind Solver** | Answers each question from the handbook without the reference answer, as an independent second answer. |
| **Fact-Checker** | Re-derives the answer, checks every claim and key point, searches the rest of the handbook for conflicts, and compares with the blind solver. |
| **Quality Reviewer** | Judges the item as a test question: unambiguous, self-contained, realistic, not trivia, gradeable. |
| **Reviser** | Applies reviewer feedback; the revised question is reviewed again from scratch. |
| **Labeler** | Describes what a passed question really tests (category, theme, the rule tested, the skill needed). The text is stored with the question to be embedded later for similarity. Labels are free-form, not a fixed list. |
| **Final Auditor** | A different model solves the question first, then compares. It passes it into the final bank, fails it, or, when unsure, sends it to you. |

There is deliberately no duplicate screen. Overlapping questions are allowed into the final bank; when a
benchmark is published from it, the labels are what similarity will be measured on. Publishing a
benchmark is not built yet.

Agents are one-shot, tool-less `claude -p` calls (no API key needed; uses the Claude Code login). The
handbook sits in a shared system prompt so it is prompt-cached. Models per seat are at the top of
`pipeline/flow.py`; all agent instructions are in `pipeline/prompts.py`.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt      # once; only needed for PDF handling
.venv/bin/python scripts/extract_handbook.py                             # once; PDF -> data/handbook.txt
```

Web UI (start and stop runs, browse both banks, review queue):

```bash
.venv/bin/python -m pipeline.server            # then open http://127.0.0.1:8765
.venv/bin/python -m pipeline.server --demo     # same UI with made-up questions and no model calls
```

Or from the command line:

```bash
caffeinate -i .venv/bin/python -m pipeline.flow run --new 40    # 40 more questions through every stage
.venv/bin/python -m pipeline.flow run --new 0                   # only finish what is part-way through
.venv/bin/python -m pipeline.flow status
```

The demo mode writes to `bank_demo/`, never to `bank/`.

## Layout

```
pipeline/flow.py      the pipeline
pipeline/bank.py      the two banks on disk
pipeline/server.py    web UI server (standard library)      pipeline/ui.html   the page
pipeline/prompts.py   agent instructions                    pipeline/common.py handbook text, quote check, agent calls
pipeline/evaluate.py  grade a system's answers against a question set
scripts/              handbook extraction; running an advising system over a question set
data/                 extracted handbook text
bank/                 the big bank and the final bank (created on the first run)
```

## Preliminary version

Before the banks, a one-off run produced a fixed 100-question benchmark with a quota per handbook area, a
novelty reviewer and a final auditor that could send items back for fixes. That code (`pipeline/run.py`),
its output (`benchmark/`, `runs/v1/`), the earlier question list it screened against
(`data/old_questions.jsonl`) and the baseline results (`runs/eval/`) are kept for reference and are not
used by the pipeline above. See `benchmark/REPORT.md`.
