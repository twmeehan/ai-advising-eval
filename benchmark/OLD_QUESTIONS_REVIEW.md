# Review of the previous evaluation questions

The 50 questions in `ai-advising/backend/set11/evaluation_dataset.xlsx` (2026 handbook) were run through the same
blind solver, fact-checker and quality reviewer used for the new benchmark. Nothing was rewritten. The final auditor
was not run on this set.

| # | Question | Fact-checker | Quality reviewer |
|---|---|---|---|
| 1 | What are the four main application items listed for the regular Rutgers ECE MS program? | pass | revise |
| 2 | Do I need the GRE to apply to the ECE graduate program? | pass | pass |
| 3 | If my previous degree was taught in English, can I avoid submitting TOEFL, IELTS, or DET scores? | pass | revise |
| 4 | How many recommendation letters are required for a PhD application? | pass | pass |
| 5 | What is the difference between the thesis and non-thesis MS options? | revise | revise |
| 6 | How many courses do I need to take to receive an MS degree? | reject | reject |
| 7 | If my MS courses are 3 credits each, how many more coursework courses does the non-thesis option require than the thesis option? | pass | revise |
| 8 | How many concentrations are there for an MS degree? | pass | revise |
| 9 | Is Cybersecurity available as an MS specialization, and which specialization areas are available only for the PhD? | revise | revise |
| 10 | How many semesters of ECE Colloquium does an MS student have to complete? | pass | pass |
| 11 | Does the handbook specify how many seminars I must attend for ECE Colloquium, and where can I find the attendance requirements? | pass | pass |
| 12 | How many core and restricted elective courses do MS students generally need in a specialization? | pass | pass |
| 13 | How many ECE residency credits are required for the thesis and non-thesis MS options? | pass | pass |
| 14 | How many online Rutgers ECE courses can count toward the MS degree? | pass | pass |
| 15 | Can an online graduate course from outside the ECE department count toward my MS degree? | revise | pass |
| 16 | Can I replace a required core or elective course with a course that is not listed for my specialization? | revise | revise |
| 17 | What is the minimum size of an MS thesis committee, and who can serve on it? | pass | pass |
| 18 | How early do I have to give my final thesis draft to my committee before the defense? | pass | pass |
| 19 | How many faculty members have to approve my MS Technical Paper? | revise | pass |
| 20 | How many chances do I get to pass the MS Technical Paper evaluation? | pass | pass |
| 21 | What do I need to qualify for a for-credit internship as an MS student? | revise | revise |
| 22 | What is the maximum number of internship credits that can count for an MS student? | pass | pass |
| 23 | How long does the internship report have to be, and when is it due? | pass | pass |
| 24 | Can a non-thesis MS student use the internship report as the MS Technical Paper? | pass | pass |
| 25 | In which months does Rutgers confer graduate degrees? | pass | pass |
| 26 | How many credits count as full-time status for ECE graduate students? | pass | pass |
| 27 | Can I take fewer than 9 credits in my final semester and still be full-time? | pass | pass |
| 28 | Can a PhD student take only 6 credits while preparing for the qualifying exam? | pass | pass |
| 29 | How many total credits are required for the ECE PhD degree? | revise | pass |
| 30 | How are the 72 PhD credits divided between coursework and dissertation research? | pass | pass |
| 31 | What coursework must I complete before I am eligible for the PhD Qualifying Exam? | revise | pass |
| 32 | How late can I wait to take the PhD Qualifying Exam, and how many attempts do I get? | pass | pass |
| 33 | What is the minimum PhD proposal committee size, and how many members must be from ECE? | revise | revise |
| 34 | What are the membership rules for the PhD dissertation committee? | revise | revise |
| 35 | What are the key timing requirements before a PhD dissertation defense? | pass | revise |
| 36 | How many ECE graduate certificate programs are listed, and how many credits does each require? | pass | revise |
| 37 | How many courses are needed for each ECE graduate certificate? | pass | reject |
| 38 | For the Cybersecurity certificate, how many courses must come from List A and how many can come from List B? | pass | revise |
| 39 | Can I transfer a graduate course if I earned a B-? | pass | pass |
| 40 | Can I transfer a course that I took more than six years ago? | pass | pass |
| 41 | What are the maximum transfer-credit amounts for regular MS, PhD, and BS/MS students? | pass | pass |
| 42 | If I am in BS/MS and use the full 12 unused undergraduate credits toward the MS, can I finish every remaining MS credit before I officially become an MS student? | pass | pass |
| 43 | If an MS student has a 3.2 GPA but earns three C+ grades, are they still in good academic standing? | reject | revise |
| 44 | If a PhD student has a 3.6 GPA but receives two C+ grades, would the handbook place the student on probation? | pass | pass |
| 45 | What happens if I have more than one Incomplete grade? | revise | revise |
| 46 | How do the handbook's general MS low-grade limits compare with the automatic academic probation rule in Section 8.4? | revise | reject |
| 47 | What is the main difference between how TA and GA positions are funded and assigned? | revise | revise |
| 48 | How many Special Problems credits can count toward an MS degree versus a PhD degree? | pass | pass |
| 49 | How do the Systems and Controls course requirements differ between thesis and non-thesis MS students? | pass | pass |
| 50 | How do the Software Engineering restricted-elective requirements differ between thesis and non-thesis MS students? | revise | revise |

## What was flagged

### 1. What are the four main application items listed for the regular Rutgers ECE MS program?

**Reference answer:** For the regular MS program, Section 2.1 lists four main items: a bachelor’s degree in electrical and/or computer engineering or a similar program, accompanied by relevant transcripts; a personal statement; a curriculum vitae (CV); and three letters of recommendation.

**Quality reviewer: revise**
- Reads as a reading-comprehension quiz: asks to list items from a section; 'four main application items' leaks the count.
- Answer cites 'Section 2.1', which is a section reference.
- Low advising value: simple list lookup, though still handbook-dependent.

### 3. If my previous degree was taught in English, can I avoid submitting TOEFL, IELTS, or DET scores?

**Reference answer:** Possibly. An exception can be granted if the applicant completed at least three years of undergraduate study in English or earned a master’s degree taught in English. The applicant should first submit the application through the admissions portal, then contact the ECE Graduate Program Coordinator (ECEGradProgram@soe.rutgers.edu) to request the exception; it is not automatic.

**Quality reviewer: revise**
- Question is slightly vague: 'previous degree taught in English' does not say whether it is a bachelor's or master's, or how long; the answer depends on this (3 years undergrad or a master's), and it is also silent on being a non-native English speaker. The answer covers the conditions, so it is workable.
- Answer includes an email address, minor trivia but relevant to the procedure.
- Label: this is better classed as procedural/scenario than direct, but difficulty is acceptable.

### 5. What is the difference between the thesis and non-thesis MS options?

**Reference answer:** Both options require 30 credits and a minimum GPA of 3.0. The thesis option requires 24 coursework credits, 6 research credits, and a successfully defended thesis. The non-thesis option requires 30 coursework credits and a Technical Paper approved by at least three ECE Graduate Faculty members.

**Fact-checker: revise**
- The question asks broadly for 'the difference' between the options, but the answer covers only Section 3.1. The handbook also sets a residency difference that applies to every MS student: at least 15 ECE residency credits for thesis versus 21 for non-thesis, excluding 701/702 (p. 12). Leaving this out makes the answer incomplete for this question.
- Some specializations set different restricted-elective minimums by option: Systems and Controls and Computer Engineering require 3 for thesis and 4 for non-thesis; Software Engineering requires 3 (thesis) and 5 (non-thesis), with different List B caps (pp. 38–40). Because the question is open-ended, a 'complete' answer has no clear boundary.
- Minor tension on the Technical Paper approvers: Section 3.1 says 'at least three members of the ECE Graduate Faculty' (p. 11), while Section 3.4 says 'three ECE graduate faculty members, including the student's advisor' (p. 13). The answer follows 3.1, which is acceptable.

**Quality reviewer: revise**
- Open-ended 'difference' invites many valid answers; scope is vague.
- Answer is accurate in substance but includes shared facts; acceptable.

### 6. How many courses do I need to take to receive an MS degree?

**Reference answer:** It depends on the MS option and the credit value of each course. Assuming standard 3-credit courses, the non-thesis option requires 10 coursework courses (30 credits), while the thesis option requires 8 coursework courses (24 credits) plus 6 research credits and a defended thesis. Both also require two semesters of zero-credit ECE Colloquium. The 8 and 10 course counts are derived from the credit requirements and example schedules, not universal fixed course counts.

**Fact-checker: reject**
- Saying the 8/10 counts are 'derived from ... example schedules' is loose. The non-thesis 3-semester example (p. 16) shows 9 lecture courses plus a 3-credit for-credit internship (Special Problems), not 10 lecture courses. The counts follow from the credit totals in Section 3.1 under a 3-credit assumption that the handbook never states for individual courses.
- The handbook states no course count. The number depends on per-course credits, which the handbook does not give; on the option chosen; and on 1–3-credit Special Problems or internship registrations. The question has no single correct answer.
- Item old-07 already tests the only derivable content (the 3-credit assumption and the 30 vs 24 credits) with the assumption stated explicitly, so this item is redundant.

**Quality reviewer: reject**
- Ambiguous: the handbook does not specify a number of courses, only credits; the question has no stated credit assumption and the answer itself admits it is derived.
- Answer bundles several things (colloquium, thesis, derivation caveats) beyond what was asked and exceeds a concise length.
- Overlaps with old-07 (same arithmetic).

### 7. If my MS courses are 3 credits each, how many more coursework courses does the non-thesis option require than the thesis option?

**Reference answer:** The non-thesis option requires 30 coursework credits and the thesis option requires 24. The difference is 6 coursework credits, or exactly 2 additional courses if each is 3 credits. The thesis option instead includes 6 research credits.

**Quality reviewer: revise**
- Simple subtraction (30 - 24 = 6 credits, 2 courses); 'hard' is overrated.
- Slightly contrived but states its assumption, so self-contained.
- Answer adds the research-credit remark beyond what was asked.

### 8. How many concentrations are there for an MS degree?

**Reference answer:** There are eight listed MS specialization areas (the handbook's term for concentrations): Communications; Signal and Information Processing; Machine Learning; Systems and Controls; Computer Engineering; Software Engineering; Electronic Devices, Circuits and Systems; and Cybersecurity. Approved cross-cutting specializations are also possible.

**Quality reviewer: revise**
- 'Concentrations' is not the handbook's term (specialization areas); the answer has to translate it.
- Ambiguity: the intro lists ten areas overall, while MS offers eight (Networking and Computational Sensing are PhD-only). That distinction is the real value but is not made explicit in the question.
- The answer lists all names, which was not necessarily asked; the answer also adds cross-cutting option.
- 'hard' difficulty is overrated: a count lookup, with minor multi-hop reasoning about PhD-only areas.

### 9. Is Cybersecurity available as an MS specialization, and which specialization areas are available only for the PhD?

**Reference answer:** Yes. Section 1 identifies only Networking and Computational Sensing as PhD-only areas, and Appendix B.8 explicitly sets out MS coursework requirements for Cybersecurity. The two sections are consistent on Cybersecurity.

**Fact-checker: revise**
- The final sentence, 'The two sections are consistent on Cybersecurity', is commentary about the sources and does not answer the question. It is accurate but it is grading noise.

**Quality reviewer: revise**
- The reference answer cites 'Section 1' and 'Appendix B.8' and adds meta-commentary ('The two sections are consistent'). The question did not ask for this, and it reads like a reading-comprehension note.
- Both parts are answered directly in the Section 1 list of specialization areas (the Appendix B.8 check is a supporting detail). The item is a simple lookup, not 'hard'.
- The question has two closely related parts, which is acceptable.

### 15. Can an online graduate course from outside the ECE department count toward my MS degree?

**Reference answer:** No. Online courses taken outside the ECE department and short courses (such as winter break, spring break or two-week courses) are not eligible for MS degree coursework requirements. Up to four Rutgers ECE online courses, totaling up to 12 credits, may count.

**Fact-checker: revise**
- The sentences on short courses and on the four-course/12-credit allowance for Rutgers ECE online courses are correct (p. 12), but the question does not ask about them. They are extraneous grading noise.

### 16. Can I replace a required core or elective course with a course that is not listed for my specialization?

**Reference answer:** Yes, but the student must petition the ECE Graduate Program Office, explain the reason for the substitution, and include the thesis advisor’s endorsement when applicable.

**Fact-checker: revise**
- 'Yes' overstates the outcome. The handbook only allows a petition (p. 11, p. 35) and does not guarantee approval.
- The question does not say whether the student is MS or PhD. For PhD qualifying-exam coursework (p. 19, p. 44), Graduate Program Office approval must be obtained before enrolling, retrospective requests may not be entertained, research-advisor backing may be required, and the substitute must be a Rutgers ECE course. The reference answer gives only the MS rule, so it is incomplete or misleading for a PhD asker.

**Quality reviewer: revise**
- The question does not say whether the asker is an MS or PhD student, and the rules differ. The answer gives only the MS rule (petition to the Graduate Program Office, with the thesis advisor's endorsement if applicable).
- For PhD students, approval must come before enrolling, retrospective requests may be denied, and the substitute must be a Rutgers ECE course.

### 19. How many faculty members have to approve my MS Technical Paper?

**Reference answer:** Three ECE graduate faculty members must evaluate and approve the paper, including the student’s advisor. Typically, the course instructor serves as primary reader and the student identifies two additional ECE graduate faculty readers.

**Fact-checker: revise**
- The second sentence ('Typically, the course instructor serves as primary reader and the student identifies two additional ECE graduate faculty readers') goes beyond the question, which only asks how many. It also sits awkwardly next to 'including the student's advisor'. If the instructor plus two additional readers make three, the handbook never says where the advisor fits (p. 13; p. 55). This adds grading noise and imports an unresolved tension in the handbook.
- Section 3.1 (p. 11) says 'at least three'; Section 3.4 (p. 13) says 'three'. These are consistent, but the answer could reflect the 'at least' wording.

### 21. What do I need to qualify for a for-credit internship as an MS student?

**Reference answer:** The program is open to thesis and non-thesis MS students. Students must be enrolled full-time, maintain a cumulative GPA of at least 3.0, and complete at least two semesters of coursework before applying unless they are in the BS/MS program (eligible as early as the first summer after the BS degree). The internship must be full-time, related to their area of study, last at least 10 weeks, and receive ECE Graduate Program Office approval before it begins.

**Fact-checker: revise**
- Section 8.2 (p. 28) makes students with Incomplete (IN) grades ineligible for for-credit internships. The question asks what is needed to qualify, so leaving this out makes the eligibility list incomplete and could mislead a student who holds an IN grade. The blind solver included it.

**Quality reviewer: revise**
- The answer is incomplete. The handbook also says students with Incomplete (IN) grades are not eligible for for-credit internships, and this is omitted.
- Because that rule comes from a separate section, the question is partly multi_hop, not a single-passage list.
- 'Hard' is overstated for what is mostly a list of requirements.
- The question is broad ('what do I need'), so the expected completeness is unclear.

### 29. How many total credits are required for the ECE PhD degree?

**Reference answer:** The PhD requires a minimum of 72 credits and a GPA of at least 3.5.

**Fact-checker: revise**
- The GPA clause ('a GPA of at least 3.5') is correct (pp. 18, 19, 27). The question only asks about total credits, so it is extraneous grading noise.

### 31. What coursework must I complete before I am eligible for the PhD Qualifying Exam?

**Reference answer:** Students must complete five specialization-specific courses: four from the core and restricted elective lists with a combined GPA of at least 3.75, and one mathematics elective with a grade of B+ or higher. They should aim to finish within their first three semesters and must finish no later than the end of the fifth semester. Appendix C provides the specialization-specific lists and requirements.

**Fact-checker: revise**
- 'four from the core and restricted elective lists' repeats the generic Section 4.1 wording (p. 19). Appendix C does not match it. Most areas (C.1–C.6, C.8, C.9) have only a core list and require exactly 4 Core courses. C.7 Computer Engineering (p. 49) and C.10 EDCS (p. 51) require exactly 3 Core + 1 Restricted Elective. The generic phrasing misleads a CE or EDCS student, who cannot freely mix core and elective courses.
- Section 4.1's '4 from core and restricted elective lists' conflicts with Appendix C's '4 Core courses' for most areas.
- In CE and EDCS, transfer credits cannot count toward the prerequisites. Such students replace transferred core courses with additional restricted electives (pp. 49, 51). The asker's area is not stated, so this is material.

### 33. What is the minimum PhD proposal committee size, and how many members must be from ECE?

**Reference answer:** At least four members, including the research advisor; at least three must be Full or Associate Members of the ECE Graduate Faculty. The committee may include one or two members from outside the ECE Graduate Faculty.

**Fact-checker: revise**
- The question asks how many members must be 'from ECE', but the answer reports membership in the ECE Graduate Faculty. Per A.1 (p. 34), that faculty also includes people from other departments. So 'from ECE' and 'ECE Graduate Faculty member' are not the same thing. The handbook uses 'primary appointment in the ECE Department' as a separate criterion for the dissertation committee (p. 24), and Section 4.3 has no such rule for the proposal committee.
- The question's wording could be read as asking about primary ECE appointment, which the proposal section does not address. The solver raised the same concern.

**Quality reviewer: revise**
- Question asks 'how many members must be from ECE' but the handbook says at least three must be Full or Associate Members of the ECE Graduate Faculty (not simply 'from ECE'); wording is slightly mismatched with the answer.
- Answer includes the extra sentence about one or two outside members, which goes beyond what was asked.
- Labeled medium but is a single-passage lookup of two facts; the question_type would be direct.

### 34. What are the membership rules for the PhD dissertation committee?

**Reference answer:** At least four members: the research advisor (a Full ECE Graduate Faculty member and chair), at least two additional Full or Associate ECE Graduate Faculty members, and at least one person outside the ECE Graduate Faculty. At least two faculty members must have their primary appointment in ECE. A member from outside Rutgers requires School of Graduate Studies approval, supported by a CV and rationale submitted to the ECE Graduate Program Office.

**Fact-checker: revise**
- 'Membership rules' is too broad. It can reasonably cover the change-of-membership rules, which the solver included and the reference left out. Changes after formation can be made only by the GD, and only if a member cannot serve or the topic changes; otherwise the SGS Dean must approve (p. 24).
- It can also cover carry-over from the proposal committee: members confirmed by the end of the year after the qualifying exam automatically join the dissertation committee (p. 23).
- The handbook is inconsistent on changes. Section 4.2.1 (p. 22) says removing initial members requires only GD approval. Section 4.4.1 (p. 24) limits GD changes to inability to serve or a topic change and sends all other changes to the SGS Dean.
- The handbook does not say whether the advisor counts toward the two primary-ECE-appointment faculty. This is not an issue as long as the answer does not take a position on it.

**Quality reviewer: revise**
- Scope is vague ('membership rules'), so many answer elements are possible; not a single gradeable answer.
- Reference answer bundles four or five separate rules (size, chair, faculty tiers, outside member, core-faculty count, SGS approval for external members), well over the two-part limit and about 80+ words.
- Note also that the handbook elsewhere (4.3) says the proposal committee may have one or two outside members, while dissertation requires at least one non-ECE-Graduate-Faculty person; not an issue per se but shows the need for narrowing.

### 35. What are the key timing requirements before a PhD dissertation defense?

**Reference answer:** Submit the complete dissertation to both the committee and the ECE Graduate Program Office at least three weeks before the defense; send the defense scheduling application to the Graduate Program Office at least three weeks before the defense; and publicly announce the defense at least one week in advance.

**Quality reviewer: revise**
- 'Key timing requirements' is vague about scope; the answer lists three items but the question does not signal how many.
- Three-part answer exceeds the two-part focus limit.
- Mixing lead times for the draft, the scheduling form and the public announcement; a procedural framing would be more natural.

### 36. How many ECE graduate certificate programs are listed, and how many credits does each require?

**Reference answer:** There are three: Cybersecurity requires 12 credits, Machine Learning requires 12 credits, and Socially Cognizant Robotics requires 9 credits.

**Quality reviewer: revise**
- Phrased as a reading-comprehension question ('how many are listed'); a student would ask which certificates exist and their credit loads.
- Overlaps heavily with old-37 (credits vs. courses for same certificates); near duplicate.
- Difficulty 'medium' is too high for a single-passage lookup.

### 37. How many courses are needed for each ECE graduate certificate?

**Reference answer:** Cybersecurity and Machine Learning each require 4 courses (12 credits), while Socially Cognizant Robotics requires 3 courses (9 credits).

**Quality reviewer: reject**
- Near duplicate of old-36; the course count is just credits divided by three and adds no new reasoning.
- Single-passage lookup labeled medium.

### 38. For the Cybersecurity certificate, how many courses must come from List A and how many can come from List B?

**Reference answer:** The certificate must include at least 2 courses from List A, and no more than 2 courses from List B.

**Quality reviewer: revise**
- Wording 'how many must come from List A and how many can come from List B' is ambiguous without stating minimum vs. maximum; answer handles this but the question is a little leading.
- Appendix D says at least two from List A and at most two from List B, and the certificate totals four courses (Section 5); the implied 'at least 2 from A, up to 2 from B' leaves combinations unaddressed, such as 4 from A, which the question does not test.
- Single-fact lookup labeled medium.

### 43. If an MS student has a 3.2 GPA but earns three C+ grades, are they still in good academic standing?

**Reference answer:** No. Section 8.4 says that accumulating 3 grades of C+ or below automatically triggers academic probation for an MS student, even if the overall GPA remains above 3.0.

**Fact-checker: reject**
- The reference presents the probation outcome as settled. Section 8 (p.27) contradicts it: 'no more than three grades of C or C+ may be counted... Students who exceed these limits... will be placed on academic probation,' so a third C+ stays within the limit.
- The dismissal thresholds also conflict: p.27 says any further grade beyond the limit leads to a dismissal recommendation, while p.29 says 4 such grades lead to a committee review.
- The probation threshold for MS students is contradictory between Section 8 (p.27) and Section 8.4 (p.29). The blind solver flagged this correctly.

**Quality reviewer: revise**
- The handbook is in tension here. Section 8 says no more than three C/C+ grades may count and that exceeding the limit brings probation (a fourth grade). Section 8.4 lists three grades of C+ or below as an automatic trigger. The reference answer states the 8.4 reading as settled and never mentions the conflict.
- 'Good academic standing' is not defined in the handbook.
- The answer cites a section number, which is unnatural.

### 45. What happens if I have more than one Incomplete grade?

**Reference answer:** A student with more than one IN grade has one semester to reduce the count to one or zero; otherwise further course registration is prohibited until all IN grades are addressed. Students with IN grades are ineligible for TA/GA/Fellowship support, for-credit internships or practical training, and graduation. An IN must be resolved within one semester or the student must request conversion to a Permanent Incomplete (PIN).

**Fact-checker: revise**
- The last sentence is accurate but is the general rule for a single IN (resolve within one semester or convert to PIN). It does not answer the 'more than one' question and is extraneous (p. 28).
- Section 8.4 (p. 29): 'Obtaining 3 Incomplete grades in a single semester' automatically triggers academic probation. This is directly relevant to a student with multiple INs and is omitted.
- Section 8.4 (p. 29): an IN not addressed in the immediate next semester is a potential probation trigger.
- Context only, no change required: G.2.2 (p. 59) allows OPT with no more than one IN, and only if it is from the immediately preceding semester. This is consistent with the answer for a student holding more than one IN.
- Context only, no change required: the program will not endorse degree applications for students with more than two PINs (p. 28).

**Quality reviewer: revise**
- The question is vague about scope ('what happens').
- The answer bundles unrelated consequences: funding ineligibility, graduation block, PIN conversion and the multiple-IN rule.
- The answer is longer than needed and goes beyond the one-sentence ask.

### 46. How do the handbook's general MS low-grade limits compare with the automatic academic probation rule in Section 8.4?

**Reference answer:** Section 8 permits no more than three C/C+ grades to count toward the MS degree and says exceeding the grade limit leads to probation. Section 8.4 explicitly lists three grades of C+ or below as an automatic probation trigger. These statements concern related but distinct rules (degree credit counting versus probation), and their threshold wording creates a potential ambiguity. Do not infer that three low grades are safe; Section 8.4 expressly triggers probation at three, and clarification should be sought from the ECE Graduate Program Office if needed.

**Fact-checker: revise**
- Calling the passages 'related but distinct rules (degree credit counting versus probation)' is misleading. The Section 8 'Grade Limitations' paragraph (p. 27) is itself a probation rule: 'Students who exceed these limits by receiving grades of C+ or below will be placed on academic probation.' Both passages set probation thresholds and they conflict.
- 'Do not infer that three low grades are safe; Section 8.4 expressly triggers probation at three' picks one side of an unresolved inconsistency and so papers over it.
- Scope wording differs: Section 8 counts 'C or C+' grades, while Section 8.4 counts 'C+ or below'.
- Dismissal thresholds also differ: Section 8 says any further grade beyond the limit initiates a dismissal recommendation, while Section 8.4 says 4 such grades trigger a committee review for possible dismissal.

**Quality reviewer: reject**
- The question cites 'Section 8.4' and asks the assistant to compare handbook passages, which is a reading-comprehension meta-question rather than something a student would ask.
- The reference answer hedges and tells the student to ask the office, so it is not cleanly gradeable.
- The underlying conflict (three versus a fourth low grade) is better tested through a concrete scenario such as old-43.

### 47. What is the main difference between how TA and GA positions are funded and assigned?

**Reference answer:** TA hiring and assignment decisions are made by the Department Chair; individual faculty cannot independently hire TAs. GAs are funded through individual faculty research grants, and interested students should contact faculty directly. Both positions are for full-time graduate students and provide a stipend, tuition and fee remission, and health insurance for appointments of at least 10 months.

**Fact-checker: revise**
- The third sentence (full-time eligibility, stipend, tuition and fee remission, health insurance for appointments of 10+ months) is correct per p. 30 but extraneous to the funding/assignment question. It is grading noise.
- The handbook does not state how TAs are funded. The question's 'funded' framing for TAs can only be answered through the hiring process, so the question should be reworded slightly to avoid inviting unsupported claims (for example, 'department-funded').

**Quality reviewer: revise**
- 'Main difference' is loosely scoped.
- The answer includes shared features of both roles (stipend, remission, insurance) that the question did not ask about.
- The answer never states who funds TAs, so it does not fully answer 'funded'.

### 50. How do the Software Engineering restricted-elective requirements differ between thesis and non-thesis MS students?

**Reference answer:** All Software Engineering MS students must take at least three core courses. Thesis students need at least three restricted electives, with at most two from List B; non-thesis students need at least five restricted electives, with at most three from List B. If Programming Methodology I or II is missing from the undergraduate transcript, the missing course(s) must be completed with Graduate Director approval and do not count toward ECE residency.

**Fact-checker: revise**
- The final sentence on Programming Methodology I/II (332:252, 332:351) is accurate (p. 40), but it is a remedial requirement that applies equally to both options. The question asks only about restricted-elective differences, so the sentence is extraneous grading noise.
- The opening sentence on 'at least three core courses' is correct (p. 40) but is also outside the question, which asks only about restricted electives.

**Quality reviewer: revise**
- The reference answer goes beyond the question. The question asks only about restricted-elective differences between thesis and non-thesis students. The answer also covers the core-course minimum and the remedial Programming Methodology I/II rule, which is unrelated to the thesis/non-thesis comparison.
- The difficulty label 'hard' is too high. Both numbers come from one short paragraph in the Software Engineering specialization section, with no cross-section reasoning or arithmetic.
- The question does not name the MS degree level or the Appendix B context, but 'Software Engineering restricted-elective' makes the intent clear, so this is a minor point.
- No question_type label is given. The item is a single-source comparison lookup, so 'direct' fits.
