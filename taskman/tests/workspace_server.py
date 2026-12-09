"""The Taskman server of a store, in a thread, with a browser session: for tests of the workspace API."""
from __future__ import annotations

import threading

from taskman.server import SESSION_COOKIE, make_server
from taskman.storage.accounts import create_token


class WorkspaceServer:
    """Serves ``store`` on 127.0.0.1. ``headers`` sign each request in as ``person``, from the server's own page.

    The person defaults to the actor of the store, so changes keep the author that the test expects.
    """

    def __init__(self, store, person: str | None = None) -> None:
        _, token = create_token(store, person or store.actor, "browser", 1)
        self.http = make_server("127.0.0.1", 0, store, log=False)
        self.thread = threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.http.server_port}"
        self.cookie = f"{SESSION_COOKIE}={token}"
        self.headers = {"Content-Type": "application/json", "X-Taskman": "1", "Origin": self.base, "Cookie": self.cookie}

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
