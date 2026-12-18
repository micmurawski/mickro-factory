"""Starts one command of a local sandbox (Seatbelt, Bubblewrap) with a clean environment.

    confine.py SETTINGS COMMAND...

SETTINGS is JSON: {"env": {...}, "env_file": path or null, "allow": [host, ...] or null}.
The command gets only `env`, plus the variables of `env_file`, which is read here so that
credentials never appear in a command line. With `allow`, it also gets an HTTPS proxy on
127.0.0.1 that connects only to those hosts; every "@PROXY_PORT@" in the command becomes
its port, so that the sandbox can permit that one port and nothing else.

Executed as a file, with the standard library only, like guard.py.
"""

import ipaddress
import json
import os
import signal
import socket
import subprocess
import sys
import threading

PORT = "@PROXY_PORT@"
HEAD_LIMIT = 65536


def read_env_file(path: str) -> dict[str, str]:
    """Docker's --env-file format: KEY=value taken literally, a bare KEY copies this environment."""
    values = {}
    with open(path, encoding="utf-8") as file:
        for line in file:
            line = line.rstrip("\r\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            key, equals, value = line.partition("=")
            key = key.strip()
            if not key:
                raise ValueError(f"{path}: a line has no variable name")
            if equals:
                values[key] = value
            elif key in os.environ:
                values[key] = os.environ[key]
    return values


def allowed(host: str, port: int, rules: list[str]) -> bool:
    """`example.com` allows port 443 of that host, `*.example.com` its subdomains, `host:port` another port."""
    host = host.lower().rstrip(".")
    for rule in rules:
        name, _, wanted = rule.lower().partition(":")
        if port != (int(wanted) if wanted.isdigit() else 443):
            continue
        if host == name or (name.startswith("*.") and host.endswith(name[1:])):
            return True
    return False


def public(address: str) -> bool:
    """Allowed names must not lead to this machine or its local network services."""
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast)


def pipe(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    finally:
        for end in (target, source):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def connect(host: str, port: int) -> socket.socket | None:
    """A connection to the first public address of host, or None if it has none.

    It connects to the address that was checked, so that a second lookup cannot change it.
    """
    failure = None
    candidates = [entry for entry in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM) if public(entry[4][0])]
    for family, kind, protocol, _, address in candidates:
        upstream = socket.socket(family, kind, protocol)
        try:
            upstream.settimeout(30)
            upstream.connect(address)
            upstream.settimeout(None)
            return upstream
        except OSError as exc:
            upstream.close()
            failure = exc
    if failure:
        raise failure
    return None


def serve(client: socket.socket, rules: list[str]) -> None:
    try:
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = client.recv(4096)
            if not chunk or len(head) > HEAD_LIMIT:
                return
            head += chunk
        line = head.split(b"\r\n", 1)[0].decode("latin-1")
        method, target, *_ = [*line.split(" "), "", ""]
        host, _, port = target.rpartition(":")
        host = host.strip("[]")
        if method.upper() != "CONNECT" or not port.isdigit():
            client.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\nOnly HTTPS (CONNECT) is proxied.\n")
            return
        if not allowed(host, int(port), rules):
            print(f"mickro-factory: blocked a connection to {host}:{port}", file=sys.stderr, flush=True)
            client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\nThis host is not allowed by the sandbox.\n")
            return
        upstream = connect(host, int(port))
    except OSError:
        try:
            client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
        except OSError:
            pass
        return
    if upstream is None:
        client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\nThe host resolves to a local address.\n")
        return
    with upstream:
        try:
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            if rest := head.split(b"\r\n\r\n", 1)[1]:
                upstream.sendall(rest)
        except OSError:
            return
        back = threading.Thread(target=pipe, args=(upstream, client), daemon=True)
        back.start()
        pipe(client, upstream)
        back.join()


def start_proxy(rules: list[str]) -> int:
    server = socket.create_server(("127.0.0.1", 0))

    def accept() -> None:
        while True:
            client, _ = server.accept()
            threading.Thread(target=_close_after, args=(client, rules), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    return server.getsockname()[1]


def _close_after(client: socket.socket, rules: list[str]) -> None:
    with client:
        serve(client, rules)


def main() -> int:
    settings, command = json.loads(sys.argv[1]), sys.argv[2:]
    env = dict(settings.get("env") or {})
    try:
        if settings.get("env_file"):
            env.update(read_env_file(settings["env_file"]))
    except (OSError, ValueError) as exc:
        print(f"mickro-factory: cannot read the env file: {exc}", file=sys.stderr)
        return 126
    rules = settings.get("allow")
    if rules is None:
        try:
            os.execvpe(command[0], command, env)
        except OSError as exc:
            print(f"{command[0]}: {exc.strerror}", file=sys.stderr)
            return 127
    port = str(start_proxy(rules))
    proxy = f"http://127.0.0.1:{port}"
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        env[name] = env[name.lower()] = proxy
    env["NODE_USE_ENV_PROXY"] = "1"  # Node's own fetch ignores the variables above otherwise.
    command = [part.replace(PORT, port) for part in command]
    # The terminal signals the whole group, the command included. This process must outlive it
    # to keep proxying; unlike SIG_IGN, a handler is not inherited by the command.
    for number in (signal.SIGINT, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(number, lambda *_: None)
    try:
        child = subprocess.Popen(command, env=env)
    except OSError as exc:
        print(f"{command[0]}: {exc.strerror}", file=sys.stderr)
        return 127
    signal.signal(signal.SIGTERM, lambda number, _: child.send_signal(number))
    code = child.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.stdout.flush()
    os._exit(main())
