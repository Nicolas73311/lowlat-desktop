#!/usr/bin/env python3
"""Log in to the signaling service and hand lowlatd its session.

The service authenticates a host by a session token it hands out at login,
and logging in is a person's job: it may need a second factor, and a new
address has to be confirmed from the account's mail. So this is a script a
person runs, not a step the service takes. The token it obtains stays valid
for as long as lowlatd keeps its signaling connection, which is what the
daemon does on its own; a machine that has been off for a week logs in again.

    lowlat-login                      # print what to put in lowlatd.env
    sudo lowlat-login --install       # write it there; leave hosting off
    sudo lowlat-login --peer          # record the host peer id (KESSEL_SESSION from the env)
    sudo lowlat-login --logout        # revoke the session lowlatd.env carries

Installed as lowlat-login; scripts/kessel-login.py in a checkout.

The API host comes from KESSEL_API_SERVER when set. Standard library only.
"""

import argparse
import getpass
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

DEFAULT_API = "https://kessel-api.parsec.app"
ENV_FILE = "/etc/lowlat/lowlatd.env"
UNIT = "lowlatd"

# The scopes the established host application asks for. Only ws.host is what
# the daemon uses; the other two let this same session read and revoke itself.
SCOPES = ["ws.host", "ws.client", "api.writer"]


def api_base():
    host = os.environ.get("KESSEL_API_SERVER", "").strip() or DEFAULT_API
    if "://" not in host:
        host = "https://" + host
    return host.rstrip("/")


def call(method, path, body=None, token=None):
    """One request; answers (status, parsed body or None)."""
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(api_base() + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, parse(response.read())
    except urllib.error.HTTPError as error:
        return error.code, parse(error.read())
    except urllib.error.URLError as error:
        sys.exit("kessel-login: cannot reach %s: %s" % (api_base(), error.reason))


def parse(raw):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return {"error": raw.decode(errors="replace")[:200]}


def reason(body):
    """What the service said went wrong, in its own words."""
    if not isinstance(body, dict):
        return "no reason given"
    codes = ",".join(code.get("type", "?") for code in body.get("codes", []) if isinstance(code, dict))
    text = body.get("error", "")
    return "%s%s" % (codes + ": " if codes else "", text or "no reason given")


def login():
    email = input("email: ").strip()
    password = getpass.getpass("password: ")
    tfa = input("two-factor code (empty if none): ").strip()
    body = {"email": email, "password": password, "session_scopes": SCOPES}
    if tfa:
        body["tfa"] = tfa
    status, answer = call("POST", "/v2/auth", body)
    # A created session is answered 201. Taking only 200 threw a successful
    # login away and left the session it created on the account.
    if status in (200, 201) and isinstance(answer, dict) and answer.get("session_id"):
        return answer
    if status == 403 and "ip_unverified" in reason(answer):
        sys.exit(
            "kessel-login: the service sent a mail to confirm this address; "
            "confirm it and run this again (a two-factor code skips the check)"
        )
    sys.exit("kessel-login: login refused, status=%d %s" % (status, reason(answer)))


def account_name(token):
    status, answer = call("GET", "/me", token=token)
    if status == 200 and isinstance(answer, dict):
        return answer.get("data", {}).get("name", "")
    return ""


def read_env():
    try:
        with open(ENV_FILE) as handle:
            return handle.read()
    except OSError as error:
        sys.exit("kessel-login: cannot read %s: %s" % (ENV_FILE, error))


def save_env(lines):
    """Write the settings back atomically and keep the file private (0600)."""
    folder = os.path.dirname(ENV_FILE)
    descriptor, temporary = tempfile.mkstemp(prefix=".lowlat-login-", dir=folder)
    try:
        with os.fdopen(descriptor, "w") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write("\n".join(lines) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, ENV_FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_session(token):
    # Tokens are opaque environment values. Refuse line injection and shell/
    # systemd quoting syntax instead of risking an extra environment setting.
    if any(not (char.isascii() and (char.isalnum() or char in "-_.~+/=")) for char in token):
        raise ValueError("session token contains unsupported characters")


def validate_peer(peer):
    # The host peer id is a base64url token from the service (for example
    # 3MkV5c6JqRDVhjiNC5BUshzmquH). Anything else (including an embedded
    # space or newline) would inject a second setting or a broken link.
    if not (8 <= len(peer) <= 64 and all(
        char.isascii() and (char.isalnum() or char in "-_") for char in peer
    )):
        raise ValueError("host peer id must be base64url (8 to 64 characters)")


def set_line(lines, key, value):
    """Replace the key's line in place, or append one when it is missing."""
    replaced = False
    for at, line in enumerate(lines):
        if line.startswith(key + "="):
            lines[at] = key + "=" + value
            replaced = True
    if not replaced:
        lines.append(key + "=" + value)


def install(token, peer=""):
    """Put the token and host peer id on their lines, keeping everything else."""
    peer = "" if peer is None else str(peer)
    validate_session(token)
    if peer:
        validate_peer(peer)
    lines = read_env().splitlines()
    set_line(lines, "KESSEL_SESSION", token)
    set_line(lines, "KESSEL_HOST_PEER", peer)
    save_env(lines)
    # Changing accounts must not silently reopen hosting. The user starts it
    # from the desktop after login, where visible controls can be checked.
    subprocess.run(["systemctl", "stop", UNIT], check=True)


def install_peer(peer):
    """Update only the host peer id, keeping the session and everything else."""
    peer = "" if peer is None else str(peer)
    if not peer:
        raise ValueError("host peer id is empty")
    validate_peer(peer)
    lines = read_env().splitlines()
    set_line(lines, "KESSEL_HOST_PEER", peer)
    save_env(lines)


def installed_token():
    for line in read_env().splitlines():
        if line.startswith("KESSEL_SESSION="):
            return line[len("KESSEL_SESSION="):].strip()
    return ""


def machine_id():
    try:
        with open("/etc/machine-id") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def listed_host_peer(token):
    """The peer id of this machine's host, from the account's host listing."""
    status, answer = call("GET", "/v2/hosts?mode=desktop", token=token)
    if status != 200 or not isinstance(answer, dict):
        sys.exit("kessel-login: cannot list hosts, status=%d %s" % (status, reason(answer)))
    hosts = answer.get("data")
    if not isinstance(hosts, list):
        hosts = answer.get("hosts", [])
    machine = machine_id()
    chosen = None
    for host in hosts:
        if not isinstance(host, dict):
            continue
        # self:true marks this account's own host; device_id is the fallback
        # for a listing that omits the flag.
        if host.get("self") is True:
            chosen = host
            break
        if chosen is None and machine and host.get("device_id") == machine:
            chosen = host
    if chosen is None:
        sys.exit("kessel-login: no host for this machine in the account listing")
    # The service names the peer `peer_id`; a listing that predates the rename
    # carries the same value as `id`, so that is the fallback.
    ident = chosen.get("peer_id") or chosen.get("id")
    keys = ", ".join(sorted(str(key) for key in chosen)) or "no fields"
    if ident is None:
        sys.exit(
            "kessel-login: the chosen host carries neither peer_id nor id; "
            "the host listing has these keys: %s" % keys
        )
    peer = str(ident)
    try:
        validate_peer(peer)
    except ValueError:
        sys.exit(
            "kessel-login: the chosen host's peer id %r is not base64url "
            "(8 to 64 characters, from peer_id/id); the host listing has "
            "these keys: %s" % (peer, keys)
        )
    return peer


def need_root(what):
    if os.geteuid() != 0:
        sys.exit("kessel-login: %s needs to run as root (sudo)" % what)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install", action="store_true", help="save the session securely and leave hosting off")
    mode.add_argument("--logout", action="store_true", help="revoke the session %s carries" % ENV_FILE)
    mode.add_argument(
        "--peer", action="store_true",
        help="record this machine's host peer id using KESSEL_SESSION from the environment; asks no password",
    )
    args = parser.parse_args()

    if args.peer:
        need_root("--peer")
        token = os.environ.get("KESSEL_SESSION", "").strip()
        if not token:
            sys.exit("kessel-login: --peer needs KESSEL_SESSION in the environment")
        peer = listed_host_peer(token)
        install_peer(peer)
        print("kessel-login: host peer %s written to %s" % (peer, ENV_FILE))
        return

    if args.logout:
        need_root("--logout")
        subprocess.run(["systemctl", "stop", UNIT], check=True)
        token = installed_token()
        if not token:
            sys.exit("kessel-login: %s carries no session" % ENV_FILE)
        status, answer = call("DELETE", "/auth/sessions", token=token)
        if status != 204:
            sys.exit("kessel-login: revoke refused, status=%d %s" % (status, reason(answer)))
        install("")
        print("kessel-login: session revoked and removed; hosting stopped")
        return

    if args.install:
        need_root("--install")

    session = login()
    token = session["session_id"]
    name = account_name(token)
    print("kessel-login: logged in as %s, host peer %s" % (name or "?", session.get("host_peer_id", "?")))
    if args.install:
        install(token, session.get("host_peer_id", ""))
        print("kessel-login: written securely to %s; open Lowlat from your desktop to start hosting" % ENV_FILE)
    else:
        print("KESSEL_SESSION=" + token)


if __name__ == "__main__":
    main()
