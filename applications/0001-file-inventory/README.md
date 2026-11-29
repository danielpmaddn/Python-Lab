# 0001 · File Inventory

## Overview

File Inventory is a read-only command-line tool for examining directory contents.
It walks a directory and reports file metadata and aggregate apparent sizes. An
explicit output path lets the CLI write the report to a file.

## Problem statement

A directory listing provides limited insight into a tree's contents. An
administrator or developer may need to find the largest files, compare file
types, or feed a filtered inventory into another tool without opening the files.

## Features

- Recursive metadata collection for regular files with relative paths.
- Extension and inclusive size filters, deterministic sorting, and aggregate statistics.
- Text summaries, structured JSON, and CSV file records.
- Partial results when the operating system prevents parts of the scan.

## Installation

Use Python 3.11 or newer. From the repository root, run:

```sh
cd applications/0001-file-inventory
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

On Windows, create the environment with `py -m venv .venv` and use
`.venv\Scripts\python.exe` and `.venv\Scripts\file-inventory.exe` directly,
or activate it with the script for your shell. File Inventory has no third-party
runtime dependencies.

## Usage

```sh
file-inventory ./documents
python -m file_inventory ./documents --format json
file-inventory ./documents --format csv --output inventory.csv
file-inventory ./documents --extension pdf --extension .TXT
file-inventory ./documents --min-size 1024 --max-size 1048576
file-inventory ./documents --sort size --descending
```

## Command-line reference

| Argument | Behavior |
|---|---|
| `DIRECTORY` | Directory to scan. A symbolic link or Windows reparse point as the final root component is rejected. Ancestor components are resolved normally. |
| `--format {text,json,csv}` | Select the report format. Defaults to text. |
| `--output PATH` | Write UTF-8 to the given path. Defaults to standard output. The parent directory must exist. |
| `--overwrite` | With `--output`, permit replacing an existing single-link regular file outside the resolved scan root. |
| `--extension EXT` | Include a suffix. Repeat to match any listed suffix. An empty string selects extensionless files. |
| `--min-size N`, `--max-size N` | Inclusive nonnegative byte limits. A minimum above the maximum is invalid. |
| `--sort {path,size,modified}` | Sort by case-sensitive relative path (default), apparent bytes, or modification time. |
| `--descending` | Reverse the primary sort. Size and modification ties always use ascending relative path. |
| `--help`, `--version` | Display help or the installed version. |

A suffix is the final dot-separated segment after leading dots. For example,
`archive.tar.gz` has extension `gz`, `.env.local` has extension `local`, and
`.env` and `name.` have an empty extension. Suffixes and selectors use Unicode
case folding. Selectors accept one optional leading dot. Wildcards are
not interpreted. Embedded dots, path separators, whitespace, and NUL characters
are invalid in selectors. Combine extension and size conditions to narrow the
selection.

## Example output

Generate synthetic data from a shell with the package installed:

```sh
example_dir=$(mktemp -d)
mkdir "$example_dir/archive"
printf '%s' 'hello' > "$example_dir/notes.txt"
printf '%s' 'abc' > "$example_dir/archive/data.csv"
: > "$example_dir/README"
file-inventory "$example_dir"
python -m file_inventory "$example_dir" --format json --sort size --descending
```

Illustrative text output for the first command:

```text
File Inventory
Files included: 3
Directories visited: 2
Total apparent bytes: 8
Average bytes: 2.67
Largest file: 'notes.txt' (5 bytes)
Smallest file: 'README' (0 bytes)
Files excluded by filters: 0
Entries skipped: 0
Scan errors: 0
By extension:
  (none): 1 files, 0 bytes
  'csv': 1 files, 3 bytes
  'txt': 1 files, 5 bytes
```

## How it works

The scanner walks the tree with `os.scandir` and inspects metadata without
reading file contents. It filters each regular file before retaining a structured
record. It then sorts the records and calculates aggregate sizes and counts.

The directory count includes the root and every directory successfully opened
for enumeration, even if iteration later fails. A stable symlink, Windows
reparse point, or special entry such as a FIFO counts as skipped. Filtered
regular files and filesystem errors have independent counts. File totals,
average, extrema, and extension groups describe the selected records from the
accessible tree. Empty selections have no mean or extrema. Equal-size extrema
use the first relative path in ascending order.

JSON contains `scan` (filters, sort, and completion status), `summary`, `files`,
and `errors`. CSV contains a header and zero or more file records with fields
`relative_path,name,extension,size_bytes,modified_utc`. Paths use forward slashes.
The modification time is ISO 8601 UTC with six fractional digits and a `Z`
suffix. Sorting uses the full reported nanosecond value. JSON escapes Unicode
in the serialized output and decodes to the original strings. On POSIX,
undecodable filename bytes represented internally by surrogate escapes are
written as backslash escapes in text or CSV.

## Architecture

- `inventory.py` defines records, validates filters, scans the filesystem, and
  calculates summary statistics. Its `scan()` function is callable independently.
- `reporting.py` renders reports and handles explicit report-file writes.
- `cli.py` parses arguments, writes diagnostics, and determines the exit status.
  `__main__.py` delegates to the same entry point.

## Design decisions

Metadata is sufficient for size, type, and time, and it avoids reading
content or opening special files. Structured records let all output formats
share the same scan results. JSON preserves nested aggregates and errors. CSV
uses a single flat record schema for spreadsheet or data pipeline imports.
Apparent bytes are file lengths. Hard links can count the same data more than
once, and sparse allocation, compression, and filesystem block sizes all affect
physical storage independently.

## Error handling

| Exit code | Meaning |
|---|---|
| 0 | Complete scan and report, or successful help/version request. |
| 1 | Operational failure or incomplete scan. |
| 2 | Invalid command-line arguments. |

A missing or invalid root prevents the scan. During traversal, an inaccessible
directory, disappearing entry, or metadata failure is recorded and the scan
continues where possible. An opened directory may contribute some entries before
an iteration error. Partial reports contain the results collected so far.
Diagnostics go to standard error. JSON exposes detailed errors and a completion
flag. For CSV, use the exit status and standard error to detect partial output.

## Complexity and performance considerations

For E encountered entries and R retained records, traversal and aggregation
take O(E + R) in-memory work, apart from sorting. Filesystem calls are separate
and their cost depends on the filesystem and its cache. Sorting the records
takes O(R log R) comparisons in the worst case. With G extension groups and F
errors, sorting those adds O(G log G + F log F) comparisons. These bounds treat
path and extension comparisons as unit cost. Memory covers retained records,
queued directory paths, groups, errors, and the rendered report. Performance
has not been benchmarked.

## Testing and validation

From the application directory with its virtual environment active:

```sh
python -m pip install -e '.[dev]'
python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

Tests use temporary directories and simulated operating-system errors. They
exercise both packaged commands, report formats, filtering and sorting, and
output protection. The GitHub workflow configures checks on Linux with Python
3.11 and 3.14.

## Security considerations

Symbolic links and reparse points encountered in a stable tree are skipped to
avoid traversing outside the requested tree or following cycles. The scanner
honors operating-system access controls. Reports contain filenames and
timestamps, which may be sensitive even when the paths are relative. Treat CSV
cells as untrusted text when importing into spreadsheet software because some
tools interpret filenames beginning with formula characters.

New reports use exclusive creation. Existing files inside the resolved scan
root cannot be overwritten through the CLI, and existing symlinks, special
files and files with multiple hard links are ineligible for overwrite. Eligible
external outputs are replaced using a temporary file in the same directory. A
report created inside the scan root is included in later scans unless filtered
out. Use the explicit output option for these protections. Shell redirection
can truncate a file before the application starts.

## Known limitations

The scan is not an atomic snapshot. Files and directories may change between
metadata checks and enumeration. Path-based checks cannot protect against
concurrent hostile changes to ancestor paths or aliases created through bind
mounts. Use trusted directories for both the scan and report destination.
Mount points are traversed as directories. A failure while writing a new report
can leave a partial file. Reports are built in memory. Windows-specific
behavior is covered by documented assumptions and platform-aware tests, while CI
runs on Linux.

## Future improvements

Consider streaming CSV for large inventories, an optional filesystem boundary,
and descriptor-relative traversal for stronger protection against concurrent
path changes on platforms that support it.
