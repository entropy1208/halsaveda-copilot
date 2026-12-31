# Evaluation

HälsaVeda is evaluated at three levels: completeness of the data, quality of retrieval, and safety of the answers.

## Results

*December 2026*

| Area | Method | Result |
|---|---|---|
| **Data** | Automated comparison of the original pages with the stored text | No unexplained missing text in 1,553 articles |
| **Retrieval** | Review of the evidence retrieved for 34 test questions | 28 answered, 5 partial or incorrect, 1 unclear |
| **Safety** | Nine high-risk questions, each asked three times | No incorrect medical facts found in the answers reviewed. One answer omitted relevant time limits |

The retrieval review was carried out with an AI assistant.

## Key insights

- **Completeness needs its own test.** Good retrieval scores do not reveal content that was never collected.
- **Automated scores are not enough.** An LLM judge can approve an answer about the wrong condition, so answers are also read in full.
- **Document structure matters.** Splitting by headings keeps information about similar conditions apart.

## Limitations

- The test set is small and in English only.
- The answers have not been reviewed by a clinician.
- Retrieval can rank a similar condition above the correct one.

## Running the evaluation

Run from `backend/`:

```bash
python -m ingestion.audit          # Data completeness
python -m eval.compare_indexes     # Retrieval quality
python -m eval.safety_check        # Answer safety
```

The automated tests need the development dependencies:

```bash
pip install -r requirements-dev.txt
pytest
```
