"""Signing in to a coding agent from its project, with the methods it announces."""

import asyncio
import json
import sys
from dataclasses import asdict
from unittest.mock import Mock

import pytest

from roomkit_assistant import acp_projects, acp_sign_in, terminal_launch
from roomkit_assistant.acp_projects import ACPProject
from roomkit_assistant.acp_sign_in import SignInMethod, SignInRequiredError
from roomkit_assistant.widgets.settings import acp_page

# An agent whose account is a file. MODE says how it refuses a session.
PEER = """
import json, pathlib, sys

mode, account = sys.argv[1], pathlib.Path(sys.argv[2])
if "--login" in sys.argv:
    account.write_text(" ".join(sys.argv[3:]))
    sys.exit(0)
if "--give-up" in sys.argv:
    sys.exit(3)
started_signed_in = account.exists()

def send(message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)

for line in sys.stdin:
    msg = json.loads(line)
    method, params, reply = msg.get("method"), msg.get("params"), {"id": msg.get("id")}
    signed_in = started_signed_in or (mode == "browser" and account.exists())
    refused = {**reply, "error": {"code": -32000, "message": "Authentication required"}}
    if method == "initialize":
        assert params["clientInfo"]["name"] in ("roomkit-assistant", "roomkit")
        methods = [{"id": "browser", "name": "Browser & more"},
                   {"id": "key", "name": "Key", "_meta": {"api-key": {}}},
                   {"id": "vars", "name": "Vars", "type": "env_var", "vars": [{"name": "K"}]}]
        if params.get("clientCapabilities", {}).get("auth", {}).get("terminal"):
            methods += [{"id": "login", "name": "Terminal", "type": "terminal",
                         "description": "Use an account.", "args": ["--login", "a b;$(c)'d"]},
                        {"id": "unsafe", "name": "Unsafe", "type": "terminal",
                         "env": {"NODE_OPTIONS": "-r x"}}]
        send({**reply, "result": {"protocolVersion": 1, "authMethods": methods,
              "agentCapabilities": {"auth": {"status": {}} if mode == "status" else {}}}})
    elif method == "auth/status":
        assert mode == "status"
        send({**reply, "result": {
            "state": "authenticated" if signed_in else "unauthenticated"}})
    elif method == "authenticate":
        assert params["methodId"] == "browser"
        if mode == "abandoned":
            continue
        account.touch()
        send({**reply, "result": {}})
    elif method == "session/new":
        # An agent that reports its status opens the session anyway.
        send({**reply, "result": {"sessionId": "s"}} if signed_in or mode == "status" else refused)
    elif method == "session/prompt":
        if signed_in:
            send({"method": "session/update", "params": {"sessionId": "s", "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Reviewed"}}}})
            send({**reply, "result": {"stopReason": "end_turn"}})
        else:
            send(refused)
"""


@pytest.fixture
def agent(tmp_path, monkeypatch):
    """Give Codex projects the peer as their agent, and a shell as their terminal."""
    script = tmp_path / "peer.py"
    script.write_text(PEER)
    account = tmp_path / "account"

    def install(mode):
        argv = [sys.executable, str(script), mode, str(account)]
        monkeypatch.setattr(ACPProject, "command", lambda self: argv)
        monkeypatch.setattr(acp_page, "agent_command", lambda _: argv)
        monkeypatch.setattr(terminal_launch, "_opener", lambda: ["/bin/sh"])
        return account

    return install


async def _dialog(qtbot, project):
    page = acp_page.ACPPage({"acp_projects": json.dumps([asdict(project)])})
    qtbot.addWidget(page)
    page._edit(0)
    dialog = page.findChild(acp_page._ProjectDialog)
    qtbot.waitUntil(lambda: dialog.task is not None)
    await _settled(dialog.task)
    return dialog


async def _settled(task):
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)


@pytest.mark.parametrize("mode", ["refuse", "status"])
async def test_a_signed_out_agent_says_how_to_sign_in(agent, tmp_path, monkeypatch, mode):
    agent(mode)
    project = ACPProject("codex", "dev", str(tmp_path))
    with pytest.raises(SignInRequiredError, match=r"^Codex needs you to sign in\.$") as refused:
        await acp_projects.test_connection(project)
    browser, terminal = refused.value.methods
    assert browser == SignInMethod("browser", "Browser & more")
    assert terminal.args == ("--login", "a b;$(c)'d")
    # Without a terminal to open, the agent does not offer it.
    monkeypatch.setattr(terminal_launch, "_opener", lambda: None)
    with pytest.raises(SignInRequiredError) as refused:
        await acp_projects.test_connection(project)
    assert refused.value.methods == (browser,)


async def test_the_agents_own_flow_signs_in_on_the_same_connection(agent, qtbot, tmp_path):
    account = agent("browser")
    dialog = await _dialog(qtbot, ACPProject("codex", "dev", str(tmp_path)))
    assert dialog.sign_in.isVisible() and dialog.save_button.isEnabled()
    button = dialog.sign_in.buttons[0]
    assert button.text() == "Browser && more"
    button.click()
    assert "in your browser" in dialog.feedback.text()
    assert dialog.sign_in.isHidden()
    await _settled(dialog.task or asyncio.sleep(0))
    assert account.exists()
    assert dialog.feedback.text().startswith("Connected.")


async def test_a_sign_in_left_in_the_browser_can_start_over(agent, qtbot, tmp_path):
    agent("abandoned")
    dialog = await _dialog(qtbot, ACPProject("codex", "dev", str(tmp_path)))
    dialog.sign_in.buttons[0].click()
    abandoned = dialog.task
    await asyncio.sleep(0.5)
    dialog._refresh_adapter()  # Back from the browser.
    assert not abandoned.done() and dialog.test.isEnabled()
    dialog.test.click()
    await _settled(abandoned)
    assert abandoned.cancelled() and dialog.task is not abandoned
    await _settled(dialog.task)
    assert dialog.sign_in.isVisible() and dialog.test.isEnabled()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows opens a console window")
async def test_the_terminal_flow_reconnects_once_it_succeeds(agent, qtbot, tmp_path):
    account = agent("status")
    dialog = await _dialog(qtbot, ACPProject("codex", "dev", str(tmp_path)))
    hint = dialog.sign_in.findChild(acp_page.QLabel, "settingsHint")
    assert hint.text().startswith("Use an account. Opens a terminal with: ")
    assert hint.text().endswith("""--login 'a b;$(c)'"'"'d'""")
    dialog.sign_in.buttons[1].click()
    assert "terminal window" in dialog.feedback.text()
    qtbot.waitUntil(lambda: dialog.task is not None)
    await _settled(dialog.task)
    # Its arguments reached the agent as they were announced.
    assert account.read_text() == "--login a b;$(c)'d"
    assert dialog.feedback.text().startswith("Connected.")
    assert dialog.sign_in.isHidden()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows opens a console window")
async def test_an_unfinished_terminal_flow_can_be_tried_again(agent, qtbot, tmp_path, monkeypatch):
    agent("refuse")
    dialog = await _dialog(qtbot, ACPProject("codex", "dev", str(tmp_path)))
    choices = dialog.sign_in
    give_up = SignInMethod("login", "Terminal", args=("--give-up",))
    choices.offer(dialog.project(), (give_up,))
    choices.buttons[0].click()
    qtbot.waitUntil(lambda: choices._run is None)
    assert "did not finish" in dialog.feedback.text()
    assert dialog.task is None and choices.isVisible()
    # Another folder is another connection: the terminal is no longer waited for.
    monkeypatch.setattr(terminal_launch, "_opener", lambda: ["/usr/bin/true"])
    choices.buttons[0].click()
    folder = choices._run._folder
    assert folder.is_dir()
    dialog.folder.setText(str(tmp_path / "elsewhere"))
    assert choices._run is None and not folder.exists() and choices.isHidden()
    monkeypatch.setattr(terminal_launch, "_opener", lambda: ["/missing/terminal"])
    choices.offer(dialog.project(), (give_up,))
    choices.buttons[0].click()
    assert "Could not open a terminal" in dialog.feedback.text()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows opens a console window")
@pytest.mark.parametrize(
    ("code", "status"), [("exit 0", 0), ("exit 7", 7), ("kill -HUP $PPID", 129)]
)
def test_the_script_reports_how_the_command_ended(qtbot, tmp_path, monkeypatch, code, status):
    monkeypatch.setattr(terminal_launch, "_opener", lambda: ["/bin/sh"])
    monkeypatch.setenv("ACCOUNT_DIR", "from the shell")
    folder = tmp_path / "it's here"
    folder.mkdir()
    command = f'printf %s "$PWD|$VALUE|${{ACCOUNT_DIR-unset}}" > out; {code}'
    run = terminal_launch.TerminalRun(
        ["/bin/sh", "-c", command],
        cwd=str(folder),
        env={"VALUE": "a 'b' $(c)"},
        unset=["ACCOUNT_DIR"],
    )
    qtbot.waitUntil(lambda: run.exit_code() is not None)
    assert run.exit_code() == status
    assert (folder / "out").read_text() == f"{folder.resolve()}|a 'b' $(c)|unset"
    run.discard()
    with pytest.raises(ValueError, match="variable name"):
        terminal_launch.TerminalRun(["x"], cwd=str(folder), env={"A;B": ""})


def test_the_terminal_uses_the_connections_account(tmp_path, monkeypatch):
    opened = Mock()
    monkeypatch.setattr(terminal_launch, "TerminalRun", opened)
    monkeypatch.setattr(ACPProject, "command", lambda self: ["/bin/agent", "--acp"])
    monkeypatch.setenv("ROOMKIT_CODE_STATE_DIR", "/state")
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    method = SignInMethod("setup", "Set up", args=("--setup",), env={"STEP": "1"})
    acp_sign_in.open_terminal(ACPProject("roomkit-code", "dev", str(tmp_path)), method)
    assert opened.call_args.args == (["/bin/agent", "--acp", "--setup"],)
    options = opened.call_args.kwargs
    assert options["env"]["ROOMKIT_CODE_STATE_DIR"] == "/state" and options["env"]["STEP"] == "1"
    assert options["unset"] == ["XDG_DATA_HOME"] and options["cwd"] == str(tmp_path)
    acp_sign_in.open_terminal(ACPProject("claude-code", "dev", str(tmp_path)), method)
    assert opened.call_args.kwargs["unset"] == ["CLAUDE_CONFIG_DIR"]


def test_windows_never_gives_arguments_to_a_batch_file(monkeypatch):
    monkeypatch.setattr(terminal_launch.sys, "platform", "win32")
    assert terminal_launch.can_run(r"C:\bin\roomkit-code.exe")
    assert not terminal_launch.can_run(r"C:\bin\claude-agent-acp.CMD")


@pytest.mark.parametrize("mode", ["refuse", "status"])
async def test_a_task_says_where_to_sign_in_then_reconnects(agent, tmp_path, mode):
    from roomkit import RoomKit

    from roomkit_assistant.acp_agents import ACPAgents

    account = agent(mode)
    project = ACPProject("codex", "dev", str(tmp_path))
    kit = RoomKit()
    completed = asyncio.Queue()
    workers = ACPAgents(kit, Mock(), lambda *result: completed.put_nowait(result), Mock(), Mock())
    try:
        await workers.configure([project], pytest.fail)
        await kit.create_room(room_id="talk")
        results = []
        for _ in range(2):
            await kit.delegate(room_id="talk", agent_id=project.channel_id, task="Review")
            results.append(await asyncio.wait_for(completed.get(), 10))
            account.touch()  # The user signs in while the first process still runs.
        (_, _, failed, message), (_, _, succeeded, answer) = results
        assert failed == "failed"
        assert "Codex · dev needs you to sign in. Open Settings → Integrations" in message
        assert (succeeded, answer) == ("completed", "Reviewed")
    finally:
        await kit.close()
