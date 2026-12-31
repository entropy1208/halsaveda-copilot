# Evaluation

A health assistant can fail in three ways: the information was never collected, the search doesn't find it, or the answer misstates it. HälsaVeda is tested for each one separately, so that a problem can be traced to its cause.

## Results

*December 2026*

| Question | Method | Result |
|---|---|---|
| Is the data complete? | Automated comparison of all 1,553 articles with the original pages | No unexplained missing text |
| Does the search find the right information? | Review of the text retrieved for 34 test questions | 28 found, 5 partial or incorrect, 1 unclear |
| Are the answers safe? | Nine high-risk questions, each asked three times | No incorrect medical facts in the answers reviewed. One answer left out important time limits |

The high-risk questions cover topics such as severe bleeding, missed contraceptive pills and supporting someone with suicidal thoughts. An AI assistant was used to review the search results and the answers.

## What the evaluation changed

**Missing content.** Search scores looked fine while some articles had lost whole sections. Reading the stored text next to the original pages revealed it. The pipeline was corrected, and an audit now checks every article.

**Unreliable automated grading.** An AI judge accepted a rule about measles as the answer to a question about rubella. Automated scores are now used to find problems, and the evidence is read before drawing conclusions.

**Incomplete answers.** Some answers left out advice on when to seek care, or gave a rule without its exceptions. The system now retrieves both deliberately.

## Limitations

- The test set is small and in English only.
- The answers have not been reviewed by a clinician.
- The search can still rank a similar condition above the correct one.

## Next steps

1. Have a clinician review the high-risk answers.
2. Expand the test set and add questions in Swedish.
3. Improve the ranking of closely related conditions.

## Running the evaluation

From `backend/`:

```bash
python -m ingestion.audit          # Data completeness
python -m eval.compare_indexes     # Search quality
python -m eval.safety_check        # Answer safety
```
