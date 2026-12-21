"""Activity report module — generates engagement reports from activity logs
using SQLite query aggregation.

Usage:
    activity_report [all|sessions|commands|timeline|export] [--db PATH]

The database is looked up in this order: --db on this command, the
C2_ACTIVITY_DB environment variable, then `logging.database` from the config
resolved against the config file's own directory (not the process CWD), then
`c2_activity.db` in the CWD. The explicit flag wins over the environment so the
server console, which passes --db, cannot be redirected by a stray variable.
Before this, `client report` was useless whenever it ran from anywhere but the
directory the server was started in.
"""

import os
import sqlite3
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

ENV_DB = "C2_ACTIVITY_DB"
DEFAULT_DB = "c2_activity.db"


def run(args: list[str]) -> str:
    """Module entry point. Usage: activity_report [all|sessions|commands|timeline|export] [--db PATH]"""
    mode, db_override, error = _parse_args(args)
    if error:
        return error
    if mode is None:
        mode = "all"

    try:
        if mode == "sessions":
            return _report_sessions(db_override)
        elif mode == "commands":
            return _report_commands(db_override)
        elif mode == "timeline":
            return _report_timeline(db_override)
        elif mode == "export":
            return _report_export(db_override)
        elif mode == "all":
            sections = [
                "=== Session Summary ===",
                _report_sessions(db_override),
                "\n=== Command Statistics ===",
                _report_commands(db_override),
                "\n=== Activity Timeline ===",
                _report_timeline(db_override),
            ]
            return "\n".join(sections)
        else:
            return f"Unknown mode: {mode}\n{USAGE}"
    except Exception as e:
        return f"Activity report failed: {e}"


USAGE = "Usage: activity_report [all|sessions|commands|timeline|export] [--db PATH]"


def _parse_args(args: list[str]) -> tuple[str | None, str | None, str | None]:
    """Split argv into (mode, db_override, error_message)."""
    mode: str | None = None
    db: str | None = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--db":
            if i + 1 >= len(args):
                return None, None, f"--db needs a path\n{USAGE}"
            db = args[i + 1]
            i += 2
            continue
        if arg.startswith("--db="):
            db = arg[len("--db="):]
            i += 1
            continue
        if mode is None:
            mode = arg
        else:
            return None, None, f"Unexpected argument: {arg}\n{USAGE}"
        i += 1
    return mode, db, None


def _get_db_path(db_override: str | None = None) -> str:
    """Resolve the activity database, in precedence order.

    1. `--db` on the command
    2. $C2_ACTIVITY_DB
    3. `logging.database` from the config, relative to the config file's dir
    4. `c2_activity.db` in the CWD

    The explicit flag wins over the environment. It used to be the other way
    round, which meant the server console — which passes `--db` with the path it
    resolved — could be silently redirected to an unrelated database by a
    `C2_ACTIVITY_DB` left in the operator's shell. The common case is unchanged:
    with no `--db`, the environment still decides.
    """
    if db_override:
        return db_override

    from_env = os.environ.get(ENV_DB)
    if from_env:
        return from_env

    try:
        from config import load_config
        cfg = load_config()
        configured = cfg.get("logging", {}).get("database")
        if configured:
            return cfg.resolve_path(configured)
    except Exception:
        # A missing or broken config is not fatal here: the CWD fallback still
        # lets an operator point at the file directly.
        pass

    return os.path.abspath(DEFAULT_DB)


def _get_conn(db_path: str) -> Optional[sqlite3.Connection]:
    """Get a database connection."""
    if not os.path.exists(db_path):
        return None
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn
    except Exception:
        return None


def _missing(db_path: str) -> str:
    """Name the path we tried — a bare 'not found' hides a path bug."""
    return f"  No activity log database at {db_path}"


def _report_sessions(db_override: str | None = None) -> str:
    """Generate session summary report."""
    db_path = _get_db_path(db_override)
    conn = _get_conn(db_path)

    if not conn:
        return _missing(db_path)

    try:
        # Count total sessions
        sessions = conn.execute("SELECT COUNT(*) as count FROM sessions").fetchone()
        total_sessions = sessions["count"] if sessions else 0

        # Get latest sessions
        latest = conn.execute(
            "SELECT session_id, client_name, hostname, account, last_seen "
            "FROM sessions ORDER BY last_seen DESC LIMIT 10"
        ).fetchall()

        lines = [f"  Total sessions: {total_sessions}"]

        if latest:
            lines.append("\n  Most recent sessions:")
            for s in latest:
                lines.append(
                    f"    - {s['client_name']} @ {s['hostname']} "
                    f"({s['account']}) - {s['last_seen']}"
                )

        # Session duration stats
        durations = conn.execute(
            "SELECT MAX(julianday(last_seen) - julianday(first_seen)) as days "
            "FROM sessions"
        ).fetchone()
        if durations and durations["days"]:
            lines.append(f"\n  Max session duration: {durations['days']:.1f} days")

        # Active sessions (connected in last 1 hour)
        one_hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        active = conn.execute(
            "SELECT COUNT(*) as count FROM sessions WHERE last_seen > ?",
            (one_hour_ago,)
        ).fetchone()
        lines.append(f"  Active sessions (last 1h): {active['count']}")

        return "\n".join(lines)
    except Exception as e:
        return f"  Error generating session report: {e}"
    finally:
        conn.close()


def _report_commands(db_override: str | None = None) -> str:
    """Generate command statistics report."""
    db_path = _get_db_path(db_override)
    conn = _get_conn(db_path)

    if not conn:
        return _missing(db_path)

    try:
        # Total commands
        total = conn.execute("SELECT COUNT(*) as count FROM commands").fetchone()
        total_commands = total["count"] if total else 0

        # Commands by status
        by_status = conn.execute(
            "SELECT status, COUNT(*) as count FROM commands GROUP BY status"
        ).fetchall()

        # Top commands
        top_cmds = conn.execute(
            "SELECT command, COUNT(*) as count FROM commands "
            "GROUP BY command ORDER BY count DESC LIMIT 10"
        ).fetchall()

        # Commands by session
        by_session = conn.execute(
            "SELECT session_id, COUNT(*) as count FROM commands "
            "GROUP BY session_id ORDER BY count DESC LIMIT 5"
        ).fetchall()

        lines = [f"  Total commands executed: {total_commands}"]

        if by_status:
            lines.append("\n  Commands by status:")
            for s in by_status:
                lines.append(f"    - {s['status']}: {s['count']}")

        if top_cmds:
            lines.append("\n  Top commands:")
            for c in top_cmds:
                cmd = c["command"][:60]
                lines.append(f"    - {cmd} ({c['count']}x)")

        if by_session:
            lines.append("\n  Commands by session:")
            for s in by_session:
                lines.append(f"    - Session {s['session_id']}: {s['count']}")

        # Commands in last 24 hours
        yesterday = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        recent = conn.execute(
            "SELECT COUNT(*) as count FROM commands WHERE timestamp > ?",
            (yesterday,)
        ).fetchone()
        lines.append(f"\n  Commands (last 24h): {recent['count']}")

        return "\n".join(lines)
    except Exception as e:
        return f"  Error generating command report: {e}"
    finally:
        conn.close()


def _report_timeline(db_override: str | None = None) -> str:
    """Generate activity timeline report."""
    db_path = _get_db_path(db_override)
    conn = _get_conn(db_path)

    if not conn:
        return _missing(db_path)

    try:
        # Get recent events (last 50)
        events = conn.execute(
            "SELECT timestamp, event_type, detail "
            "FROM events ORDER BY timestamp DESC LIMIT 50"
        ).fetchall()

        # Recent commands (last 20)
        recent_cmds = conn.execute(
            "SELECT timestamp, command, status "
            "FROM commands ORDER BY timestamp DESC LIMIT 20"
        ).fetchall()

        lines = []

        if events:
            lines.append("  Recent events:")
            for e in events:
                detail = e["detail"][:80] if e["detail"] else ""
                lines.append(f"    [{e['timestamp']}] {e['event_type']}: {detail}")

        if recent_cmds:
            lines.append("\n  Recent commands:")
            for c in recent_cmds:
                cmd = c["command"][:60]
                lines.append(f"    [{c['timestamp']}] {c['status']}: {cmd}")

        return "\n".join(lines) if lines else "  No timeline data found."
    except Exception as e:
        return f"  Error generating timeline: {e}"
    finally:
        conn.close()


def _export_dir(db_path: str) -> str:
    """Where an export lands.

    Next to the database, not inside the package tree. The old default was
    `c2/client/.reports`, which only made sense when the implant ran the module:
    from the server that writes into the source checkout, so an export would
    appear in a git working tree. The database's own directory is the one place
    both entry points agree on and neither has to create a package path for.
    """
    directory = os.path.dirname(os.path.abspath(db_path))
    return os.path.join(directory, ".reports")


def _report_export(db_override: str | None = None) -> str:
    """Export report data to a JSON file."""
    db_path = _get_db_path(db_override)
    conn = _get_conn(db_path)

    if not conn:
        return _missing(db_path)

    try:
        import json

        export_dir = _export_dir(db_path)
        os.makedirs(export_dir, exist_ok=True)

        timestamp = int(time.time())
        filename = f"activity_report_{timestamp}.json"
        export_path = os.path.join(export_dir, filename)

        # Gather report data
        report = {
            "generated": datetime.now(timezone.utc).isoformat(),
            "database": db_path,
            "sessions": {},
            "commands": {},
            "events": [],
        }

        # Session stats
        sessions = conn.execute("SELECT * FROM sessions ORDER BY last_seen DESC").fetchall()
        report["sessions"]["count"] = len(sessions)
        report["sessions"]["list"] = [dict(s) for s in sessions[:20]]

        # Command stats
        total_cmds = conn.execute("SELECT COUNT(*) as count FROM commands").fetchone()
        report["commands"]["total"] = total_cmds["count"] if total_cmds else 0

        recent_cmds = conn.execute(
            "SELECT * FROM commands ORDER BY timestamp DESC LIMIT 50"
        ).fetchall()
        report["commands"]["recent"] = [dict(c) for c in recent_cmds]

        # Events
        events = conn.execute(
            "SELECT * FROM events ORDER BY timestamp DESC LIMIT 100"
        ).fetchall()
        report["events"] = [dict(e) for e in events]

        # Write report
        with open(export_path, "w") as f:
            json.dump(report, f, indent=2, default=str)

        return f"Report exported: {export_path} ({_file_size(export_path)})"
    except Exception as e:
        return f"  Error exporting report: {e}"
    finally:
        conn.close()


def _file_size(filepath: str) -> str:
    """Return human-readable file size."""
    if not os.path.exists(filepath):
        return "unknown"
    size_bytes = os.path.getsize(filepath)
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    else:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
