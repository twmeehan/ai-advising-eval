# Benchmark report — ECE Graduate Handbook advising questions (run `runs/v1`)

100 questions with verified reference answers, generated from the 2026 ECE Graduate Student Handbook on
2026-12-04. Readable list: `questions.md`. Machine-readable: `ece_grad_handbook_benchmark.jsonl` / `.json` /
`.csv` / `.xlsx`.

## Composition

| Question type | n | | Difficulty | n |
|---|---|---|---|---|
| scenario | 29 | | easy | 21 |
| multi-hop | 23 | | medium | 55 |
| numeric | 21 | | hard | 24 |
| procedural | 12 | | | |
| direct | 10 | | | |
| unanswerable | 5 | | | |

- Every one of the 20 handbook areas in the coverage plan has 3–8 questions.
- 57 questions cite evidence from more than one handbook page.
- Every evidence quote was machine-checked to be verbatim handbook text on the cited page.
- Difficulty labels are the quality reviewer's judgement, not a measurement; the baselines below are a better guide.

## How the set was produced

| Stage | Result |
|---|---|
| Candidates generated | 271 (199 in the main rounds, 72 in a hard-question round) |
| Passed fact-checker and quality reviewer first time | 181 |
| Revised once / twice | 71 / 27 |
| Dropped after two revisions without both reviewers passing | 8 |
| Removed by the novelty reviewer | 82 (25 too close to an old question, 57 too close to another new one) |
| Final-auditor verdicts | 140 pass, 8 fix requests, 0 fail |
| Passed everything | 140 |
| Removed in manual curation | 6 (5 repeated a reasoning pattern already in the set; 1 had a hedged answer) |
| Published | 100, chosen from the remaining 134 by area quota, preferring harder questions |

Manual steps after the automated run: every published question and answer was read against the handbook;
no wrong answers were found. Six items were removed as noted above, and the key points of two items were
trimmed where they demanded more than the question asked. These edits are recorded in each item's history
in `runs/v1/items.json`.

The old question bank used for the novelty screen is `ai-advising/backend/set11/evaluation_dataset.xlsx`
(50 questions on the 2026 handbook) plus the handbook questions in set3/set4.

## Baselines (grader: `pipeline/evaluate.py`, judge = Sonnet, key-point rubric)

| System | Correct | Partial | Incorrect |
|---|---|---|---|
| Haiku, no handbook (closed book) | 7% | 21% | 72% |
| Haiku, whole handbook in context (open book) | 92% | 7% | 1% |

Open-book by difficulty: easy 95%, medium 95%, hard 83% correct. By type the weakest is multi-hop (78%).
Closed-book on hard questions: 0%.

So the questions cannot be answered from general knowledge, and are answerable from the handbook. A
retrieval-based advisor should land between the two rows; the gap to the open-book row is what retrieval and
reasoning are costing it. Scores vary by a few points between runs because the model's answers vary: an
earlier run on a near-identical set gave 6% and 90%.

## Known limitations

- All agents are Claude models (three different ones). Their agreement is strong evidence, not proof; a
  spot-check by program staff would add more than another automated layer.
- The handbook contradicts itself in places (e.g. Section 8 vs 8.4 on how many C/C+ grades trigger MS
  probation). Questions that depend on those passages were avoided, so the benchmark does not test them.
- Reference answers reflect the handbook text only, not unwritten office practice.
- Only 5 questions test "the handbook does not say"; add more if hallucination is the main concern.
- The grader is an LLM judge. It is strict about contradictions: a response with the right verdict but one
  wrong supporting fact is marked incorrect.
- The final auditor was unavailable (usage limit) for the review of the old questions, so
  `OLD_QUESTIONS_REVIEW.md` reflects the fact-checker and quality reviewer only.

## Cost

About $49 at list price for the benchmark (smoke test $8, main and hard rounds $39, old-question review $2),
excluding the baseline runs, across roughly 440 agent calls.
