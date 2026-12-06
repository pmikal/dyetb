import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import create_app  # noqa: E402


@pytest.fixture
def client(tmp_path):
    return create_app(str(tmp_path / "test.db")).test_client()


def add(client, title="buy milk"):
    return client.post("/todos", json={"title": title})


def test_create_and_get(client):
    r = add(client)
    assert r.status_code == 201
    assert r.json == {"id": 1, "title": "buy milk", "done": False}
    assert client.get("/todos/1").json == r.json


def test_create_validation(client):
    assert client.post("/todos", json={}).status_code == 400
    assert client.post("/todos", json={"title": "  "}).status_code == 400
    assert client.post("/todos", json={"title": 5}).status_code == 400
    assert client.post("/todos", data="nope").status_code == 400


def test_list_and_filter(client):
    add(client, "a")
    add(client, "b")
    client.patch("/todos/2", json={"done": True})
    assert [t["title"] for t in client.get("/todos").json] == ["a", "b"]
    assert [t["title"] for t in client.get("/todos?done=true").json] == ["b"]
    assert [t["title"] for t in client.get("/todos?done=false").json] == ["a"]
    assert client.get("/todos?done=maybe").status_code == 400


def test_update(client):
    add(client)
    r = client.patch("/todos/1", json={"title": "new", "done": True})
    assert r.json == {"id": 1, "title": "new", "done": True}
    assert client.patch("/todos/1", json={"done": "yes"}).status_code == 400
    assert client.patch("/todos/1", json={"title": ""}).status_code == 400
    assert client.patch("/todos/1", json=[1]).status_code == 400
    assert client.patch("/todos/99", json={"done": True}).status_code == 404


def test_delete(client):
    add(client)
    assert client.delete("/todos/1").status_code == 204
    assert client.get("/todos/1").status_code == 404
    assert client.delete("/todos/1").status_code == 404


def test_persistence(tmp_path):
    path = str(tmp_path / "p.db")
    add(create_app(path).test_client())
    assert len(create_app(path).test_client().get("/todos").json) == 1
