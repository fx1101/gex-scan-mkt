# SPDX-License-Identifier: Apache-2.0
"""Scan a LIVE Cboe delayed chain into the dashboard. Read-only, no orders.

Fetches the public Cboe delayed-quotes CDN for each symbol in the universe,
parses it with the same ``cboe_delayed`` adapter the tests use, ranks the
universe with ``scan_universe``, and stores the rows so the dashboard at
``127.0.0.1:8765`` shows current data instead of the synthetic fixtures.

Cboe delayed quotes are roughly 15 minutes behind and carry prior-session
open interest. That is the point of this script: it is the free path to a
chain with real OI, IV and greeks. No API key is needed. This script never
places an order.

Usage::

    python scripts/live_scan.py                     # whole universe
    python scripts/live_scan.py SPY QQQ SPX         # just these
    python scripts/live_scan.py --sleep 1.5         # be gentle on the CDN
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from gex_scanner.adapters.cboe_delayed import fetch_delayed_quotes
from gex_scanner.adapters.fixtures import write_raw_cache
from gex_scanner.scanner import Universe, load_universe, scan_universe
from gex_scanner.store import SnapshotStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbols", nargs="*", help="Override the universe with these symbols.")
    parser.add_argument("--universe", type=Path, default=Path("config/universe.toml"))
    parser.add_argument("--db", type=Path, default=Path("data/scanner.sqlite"))
    parser.add_argument("--cache-dir", type=Path, default=Path("data/cache"))
    parser.add_argument("--session", default="us_rth")
    parser.add_argument(
        "--sleep",
        type=float,
        default=1.5,
        help="Seconds to wait between downloads. The CDN is not an SLA.",
    )
    parser.add_argument("--no-cache", action="store_true", help="Skip the gzipped raw payload.")
    args = parser.parse_args(argv)

    if args.symbols:
        named = tuple(item.upper() for item in args.symbols)
        # Keep the universe's own order when the caller named a subset of it.
        ordered = tuple(sym for sym in load_universe(args.universe).symbols() if sym in named)
        symbols = ordered + tuple(sym for sym in named if sym not in ordered)
    else:
        symbols = load_universe(args.universe).symbols()
    universe = Universe(indexes=(), etfs=(), stocks=symbols)

    chains: dict[str, object] = {}
    failed: list[str] = []
    for index, symbol in enumerate(symbols):
        try:
            snapshot = fetch_delayed_quotes(symbol, network=True, cache_dir=args.cache_dir)
        except Exception as exc:  # noqa: BLE001 - one bad symbol must not stop the scan
            print(f"{symbol}: fetch failed: {exc}", file=sys.stderr)
            failed.append(symbol)
            continue
        if not args.no_cache:
            try:
                write_raw_cache(snapshot, args.cache_dir)
            except ValueError:
                pass
        chains[symbol] = snapshot
        print(
            f"{symbol}: contracts={len(snapshot.contracts)} spot={snapshot.spot} "
            f"session={snapshot.session_key} snapshot={snapshot.snapshot_id}"
        )
        if index < len(symbols) - 1 and args.sleep > 0:
            time.sleep(args.sleep)

    if not chains:
        print("No chain was downloaded. Nothing was written.", file=sys.stderr)
        return 1

    as_of = datetime.now(UTC)
    result = scan_universe(chains, universe, as_of=as_of, active_session=args.session)
    store = SnapshotStore(args.db)
    store.save_scan(result.rows, chains)
    store.close()

    print()
    for row in result.rows:
        print(
            f"{row.underlying:6s} score={row.score:.3f} regime={row.regime_sign:8s} "
            f"spot={row.spot:.2f} flip={row.flip} call={row.call_wall} put={row.put_wall} "
            f"age={row.data_age_seconds:.0f}s contracts={row.contracts_included}/{row.contracts_seen}"
        )
    if result.skipped:
        print("skipped " + ",".join(result.skipped))
    if failed:
        print("failed " + ",".join(failed))
    print(f"\nWrote {len(result.rows)} rows to {args.db}. Refresh the dashboard.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
