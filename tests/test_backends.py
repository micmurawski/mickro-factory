"""Sandbox backends: the commands they build, and real runs where the tool is installed.

Seatbelt tests run on macOS; Bubblewrap and Podman tests run where bwrap or podman work.
"""

import asyncio
import importlib.util
import json
import os
import pty
import select
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from mickro_factory import Bubblewrap, Check, Claude, Docker, Flow, Podman, SandboxError, Seatbelt, Step
from mickro_factory.sandbox import PROXY_PORT, Room

spec = importlib.util.spec_from_file_location("confine", Path(__file__).parents[1] / "src/mickro_factory/confine.py")
confine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(confine)


def works(command):
    try:
        return subprocess.run(command, capture_output=True, timeout=20, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


seatbelt = pytest.mark.skipif(
    sys.platform != "darwin" or not works(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "true"]),
    reason="needs macOS sandbox-exec",
)
bubblewrap = pytest.mark.skipif(
    not works(["bwrap", "--unshare-all", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "true"]),
    reason="needs a working bwrap",
)
podman = pytest.mark.skipif(
    not works(["podman", "run", "--rm", "--pull=never", "mickro-factory", "true"]),
    reason="needs Podman and the mickro-factory image",
)


@pytest.fixture
def room(tmp_path):
    workspace = tmp_path / "work"
    (workspace / ".git").mkdir(parents=True)
    (tmp_path / "run/artifacts").mkdir(parents=True)
    return Room("label", workspace, tmp_path / "run/homes/a", (tmp_path / "run/artifacts",))


def unwrap(command):
    """Split a local sandbox's command into confine.py's settings and the tool's own command."""
    assert command[:3] == [sys.executable, "-I", "-S"] and command[3].endswith("confine.py")
    return json.loads(command[4]), command[5:]


# Commands built


def test_podman_keeps_files_owned_by_the_user(room):
    box = Podman("image", env_file="/secrets/env")
    command = box.wrap(["claude"], room, name="n", agent=True)
    assert command[:2] == ["podman", "run"] and "--userns=keep-id" in command
    assert not [arg for arg in command if arg.startswith("--user=")]
    assert "--env-file=/secrets/env" in command and command[-2:] == ["image", "claude"]
    assert box.stop("n") == ["podman", "rm", "--force", "n"]
    assert "--env-file=/secrets/env" not in box.wrap(["make"], room, name="n", agent=False)


def test_checks_can_have_a_network_of_their_own(room):
    box = Docker("image", checks_network="none")
    assert "--network=bridge" in box.wrap(["claude"], room, name="n", agent=True)
    assert "--network=none" in box.wrap(["make"], room, name="n", agent=False)
    assert "--network=bridge" in Docker("image").wrap(["make"], room, name="n", agent=False)


def test_seatbelt_profile_limits_writes_to_the_room(room, tmp_path):
    box = Seatbelt(env_file=tmp_path / "env", env={"A": "1"}, read_only=[tmp_path / "plugins"])
    settings, command = unwrap(box.wrap(["claude", "-p"], room, name="n", agent=True))
    assert command[0] == "/usr/bin/sandbox-exec" and command[-2:] == ["claude", "-p"]
    profile = command[command.index("-p") + 1]
    work, home = room.workspace.resolve(), room.home.parent.resolve() / "a"
    assert f'(allow file-write* (subpath "{work}") (subpath "{home}"))' in profile
    git, artifacts = work / ".git", (tmp_path / "run/artifacts").resolve()
    assert f'(deny file-write* (literal "{git}") (literal "{artifacts}")' in profile
    assert profile.index("(deny file-write*)") < profile.index(f'(allow file-write* (subpath "{work}")')
    assert '(allow network-outbound (remote ip "*:*"))' in profile and "PROXY_PORT" not in profile
    assert settings["env"]["HOME"] == str(home) and settings["env"]["A"] == "1"
    assert settings["env"]["TMPDIR"] == str(home / "tmp") and (home / "tmp").is_dir()
    assert settings["env_file"] == str((tmp_path / "env").resolve()) and settings["allow"] is None
    # Checks get no credentials, and nothing from this environment but the basics.
    settings, _ = unwrap(box.wrap(["make"], room, name="n", agent=False))
    assert settings["env_file"] is None
    assert set(settings["env"]) <= {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME", "SHELL"} | {
        "HOME",
        "TERM",
        "TMPDIR",
        "GIT_OPTIONAL_LOCKS",
        "A",
    }


def test_seatbelt_network_choices(room):
    _, closed = unwrap(Seatbelt(network=False).wrap(["make"], room, name="n", agent=False))
    assert "remote ip" not in closed[-2] and "AF_INET" not in closed[-2]
    settings, listed = unwrap(Seatbelt(network=["api.anthropic.com"]).wrap(["c"], room, name="n", agent=True))
    assert settings["allow"] == ["api.anthropic.com"]
    assert listed[1:3] == ["-D", f"PROXY_PORT={PROXY_PORT}"]
    assert '(remote ip (string-append "localhost:" (param "PROXY_PORT")))' in listed[-2]
    assert '(remote ip "*:*")' not in listed[-2]
    with pytest.raises(SandboxError, match="network"):
        Seatbelt(network="none")


def test_programs_in_hidden_directories_stay_readable(room, tmp_path, monkeypatch):
    private = tmp_path / "private"
    (private / ".local/bin").mkdir(parents=True)
    (private / ".tools").mkdir()
    (private / ".local/.npmrc").write_text("token")
    monkeypatch.setenv("PATH", f"{private / '.local/bin'}:{private / '.tools'}:/usr/bin:relative")
    monkeypatch.setattr("mickro_factory.sandbox.SECRETS", ("~/.npmrc", str(private / ".local/.npmrc")))
    box = Seatbelt(hide=[private])
    _, command = unwrap(box.wrap(["make"], room, name="n", agent=False))
    profile, resolved = command[-2], private.resolve()
    deny = profile.index(f'(deny file-read* (subpath "{resolved}"))')
    allow = profile.index(f'(allow file-read* (subpath "{resolved / ".local"}") (subpath "{resolved / ".tools"}"))')
    secret = profile.index(f'(deny file-read* (subpath "{resolved / ".local/.npmrc"}"))')
    assert deny < allow < secret < profile.index(f'(allow file-read* (subpath "{room.workspace.resolve()}")')


def test_seatbelt_refuses_paths_it_cannot_quote(tmp_path):
    workspace = tmp_path / 'say "hi"'
    workspace.mkdir()
    with pytest.raises(SandboxError, match="quotes"):
        Seatbelt().wrap(["make"], Room("r", workspace, tmp_path / "home"), name="n", agent=False)


def test_bubblewrap_command(room, tmp_path, monkeypatch):
    private = tmp_path / "private"
    (private / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", f"{private / 'bin'}:/usr/bin")
    box = Bubblewrap(network=False, hide=[private], env_file=tmp_path / "env")
    settings, command = unwrap(box.wrap(["make", "test"], room, name="n", agent=False))
    assert settings["env_file"] is None and settings["allow"] is None
    assert command[:3] == ["bwrap", "--die-with-parent", "--unshare-all"] and "--share-net" not in command
    assert "--new-session" in command and command[-5:] == [
        "--chdir",
        str(room.workspace.resolve()),
        "--",
        "make",
        "test",
    ]

    def at(*args):
        return next(i for i in range(len(command)) if command[i : i + len(args)] == list(args))

    work, resolved = str(room.workspace.resolve()), private.resolve()
    git, artifacts = f"{work}/.git", str((tmp_path / "run/artifacts").resolve())
    assert at("--ro-bind", "/", "/") < at("--tmpfs", str(resolved)) < at("--ro-bind", str(resolved), str(resolved))
    assert at("--ro-bind", str(resolved), str(resolved)) < at("--bind", work, work) < at("--ro-bind", git, git)
    assert at("--ro-bind", artifacts, artifacts)
    interactive = box.wrap(["sh"], room, name="n", agent=True, interactive=True)
    assert "--new-session" not in interactive and "--share-net" in Bubblewrap().wrap(["sh"], room, name="n", agent=True)
    assert unwrap(interactive)[0]["env_file"] == str((tmp_path / "env").resolve())
    with pytest.raises(SandboxError, match="Seatbelt"):
        Bubblewrap(network=["example.com"])


def test_missing_paths_are_reported(tmp_path):
    for box in (Seatbelt(writable=[tmp_path / "cache"]), Podman("x", home=tmp_path / "template")):
        with pytest.raises(SandboxError, match="does not exist"):
            asyncio.run(box.check())


# confine.py


def test_env_file_is_read_like_docker_reads_it(tmp_path, monkeypatch):
    monkeypatch.setenv("FROM_HOST", "host value")
    path = tmp_path / "env"
    path.write_text("# comment\n\nTOKEN=a=b c \nFROM_HOST\nMISSING\nEMPTY=\n")
    assert confine.read_env_file(path) == {"TOKEN": "a=b c ", "FROM_HOST": "host value", "EMPTY": ""}
    path.write_text("=value\n")
    with pytest.raises(ValueError):
        confine.read_env_file(path)


def test_allowed_hosts():
    rules = ["api.anthropic.com", "*.github.com", "example.com:8443"]
    assert confine.allowed("API.anthropic.com.", 443, rules)
    assert not confine.allowed("api.anthropic.com", 80, rules)
    assert confine.allowed("codeload.github.com", 443, rules) and not confine.allowed("github.com", 443, rules)
    assert not confine.allowed("evilgithub.com", 443, rules)
    assert confine.allowed("example.com", 8443, rules) and not confine.allowed("example.com", 443, rules)
    assert not confine.public("127.0.0.1") and not confine.public("::ffff:127.0.0.1")
    assert not confine.public("169.254.169.254") and confine.public("93.184.215.14")


def ask(port, request):
    with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
        client.sendall(request)
        return client.recv(65536)


def test_proxy_tunnels_only_to_allowed_hosts(monkeypatch):
    upstream = socket.create_server(("127.0.0.1", 0))
    target = upstream.getsockname()[1]

    def echo():
        connection, _ = upstream.accept()
        with connection:
            connection.sendall(connection.recv(100).upper())

    threading.Thread(target=echo, daemon=True).start()
    port = confine.start_proxy(["localhost:" + str(target)])
    assert b"403" in ask(port, f"CONNECT localhost:{target} HTTP/1.1\r\n\r\n".encode())  # Resolves to this machine.
    assert b"403" in ask(port, b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
    assert b"405" in ask(port, b"GET http://localhost/ HTTP/1.1\r\n\r\n")
    monkeypatch.setattr(confine, "public", lambda address: True)
    with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
        client.sendall(f"CONNECT localhost:{target} HTTP/1.1\r\nHost: x\r\n\r\nhello".encode())
        reply = b""
        while b"HELLO" not in reply:
            reply += client.recv(100)
    assert reply.startswith(b"HTTP/1.1 200")


# Real Seatbelt sandboxes


def agent_script(repo, body):
    script = repo / "agent.sh"
    script.write_text(
        f"#!/bin/sh\ncat > /dev/null\n{body}\n"
        'echo \'{"type":"result","structured_output":{"status":"done","feedback":"","summary":""}}\'\n'
    )
    script.chmod(0o755)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "agent"], cwd=repo, check=True)
    return Claude(executable="./agent.sh")


@seatbelt
def test_seatbelt_contains_an_agent(go, repo, tmp_path):
    hidden = tmp_path / "hidden"
    hidden.mkdir()
    (hidden / "secret").write_text("private")
    env = tmp_path / "env"
    env.write_text("TOKEN=top-secret\n")
    harness = agent_script(
        repo,
        f"""
echo turn >> $HOME/turns
{{
  echo "turns=$(grep -c turn $HOME/turns)" "token=$TOKEN"
  echo "secret=$(cat {hidden}/secret 2>/dev/null)"
  touch {hidden}/planted 2>/dev/null && echo "outside=writable"
  git config core.hooksPath /x 2>/dev/null && echo "config=writable"
  rm -f .git 2>/dev/null && echo "pointer=writable"
  kill -0 1 2>/dev/null && echo "signal=allowed"
  echo "status=$(git status --porcelain | tr '\\n' ' ')"
}} > report""",
    )
    work = Step("work", harness, "Work", outputs={"report": "report"})
    tests = Check("tests", 'echo "token=[$TOKEN] turns=[$(cat $HOME/turns 2>/dev/null)]"; false')
    box = Seatbelt(env_file=env, hide=["~", hidden])
    result = go(Flow((work * tests).limit(2)), workspace=repo, isolate=True, sandbox=box)
    assert result.status == "exhausted" and "\ntoken=[] turns=[]" in result.feedback, result.feedback
    report = (result.workspace / "report").read_text()
    assert "turns=2 token=top-secret" in report and "secret=\n" in report
    assert "writable" not in report and "allowed" not in report and "status=?? report" in report
    assert not (hidden / "planted").exists()
    for file in ("journal.jsonl", "status.json"):
        assert "top-secret" not in (result.directory / file).read_text()


@seatbelt
def test_seatbelt_without_network(go):
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    check = Check("c", f"curl -sS -m5 http://127.0.0.1:{port}/", sandbox=Seatbelt(network=False))
    result = go(Flow(check))
    listener.close()
    assert result.status == "revise" and "exited with 7" in result.feedback, result.feedback


@seatbelt
def test_seatbelt_hosts_go_through_the_proxy(go):
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    script = (
        'curl -sS -m5 -o /dev/null https://example.com; echo "listed=$?"; '
        f'curl -sS -m5 --noproxy "*" http://127.0.0.1:{port}/; echo "direct=$?"; false'
    )
    check = Check("c", script, sandbox=Seatbelt(network=["localhost"]))
    result = go(Flow(check))
    listener.close()
    assert "blocked a connection to example.com:443" in result.feedback, result.feedback
    assert "listed=56" in result.feedback and "direct=0" not in result.feedback


@seatbelt
def test_seatbelt_timeout_ends_the_command(go):
    check = Check("slow", "sleep 4321", timeout=3, sandbox=Seatbelt())
    assert go(Flow(check)).status == "revise"
    commands = subprocess.check_output(["ps", "-axo", "command="], text=True).splitlines()
    assert "sleep 4321" not in [line.strip() for line in commands]


@seatbelt
def test_seatbelt_gives_a_person_a_terminal(tmp_path):
    room = Room("r", tmp_path, tmp_path / "home")
    command = Seatbelt().wrap(
        ["sh", "-c", "tty; echo typed=$(head -c 2)"], room, name="n", agent=True, interactive=True
    )
    pid, window = pty.fork()
    if pid == 0:
        os.chdir(tmp_path)
        os.execv(command[0], command)
    os.write(window, b"ok\n")
    output = b""
    deadline = time.monotonic() + 20
    while b"typed=" not in output and time.monotonic() < deadline:
        if select.select([window], [], [], 1)[0]:
            try:
                output += os.read(window, 1024)
            except OSError:
                break
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    os.close(window)
    assert b"/dev/ttys" in output and b"typed=ok" in output, output


@seatbelt
def test_seatbelt_reaches_only_its_own_sockets():
    # Short paths: a socket's path is limited to about 100 characters.
    with tempfile.TemporaryDirectory(dir="/tmp") as scratch:
        base = Path(scratch).resolve()
        (base / "w").mkdir()
        servers = []
        for path in (base / "outside.sock", base / "w/inside.sock"):
            server = socket.socket(socket.AF_UNIX)
            server.bind(str(path))
            server.listen()
            servers.append(server)
        probe = (
            "import socket, sys\n"
            "for path in sys.argv[1:]:\n"
            "    try:\n"
            "        socket.socket(socket.AF_UNIX).connect(path); print(path, 'open')\n"
            "    except OSError:\n"
            "        print(path, 'refused')\n"
        )
        command = ["python3", "-c", probe, str(base / "outside.sock"), str(base / "w/inside.sock")]
        wrapped = Seatbelt().wrap(command, Room("r", base / "w", base / "h"), name="n", agent=False)
        output = subprocess.run(wrapped, cwd=base / "w", capture_output=True, text=True, check=True).stdout
        for server in servers:
            server.close()
    assert "outside.sock refused" in output and "inside.sock open" in output, output


@seatbelt
def test_seatbelt_check_passes():
    asyncio.run(Seatbelt(network=["api.anthropic.com"]).check())


# Real Bubblewrap and Podman sandboxes, where available


@bubblewrap
def test_bubblewrap_contains_a_check(go, repo, tmp_path):
    hidden = tmp_path / "hidden"
    hidden.mkdir()
    (hidden / "secret").write_text("PRIVATE")
    # Lowercased output, so that it cannot be mistaken for the command quoted in the feedback.
    script = (
        f"cat {hidden}/secret | tr A-Z a-z; touch {hidden}/planted; "
        "git config core.hooksPath /x && echo CONFIG_CHANGED | tr A-Z a-z; "
        'echo "token=[$TOKEN]"; touch made; false'
    )
    box = Bubblewrap(env_file=tmp_path / "env", hide=["~", hidden], network=False)
    (tmp_path / "env").write_text("TOKEN=abc\n")
    result = go(Flow(Check("c", script, sandbox=box)), workspace=repo, isolate=True)
    assert "private" not in result.feedback and "config_changed" not in result.feedback, result.feedback
    assert "token=[]" in result.feedback and not (hidden / "planted").exists()
    assert (result.workspace / "made").exists()


@podman
def test_podman_runs_a_check(go):
    result = go(Flow(Check("c", "id -u > uid", sandbox=Podman("mickro-factory"))))
    assert result.status == "done", result.feedback
    assert (result.workspace / "uid").read_text().strip() == str(os.getuid())
