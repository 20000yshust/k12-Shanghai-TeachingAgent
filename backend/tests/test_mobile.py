# 作者: Niles Yang，商用必究
"""手机传图：口令、收件箱、局域网来的请求只能碰传图的两个地址。"""

from __future__ import annotations

from fastapi.testclient import TestClient

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


def remote(app) -> TestClient:
    """模拟手机：来自局域网别的地址。"""
    return TestClient(app, client=("192.168.1.23", 50000))


def test_phone_upload_lands_in_the_inbox_and_the_computer_can_fetch_it(client):
    info = client.get("/api/mobile/info").json()
    token = info["url"].rsplit("/", 1)[-1]
    phone = remote(client.app)

    page = phone.get(f"/m/{token}")
    assert page.status_code == 200 and "拍照" in page.text

    sent = phone.post(f"/api/mobile/{token}/upload", files={"file": ("a.jpg", JPEG, "image/jpeg")})
    assert sent.status_code == 200
    rows = client.get("/api/mobile/inbox").json()
    assert [row["name"] for row in rows] == [sent.json()["name"]]
    assert client.get(rows[0]["url"]).content == JPEG
    assert client.delete(rows[0]["url"]).status_code == 204
    assert client.get("/api/mobile/inbox").json() == []


def test_a_wrong_token_or_a_non_image_is_refused(client):
    token = client.get("/api/mobile/info").json()["url"].rsplit("/", 1)[-1]
    phone = remote(client.app)
    assert phone.get("/m/nope").status_code == 404
    bad = phone.post("/api/mobile/nope/upload", files={"file": ("a.jpg", JPEG, "image/jpeg")})
    assert bad.status_code == 404
    text = phone.post(f"/api/mobile/{token}/upload", files={"file": ("a.txt", b"hi", "text/plain")})
    assert text.status_code == 415


def test_remote_clients_cannot_reach_anything_else(client):
    phone = remote(client.app)
    for path in ("/api/students", "/api/mobile/info", "/api/mobile/inbox", "/api/settings/llm"):
        assert phone.get(path).status_code == 403, path
    assert phone.put("/api/settings/llm/key", json={"api_key": "x"}).status_code == 403


def test_renewing_the_token_kills_the_old_link(client):
    old = client.get("/api/mobile/info").json()["url"].rsplit("/", 1)[-1]
    new = client.post("/api/mobile/renew").json()["url"].rsplit("/", 1)[-1]
    assert old != new
    phone = remote(client.app)
    assert phone.get(f"/m/{old}").status_code == 404
    assert phone.get(f"/m/{new}").status_code == 200


def test_files_without_a_path_answer_404_not_500(client):
    assert client.get("/api/files/999").status_code == 404
