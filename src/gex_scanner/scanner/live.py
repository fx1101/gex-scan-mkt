# SPDX-License-Identifier: Apache-2.0
"""Live Cboe delayed-quote scans, shared by the script and the dashboard."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from gex_scanner.adapters.cboe_delayed import fetch_delayed_quotes
from gex_scanner.adapters.fixtures import write_raw_cache
from gex_scanner.scanner.scan import ScanResult, scan_universe
from gex_scanner.scanner.universe import Universe, load_universe
from gex_scanner.store.sqlite import SnapshotStore


def scan_symbols(
    symbols: tuple[str, ...],
    *,
    sleep_seconds: float = 1.5,
    cache_dir: Path | str | None = None,
    on_symbol: object = None,
) -> tuple[dict[str, object], list[str]]:
    """Download and parse one Cboe delayed chain per symbol.

    Returns ``(chains, failed)``. A failed symbol is skipped, never invented.
    """

    chains: dict[str, object] = {}
    failed: list[str] = []
    for index, symbol in enumerate(symbols):
        try:
            snapshot = fetch_delayed_quotes(symbol, network=True, cache_dir=None)
        except Exception as exc:  # noqa: BLE001 - one bad symbol must not stop the scan
            failed.append(f"{symbol}: {exc}")
            continue
        if cache_dir is not None:
            try:
                write_raw_cache(snapshot, cache_dir)
            except ValueError:
                pass
        chains[symbol] = snapshot
        if callable(on_symbol):
            on_symbol(symbol, snapshot)
        if index < len(symbols) - 1 and sleep_seconds > 0:
            time.sleep(sleep_seconds)
    return chains, failed


def live_scan(
    store: SnapshotStore,
    *,
    universe_path: Path | str = "config/universe.toml",
    symbols: tuple[str, ...] | None = None,
    sleep_seconds: float = 1.5,
    cache_dir: Path | str | None = None,
    active_session: str = "us_rth",
) -> ScanResult:
    """One live pass over the universe, stored in ``store``. Raises if nothing loads."""

    if symbols is None:
        symbols = load_universe(universe_path).symbols()
    universe = Universe(indexes=(), etfs=(), stocks=symbols)
    chains, failed = scan_symbols(
        symbols, sleep_seconds=sleep_seconds, cache_dir=cache_dir
    )
    if not chains:
        raise RuntimeError("no chain downloaded: " + "; ".join(failed[:3]))
    result = scan_universe(
        chains, universe, as_of=datetime.now(UTC), active_session=active_session
    )
    store.save_scan(result.rows, chains)
    return result
