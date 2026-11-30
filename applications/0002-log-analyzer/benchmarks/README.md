# Synthetic log benchmarks

The generator writes generic timestamped logs incrementally. Timestamps start
at 2027-01-05 08:00:00 UTC and advance one second per line. Seed 27 drives the
severity choice with INFO/WARNING/ERROR/DEBUG weights of 55/15/25/5.
The message key cycles through 20 distinct values by default. Every thousandth
line is malformed. Use `--keys`, `--malformed-every`, and `--seed` to vary
the workload.

From the application directory with the package installed:

```sh
benchmark_dir=$(mktemp -d)
for lines in 10000 100000 1000000; do
    python benchmarks/workloads.py generate "$benchmark_dir/$lines.log" --lines "$lines"
    python benchmarks/workloads.py measure "$benchmark_dir/$lines.log" --lines "$lines"
done
python benchmarks/workloads.py generate "$benchmark_dir/high.log" \
    --lines 100000 --keys 100000
python benchmarks/workloads.py measure "$benchmark_dir/high.log" --lines 100000
rm -r -- "$benchmark_dir"
```

The measure command starts one CLI child per invocation on Linux. Use the
generated line count as the `--lines` value for the throughput denominator.
Timing includes process startup, reading, parsing, aggregation and rendering
JSON to a null device. It excludes generation. Peak RSS is the Linux
`getrusage(RUSAGE_CHILDREN).ru_maxrss` high-water mark in KiB. RSS includes the
interpreter and other resident memory alongside the application's data.
Diagnostics are emitted as normal.

## Measurements

CPython 3.12.14 on Debian 13, Linux 6.18.57, x86-64 managed cloud runtime.
The host reports an AMD EPYC 9V74, with five logical CPUs visible, a quota of
four CPU equivalents and a 32 GiB cgroup memory limit. The table reports one measured run per workload against the final code. An
earlier exploratory pass used the same workloads. Inputs were locally generated immediately before measurement
and filesystem cache state was uncontrolled. All runs used lenient mode,
plain files containing generic records, hourly buckets, default resource
limits, and no filters or rules.

| Lines | Key setting | Bytes | Wall seconds | Lines/s | Peak RSS (KiB) |
|---:|---:|---:|---:|---:|---:|
| 10,000 | 20 | 557,293 | 0.130 | 76,664 | 14,716 |
| 100,000 | 20 | 5,572,153 | 0.783 | 127,730 | 14,716 |
| 1,000,000 | 20 | 55,720,179 | 7.378 | 135,538 | 14,972 |
| 100,000 | 100,000 | 5,572,153 | 0.805 | 124,189 | 14,584 |

The high-cardinality input uses a unique message key per parsed line. Only
error-level messages enter the frequency table, which hits its 256-key
retention limit in that workload. RSS stayed within about 400 KiB across these
runs. Startup overhead is included in the smallest workload, and shared
machine load and cache state can affect timings. These measurements apply to
the stated synthetic inputs and do not characterize gzip, long lines, rules,
or alternate log formats.
