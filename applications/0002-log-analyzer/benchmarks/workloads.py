"""Generate or measure one synthetic workload per invocation."""

import argparse
import json
import random
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter

BASE = datetime(2027, 1, 5, 8, tzinfo=UTC)


def generate(
    path: Path, records: int, keys: int, malformed_every: int, seed: int
) -> None:
    random_source = random.Random(seed)
    with path.open("x", encoding="utf-8", newline="\n") as output:
        for index in range(records):
            if malformed_every and (index + 1) % malformed_every == 0:
                output.write("malformed synthetic event\n")
                continue
            timestamp = (BASE + timedelta(seconds=index)).isoformat()
            level = random_source.choices(
                ("INFO", "WARNING", "ERROR", "DEBUG"), weights=(55, 15, 25, 5)
            )[0]
            key = index % keys
            output.write(f"{timestamp} {level} synthetic event {key:07d}\n")


def measure(path: Path, lines: int) -> None:
    if not sys.platform.startswith("linux"):
        raise SystemExit("RSS measurement in this script requires Linux")
    import resource

    start = perf_counter()
    subprocess.run(
        [sys.executable, "-m", "log_analyzer", str(path), "--format", "json"],
        stdout=subprocess.DEVNULL,
        check=True,
    )
    seconds = perf_counter() - start
    print(
        json.dumps(
            {
                "lines": lines,
                "input_bytes": path.stat().st_size,
                "wall_seconds": round(seconds, 3),
                "lines_per_second": round(lines / seconds),
                "peak_child_rss_kib": resource.getrusage(
                    resource.RUSAGE_CHILDREN
                ).ru_maxrss,
            }
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    generator = commands.add_parser("generate")
    meter = commands.add_parser("measure")
    for command in (generator, meter):
        command.add_argument("path", type=Path)
        command.add_argument("--lines", type=int, required=True)
    generator.add_argument("--keys", type=int, default=20)
    generator.add_argument("--malformed-every", type=int, default=1000)
    generator.add_argument("--seed", type=int, default=27)
    options = parser.parse_args()
    if options.lines < 1:
        parser.error("--lines must be positive")
    if options.command == "generate":
        if options.keys < 1 or options.malformed_every < 0:
            parser.error(
                "--keys must be positive and --malformed-every must be nonnegative"
            )
        generate(
            options.path,
            options.lines,
            options.keys,
            options.malformed_every,
            options.seed,
        )
    else:
        measure(options.path, options.lines)


if __name__ == "__main__":
    main()
