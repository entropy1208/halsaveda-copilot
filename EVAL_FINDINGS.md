# Evaluation findings

What testing HälsaVeda showed, including what didn't work. In short: **the scores looked good while real problems stayed hidden. Reading the actual text and answers found them.**

Earlier, longer notes are in this file's git history.

## 1. A perfect score hid missing content

**Found:** retrieval scored 100% (the right article was in the top 5 for all 34 test questions). But the scraper had collected only three of the site's six sections, and 596 of 1,820 pages, about a third, were never fetched.

**Why the score missed it:** the test questions were written from the same incomplete data.

**Fix:** all six sections are scraped, and the run stops if one is empty.

## 2. Medical text was lost without any error

| Cause | Effect |
|---|---|
| Stored text was cut at 1,000 characters | The model saw incomplete text for most chunks |
| The parser skipped fact boxes as clutter | 25 pages lost content, including how to stop severe bleeding |
| A rule removed text repeated across pages | Sections such as "When do I get my results?" vanished from pages |

**Fix:** an audit compares the original pages with the parsed text and the chunks, and lists everything left out.

## 3. Chunks mixed diseases

**Found:** text was split by length, so one chunk could end with the rubella rule and continue with scarlet fever.

**Fix:** split by the page's own headings. Semantic chunking wasn't needed: only 68 of 30,513 sections were too long for one chunk.

**Did search improve?** Not measurably. With equal amounts of text, a review of the retrieved evidence for 34 questions gave:

| | Old index | New index |
|---|---|---|
| Evidence answers the question | 26 | 28 |
| Unclear | 1 | 1 |
| Partial, wrong or missing | 7 | 5 |

The new index was better on 4 questions and the old one on 2 (p ≈ 0.69). The clear gain is coverage: the new index can answer about interpreters and first aid.

*The review was done with an AI assistant, from quoted evidence rather than the full text.*

## 4. The LLM judge approved a wrong rule

**Found:** for "How long should my child stay home with rubella?", the old index returned the measles page (up to 5 days). The right answer is at least 8. The judge gave it full marks because the quote was real. The app itself said it didn't know.

**Lesson:** checking that a quote exists is not enough. It must be about the right condition.

## 5. The model mixed up birth control pills

**Found:** the app called progestin-only pills "combination pills". No score caught it.

**Fix:** the prompt defines each pill type, and `safety_check` asks nine risky questions three times each.

**The check was wrong too:** its first version passed an answer with the right numbers on the wrong pills. That answer is now a test case.

**Model choice:** `gpt-4o-mini` invented steps for combined pills. `gpt-6-luna` said the source didn't include them, so it was chosen. In one of three runs, it left out the time limits.

## 6. What didn't work

- **Agent with retries:** on one question, searching again made the answer worse. Not deployed.
- **Fine-tuned Llama 3.1 8B:** the question used to test it was also in its training data, so the good result proves nothing. Not deployed.
- **A larger embedding model:** the top-5 score rose from 94% to 100%, but with 34 questions that isn't statistically significant (p = 0.50).

## Known limits

- Only 34 test questions, all in English and drafted by an LLM.
- The safety check covers nine questions and catches only known mistakes.
- No clinician has reviewed the answers.
- Search can still rank a similar condition first. A reranker is the next thing to try.
- The agent and the older eval scripts use `gpt-4o-mini`, which OpenAI retires on 14 January 2027.
