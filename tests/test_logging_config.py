"""Offline tests for logging setup: restricted files and directory permissions."""

from __future__ import annotations

import os
import stat

import pytest
from ticker_news_signals.logging_config import setup_logging


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_log_dir_permissions_leave_existing_parent_unchanged(tmp_path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    log_path = shared / "ticker.log"
    try:
        setup_logging(level="INFO", log_file=log_path, file_level="INFO", console=False)
        assert _mode(shared) == 0o755
        assert _mode(log_path) == 0o600
    finally:
        setup_logging(console=False, log_file=None)


def test_log_dir_created_with_restricted_permissions(tmp_path) -> None:
    log_dir = tmp_path / "private"
    log_path = log_dir / "ticker.log"
    try:
        setup_logging(level="INFO", log_file=log_path, file_level="INFO", console=False)
        assert _mode(log_dir) == 0o700
        assert _mode(log_path) == 0o600
    finally:
        setup_logging(console=False, log_file=None)


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="requires O_NOFOLLOW")
def test_log_file_refuses_symlink(tmp_path) -> None:
    target = tmp_path / "target.txt"
    target.write_text("keep", encoding="utf-8")
    link = tmp_path / "ticker.log"
    link.symlink_to(target)
    try:
        with pytest.raises(OSError):
            setup_logging(level="INFO", log_file=link, file_level="INFO", console=False)
        assert target.read_text(encoding="utf-8") == "keep"
    finally:
        setup_logging(console=False, log_file=None)
