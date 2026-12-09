"""Shared fixtures for the c2_tool test suite."""
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from config import Config  # noqa: E402


@pytest.fixture
def minimal_config() -> Config:
    """A config with every section the runtime reads."""
    return Config(
        {
            "network": {"port": 8080, "bind_address": "", "c2_server": "localhost"},
            "encryption": {"key": "test-key", "zip_password": "test-pass"},
            "http": {
                "cmd_request_path": "/book?isbn=",
                "file_request_path": "/author?name=",
                "file_upload_path": "/reviews",
                "response_path": "/inventory",
                "cwd_response_path": "/title",
                "response_key": "index",
                "user_agent": "Mozilla/5.0 (test)",
                "proxy": None,
            },
            "beacon": {"sleep_seconds": 60, "jitter_percent": 20},
            "server": {
                "storage_dir": "incoming",
                "input_timeout": None,
                "keep_alive_cmd": "date",
            },
            "logging": {"enabled": False, "database": "c2_activity.db"},
            "persistence": {
                "cron": False,
                "systemd": False,
                "systemd_service_name": "sysupdate",
                "registry_run": False,
                "scheduled_task": False,
                "task_name": "SystemHealthMonitor",
            },
            "profile": None,
        }
    )
