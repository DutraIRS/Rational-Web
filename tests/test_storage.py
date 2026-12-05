"""Local storage: where the bytes go, what is left when a write fails, and the signed links to them."""

import os
import time

import pytest
from starlette.testclient import TestClient

from rational import App, Limits
from rational.storage import FILES_PATH, LocalStorage, UploadedFile, check_key, new_key

KEY = "0123456789abcdef0123456789abcdef"


async def chunks(*parts: bytes):
    for part in parts:
        yield part


@pytest.fixture
def storage(tmp_path):
    local = LocalStorage(tmp_path / "files")
    App(storage=local, secret_key="s" * 32)
    return local


async def read(storage, key):
    return b"".join([chunk async for chunk in storage.open(key)])


def test_a_new_key_is_random_hex_and_only_such_keys_pass():
    assert check_key(new_key()) and new_key() != new_key()
    for bad in ("", "../x", "a/b", "..\\x", KEY.upper(), KEY + "0", KEY[:-1], "x" * 32, KEY + ".meta", None, 5):
        with pytest.raises(ValueError, match="not a storage key"):
            check_key(bad)


async def test_a_file_is_stored_and_read_back_with_its_metadata(storage):
    assert await storage.put(KEY, chunks(b"hello ", b"world"), content_type="text/plain", name="a.txt") == 11
    assert await read(storage, KEY) == b"hello world"
    path, meta = storage.locate(KEY)
    assert path.name == KEY and path.parent == storage.directory
    assert meta == {"name": "a.txt", "content_type": "text/plain", "size": 11}
    assert sorted(p.name for p in storage.directory.iterdir()) == [KEY, f"{KEY}.meta"]


async def test_a_large_file_is_written_in_pieces(storage):
    body = os.urandom(3 * 1024 * 1024 + 5)
    pieces = [body[i : i + 100_000] for i in range(0, len(body), 100_000)]
    assert await storage.put(KEY, chunks(*pieces), content_type="a/b", name="x") == len(body)
    assert await read(storage, KEY) == body


async def test_the_clients_name_is_data_it_never_decides_where_the_file_goes(storage):
    await storage.put(KEY, chunks(b"x"), content_type="a/b", name="../../outside.txt")
    assert storage.locate(KEY)[1]["name"] == "../../outside.txt"  # kept as given: clean it before it gets here
    assert not (storage.directory.parent / "outside.txt").exists()
    assert os.listdir(storage.directory.parent) == ["files"]


async def test_a_failed_write_leaves_nothing_behind(storage):
    async def breaks():
        yield b"partial"
        raise RuntimeError("the connection dropped")

    with pytest.raises(RuntimeError, match="dropped"):
        await storage.put(KEY, breaks(), content_type="a/b", name="x")
    assert os.listdir(storage.directory) == []
    with pytest.raises(FileNotFoundError):
        await read(storage, KEY)


async def test_deleting_removes_the_file_and_is_idempotent(storage):
    await storage.put(KEY, chunks(b"x"), content_type="a/b", name="x")
    await storage.delete(KEY)
    await storage.delete(KEY)
    assert os.listdir(storage.directory) == []
    with pytest.raises(FileNotFoundError):
        storage.locate(KEY)


async def test_a_key_that_is_not_a_key_never_touches_the_disk(storage, tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    for bad in ("../secret.txt", "..", "/etc/passwd", "C:\\x", f"{KEY}/../..", "secret.txt"):
        with pytest.raises(ValueError, match="not a storage key"):
            await storage.put(bad, chunks(b"x"), content_type="a/b", name="x")
        with pytest.raises(ValueError, match="not a storage key"):
            storage.locate(bad)
        with pytest.raises(ValueError, match="not a storage key"):
            await storage.delete(bad)
        with pytest.raises(ValueError, match="not a storage key"):
            storage.url(bad)
    assert (tmp_path / "secret.txt").read_text() == "secret"


def test_stale_half_written_files_are_removed_but_fresh_ones_stay(storage):
    storage.directory.mkdir()
    old, fresh = storage.directory / f"{KEY}.part", storage.directory / f"{'f' * 32}.part"
    old.write_bytes(b"x")
    fresh.write_bytes(b"x")
    long_ago = time.time() - 7200
    os.utime(old, (long_ago, long_ago))
    assert storage.remove_stale() == 1
    assert not old.exists() and fresh.exists()
    assert LocalStorage(storage.directory / "missing").remove_stale() == 0


def test_a_link_names_the_file_until_it_expires(storage):
    link = storage.url(KEY, expires=60)
    assert link.startswith(FILES_PATH + "/")
    token = link.rsplit("/", 1)[1]
    assert storage.key_for(token) == KEY
    assert storage.key_for(storage.url(KEY, expires=-1).rsplit("/", 1)[1]) is None


def test_a_link_that_was_not_made_here_names_nothing(storage):
    token = storage.url(KEY).rsplit("/", 1)[1]
    other = LocalStorage(storage.directory)
    App(storage=other, secret_key="another secret key of 32 bytes!!")
    assert other.key_for(token) is None  # another app's secret
    payload, _, mac = token.rpartition(".")
    for bad in ("", ".", "x", token + "x", payload + "." + mac[::-1], "../" + token, payload):
        assert storage.key_for(bad) is None
    foreign = storage._app.signer("rational.session.cookie").sign([KEY, int(time.time()) + 60])  # another purpose
    assert storage.key_for(foreign) is None
    traversal = storage._app.signer("rational.storage.url").sign(["../../etc/passwd", int(time.time()) + 60])
    assert storage.key_for(traversal) is None  # even a genuine signature does not make a path a key


def test_a_storage_without_an_app_cannot_make_links(tmp_path):
    with pytest.raises(RuntimeError, match="App"):
        LocalStorage(tmp_path).url(KEY)
    assert LocalStorage(tmp_path).key_for("x.y") is None


def test_links_can_be_given_a_base_address(tmp_path):
    local = LocalStorage(tmp_path, base_url="https://cdn.example.com/app/")
    App(storage=local, secret_key="s" * 32)
    assert local.url(KEY).startswith("https://cdn.example.com/app" + FILES_PATH + "/")


def test_what_the_handler_receives_is_a_frozen_typed_object():
    file = UploadedFile(name="a.png", content_type="image/png", size=3, key=KEY, url="/x")
    assert file.model_dump()["key"] == KEY
    with pytest.raises(ValueError, match="frozen"):
        file.name = "b"


def test_the_limits_for_uploads_are_checked():
    assert Limits().max_upload_bytes == 10 * 1024 * 1024
    assert Limits().upload_limit.count == 30 and Limits().upload_quota_limit.window == 3600
    assert Limits(upload_rate=None, upload_quota=None).upload_limit is None
    assert Limits(upload_quota=None).upload_quota_limit is None
    for bad in ({"max_upload_bytes": 0}, {"upload_rate": "lots"}, {"upload_quota": 0}):
        with pytest.raises(ValueError, match=r"upload|rate|least"):
            Limits(**bad)


def test_local_storage_in_production_needs_a_secret_before_the_first_upload(tmp_path, monkeypatch):
    monkeypatch.delenv("RATIONAL_SECRET_KEY", raising=False)
    app = App(storage=LocalStorage(tmp_path), debug=False)
    with pytest.raises(RuntimeError, match="secret"), TestClient(app):
        pass
    with TestClient(App(storage=LocalStorage(tmp_path), debug=False, secret_key="s" * 32)):
        pass


def test_the_app_closes_its_storage_when_it_stops(tmp_path):
    closed = []

    class Recording(LocalStorage):
        async def close(self):
            closed.append(True)

    with TestClient(App(storage=Recording(tmp_path), secret_key="s" * 32)):
        assert closed == []
    assert closed == [True]
