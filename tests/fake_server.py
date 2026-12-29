"""A tiny in-memory AccountantWS server for tests (an httpx MockTransport)."""
from __future__ import annotations

import json

import httpx

BASE = "https://api.test.example"
STORAGE = "https://storage.test.example"


class FakeServer:
    def __init__(self):
        self.password = "secret"
        self.sessions: set[str] = set()
        self.clients = {"active": [{"id": 7, "user_full_name": "Ann Lee", "user_email": "Ann@Example.com"}], "inactive": [], "archive": [], "bns_active": []}
        self.files: dict[tuple, list[dict]] = {}
        self.blobs: dict[int, bytes] = {}
        self.requests: list[httpx.Request] = []
        self.logins = 0
        self.expire_next = False
        self.always_500 = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = request.url
        if url.host == "storage.test.example":
            return self._storage(request)
        if url.path == "/api/config/":
            return httpx.Response(401, headers={"set-cookie": "csrftoken=tok123; Path=/"})
        if url.path == "/api/authentication/":
            return self._login(request)
        if not self._logged_in(request):
            if request.url.path.startswith("/file_download/"):
                return httpx.Response(302, headers={"location": "/signin/"})
            return httpx.Response(500)  # what the real server does for JSON endpoints without a session
        if self.always_500:
            return httpx.Response(500)
        if url.path == "/api/userlist/":
            return httpx.Response(200, json={"data": self.clients[url.params["section"]], "edit_mode": True})
        if url.path == "/api/clientdashboard/":
            key = (url.params["cat"], url.params["upload_type"])
            return httpx.Response(200, json={"data": self.files.get(key, [])})
        if url.path.startswith("/file_download/"):
            file_id = int(url.path.strip("/").split("/")[-1])
            if file_id not in self.blobs:
                return httpx.Response(302, headers={"location": "error"})
            return httpx.Response(302, headers={"location": f"{STORAGE}/blob/{file_id}?sig=abc"})
        return httpx.Response(404)

    def _login(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["x-csrftoken"] == "tok123"
        body = dict(pair.split("=") for pair in request.content.decode().split("&"))
        self.logins += 1
        if body["password"] != self.password:
            return httpx.Response(412, json={"query_response": {"fail_response": [{"key": "password", "value": "Incorrect password"}]}})
        session = f"sess{self.logins}"
        self.sessions.add(session)
        return httpx.Response(200, json={"path": "/dashboard/"}, headers={"set-cookie": f"sessionid={session}; Path=/"})

    def _logged_in(self, request: httpx.Request) -> bool:
        if self.expire_next:
            self.expire_next = False
            self.sessions.clear()
        return request.headers.get("cookie", "").split("sessionid=")[-1].split(";")[0] in self.sessions

    def _storage(self, request: httpx.Request) -> httpx.Response:
        assert "cookie" not in request.headers, "session cookie leaked to the storage host"
        return httpx.Response(200, content=self.blobs[int(request.url.path.split("/")[-1])])


def file_row(file_id: int, name: str, year=2024, bns="", version=1) -> dict:
    return {"id": file_id, "f_file_name": [{"type": "text", "value": name, "badgeType": None}, {"type": "badge", "value": "Admin Only"}],
            "f_year": year, "f_file_cat_name": "W2", "f_bns_name": bns, "f_version": version, "f_upload_time": "01-02-2025 10:00 AM"}


def pdf_bytes(extra: str = "") -> bytes:
    """A small real PDF (10+ words so it counts as a text page) holding only non-personal text."""
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 80), "Wages and tax statement summary page with enough ordinary words to count as text 52,000.00", fontsize=9)
    for i, line in enumerate(extra.split("|") if extra else []):
        page.insert_text((50, 110 + 15 * i), line, fontsize=9)
    return doc.tobytes()
