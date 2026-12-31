# Evaluation

## How it is tested

| Check | Question it answers |
|---|---|
| `python -m ingestion.audit` | Is any page or text missing? |
| `python -m eval.compare_indexes` | Does search find text that answers the question? |
| `python -m eval.safety_check` | Are answers right where a mistake could hurt someone? |
| `pytest` | Does the code work? |

## Results (December 2026)

- **Data:** 1,553 articles from all six main sections of 1177.se. The audit found no unexplained missing text.
- **Search:** the evidence found answered 28 of 34 test questions. 5 were partial or wrong, and 1 was unclear. Reviewed with an AI assistant.
- **Safety:** nine risky questions, such as severe bleeding, rubella and missed birth control pills, asked three times each. No wrong medical facts were found in the answers reviewed. One answer about pills left out the time limits.

## Main lessons

- Test for missing content, not only for good search results.
- Read the answers. Automatic scores can approve a wrong one.
- Splitting by headings keeps similar conditions apart.

## Limits

- The test set is small and in English only.
- No clinician has reviewed the answers.
- Search sometimes ranks a similar condition first.
