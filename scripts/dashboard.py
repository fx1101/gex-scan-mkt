# SPDX-License-Identifier: Apache-2.0
"""Serve the local dashboard from a SQLite file. Binds to loopback."""

from __future__ import annotations

import argparse
from pathlib import Path

from gex_scanner.dashboard import serve
from gex_scanner.dashboard.server import LiveRefresher
from gex_scanner.store import SnapshotStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/scanner.sqlite"))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--live",
        nargs="?",
        type=float,
        const=300.0,
        default=None,
        metavar="SECONDS",
        help=(
            "Re-scan live Cboe delayed chains on this clock while serving. "
            "Default 300 s (5 min) when the flag is given with no value."
        ),
    )
    parser.add_argument(
        "--universe", type=Path, default=Path("config/universe.toml"), help="Used with --live."
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=1.5,
        help="Seconds between per-symbol downloads inside one live cycle.",
    )
    args = parser.parse_args(argv)
    if args.host not in {"127.0.0.1", "localhost"}:
        raise SystemExit("The dashboard binds to loopback only.")
    store = SnapshotStore(args.db)
    refresher = None
    if args.live is not None:
        if args.live < 30:
            raise SystemExit("--live below 30 s is not allowed: the CDN is not an SLA.")
        refresher = LiveRefresher(
            store,
            universe=args.universe,
            interval_seconds=args.live,
            sleep_seconds=args.sleep,
        )
        print(
            f"Live refresh every {args.live:g} s over {args.universe}. "
            "Delayed Cboe chains, no orders."
        )
    serve(store, host=args.host, port=args.port, refresher=refresher)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
