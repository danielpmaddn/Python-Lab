# 0002 · Log File Analyzer

## Overview

Log File Analyzer summarizes explicitly supplied local logs in one pass. It
reports severity, recurring error messages, activity over time, and matches
against optional literal rules. The CLI reads log sources without modifying them.

## Problem and requirements

Administrators and developers often need to answer basic questions about a log
before investigating individual lines. Which errors recur? When did activity
increase? Which lines match a known failure pattern? The tool answers these
questions even when some lines are malformed or one of several inputs fails.

## Installation

From the repository root, with Python 3.11 or newer:

```sh
cd applications/0002-log-analyzer
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

On Windows, create the environment with `py -m venv .venv` and use
`.venv\Scripts\python.exe` and `.venv\Scripts\log-analyzer.exe` or activate
it with the script for your shell. The application uses the standard library at
runtime.

## Usage

Run these commands from the application directory against the supplied synthetic logs:

```sh
log-analyzer examples/application.log --rules examples/rules.json
python -m log_analyzer examples/python.log --input-format python --input-timezone UTC
log-analyzer examples/syslog.log --input-format syslog --syslog-year 2027 \
    --input-timezone UTC --rules examples/rules.json
log-analyzer examples/structured.jsonl --input-format jsonl --format json
log-analyzer - --input-format plain < examples/application.log
log-analyzer examples/application.log examples/application.log --severity ERROR \
    --bucket minute --format csv --output timeline.csv
```

The first example selects four records, including one warning and two repeated
database errors. The database rule reaches its threshold of two. The last
command deliberately lists the same source twice and counts it twice.

## Inputs and formats

Supply 1–128 source paths in the desired processing order. Use `-` once for
standard input. Regular files named with a `.gz` suffix (case-insensitive) are
decompressed as they are read. Standard input expects decompressed bytes.
The reader accepts strict UTF-8 without a byte-order mark, LF, CRLF or CR
line endings, mixed endings, and a final line without a terminator. Empty
and whitespace-only decoded lines are skipped. Oversized lines are counted once
and drained to their terminator so processing can resume at the next line.

Choose one format per invocation with `--input-format`:

| Format | Accepted layout and extracted fields |
|---|---|
| `generic` (default) | `TIMESTAMP LEVEL MESSAGE`, with spaces or tabs separating fields. An empty message is allowed. |
| `python` | `TIMESTAMP - LOGGER - LEVEL - MESSAGE`, with literal delimiters, a single-token logger and severity, and an optional empty message after the final delimiter. |
| `jsonl` | One object on each line. Required fields are string `timestamp`, nonblank string `level`, and string `message`. Optional `service` and `host` are nonempty strings or null. Optional `pid` is an integer from 0 to 2³¹−1 or null. Extra fields are ignored. Duplicate object keys, NaN and Infinity tokens, and top-level arrays are rejected. |
| `syslog` | `Mon DD HH:MM:SS HOST PROGRAM[PID]: MESSAGE`, an RFC 3164-style subset with English month abbreviations and an optional PID from 0 to 2³¹−1. No priority prefix or full syslog framing. Severity is unavailable. |
| `plain` | The original decoded message with only its line terminator removed. Timestamp and severity are unavailable. |

ISO timestamps use a calendar date, `T` or a space, and `HH:MM:SS`. They accept
one to six fractional digits introduced by a period or comma, followed by `Z`
or a signed `HH:MM` offset. A timestamp without an offset requires
`--input-timezone UTC` or a fixed offset such as `--input-timezone=-05:00`.
Filter timestamps always require their own explicit offset. Traditional syslog
requires both `--syslog-year` and `--input-timezone`. The same supplied year and
offset apply throughout an invocation. UTC conversion makes events comparable
across offsets, including events crossing midnight. Leap seconds, named time
zones, daylight-saving inference and the unknown offset `-00:00` are unsupported.

Records include source label, one-based line number, parser format, message,
and nullable timestamp, severity, service, host, and process ID. Python logger
names and syslog program names populate the service field. Severity is
case-insensitive. `WARN` becomes `WARNING`, and `FATAL` becomes `CRITICAL`.
Recognized levels are TRACE, DEBUG, INFO, NOTICE, WARNING, ERROR, CRITICAL,
ALERT, and EMERGENCY. Unrecognized level strings become `UNKNOWN`. An absent
level is reported separately as `MISSING`.

## Filters and ranking

| Option | Behavior |
|---|---|
| `--severity LEVEL` | Repeat for any listed level. Accepts aliases, `UNKNOWN`, and `MISSING`. |
| `--start TIMESTAMP`, `--end TIMESTAMP` | Inclusive UTC-normalized bounds. Excludes records without timestamps. |
| `--contains TEXT` | Case-sensitive literal substring match. |
| `--service NAME`, `--host NAME` | Exact case-sensitive match. Records with missing fields are excluded. |
| `--source LABEL` | Repeat to match any exact supplied source spelling, including `-`. |
| `--bucket minute\|hour\|day` | UTC-aligned intervals. Defaults to hour. |
| `--top N` | Display at most N retained keys per ranked table. Defaults to 10 and accepts 1–4096. |

Different filter types combine with AND. Per-source, severity, time, frequency,
and rule statistics describe selected records. Source filters affect event
selection while all explicitly supplied inputs are processed.

## Statistics and limits

`lines = parsed + malformed + skipped` for lines the reader delivered. Parsed
records include plain-text records. The report counts requested sources, even
failed sources, and counts one operational input error per failed source
occurrence. Missing timestamps are counted separately for all parsed records and
for selected records. Earliest and latest are calculated across all selected
timestamped records, regardless of their input order or bucket retention.
The reported span is their difference in seconds, or null when both are absent.

Error counts and message rankings use ERROR, CRITICAL, ALERT, and EMERGENCY.
Message keys use exact equality with no normalization. Ranked tables sort by
descending count, then ascending key. Time buckets are half-open UTC intervals
starting at the reported time. Only observed keys are kept, and the retained
buckets are sorted chronologically. Missing timestamps contribute to neither
the range nor the timeline.

| Resource | Default | Limits |
|---|---:|---|
| `--max-line-bytes` | 65,536 | 1–1,048,576 decompressed bytes per line, excluding terminator |
| `--max-keys` | 256 | 1–4096 per error message, service, and host table |
| `--max-buckets` | 1024 | 1–4096 observed time buckets |
| `--samples` | 3 | 0–20 parse-error references and separately 0–20 examples per rule |

The first eligible distinct keys and buckets are retained in input order.
Existing keys continue to receive exact counts after capacity is reached.
Events for other keys or buckets count toward explicit omission totals.
Keys longer than 512 characters are omitted from the ranked tables. The
`undisplayed_keys` field counts retained keys hidden by `--top`, separately from
`omitted_events`. Under saturation, the ranking describes the retained
population. A frequently occurring late key can be absent. The severity and
source tables, input totals, time range, and rule counts remain exact for the
records processed. There is no distinct count for omitted keys.

## Rules

Pass `--rules examples/rules.json` to load a UTF-8 JSON array with up to 32
objects and a 64 KiB file limit. Each object has unique `id`, `description`,
and case-sensitive literal `contains` strings. Optional `severity` and
`service` further restrict matches. Optional positive integer `threshold`
defaults to 1. Text fields must be nonblank and at most 512 characters.
Duplicate keys are rejected. Configuration is validated before reading log sources.

Every selected event is evaluated against each configured rule. Counts are
exact even below threshold. Reports preserve configuration order and identify
whether each threshold was reached. Samples provide message, source, line, and
UTC timestamp when available. Messages in samples are clipped to 256 characters
with an explicit flag. Counts are global across selected sources and cover the
observed input interval. A match is an observed pattern for investigation and
requires independent evidence before an incident can be verified.

## Reports and exit status

`--format text` displays processing counts, rankings, buckets, and rule
evidence. `--format json` emits UTF-8 JSON with `schema_version: 1`. The top-level
sections are `processing`, `filters`, `statistics`, `severity_counts`,
`frequent_errors`, `services`, `hosts`, `source_counts`, `time_range`,
`timeline`, `rules`, `parse_errors`, and `input_errors`. UTC values use ISO
8601 with six fractional digits and a `Z` suffix. Unavailable values are null.
The `processing.partial` flag means a source-level failure. The
`processing.strict_failed` flag indicates that strict mode encountered malformed
lines. Ranked, timeline and sample omissions are reported in their respective
sections. Strings are JSON-escaped for machine consumption.

`--format csv` emits just `bucket_start_utc,events,errors` in chronological
order. These fields contain generated timestamps and numeric counts, so log
messages and other untrusted text never appear as spreadsheet cells. Check
standard error and exit status for input failures, malformed lines, and omitted
buckets. A timestamp-free result yields a header only.

Reports go to standard output unless `--output PATH` is supplied. Diagnostics
go to standard error. New report files use exclusive creation. `--overwrite`
allows atomic replacement of an eligible single-link regular report file and
rejects input and rules collisions, including aliases and redirected standard
input. The output parent must exist. A failed write to a new file can leave a
partial report.

| Code | Meaning |
|---|---|
| 0 | Analysis and report completed. Lenient mode counts individual malformed lines and continues. |
| 1 | At least one source failed, output failed, or `--strict` encountered malformed lines. |
| 2 | Arguments or rule configuration were invalid. |

A source-level failure, including invalid or truncated gzip, preserves lines
already delivered and processing moves to later sources. Strict mode still
completes the scan and attempts to write its report. Parse-error diagnostics
group counts by category, with limited source and line references in JSON.
Oversized and invalid UTF-8 lines are malformed in every format. Skipped
whitespace-only lines do not cause failure.

## Architecture and complexity

`inputs.py` handles binary streams and logical line boundaries.
`parsing.py` recognizes the selected format and normalizes timestamps and
fields into `models.Record`. A regular parser returns the same record type as
plain mode, so filters, aggregators and rules can use normalized fields
independently of the original layout. `analysis.py` coordinates per-record
processing and keeps bounded aggregates. `rules.py` validates configuration
and matches literal patterns. `reporting.py` formats summaries and handles
explicit report paths. `cli.py` controls arguments, diagnostics, and status.

For N logical lines and B uncompressed input bytes, scanning and UTF-8 decoding
read O(B) bytes. Format recognition, JSON decoding, datetime conversion, and
key hashing add work proportional to the corresponding bounded line fields,
subject to the standard-library decoder's numeric and nesting limits. Fixed
regexes parse the known layouts. R rules add up to R literal substring checks
per selected record, so both the number of selected messages and their lengths
affect CPU time. Compressed inputs add decompression and integrity-check work,
and their decompressed size determines line-processing cost.

Tracking exact frequencies for all D distinct messages would require O(D) keys.
Each ranked table keeps at most K eligible keys, and the timeline at most H
observed buckets. Expected dictionary lookups are constant-time after hashing.
Report sorting costs O(K log K) per ranked table and O(H log H) for buckets,
assuming unit-cost key comparisons. With per-list sample cap S, retained
evidence is O((R + 1)S) samples. Input buffering is bounded by the configured line
size and fixed read chunks, plus decoder state, bounded source bookkeeping,
the aggregate tables, and the rendered summary. String lengths, serialized
report size and the chosen limits affect actual memory use.

## Performance measurements

See [the benchmark procedure and measurements](benchmarks/README.md) for
the measured 10,000-, 100,000-, and 1,000,000-line workloads and a
high-cardinality comparison.

## Testing

```sh
python -m pip install -e '.[dev]'
python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

Tests exercise the packaged entry points, temporal and rule boundaries, gzip
failures, simulated permissions, report-path aliases, and incremental
processing with bounded reads and high-cardinality data. The existing CI
matrix runs both PythonLab applications on Linux with Python 3.11 and 3.14.

## Privacy, security, and limitations

Logs stay local. The tool reads explicitly named inputs and uses literal
matching against configured text. The text report quotes untrusted strings to
escape terminal control characters. JSON may still contain sensitive message
and path data when decoded. Handle exported reports as you would the source logs.

Actively changing files can yield inconsistent results. Output checks assume
trusted directories and cannot prevent concurrent hostile changes to paths.
Shell redirection can truncate a file before the application starts. A single
invocation uses one parser and processes one physical line per record, so mixed
formats and multiline tracebacks require preprocessing. There is no record
export. Decompression is incremental, but a small compressed file can still
require substantial processing time. Validation was performed on Linux.

## Future improvements

Potential extensions include parser selection per source, configurable
multiline recognition, streaming selected-record export, and a second-pass
frequency mode for users who need exact rankings across high-cardinality logs.
