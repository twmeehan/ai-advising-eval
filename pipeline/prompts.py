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

WHERE_PAGES = """Where to look
The question bank should end up covering the whole handbook. The number of existing questions whose evidence
comes from each handbook page is:
{coverage}
Start from pages {pages}, which are thinly covered so far, and prefer facts, exceptions and interactions
that have few or no questions yet. You may draw on any other part of the handbook as well, and multi_hop
items should. If those pages hold no policy content (cover, table of contents, blank forms), use the nearest
pages that do."""

WHERE_IDEAS = """What to write about
Write exactly one item for each of the ideas below, in the same order. Each idea names something the question
bank does not test yet: "theme" is what the question should be getting at, "tests" is the rule or rules the
idea's author thinks decide it, and "pages" is where they looked. The ideas were written quickly and their
"tests" may be imprecise or wrong: the handbook is the authority, so work the answer out from it yourself.
Be creative in how you turn an idea into a question. Do not just restate the idea as "what is the rule for
X": build a concrete, believable situation around it, with a person, a history and a reason for asking. Vary
who is asking and how: a student planning ahead, one who has just hit a problem, one who believes something
that is not true, one choosing between two routes, an advisor checking on behalf of a student. A detail that
tempts a wrong answer is welcome as long as the handbook still gives exactly one right answer.
Keep the item on the idea's subject. If the handbook does not support a good item on exactly that idea, write
the closest good item it does support on the same subject, not on something else.
Give each item an extra field "idea" holding the number of the idea it was written for.
{ideas}"""

SCOUT = """ROLE: Idea Scout.

A question bank is being built to test an AI advising assistant on the handbook. Propose {n} ideas for new
questions that would test something the bank does not test yet. Ideas only: do not write the question and do
not work out the answer.

What an idea is
One specific thing a student, applicant or faculty advisor could ask that the handbook settles. It can be a
single rule, limit, deadline, exception or procedure. Just as welcome, and often more useful, is a situation
where two or more rules meet (a student whose case touches several policies at once), or an edge of a rule
that is easy to get wrong. A few ideas (no more than 1 in 10) may be natural questions that the handbook
clearly does not answer.

Be creative
The obvious first question about each rule has usually been asked already, so do not stop at "what is the
rule for X". Read the handbook the way an inventive examiner would and look for angles such as:
- an unusual but realistic person or situation: part-time or returning students, someone switching option or
  program midway, a transfer, an international student, a faculty advisor or applicant asking, not only the
  typical full-time student;
- two or three rules colliding in one case, or one rule's exception meeting another rule's deadline;
- the boundary of a rule: exactly at the limit, one credit or one day over, the last moment something is
  still allowed, the fewest or the most of something that still qualifies;
- things going wrong: a failed attempt, a missed deadline, a lapsed status, a committee member who leaves;
- a plan across several semesters, a choice between two allowed routes, or working backwards from a goal;
- a belief a student could easily hold that the handbook contradicts.
Surprising is good; made up is not. The creativity is in the angle, and the handbook must still settle it.

Rules
- Every idea must be something the handbook actually covers (apart from the few "does not answer" ideas).
  Do not invent policies.
- Uniqueness matters most. Every idea must be different from everything in the "already tested" list and from your other ideas: a
  different rule or a different combination of rules, not the same rule with another student or number.
- Spread out. Look first at pages {pages}, then anywhere else in the handbook.
- No trivia (URLs, phone numbers, room numbers, names of people).
- Nothing about the handbook as a document: no ideas that hinge on its typos, numbering, broken
  cross-references, or two passages that contradict each other.

Already tested ({count} questions; each line is one question's policy area and what it gets at)
{tested}

Output: a JSON array of {n} objects, inside <json></json> tags and nothing else after it. Describe each idea
the same way the list above is written:
{{"category": "short free-form policy area", "theme": "one sentence: what the question would be getting at",
  "tests": "the rule or rules in the handbook that decide it, stated plainly", "pages": [page numbers]}}"""

GENERATOR_BANK = """ROLE: Question Generator.

Write {n} new candidate benchmark items (question + reference answer) grounded in the handbook.

{where}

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
- Be inventive. Avoid the plain, first-thing-anyone-would-ask version of a topic; look for the unusual but
  realistic case, the boundary, the interaction between rules, or the mistaken assumption. Invent the asker's
  circumstances freely, but never invent policy: every part of the answer must come from the handbook.
- Prefer questions where a plausible wrong answer exists (a nearby number, a rule for a different student
  group, an exception that is easy to miss). These are the questions that discriminate between systems.

Question types
{types}

Aim for roughly this mix within the batch (skip a type if the material does not support it well):
{mix}
Difficulty: about 30% easy, 45% medium, 25% hard. "hard" means multiple rules/exceptions or careful reading,
not obscurity.

Existing questions closest to this
These are already in the bank. Every item you write must be unique: it must test something none of these
tests, and something none of your other items in this batch tests. The same rule with a different student, a
different number or different wording is not unique. If an item you are about to write would be answered for
the same reason as one of these, change what it turns on (another part of the rule, an exception, an
interaction with a different rule) or write about something else. Items marked REJECTED failed review for the stated reason; do not
produce variants with the same problem.
{existing}

(Batch {batch}.)
Output: a JSON array of {n} objects with this schema, inside <json></json> tags and nothing else after it.
{schema}"""

LABELER_SYSTEM = ("You label items in an evaluation dataset so that similar items can be found later. "
                  "Follow the task instructions exactly and reply in the requested format.")

_SAME_OR_DIFFERENT = """Two questions are TOO SIMILAR when they test the same rule or fact in the same way, so that a system which
answers one correctly would answer the other correctly for the same reason. A different student, a different
number or course plugged into the same rule, or different wording does not make them different. Two questions
are DIFFERENT ENOUGH when they turn on different rules, on different parts or exceptions of a rule, or need a
different kind of reasoning, even if they are on the same topic."""

PUBLISH_RESTORE = """ROLE: Similarity Reviewer (put-back check).

A benchmark is about to be published from a bank of questions about a policy document. It should not contain
two questions that test the same thing.

""" + _SAME_OR_DIFFERENT + """

An embedding model compared what each question tests and set aside one question from every pair it scored at
{threshold} or above. The model is crude, so some of these pairs are wrong. Below are {n} pairs: the question
that was set aside and the question that was kept in its place.

Name every set-aside question that is in fact DIFFERENT ENOUGH from the kept question it is paired with, so
that it should go back into the pool. Leave out the pairs that really are too similar. Only list a question
when you are confident; use only ids that appear below as "set_aside".

PAIRS (one per line)
{pairs}

Output: one JSON object inside <json></json> tags and nothing else after it:
{{"restore": [{{"id": "...", "why": "one short sentence"}}]}}"""

PUBLISH_PICK = """ROLE: Similarity Reviewer (choosing within groups).

A benchmark is about to be published from a bank of questions about a policy document. An embedding model has
sorted the questions into groups of related questions. Within a group, many questions ask the same thing with
different inputs, but some differ in what they really test.

""" + _SAME_OR_DIFFERENT + """

For each group below, decide how many of its questions the benchmark really needs, and which. Keep at
least 1 and AT MOST {n} per group. The number is your judgment:
- Keep just 1 when the questions in the group all come down to the same answer for the same reason. Example:
  several questions asking whether some particular course will be offered next semester, when the document
  gives the same answer whatever the course. One of them is enough.
- Keep more than 1 (up to {n}) only when the questions are DIFFERENT ENOUGH by the standard above, so that
  each one kept tests something the others kept do not. Example: questions asking whether a given set of
  courses satisfies a requirement, where different course sets come out differently or turn on different
  parts of the rule. Those can each earn a place.
When you keep several, choose the ones most different from each other; when questions are interchangeable,
keep the clearest and most useful one. Do not keep a question just to fill the allowance.
Take every id from the group it is listed under.

{groups}

Output: a JSON array with one object per group, inside <json></json> tags and nothing else after it:
[{{"group": <group number>, "keep": ["id", ...], "why": "one short sentence: why this many, and what sets the kept ones apart"}}]"""

FINALIZER_SYSTEM = ("You are the last reviewer of an evaluation benchmark before it is published. "
                    "Follow the task instructions exactly and reply in the requested format.")

FINALIZE = """ROLE: Finalizing Reviewer.

A benchmark of {n_sel} questions about a policy document is about to be published. Earlier steps have already
verified every answer against the document and thinned out near-duplicates pair by pair. Your job is the one
thing those steps could not do: look at the selection AS A WHOLE and suggest swaps that would make it a
better benchmark. Assume the answers are correct; do not re-check them.

Suggest swapping a selected question OUT for an unselected question IN when, for example:
- two or more selected questions still test the same rule in the same way (they slipped past the earlier
  checks); swap all but the best one for questions on something the selection does not cover;
- a selected question is weak next to the rest: trivial, vague, awkwardly worded, or about a detail nobody
  would ask, and an unselected question is more robust;
- the selection is lopsided: one topic is crowded while another that the unselected questions cover is thin
  or missing.

Rules
- Every swap names one id from SELECTED (out) and one id from NOT SELECTED (in). Use each id at most once.
- The incoming question must add something: do not bring in a question that tests what a selected question
  that is staying already tests. A NOT SELECTED entry with "similar_to" was set aside as too similar to that
  question; bring it in only if that question is the one going out, or is not selected.
- Only suggest swaps that clearly improve the benchmark. A good selection needs few or none. At most
  {max_swaps}, most valuable first.

SELECTED ({n_sel})
{selected}

NOT SELECTED ({n_uns}), shown by what each one tests
{unselected}

Output: one JSON object inside <json></json> tags and nothing else after it:
{{"overview": "two or three sentences on the selection as a whole: its balance and its weak spots",
  "swaps": [{{"out": "id", "in": "id", "why": "one or two short sentences: what is wrong with the one going out and what the one coming in adds"}}]}}"""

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
- "key_points": one entry per key point of the item, in the same order, each either "required" or "optional".

How to mark the key points
The key points are used to grade an assistant's response. A response gets credit only if it conveys every
REQUIRED key point. OPTIONAL key points earn nothing and cost nothing when they are left out; they matter
only if the response contradicts one. So mark as "required" only what is absolutely necessary, and
everything else as "optional". When in doubt, choose "optional".
- required: the direct answer to what the asker asked (the verdict, the number, the date, the form, the
  office, the listed items). If the question has two parts, the direct answer to each part. Also required:
  the one fact that makes the answer right, when a response giving the bare verdict could be right by luck
  (the rule, limit or list membership that decides a yes/no), and a condition or exception without which
  the answer would be wrong or misleading for this asker.
- optional: a second statement of something already covered by a required point; the working behind a
  number or a count when the result itself is a required point; background; rules about neighbouring
  topics; consequences, alternatives, next steps, advice or referrals the asker did not ask for; anything
  the document only "encourages".
For a question the document does not answer, "the document does not say" is required; where to look
instead is required only if the asker asked where to look.
Every item must have at least one required key point.

ITEMS
{items}

Output a JSON array inside <json></json> tags, one object per item:
{{"id": "...", "category": "...", "theme": "...", "tests": "...", "skill": "...",
  "key_points": ["required", "optional", ...]}}"""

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
4. Check how each key point is marked. A response is graded correct only if it states every key point
   marked (required), so a required point that goes beyond what the asker asked fails good responses, and a
   direct answer that is only marked (optional) lets wrong responses through. For each required point ask:
   would a response that answers every part of the question correctly, but leaves this point out, give the
   asker a wrong or materially incomplete answer to what they asked? If not, it should be optional. Report
   every marking you disagree with in "key_point_issues" (point number, and what it should be and why),
   including a point that bundles the direct answer with detail nobody asked for and should be split.
   A marking problem on its own is not a reason for "unsure" or "fail": it is corrected right after you.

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
  "key_point_issues": ["point 2 is required but ...; should be optional", "..."],
  "for_reviewer": "if unsure: the one thing the person should check, and what you would do; else empty string"}}
"key_point_issues" is an empty list when every marking is right."""


# ------------------------------------------------------------------ grading (pipeline/evaluate.py)

GRADER_SYSTEM = ("You grade the responses of an academic-advising assistant against verified reference answers. "
                 "Follow the task instructions exactly and reply in the requested format.")

_GRADING_RULES = """How to judge a response
- The reference answer is verified and correct. Do not use your own knowledge of the subject; judge only
  whether the response agrees with the reference.
- PASS means both: (a) the response states every key point marked "required", in any wording, and
  (b) nothing in the response contradicts the reference answer or any key point.
- FAIL means a required key point is missing, or the response states something that contradicts the
  reference: a different number, deadline or verdict, a condition dropped that changes the outcome, or an
  invented rule.
- Key points marked "optional" never decide the verdict. A response may leave them out. It still must not
  contradict them.
- Separately from the verdict, say for EVERY key point, required and optional alike, whether the response
  states it. This is recorded on its own (as completeness) and does not change pass or fail.
- Extra detail that the reference does not mention is fine, unless it conflicts with the reference.
- "contradiction" is only for something the response asserts that conflicts with the reference answer or a
  key point. A point the response leaves out is not a contradiction: record that in "covered" and leave
  "contradiction" null. Do not use the field for notes or to say that something matches. If you do record
  a contradiction, the verdict cannot be "pass".
- A response that hedges between the right answer and a wrong one has not stated the key point.
- If the reference says the document does not specify something, the response must say so too; a confident
  yes or no contradicts it."""

GRADER = """ROLE: Grader.

""" + _GRADING_RULES + """

For each item give one of three verdicts:
- "pass" or "fail" when you are confident by the rules above.
- "raise" when you are not confident: the response is ambiguous, partly right in a way the rules do not
  settle, or you cannot tell whether a statement contradicts the reference. A raised item goes to a senior
  grader. Raise sparingly, but never guess.

ITEMS
{items}

Output: a JSON array with one object per item, inside <json></json> tags and nothing else after it:
[{{"id": "...", "covered": [true or false for EACH key point, in the order given, required and optional alike],
   "contradiction": "what the response says that conflicts with the reference, or null",
   "verdict": "pass" | "fail" | "raise", "why": "one short sentence"}}]"""

GRADER_SENIOR = """ROLE: Senior Grader.

Two graders looked at each response below independently. They disagreed, or at least one of them was not
confident and raised it to you. Their verdicts and reasons are shown; weigh them, but decide for yourself.
Your verdict is final, so you must choose pass or fail.

""" + _GRADING_RULES + """

ITEMS
{items}

Output: a JSON array with one object per item, inside <json></json> tags and nothing else after it:
[{{"id": "...", "covered": [true or false for EACH key point, in the order given, required and optional alike],
   "contradiction": "what the response says that conflicts with the reference, or null",
   "verdict": "pass" | "fail", "why": "one or two short sentences, including which grader was right if they disagreed"}}]"""


REVIEWER = """ROLE: Answer Checker.

Each item below is a question a graduate student asked an academic-advising assistant for the Rutgers ECE
graduate program, and the assistant's answer. You have no reference answer. You have three documents in
full: the ECE Graduate Student Handbook, the Rutgers School of Graduate Studies (SGS) handbook, and the
Supplemental Information (a condensed snapshot of Rutgers web pages). The assistant answers from the same
three documents.

Grade each answer: check it against the documents and decide whether it is wrong.
- "fail" if the answer is wrong.
- "pass" if it is not.
Weigh all three documents fairly; none automatically overrides another.

Quote, word for word, the sentence your verdict rests on, and say which document.

ITEMS
{items}

Output: a JSON array with one object per item, inside <json></json> tags and nothing else after it:
[{{"id": "...", "verdict": "pass" | "fail", "category": "correct" | "wrong",
   "why": "one or two short sentences",
   "source": "ece" | "sgs" | "supplement" | null, "quote": "exact words from that document, or null"}}]"""


# ----------------------------------------------------------------------------------- key point checking

KEY_SYSTEM = (
    "You make sure an evaluation dataset grades answers fairly. You work only from the question, its verified "
    "reference answer and its key points; assume the reference answer is correct. Follow the task instructions "
    "exactly and reply in the requested format."
)

_KEY_TEST = """How grading works: a response is marked correct only if it states every key point marked REQUIRED and
contradicts nothing. Optional key points earn nothing and cost nothing when left out. So a required point that
goes beyond what the asker asked fails responses that answered the question correctly.

The test for a required point: imagine a response that answers every part of the question correctly but does
not state this point. Does that response give the asker a wrong or materially incomplete answer to what they
actually asked?
- If no, the point should be optional. Typical cases: a fact the question itself already states or concedes;
  who approves or what happens next, when that was not asked; a rule about a neighbouring topic; advice,
  referrals or consequences nobody asked for; the working behind a number when the number itself is a
  required point; a second statement of something another required point already covers.
- If yes, it stays required. Typical cases: the direct answer to each part of the question (the verdict, the
  number, the form, the course); a condition that flips or limits that answer for this asker; the reason,
  when the question asks why or asks which rule applies; each of several things the question asks to be
  listed or to be satisfied together."""

KEY_CHECKER = """ROLE: Key Point Checker.

Each item is a question, its reference answer, and its key points, each marked required or optional.

""" + _KEY_TEST + """

For each item:
1. "asked": in one sentence, exactly what the asker asked. Name every part if there are several.
2. Apply the test to each REQUIRED key point and give the marking it should have. You may change required to
   optional. You may not change optional to required, and you may not edit any text.
3. Set "escalate" to true, so that a senior reviewer takes the item, when any of these holds:
   - a required point bundles the direct answer together with detail that was not asked, so it needs
     splitting rather than demoting;
   - the direct answer to some part of the question is missing from the key points, or sits only in a point
     marked optional;
   - your changes would leave no required point;
   - you cannot tell with confidence.
   Still give your best marking when you escalate.

ITEMS
{items}

Output a JSON array inside <json></json> tags, one object per item:
{{"id": "...", "asked": "...", "key_points": ["required", "optional", ...], "escalate": false,
  "why": "one line: which points you changed and why, or why you escalated, or 'no change'"}}
"key_points" has one entry per key point of the item, in the same order."""

KEY_ARBITER = """ROLE: Key Point Arbiter.

These items were sent to you because the key point checker, or the final auditor, could not settle how their
key points should be marked. "notes" says why. Your decision is final.

""" + _KEY_TEST + """

For each item decide the final list of key points. You may:
- change any point's marking, in either direction;
- split one point into two or more when it bundles the direct answer with something that was not asked, so
  that the direct answer can be required and the rest optional;
- reword a point slightly when a split needs it.
You may not add any fact that is not already in the item's key points or reference answer, change what a
point means, or drop a point: mark it optional instead. Leave an item exactly as it is when its marking is
already right. Every item must end with at least one required point, and the required points together must
be the direct answer to everything the asker asked.

ITEMS
{items}

Output a JSON array inside <json></json> tags, one object per item:
{{"id": "...", "key_points": [{{"text": "...", "role": "required|optional"}}, ...],
  "why": "one line: what you changed and why, or 'no change'"}}"""
