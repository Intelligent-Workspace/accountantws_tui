"""Authenticated HTTP access to AccountantWS.

`ApiSession` owns everything about *how* we talk to the server: cookies, the CSRF
token, logging in again when the session expires, and downloading files. Other API
classes (clients, documents) only say *what* to ask for.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from .errors import AuthenticationError, ConnectionFailedError, DownloadError, ServerError, SessionExpiredError

SIGNIN_PATH = "/signin/"
CSRF_COOKIE = "csrftoken"
SESSION_COOKIE = "sessionid"


@dataclass(frozen=True)
class Credentials:
    admin_code: str
    email: str
    password: str


class ApiSession:
    """A logged-in conversation with one AccountantWS server."""

    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None, timeout: float = 60.0):
        self._base_url = base_url.rstrip("/") + "/"
        self._transport = transport
        self._timeout = timeout
        self._credentials: Credentials | None = None
        self._http = self._new_client()

    # ------------------------------------------------------------------ login
    def login(self, credentials: Credentials) -> None:
        """Log in and remember the credentials in memory so we can log in again."""
        self._credentials = credentials
        self._http.cookies.clear()
        self._fetch_csrf_cookie()
        response = self._http.post(
            "api/authentication/?section=signin",
            data={"admin_code": credentials.admin_code, "email": credentials.email, "password": credentials.password},
            headers=self._write_headers(),
        )
        if response.status_code in (401, 412):
            raise AuthenticationError(self._login_error_message(response))
        if response.status_code != 200 or SESSION_COOKIE not in self._http.cookies:
            raise ServerError("Login did not return a session", response.status_code)

    def _fetch_csrf_cookie(self) -> None:
        # This endpoint always sets the CSRF cookie, even when we are not logged in.
        self._http.get("api/config/")
        if CSRF_COOKIE not in self._http.cookies:
            raise ServerError("Server did not provide a CSRF cookie")

    @staticmethod
    def _login_error_message(response: httpx.Response) -> str:
        try:
            errors = response.json()["query_response"]["fail_response"] or []
            return "; ".join(item["value"] for item in errors) or "Login failed"
        except (ValueError, KeyError, TypeError):
            return "Login failed"

    # ---------------------------------------------------------------- requests
    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a JSON endpoint. Logs in again once if the session has expired."""
        return self._with_relogin(lambda: self._get_json_once(path, params))

    def download(self, path: str, destination: Path) -> None:
        """Stream a file to `destination`. Logs in again once if the session has expired."""
        self._with_relogin(lambda: self._download_once(path, destination))

    def close(self) -> None:
        self._http.close()

    # --------------------------------------------------------------- internals
    def _new_client(self) -> httpx.Client:
        return httpx.Client(base_url=self._base_url, transport=self._transport, timeout=self._timeout, follow_redirects=False)

    def _write_headers(self) -> dict[str, str]:
        # Django's CSRF check wants the token in a header, plus a Referer on HTTPS.
        return {"X-CSRFToken": self._http.cookies.get(CSRF_COOKIE, ""), "Referer": self._base_url}

    def _with_relogin(self, action):
        try:
            return self._reaching_the_server(action)
        except SessionExpiredError:
            if self._credentials is None:
                raise
            self.login(self._credentials)
            try:
                return self._reaching_the_server(action)
            except SessionExpiredError as error:
                raise ServerError("Request still failing after logging in again") from error

    @staticmethod
    def _reaching_the_server(action):
        """Network trouble (no internet, timeout, dropped connection) becomes one error type that callers can recognise and retry later."""
        try:
            return action()
        except httpx.TransportError as error:
            raise ConnectionFailedError(f"Could not reach the server ({type(error).__name__})") from error

    def _get_json_once(self, path: str, params: dict[str, Any] | None) -> Any:
        response = self._http.get(path.lstrip("/"), params=params)
        # Without a valid session the JSON endpoints answer 500 (their handlers return nothing),
        # so 500 is treated as "maybe expired": we log in again once and retry.
        if self._is_signin_redirect(response) or response.status_code in (401, 403, 500):
            raise SessionExpiredError("Session expired")
        if response.status_code != 200:
            raise ServerError(f"GET {path} returned {response.status_code}", response.status_code)
        try:
            return response.json()
        except json.JSONDecodeError as error:
            raise ServerError(f"GET {path} did not return JSON") from error

    def _download_once(self, path: str, destination: Path) -> None:
        response = self._http.get(path.lstrip("/"))
        if self._is_signin_redirect(response):
            raise SessionExpiredError("Session expired")
        if not response.is_redirect:
            raise DownloadError(f"{path} did not redirect to a file (status {response.status_code})")
        location = response.headers["location"]
        if location == "error":  # the server answers url="error" for e-signed files it cannot fetch
            raise DownloadError("The server could not produce this file (e-signed document?)")
        self._stream_to_disk(urljoin(str(response.url), location), destination)

    def _stream_to_disk(self, url: str, destination: Path) -> None:
        # The storage link is signed and short-lived (about 10 seconds) so start at once.
        # It normally lives on another host, which must not receive our session cookies.
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".part")
        if self._is_own_host(url):
            self._write_stream(self._http, url, temporary, destination)
        else:
            with httpx.Client(transport=self._transport, timeout=self._timeout, follow_redirects=True) as storage:
                self._write_stream(storage, url, temporary, destination)
        temporary.replace(destination)

    def _write_stream(self, client: httpx.Client, url: str, temporary: Path, destination: Path) -> None:
        with client.stream("GET", url) as response:
            if self._is_signin_redirect(response):
                raise SessionExpiredError("Session expired")
            if response.status_code != 200:
                raise DownloadError(f"Storage returned {response.status_code} for {destination.name}")
            with temporary.open("wb") as handle:
                for chunk in response.iter_bytes():
                    handle.write(chunk)

    def _is_signin_redirect(self, response: httpx.Response) -> bool:
        return response.is_redirect and urlparse(response.headers.get("location", "")).path.startswith(SIGNIN_PATH)

    def _is_own_host(self, url: str) -> bool:
        return urlparse(url).netloc == urlparse(self._base_url).netloc
