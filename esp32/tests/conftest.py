import pytest


def pytest_collection_modifyitems(config, items):
    board = config.getoption("--board")
    if not board:
        return
    skip = pytest.mark.skip(reason=f"Not selected (running board {board})")
    board_markers = {"a": "board_a", "b": "board_b", "c": "board_c"}
    selected_marker = board_markers.get(board)
    if not selected_marker:
        return
    for item in items:
        has_board_marker = any(
            m.name in board_markers.values() for m in item.iter_markers()
        )
        if has_board_marker and not any(m.name == selected_marker for m in item.iter_markers()):
            item.add_marker(skip)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Shout about skips.

    A hardware suite that goes green because every test skipped is a lie. The
    mining/interop tests skip whenever their target is unreachable, which is
    the common case on a laptop, so the skip count is printed as a block that
    cannot be mistaken for a pass.
    """
    skipped = terminalreporter.stats.get("skipped", [])
    if not skipped:
        return
    mining_skips = [
        rep for rep in skipped
        if "mining" in str(getattr(rep, "nodeid", "")).lower()
        or "ehash" in str(getattr(rep, "nodeid", "")).lower()
    ]
    if not mining_skips:
        return

    def reason_of(rep) -> str:
        longrepr = rep.longrepr
        # pytest represents a skip as (file, lineno, "Skipped: <reason>") ...
        if isinstance(longrepr, tuple) and len(longrepr) == 3:
            text = str(longrepr[2])
        else:
            text = str(longrepr)
        return text.replace("Skipped: ", "").strip()

    counts: dict[str, int] = {}
    for rep in mining_skips:
        key = reason_of(rep).splitlines()[0]
        counts[key] = counts.get(key, 0) + 1

    writer = terminalreporter
    writer.write_line("")
    writer.write_line("=" * 72)
    writer.write_line(f"  MINING/EHASH: {len(mining_skips)} test(s) did NOT run")
    writer.write_line("  Green here does not mean the mining API works. It means the")
    writer.write_line("  target was missing, unreachable, or exposed no observable:")
    for reason, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        writer.write_line(f"    {count:3d}x  {reason[:180]}")
    writer.write_line("=" * 72)
