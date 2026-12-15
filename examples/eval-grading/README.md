# Example: grade short answers

A runnable end-to-end job: six synthetic short-answer rows in
[`data/answers.jsonl`](data/answers.jsonl), a grading prompt in
[`prompt.md`](prompt.md), and `grades.jsonl` as the expected output. The worker
scores each candidate answer 0, 1 or 2 against its reference and reports the
mean score in `result.json`.

The rows are made up for this example. They hold no personal data, and the mix
of right, partly right and wrong candidates exercises the full range of scores.

## Run it

Submit the job (an alias keeps the wake out of your main inbox flow):

```bash
gemini-work-bridge --recipient "$GEMINI_BRIDGE_WAKE_RECIPIENT" submit --data-dir examples/eval-grading/data --task-type eval-grading --prompt-file examples/eval-grading/prompt.md --expected-output grades.jsonl:jsonl
```

Note the `job_id` it prints, then poll and fetch:

```bash
gemini-work-bridge status <job_id>          # exit 3 while pending, 0 when done
gemini-work-bridge fetch <job_id> --out out/
```

`out/grades.jsonl` holds one `{"id", "score", "reason"}` object per row, and
`out/result.json` reports `{"mean_score", "n"}` in `metrics`.

## Build the data file from Python

[`data/answers.jsonl`](data/answers.jsonl) was written with `write_jsonl` from
the package. The same call works for your own records:

```python
from gemini_work_bridge import write_jsonl

rows = [
    {"id": "q1", "question": "...", "reference": "...", "candidate": "..."},
    {"id": "q2", "question": "...", "reference": "...", "candidate": "..."},
]
write_jsonl(rows, "examples/eval-grading/data/answers.jsonl")
```
