"""The log file the app writes beside its console."""

import logging
import sys

import pytest
from PySide6.QtCore import QLoggingCategory

_GRAPHICS_KEYS = ("QTWEBENGINE_CHROMIUM_FLAGS", "QT_QUICK_BACKEND", "LIBGL_ALWAYS_SOFTWARE")


@pytest.fixture
def app_module(monkeypatch):
    # Importing app.py applies its graphics environment with setdefault: set
    # the keys first so the import changes nothing monkeypatch won't restore.
    for key in _GRAPHICS_KEYS:
        monkeypatch.setenv(key, "test")
    import roomkit_assistant.app as app

    return app


@pytest.fixture
def root_logging():
    """basicConfig(force=True) replaces the root handlers: put pytest's back."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    QLoggingCategory.setFilterRules("")
    for handler in root.handlers:
        handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


def test_the_log_file_takes_characters_outside_the_locale(
    app_module, monkeypatch, tmp_path, root_logging
):
    # Windows' locale is cp1252, which has no "→": every such line failed.
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    app_module._configure_logging()

    logging.getLogger("roomkit_assistant.test").info("Settings → Components")
    for handler in logging.getLogger().handlers:
        handler.flush()

    log = tmp_path / "roomkit-assistant" / "logs" / "roomkit-assistant.log"
    assert "Settings → Components" in log.read_text(encoding="utf-8")


@pytest.fixture
def log_path(monkeypatch, tmp_path, root_logging):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.delenv("DEBUG", raising=False)
    return tmp_path / "roomkit-assistant" / "logs" / "roomkit-assistant.log"


def test_console_reports_milestones_and_problems_without_sdk_traffic(app_module, log_path, capsys):
    from roomkit_assistant.app_logging import activity

    app_module._configure_logging()
    activity.info("Listening for the wake word")
    logging.getLogger("roomkit_assistant.test").info("Application context")
    logging.getLogger("roomkit_assistant.test").debug("Tool inventory")
    logging.getLogger("roomkit.voice.pipeline.aec").info("AEC stats")
    logging.getLogger("roomkit_providers.whatsapp.personal.voice.incoming").info(
        "WhatsApp inbound event=listening"
    )
    logging.getLogger("roomkit_providers.whatsapp.personal.voice").info("SDK traffic")
    logging.getLogger("httpx2").info("POST https://example.invalid/?key=secret")
    logging.getLogger("mcp").warning("Server disconnected")
    try:
        raise RuntimeError("low-level details")
    except RuntimeError:
        logging.getLogger("roomkit_assistant.engine").exception("Session failed")

    console = capsys.readouterr().err.splitlines()
    assert len(console) == 3
    assert console[0].endswith("Listening for the wake word")
    assert "WARNING" in console[1] and "Server disconnected" in console[1]
    assert "ERROR" in console[2] and "Session failed" in console[2]
    assert "RuntimeError" in console[2] and "roomkit-assistant.log" in console[2]
    log = log_path.read_text(encoding="utf-8")
    assert "Application context" in log and "RuntimeError: low-level details" in log
    assert "WhatsApp inbound event=listening" in log and "SDK traffic" not in log
    assert "Server disconnected" in log
    assert all(x not in log for x in ("secret", "AEC stats", "Tool inventory"))


def test_long_warnings_fit_on_one_line_with_the_full_message_in_the_file(
    app_module, log_path, capsys
):
    app_module._configure_logging()
    message = "Server warning " + "x" * 500 + "\nMore details"
    logging.getLogger("mcp").warning(message)
    (line,) = capsys.readouterr().err.splitlines()
    assert len(line) < 300 and "Server warning" in line and "roomkit-assistant.log" in line
    assert message in log_path.read_text(encoding="utf-8")


def test_verbose_diagnostics_require_explicit_opt_in(app_module, monkeypatch, log_path, capsys):
    for value, verbose in (("1", True), ("0", False)):
        monkeypatch.setenv("DEBUG", value)
        app_module._configure_logging()
        logging.getLogger("roomkit.channels.realtime_voice").debug("Voice trace")
        logging.getLogger("mcp").debug("MCP trace")
        for output in (capsys.readouterr().err, log_path.read_text(encoding="utf-8")):
            assert ("Voice trace" in output) is verbose
            assert ("MCP trace" in output) is verbose


def test_qt_image_info_follows_debug_without_muting_warnings(app_module, monkeypatch, log_path):
    image_io = QLoggingCategory("qt.gui.imageio")
    for value, verbose in (("0", False), ("1", True)):
        monkeypatch.setenv("DEBUG", value)
        app_module._configure_logging()
        assert image_io.isInfoEnabled() is verbose
        assert image_io.isWarningEnabled()
        assert image_io.isCriticalEnabled()


def test_console_reports_repeated_audio_warnings_and_missed_capture_deadlines(
    app_module, monkeypatch, log_path, capsys
):
    from roomkit_assistant.app_logging import _SLOW_CAPTURE, _UNDERRUN

    app_module._configure_logging()
    speaker = logging.getLogger("roomkit.voice.local")
    mic = logging.getLogger("roomkit.voice.capture")
    speaker.warning(_UNDERRUN, 1)
    mic.warning(_SLOW_CAPTURE, "session:first", 18.7, 20, 1)
    assert capsys.readouterr().err == ""

    speaker.warning(_UNDERRUN, 2)
    mic.warning(_SLOW_CAPTURE, "session:first", 15.2, 20, 3)
    mic.warning(_SLOW_CAPTURE, "session:second", 10.0, 10, 1)
    mic.warning("Capture subscriber %s dropped a frame", "first")
    speaker.error(_UNDERRUN, 1)
    console = capsys.readouterr().err.splitlines()
    assert len(console) == 5
    assert "underrun #2" in console[0]
    assert "15.2 ms for a 20 ms block" in console[1]
    assert "10.0 ms for a 10 ms block" in console[2]
    assert all("session:" not in line for line in console[:3])
    assert "dropped a frame" in console[3]
    assert "ERROR" in console[4] and "Speaker underrun #1" in console[4]

    log = log_path.read_text(encoding="utf-8")
    assert "WARNING Speaker underrun #1" in log and "WARNING Speaker underrun #2" in log
    assert "subscriber session:first took 18.7ms" in log
    assert "subscriber session:first took 15.2ms" in log
    assert "subscriber session:second took 10.0ms" in log

    monkeypatch.setenv("DEBUG", "1")
    app_module._configure_logging()
    speaker.warning(_UNDERRUN, 1)
    mic.warning(_SLOW_CAPTURE, "session:first", 18.7, 20, 1)
    verbose = capsys.readouterr().err
    assert "Speaker underrun #1" in verbose
    assert "subscriber session:first took 18.7ms" in verbose
