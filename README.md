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
| `passed` | the fact-checker and the quality reviewer both passed it (within 4 revisions) |
| `needs_human` | the final auditor was unsure; waiting for you in the UI |
| `final` | in the final bank |
| `rejected` | failed review, failed the final audit, or you rejected it |

Everything is written to disk as it happens, so a crash or a stop loses nothing; the next run finishes
whatever was part-way through.

A run has three lanes working at the same time: one scouts ideas and generates questions in waves, one
reviews and revises them in independent groups of 12 (so a question needing several revisions holds up only
its own group), and one labels and audits questions as soon as they pass. `--concurrency` (default 12) caps
reviewer-side agent calls in flight and `--gen-concurrency` (default 10) caps scout and generator calls.

## Pipeline

```
 Idea Scout (codex, gpt-6.2-sol) ─► ideas scored against the bank's labels ─► the most novel third go to the Generator

 Generator ─► quote check ─► Blind Solver ─► Fact-Checker ─┐
  (codex)        (code)        (sonnet)        (opus)       ├─► both pass ─► Labeler ─► Key-Point Checker ─► Final Auditor
                                             Quality Reviewer ┘               (sonnet)     (opus)
                                               (haiku)                                        │
                                                  │ revise                          pass ─► final bank
                                                  ▼                                 fail ─► rejected
                                             Reviser (opus) ─► reviewed again     unsure ─► you decide in the UI
                                             (max 4 revisions, else rejected)
```

| Agent | What it does |
|---|---|
| **Idea Scout** | Before each batch, reads the labels of everything already in the bank and proposes three times as many ideas as questions wanted: things the bank does not test yet, including combinations of rules. Ideas only, no questions or answers. Each idea is embedded and scored against the existing labels, and the most novel third are kept. One pass, no retries; the scores are logged to `bank/ideas.jsonl` and shown in the UI's Ideas tab, where a rising average means the bank is filling up. |
| **Generator** | Writes one question per scouted idea, with reference answer, key points and handbook quotes, and is shown the existing questions closest to its ideas. If the scout or the embedding model is unavailable, it is instead pointed at the handbook pages with the fewest questions. |
| **Quote check** (code) | Every evidence quote must appear verbatim in the handbook; page numbers are corrected automatically, missing quotes force a revision. |
| **Blind Solver** | Answers each question from the handbook without the reference answer, as an independent second answer. |
| **Fact-Checker** | Re-derives the answer, checks every claim and key point, searches the rest of the handbook for conflicts, and compares with the blind solver. |
| **Quality Reviewer** | Judges the item as a test question: unambiguous, self-contained, realistic, not trivia, gradeable. |
| **Reviser** | Applies reviewer feedback; the revised question is reviewed again from scratch. |
| **Labeler** | Describes what a passed question really tests (category, theme, the rule tested, the skill needed). The text is stored with the question to be embedded later for similarity. Labels are free-form, not a fixed list. In the same call it marks each key point `required` or `optional` (stored as `key_point_roles`): a response earns credit by conveying every required point; optional points matter only if the response contradicts them. |
| **Key-Point Checker** (Haiku) | Right after the labeler, checks each `required` key point against what the question asked: would a response that answers the question correctly but omits this point be wrong? If not, the point is demoted to `optional`. It can only demote. It runs as two independent passes, because a single pass changes its mind on about one question in six: a marking is applied only when both passes agree. It escalates to the arbiter when the passes disagree, a point needs splitting, the direct answer is not required, or it is unsure. |
| **Key-Point Arbiter** (Opus) | Settles what the checker escalates, and any marking the Final Auditor disagrees with. It can change a marking either way and split a key point that bundles the direct answer with detail nobody asked for. Every change is kept in the question's history. |
| **Final Auditor** | Solves the question first, then compares. It passes it into the final bank, fails it, or, when unsure, sends it to you. |

There is deliberately no duplicate screen. Overlapping questions are allowed into the final bank.
Instead, `pipeline/similarity.py` embeds each label with a local model (Ollama, `bge-m3`) and scores every
pair of final-bank questions from 0 to 1 (`bank/similarity.json`). It runs at the end of each pipeline run
when Ollama is running, or by hand with `python -m pipeline.similarity`. The UI's Similarity tab shows the
closest pairs and how many questions would stay distinct at a chosen threshold. Nothing is removed from
the bank.

## Publishing a benchmark

The UI's Publish tab (`pipeline/publish.py`) builds a fixed benchmark from the final bank:

1. Hard cutoff (slider). One question from every pair scoring at or above it is set aside.
2. A Sonnet agent reads the set-aside pairs and puts back any question that is different enough after all.
3. Grouping (slider, default 0.77). What is left is grouped by complete-linkage hierarchical clustering, so
   a group holds questions on the same thing, including the same question with different inputs.
4. Per group (slider, default 2). For each group of two or more the agent decides how many questions the
   benchmark needs, from 1 up to N: one when they all come down to the same answer, more when they really
   differ. The rest are set aside.
5. The remaining questions are listed by group or most-unique first. Tick the top N automatically, then
   tick or untick by hand (set-aside questions can be ticked back in too).
6. Publish writes the ticked questions to `benchmark/vN/` (`benchmark.jsonl`, `benchmark.json`,
   `manifest.json`). Each key point carries its `required` / `optional` role. The final bank is unchanged.

Agents are one-shot, tool-less `claude -p` calls (no API key needed; uses the Claude Code login). A seat whose
model in `MODELS` (`pipeline/flow.py`) is `codex` or `codex:<model>` instead runs through OpenAI's Codex CLI
(`codex exec`, using its ChatGPT sign-in); the idea scout and generator do, for variety. Codex reports tokens but
no cost, so those seats show $0 in the usage figures. The
handbook sits in a shared system prompt so it is prompt-cached. Models per seat are at the top of
`pipeline/flow.py`; all agent instructions are in `pipeline/prompts.py`.

The Publish tab can limit the pool before any of this: chips for difficulty (easy, medium, hard) and question
type restrict which final-bank questions are considered, so a hard-only benchmark is thinned and grouped
among hard questions alone. The manifest records the filter.

## Grading a system

`pipeline/evaluate.py` is the grading plumbing. A script hands it a function that answers one question
(`evaluate.run(benchmark, ask, out_dir)`), and it walks the whole benchmark, saves every answer, and grades
them. A file of answers collected some other way works too:

    python -m pipeline.evaluate --benchmark benchmark/<name>/benchmark.jsonl --responses answers.jsonl

Two small graders, Luna (through Codex) and Haiku, judge each response independently against the reference
answer and key points. If they agree, that is the verdict. If they disagree, or either one raises it, Opus
decides and its verdict is final. Two scores are kept apart:

- **Accuracy**: every required key point is stated and nothing contradicts the reference.
- **Completeness**: accurate, and every key point is stated, the optional ones too.

The output folder holds `responses.jsonl` (the answers), `graded.jsonl` and `graded.csv` (each answer with
every grader's verdict and reasons and which key points it covered) and `report.json` (both scores, overall
and by type and difficulty). Runs resume where they stopped.

`scripts/evaluate_set11.py` does this for the set 11 RAG backend in the ai-advising repo:

    pip install -r scripts/requirements-set11.txt
    python scripts/evaluate_set11.py --benchmark benchmark/<name>/benchmark.jsonl

To browse how each answer was graded, `python scripts/view_grades.py runs/eval/<run>` writes a
`viewer.html` into the run folder (the set 11 script does this itself at the end).

It also records what set 11 retrieved and reports accuracy by whether the evidence was found. `--limit N`
runs the first N questions, `--answers-only` stops before grading.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt      # once; only needed to read the PDF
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
pipeline/similarity.py  label embeddings and pairwise similarity for the final bank
pipeline/publish.py     thin by similarity, similarity review, and writing benchmark/vN/
pipeline/server.py    web UI server (standard library)      pipeline/ui.html   the page
pipeline/prompts.py   agent instructions                    pipeline/common.py handbook text, quote check, agent calls
scripts/              handbook extraction (PDF -> text)
data/                 extracted handbook text
bank/                 the big bank and the final bank (created on the first run)
```
