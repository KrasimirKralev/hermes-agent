"""read_file's full-read baseline must not cancel this process's SQLite locks (#162877)."""

import os

import pytest

from hermes_cli.sqlite_safe_read import connect_tracked
from tools import file_tools_read_tracking as tracking


def _posix_locks_held_on(path) -> int:
    """fcntl locks this process holds on *path*, as listed in /proc/locks."""
    st = os.stat(path)
    inode = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
    with open("/proc/locks", encoding="ascii") as locks:
        return sum(1 for line in locks
                   if line.split()[1] == "POSIX" and line.split()[4] == str(os.getpid())
                   and line.split()[5] == inode)


@pytest.mark.platforms("linux")
def test_baseline_hash_keeps_the_live_connections_locks(tmp_path):
    db = tmp_path / "state.db"
    conn = connect_tracked(db)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t (x)")
        conn.commit()
        conn.execute("BEGIN")
        conn.execute("SELECT * FROM t").fetchall()
        held = _posix_locks_held_on(db)
        assert held, "the open read transaction should hold a lock on the database"

        tracking._mark_full_write_baseline(str(db), "task")

        # Closing any descriptor of the file drops every fcntl lock this process holds on it.
        assert _posix_locks_held_on(db) == held
        conn.execute("COMMIT")
    finally:
        conn.close()


def test_baseline_hash_still_snapshots_an_unopened_database(tmp_path):
    db = tmp_path / "state.db"
    conn = connect_tracked(db)
    conn.execute("CREATE TABLE t (x)")
    conn.commit()
    conn.close()

    tracking._mark_full_write_baseline(str(db), "task")

    assert tracking._has_full_write_baseline(str(db), "task")
