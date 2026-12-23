"""Entry point: the window, or a headless report with --report."""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import sys

from windiskcleaner import __version__


def main(argv: list[str] | None = None) -> int:
    multiprocessing.freeze_support()  # scan worker processes in the packaged exe
    parser = argparse.ArgumentParser(prog="windiskcleaner", description="Disk space analyzer.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--report", choices=("json", "html", "csv"), help="scan without a window")
    parser.add_argument("--root", help="drive or folder to scan (a report: default the "
                        "system drive; the window: scanned as soon as it opens)")
    parser.add_argument("--out", help="report file (default: standard output)")
    parser.add_argument("--workers", type=int, default=1, help="scan processes")
    args = parser.parse_args(argv)
    root = args.root
    if root and root.endswith(":"):
        root += os.sep  # "E:" alone means the current folder of that drive

    if not args.report:
        from windiskcleaner.ui.main_window import run

        return run(root)

    if not args.out:
        if sys.stdout is None:  # the packaged exe has no console of its own
            parser.error("--out is needed here: there is no standard output")
        sys.stdout.reconfigure(encoding="utf-8", newline="")  # as in the file

    from windiskcleaner import advisor, report, rules, settings, system

    root = root or os.environ.get("SystemDrive", "C:") + os.sep
    settings.migrate_old_home()
    from windiskcleaner.scanner import scan

    result = scan(root, watch_paths=rules.watch_paths(root),
                  watch_names=advisor.REGENERABLE, workers=args.workers)
    programs = system.installed_programs()
    recs = advisor.build(result, programs=programs, exclude=settings.load()["exclude"])
    data = report.to_dict(result, recs, programs)
    if args.report == "csv":
        text = report.to_csv(result)
    else:
        text = json.dumps(data, indent=2) if args.report == "json" else report.to_html(data)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
