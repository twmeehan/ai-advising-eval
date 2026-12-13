"""Task instructions for every agent in the pipeline. Agents that need the handbook receive it in
their system prompt (see common.HANDBOOK_SYSTEM); these strings are the user-message instructions."""

ITEM_SCHEMA = """{
  "question": "the question exactly as the user would type it to the AI advisor",
  "answer": "reference answer: lead with the bottom line (yes/no, the number, the office, the deadline), then only the reasoning and conditions needed to justify it. 1-3 sentences, at most ~80 words",
  "key_points": ["1-4 atomic, independently checkable facts that a response MUST contain to be graded correct"],
  "evidence": [{"page": 12, "quote": "verbatim handbook excerpt (max ~40 words) that supports the answer"}],
  "sections": ["handbook section numbers / appendix ids the answer relies on, e.g. '3.2', 'Appendix B.4'"],
  "topic": "2-5 word topic label",
  "question_type": "direct | scenario | multi_hop | procedural | numeric | unanswerable",
  "difficulty": "easy | medium | hard",
  "persona": "who is asking, e.g. 'non-thesis MS student', 'international PhD student', 'BS/MS applicant', 'faculty advisor'"
}"""

QUESTION_TYPES = """- direct: looks up one policy fact, phrased the way a student would naturally ask it.
- scenario: a concrete situation (specific grades, credits, semesters, visa status, ...) that requires applying one or more handbook rules to reach a verdict.
- multi_hop: can only be answered by combining two or more separate handbook passages, ideally from different sections/pages.
- procedural: which steps, forms, approvals, lead times or offices are involved in getting something done.
- numeric: requires counting or arithmetic on top of handbook rules (credits remaining, latest possible date, maximum allowed, ...).
- unanswerable: a plausible advising question that the handbook does NOT answer or explicitly defers elsewhere. The reference answer must say that the handbook does not specify it and name the office/website/document the handbook points to (if any). These test whether the assistant hallucinates."""

GENERATOR = """ROLE: Question Generator.

Write {n} new candidate benchmark items (question + reference answer) grounded in the handbook.
Focus area for this batch: **{bucket_name}** — handbook pages {pages}. The primary evidence for every
item must come from those pages; multi_hop items should additionally draw on other parts of the handbook.

What makes a good item
- It is something a real student, applicant or faculty advisor would ask an AI advising assistant. Write most
  questions in a natural first-person voice with the concrete details needed to answer them; vary the phrasing,
  length and persona. Never mention "the handbook", section numbers or page numbers in the question.
- It has exactly one defensible answer that follows from the handbook alone. If two careful readers could
  reach different answers, or the relevant passages are in tension with each other, do not write the item.
- It is self-contained: every fact about the asker's situation that the answer depends on is in the question.
- The reference answer is correct, complete and concise. It contains nothing that is not in the handbook, and
  it includes every condition or exception that changes the answer for this asker.
- key_points are the minimal set of facts a grader will require. Each must be atomic and checkable. Do not
  add nice-to-have detail.
- evidence quotes are copied character-for-character from the handbook (they are machine-verified) and
  together are sufficient to justify the answer. Give the page each quote is on.
- It is pointed: it asks for a verdict, a number, a deadline, a named form/office, or a short specific list.
  Avoid open-ended questions ("what do I need to know/do about X?", "what are the rules for X?") — they have no
  crisp reference answer. The answer addresses exactly what was asked and nothing more: no background, no
  neighbouring policies, no general eligibility recaps the asker did not ask about.
- No trivia: do not ask for URLs, phone numbers, room numbers, e-mail addresses, or lists of faculty names.
- Prefer questions where a plausible wrong answer exists (a nearby number, a rule for a different student
  group, an exception that is easy to miss). These are the questions that discriminate between systems.

Question types
{types}

Aim for roughly this mix within the batch (skip a type if the material does not support it well):
{mix}
Difficulty: about 30% easy, 45% medium, 25% hard. "hard" means multiple rules/exceptions or careful reading,
not obscurity.

Do not duplicate existing questions
A previous benchmark already covers the questions listed under OLD QUESTIONS, and this pipeline has already
produced the items under EXISTING ITEMS IN THIS AREA. A new item must not test the same fact with the same
answer as any of them, even reworded or wrapped in a scenario. Look for facts, exceptions, interactions
and situations those lists have not touched.{rejected_note}

OLD QUESTIONS
{old}

EXISTING ITEMS IN THIS AREA
{existing}

Output: a JSON array of exactly {n} objects with this schema, inside <json></json> tags and nothing else after it.
{schema}"""

SOLVER = """ROLE: Blind Solver.

You are an expert graduate-program advisor. Answer each question below using ONLY the handbook. You have not
seen any reference answers; your answers will be compared with them to detect wrong or ambiguous items.

For each question:
- Give the answer you would give the asker: bottom line first, then the conditions that matter (1-4 sentences).
- List the handbook pages you relied on.
- If the handbook does not answer the question, say so plainly (and say where the handbook points, if anywhere).
- If the question is ambiguous, is missing information needed to answer it, or the handbook is inconsistent on
  the point, explain that in "notes" — this is important signal, do not silently pick one reading.

QUESTIONS
{questions}

Output a JSON array inside <json></json> tags, one object per question:
{{"id": "...", "answer": "...", "pages": [..], "confidence": "high|medium|low", "notes": "ambiguity / missing info / inconsistency, else empty string"}}"""

FACT_CHECKER = """ROLE: Accuracy Reviewer (fact-checker).

Each item below has a question, a reference answer, key points, evidence quotes, and the answer an independent
blind solver gave without seeing the reference. Decide whether the reference answer is exactly right
according to the handbook. Be strict: a benchmark item with a wrong or debatable answer is worse than no item.

For each item, in order:
1. Re-derive the answer yourself from the handbook before trusting the reference.
2. Check every sentence of the reference answer and every key point. Each must be directly supported by the
   handbook; flag anything unsupported, overstated, imprecise (wrong number, wrong office, wrong student group),
   or anything from outside the handbook. Check all arithmetic.
3. Search the WHOLE handbook — including Sections 8-12 and the appendices — for other passages on the same
   subject that qualify, add an exception to, or contradict the reference answer. If a material
   condition/exception is missing from the answer, or the handbook is inconsistent on the point, the item
   cannot pass as is.
4. Compare with the blind solver's answer. If they disagree on substance, work out from the handbook who is
   right. If both readings are defensible, the question is ambiguous: it needs a revision that removes the
   ambiguity, or rejection.
5. Check the evidence: do the quotes actually establish the answer? `quote_found_on_pages` is a machine check
   of each quote; an empty list means the quote is NOT verbatim handbook text and must be fixed.
6. For "unanswerable" items, confirm the handbook really does not contain the requested information and that
   any redirect named in the answer is what the handbook says.

Scope rule (important for calibration)
- The reference answer only has to answer the question that was asked, for the asker described. Do NOT request
  additional background, general eligibility recaps or neighbouring policies. A "missing condition" counts only
  if leaving it out makes the answer wrong or misleading for this asker given the facts stated in the question.
- Conversely, claims in the answer or key points that go beyond what the question asks are grading noise:
  if they are wrong, that is an error; if they are right but extraneous, ask for them to be removed (revise).
- Reference answers should stay within about 80 words.

Verdicts
- "pass": answer and key points are fully correct and complete; nothing to change.
- "revise": the item is salvageable with a specific fix (state exactly what to change in the question,
  answer, key points or evidence).
- "reject": wrong beyond repair, hinges on inconsistent/unclear handbook text, or not answerable from the handbook.

ITEMS
{items}

Output a JSON array inside <json></json> tags, one object per item:
{{"id": "...", "my_answer": "your own one-sentence answer", "solver_agreement": "agree|partial|disagree",
  "unsupported_or_wrong": ["each problematic claim, with what the handbook actually says and the page"],
  "missing_conditions_or_conflicts": ["..."], "evidence_ok": true, "verdict": "pass|revise|reject",
  "fix": "precise instructions if verdict is revise, else empty string"}}"""

QUALITY_REVIEWER = """ROLE: Question Quality Reviewer (evaluation-design specialist).

The accuracy of the answers is checked by someone else. Your job is to decide whether each item is a GOOD
BENCHMARK QUESTION for an AI advising assistant. Judge each item against these criteria:

1. Clear and unambiguous: one reading, one gradeable answer. No vague scope ("what are the rules about X?").
2. Self-contained: includes every detail about the asker's situation that the answer depends on.
3. Realistic: something a student/applicant/advisor would actually ask; natural phrasing; does not mention
   the handbook's section or page numbers; not a reading-comprehension quiz.
4. Useful: tests policy knowledge or reasoning that matters for advising, not trivia (URLs, phone numbers,
   room numbers, name lists). Requires the handbook — not answerable from common sense alone.
5. Not leading: the question does not give away its own answer.
6. Focused: at most two closely related parts. Not a bundle of unrelated sub-questions.
7. Gradeable: the reference answer is direct, concise (about 80 words or fewer) and limited to what was asked; key_points are atomic, all necessary, jointly
   sufficient, and consistent with the answer (no key point that goes beyond what the question asks).
8. Labels: question_type and difficulty are accurate (definitions below). If they are wrong but the item is
   otherwise fine, pass it and supply corrected labels.

Question types
{types}

Verdicts: "pass" | "revise" (give a specific, minimal fix) | "reject" (not worth fixing).

ITEMS
{items}

Output a JSON array inside <json></json> tags, one object per item:
{{"id": "...", "scores": {{"clarity": 1-5, "realism": 1-5, "value": 1-5}}, "issues": ["..."],
  "verdict": "pass|revise|reject", "fix": "specific instructions if revise, else empty string",
  "question_type": "corrected or unchanged label", "difficulty": "corrected or unchanged label"}}"""

REVISER = """ROLE: Item Reviser.

The items below were sent back by reviewers. For each one, produce a corrected version that resolves EVERY
issue raised, re-checking the result against the handbook yourself. Keep the tested concept and the
asker's voice unless the fix requires changing them. Prefer the smallest change that resolves the issue: when an
answer is disputed because the question is too open, narrow the QUESTION so it has one crisp answer rather than
lengthening the answer. The revised answer must address only what the question asks and stay within ~80 words;
key points must be the minimal set a grader should require. Evidence quotes must be verbatim handbook text with the
correct page. If an item cannot be fixed into a question with exactly one defensible handbook answer, drop it.

ITEMS AND REVIEWER FEEDBACK
{items}

Output a JSON array inside <json></json> tags, one object per item. Either the full corrected item:
{{"id": "<same id>", "change_summary": "what you changed and why", <all fields of the item schema below>}}
or {{"id": "<same id>", "drop": true, "reason": "..."}}

Item schema:
{schema}"""

NOVELTY_SYSTEM = "You are a meticulous reviewer of evaluation datasets. Follow the task instructions exactly and reply in the requested format."

NOVELTY = """ROLE: Novelty Reviewer.

You guard a benchmark against duplicates. OLD QUESTIONS is a previously used evaluation set; the new
benchmark must not match it too closely. Each CANDIDATE comes with its nearest neighbours among items already
in the new pool (and among other candidates still pending).

Mark a candidate "duplicate" if it tests the same underlying fact or rule, with the same answer, as an old
question or a pool item — even if it is reworded, asked by a different persona, or wrapped in a thin
scenario. Test: could someone who knows only that one existing question and its answer fully answer the
candidate? If yes, it is a duplicate.

Mark it "novel" if answering it needs at least one material fact, exception or reasoning step that the
closest existing question does not cover. Sharing a topic, or sharing one fact among several that are needed,
is acceptable.

When two pending candidates duplicate each other, mark the weaker one as duplicate of the other (never both).

OLD QUESTIONS
{old}

CANDIDATES
{candidates}

Output a JSON array inside <json></json> tags, one object per candidate:
{{"id": "...", "closest_id": "id of the most similar old/pool/pending question, or null",
  "overlap": "what the two share and what the candidate adds", "verdict": "novel|duplicate"}}"""

AUDITOR = """ROLE: Final Auditor.

These items have passed generation, blind solving, fact-checking, quality review and de-duplication. You are
the last independent check before they are published as a benchmark with authoritative reference answers.
Assume nothing: earlier reviewers may have shared a blind spot.

For each item:
1. Read only the question first and work out the answer from the handbook yourself, noting the pages.
2. Then compare with the reference answer and each key point. Every claim must be supported by the handbook;
   every condition that changes the answer for this asker must be present; arithmetic must be right.
3. Actively look for a passage elsewhere in the handbook that would make a careful expert answer differently,
   and for a second reasonable reading of the question. Either one is a failure.
4. Confirm the key points are what a grader should require — none wrong, none beyond the question's scope.

Verdicts
- "pass": publishable exactly as is.
- "fix": substantively right but something specific must change (say exactly what).
- "fail": wrong, ambiguous, or dependent on inconsistent handbook text.

ITEMS
{items}

Output a JSON array inside <json></json> tags, one object per item:
{{"id": "...", "my_answer": "...", "pages": [..], "problems": ["..."], "verdict": "pass|fix|fail",
  "fix": "precise instructions if verdict is fix, else empty string"}}"""

JUDGE = """You are grading an AI academic-advising assistant against a reference answer that has been verified
against the official handbook.

QUESTION
{question}

REFERENCE ANSWER
{answer}

KEY POINTS (each must be conveyed for full credit)
{key_points}

ASSISTANT RESPONSE
{response}

Grade the response:
- For each key point decide whether the response conveys it (wording may differ; the substance must match).
- Note any statement in the response that CONTRADICTS the reference answer or key points. Extra detail that
  is merely not in the reference is not a contradiction.
- For questions whose reference answer says the handbook does not specify something, a response that invents
  a specific answer is a contradiction.

Label: "correct" = all key points conveyed and no contradiction; "partial" = at least one but not all key
points conveyed and no contradiction; "incorrect" = no key point conveyed, or any contradiction.

Output inside <json></json> tags:
{{"key_points_met": [true, false, ...], "contradictions": ["..."], "label": "correct|partial|incorrect", "rationale": "one sentence"}}"""


# ---------------------------------------------------------------------------------------------------
# Prompts for the big bank / final bank pipeline (pipeline/flow.py). The solver, fact-checker, quality
# reviewer and reviser prompts above are shared with it.

GENERATOR_BANK = """ROLE: Question Generator.

Write {n} new candidate benchmark items (question + reference answer) grounded in the handbook.

Where to look
The question bank should end up covering the whole handbook. The number of existing questions whose evidence
comes from each handbook page is:
{coverage}
Start from pages {pages}, which are thinly covered so far, and prefer facts, exceptions and interactions
that have few or no questions yet. You may draw on any other part of the handbook as well, and multi_hop
items should. If those pages hold no policy content (cover, table of contents, blank forms), use the nearest
pages that do.

What makes a good item
- It is something a real student, applicant or faculty advisor would ask an AI advising assistant. Write most
  questions in a natural first-person voice with the concrete details needed to answer them; vary the phrasing,
  length and persona. Never mention "the handbook", section numbers or page numbers in the question.
- It has exactly one defensible answer that follows from the handbook alone. If two careful readers could
  reach different answers, or the relevant passages are in tension with each other, do not write the item.
- It is self-contained: every fact about the asker's situation that the answer depends on is in the question.
- The reference answer is correct, complete and concise. It contains nothing that is not in the handbook, and
  it includes every condition or exception that changes the answer for this asker.
- key_points are the minimal set of facts a grader will require. Each must be atomic and checkable. Do not
  add nice-to-have detail.
- evidence quotes are copied character-for-character from the handbook (they are machine-verified) and
  together are sufficient to justify the answer. Give the page each quote is on.
- It is pointed: it asks for a verdict, a number, a deadline, a named form/office, or a short specific list.
  Avoid open-ended questions ("what do I need to know/do about X?", "what are the rules for X?") — they have no
  crisp reference answer. The answer addresses exactly what was asked and nothing more.
- No trivia: do not ask for URLs, phone numbers, room numbers, e-mail addresses, or lists of faculty names.
- Prefer questions where a plausible wrong answer exists (a nearby number, a rule for a different student
  group, an exception that is easy to miss). These are the questions that discriminate between systems.

Question types
{types}

Aim for roughly this mix within the batch (skip a type if the material does not support it well):
{mix}
Difficulty: about 30% easy, 45% medium, 25% hard. "hard" means multiple rules/exceptions or careful reading,
not obscurity.

Existing questions near these pages
These are already in the bank. Some overlap across the bank is acceptable, but do not simply rewrite one of
these; look for what they have not touched. Items marked REJECTED failed review for the stated reason; do not
produce variants with the same problem.
{existing}

(Batch {batch}.)
Output: a JSON array of {n} objects with this schema, inside <json></json> tags and nothing else after it.
{schema}"""

LABELER_SYSTEM = ("You label items in an evaluation dataset so that similar items can be found later. "
                  "Follow the task instructions exactly and reply in the requested format.")

LABELER = """ROLE: Labeler.

Each item below is a question about a policy document, with its verified reference answer and the document
passages it rests on. Describe what each item is really testing. Your labels are not shown to people: they
are turned into an embedding and used to measure how similar two items are, so two items that test the same
rule should get nearly the same label even if they are worded differently or wrapped in different scenarios,
and items that test different rules should get clearly different labels.

For each item give:
- "category": the part of the document / policy area it belongs to, in a few words of your own choosing
  (e.g. "MS thesis committee composition"). There is no fixed list.
- "theme": one sentence on what the question is getting at.
- "tests": the specific rule(s), number(s), exception(s) or procedure(s) a system must know to answer it,
  stated as facts, without the asker's story.
- "skill": the kind of work needed, in a few words (e.g. "single fact lookup", "apply a rule to a case",
  "combine two rules", "count credits", "recognise the document is silent").

ITEMS
{items}

Output a JSON array inside <json></json> tags, one object per item:
{{"id": "...", "category": "...", "theme": "...", "tests": "...", "skill": "..."}}"""

AUDITOR_BANK = """ROLE: Final Auditor.

These items have passed generation, blind solving, fact-checking and quality review. You are the last
automated check before they enter the final question bank with authoritative reference answers. Assume
nothing: earlier reviewers may have shared a blind spot.

For each item:
1. Read only the question first and work out the answer from the handbook yourself, noting the pages.
2. Then compare with the reference answer and each key point. Every claim must be supported by the handbook;
   every condition that changes the answer for this asker must be present; arithmetic must be right.
3. Actively look for a passage elsewhere in the handbook that would make a careful expert answer differently,
   and for a second reasonable reading of the question.
4. Confirm the key points are what a grader should require — none wrong, none beyond the question's scope.

There is no revision step after you. Choose exactly one verdict:
- "pass": you are confident it is correct, unambiguous and gradeable exactly as written. It goes into the
  final bank.
- "fail": you are confident it is wrong, ambiguous, or depends on inconsistent handbook text. It is discarded.
- "unsure": anything in between. Use this when your own answer differs from the reference but you cannot
  rule out that the reference is right, when the item is right in substance but something specific would
  need to change, or when the handbook wording leaves real doubt. A person will make the call, so explain
  the doubt precisely enough for them to decide quickly.
Do not fail an item merely because it is hard or because you needed several passages to solve it.

ITEMS
{items}

Output a JSON array inside <json></json> tags, one object per item:
{{"id": "...", "my_answer": "...", "pages": [..], "problems": ["..."], "verdict": "pass|fail|unsure",
  "for_reviewer": "if unsure: the one thing the person should check, and what you would do; else empty string"}}"""
