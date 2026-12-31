# Evaluation

I checked three things in December 2026: is all the text there, does the search find the right part of it, and are the answers safe?

| Check | Result |
|---|---|
| Compared all 1,553 articles with the original pages | No unexplained missing text |
| Asked 34 test questions and reviewed the text the search found | 28 had the answer, 5 were partial or wrong, 1 was unclear |
| Asked 9 risky questions, 3 times each | No wrong medical facts in the answers reviewed. One left out important time limits |

I used an AI assistant to review the search results and the answers.

## What I learned

Good search scores can hide missing data. Some articles had lost whole sections, and I only noticed by reading the stored text next to the original page. A script now checks this.

An AI judge can't be trusted alone. It once accepted a rule about measles as the answer to a question about rubella.

## What's still weak

- 34 questions is a small test set, and they're all in English.
- The search sometimes prefers a similar condition over the right one.
- No doctor has reviewed the answers.

## Running the checks

From `backend/`:

```bash
python -m ingestion.audit          # missing text
python -m eval.compare_indexes     # search
python -m eval.safety_check        # risky questions
```
