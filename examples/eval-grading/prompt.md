You are grading short-answer responses.

The input file `answers.jsonl` has one JSON object per line:

    {"id": "...", "question": "...", "reference": "...", "candidate": "..."}

For each row, compare `candidate` with `reference` for the question asked, and
give it a score:

- 2 — correct. The candidate agrees with the reference and adds nothing wrong.
- 1 — partly correct. The candidate is on the right track but incomplete,
  vague, or contains a minor error.
- 0 — wrong. The candidate contradicts the reference or answers a different
  question.

Use the same `id` for the row in the output. Keep each reason to one short
sentence.

Write `grades.jsonl` with one JSON object per row, in input order:

    {"id": "...", "score": 0, "reason": "..."}

The `score` is the number 0, 1 or 2. Do not write any other fields.

In `result.json`, report these metrics:

    {"mean_score": <mean of the scores, rounded to two decimals>, "n": <number of rows graded>}
