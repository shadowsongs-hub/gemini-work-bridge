# <Job title>

<!-- Fill every section. The worker sees only this brief and data/. -->

## Goal

<What question the job answers, and what decision the answer feeds. One
paragraph.>

## Inputs

<One block per file under data/. For each: what one row or line is, where it
came from, and the time range or group it covers.>

### data/<file>

| Column | Meaning | Unit or values |
|---|---|---|
| <column> | <meaning> | <unit, or every enum value with its meaning> |

## Message and event types

<Only when the data holds system-generated entries. One row per type.>

| Type | How to recognise it | Counts toward |
|---|---|---|
| <type> | <exact prefix or field value> | <metric, or "none"> |

## Known incidents and confounders

<Outages, partial windows, migrations, mix changes. Say how to treat each one.
Write "none known" if there are none.>

## Metrics

<One row per metric. Direction says which way is better and why.>

| # | Metric | Definition | Direction |
|---|---|---|---|
| 1 | <name> | <exact formula, grouping and filter> | <lower is better: reason> |

## Not computable from this bundle

<Metrics the question asks for but the bundle cannot answer, and why. The
worker reports them as not computable. Write "none" if there are none.>

## Method

<How to process the inputs. For inputs over about 4 MB: parse with code
execution, stream line by line, list any file that could not be opened.>

## Outputs

Write these plain text files to outbox/<job_id>/. Do not create Google Docs.

- `<name>.<ext>`: <exact structure: table columns or JSON keys>

In `result.json` put these read-proof metrics in `metrics`:

- `<rows_read_x>`: rows loaded from data/<file>
- `<files_read>`: files opened, out of <N>
- `<cross_check>`: <one number the caller can recompute>
