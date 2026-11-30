import json
import logging
import subprocess
import sys
from datetime import datetime

import pytest

from deploy.start import ContainerLogFile, daily_log_path


def configure_in_process(path):
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from deploy.start import configure_logging; import sys; configure_logging(sys.argv[1])",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )


def test_independent_log_directory_creates_and_appends(tmp_path):
    directory = tmp_path / "logs"
    output = configure_in_process(directory)
    ready = next(
        record
        for line in output.stdout.splitlines()
        if (record := json.loads(line))["event"] == "container.log_file_ready"
    )
    path = daily_log_path(directory, datetime.fromisoformat(ready["time"]).timestamp())
    assert path.is_file()
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert records[0]["event"] == "container.log_file_ready"
    assert records[0]["path"] == str(path)
    assert '"event":"container.logging_startup"' in output.stdout
    configure_in_process(directory)
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(records) == 2
    assert not (tmp_path / "data").exists()


def test_unwritable_log_path_reports_failure_on_stdout(tmp_path):
    directory = tmp_path / "logs"
    directory.write_text("not a directory")
    output = configure_in_process(directory)
    records = [json.loads(line) for line in output.stdout.splitlines()]
    failure = next(record for record in records if record["event"] == "container.log_file_unavailable")
    assert failure["path"].startswith(str(directory) + "/")
    assert failure["path"].endswith("/linkflow.log")
    assert failure["error_type"] in {"FileExistsError", "NotADirectoryError"}
    assert failure["os_errno"] is not None
    assert "uid" in failure


def dated_record(message, utc_time):
    record = logging.LogRecord("daily-test", logging.INFO, __file__, 0, message, (), None)
    record.created = datetime.fromisoformat(utc_time).timestamp()
    return record


@pytest.mark.parametrize(
    ("before", "after", "old_day", "new_day"),
    [
        ("2026-11-25T15:59:59+00:00", "2026-11-25T16:00:00+00:00", "2026/11/25", "2026/11/26"),
        ("2026-12-31T15:59:59+00:00", "2026-12-31T16:00:00+00:00", "2026/12/31", "2027/01/01"),
        ("2028-02-28T15:59:59+00:00", "2028-02-28T16:00:00+00:00", "2028/02/28", "2028/02/29"),
    ],
)
def test_shanghai_midnight_switches_files_and_restart_appends(tmp_path, before, after, old_day, new_day):
    legacy = tmp_path / "linkflow.log"
    legacy.write_text("legacy history\n")
    handler = ContainerLogFile(tmp_path)
    try:
        handler.handle(dated_record("before midnight", before))
        handler.handle(dated_record("after midnight", after))
    finally:
        handler.close()
    handler = ContainerLogFile(tmp_path)
    try:
        handler.handle(dated_record("after restart", after))
    finally:
        handler.close()
    assert (tmp_path / old_day / "linkflow.log").read_text() == "before midnight\n"
    assert (tmp_path / new_day / "linkflow.log").read_text() == "after midnight\nafter restart\n"
    assert legacy.read_text() == "legacy history\n"


def test_daily_directory_failure_preserves_console_logging(tmp_path, caplog):
    handler = ContainerLogFile(tmp_path)
    root = logging.getLogger()
    root.addHandler(handler)
    # Simulate an unwritable future date without changing host time or permissions.
    (tmp_path / "2099").write_text("not a directory")
    record = dated_record("new day", "2099-01-01T00:00:00+00:00")
    try:
        with caplog.at_level(logging.INFO):
            handler.handle(record)
            root.info("console still works")
        assert handler not in root.handlers
        failure = next(
            json.loads(item.message)
            for item in caplog.records
            if '"event":"container.log_file_write_failed"' in item.message
        )
        assert failure["path"] == str(tmp_path / "2099/01/01/linkflow.log")
        assert failure["os_errno"] is not None
        assert "console still works" in caplog.text
    finally:
        root.removeHandler(handler)
        handler.close()
