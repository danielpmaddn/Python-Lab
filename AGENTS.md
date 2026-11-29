# PythonLab engineering standards

## Repository organization

- Inspect the branch, working tree, and existing architecture before editing.
  Preserve user-authored content and unrelated changes.
- Place complete applications under `applications/NNNN-name/`, using a
  zero-padded identifier and a descriptive kebab-case name. Avoid placeholder
  applications and shared dependencies across unrelated packages.
- Follow established conventions where they fit. Explain meaningful deviations
  when a different architecture better serves the application.

## Implementation

- Target Python 3.11 or newer unless the application documents a different
  requirement. Prefer the standard library where it meets the requirements.
- Use descriptive names and annotate public functions and important internal
  interfaces. Separate CLI parsing from reusable logic where useful.
- Keep state local where possible. Use context managers for managed resources.
- Validate external inputs, use safe defaults, and handle expected failures
  explicitly. Let unexpected errors surface.
- Document platform assumptions. Keep credentials, secrets, and confidential
  data out of source, tests, examples, and logs.

## Testing and documentation

- Test observable results, edge cases, invalid inputs, and relevant failures.
  Use temporary directories and synthetic data. Keep unit tests independent
  of personal files, local privileges, and network services.
- Start documentation with the problem and constraints. Explain behavior,
  design decisions, inputs, outputs, setup, examples, and limitations.
- Explain relevant complexity and distinguish estimates from measurements.
  Describe the workload and method for measured results. Label illustrative
  outputs and record only checks that actually ran.

## AI-assisted changes

- Review generated work for clarity, correctness, and testability. Preserve
  meaningful human-authored decisions and explain significant trade-offs.
- Represent authorship accurately. Flag uncertainty and known defects.
  Never fabricate tests, benchmarks, or other evidence.

## Handoff

- Review the implementation and documentation together. Run available tests
  and configured lint, formatting, and type checks. Exercise documented usage
  and installation commands where practical.
- Summarize changes and distinguish successful, failed, skipped, and unavailable
  checks. Identify known limitations and remaining work.
