"""Log a command-line script in to the running app."""

from getpass import getpass

import httpx


def log_in(api: httpx.Client) -> None:
    """Ask for the username and password, which are not shown or stored."""
    name = input("Verity username: ")
    reply = api.post("/account/login", json={"username": name, "password": getpass("Password: ")})
    if not reply.is_success:
        raise SystemExit(reply.json().get("detail", "Could not log in."))
