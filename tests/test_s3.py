"""S3 storage: the signer against the examples AWS publishes, the storage against a fake S3, and (with
``RATIONAL_TEST_S3`` set) against a real server such as MinIO.

The AWS examples are in the S3 API reference, under "Signature Calculations for the Authorization Header"
and "Authenticating Requests: Using Query Parameters".
"""

import hashlib
import os
import re
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qsl, unquote

import pytest

httpx = pytest.importorskip("httpx")

from rational.s3 import (  # noqa: E402 - after the importorskip
    EMPTY_SHA256,
    MIN_PART_BYTES,
    S3Storage,
    SigV4,
    StorageError,
    canonical_query,
    sha256_hex,
)

ACCESS, SECRET = "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
AWS_DAY = datetime(2013, 5, 24, tzinfo=UTC)
KEY = "0123456789abcdef0123456789abcdef"


# -- the signer, against the examples AWS publishes ----------------------------------------------------


@pytest.fixture
def aws():
    return SigV4(ACCESS, SECRET, "us-east-1")


def test_aws_example_get_object_with_a_range_header(aws):
    headers = {
        "Host": "examplebucket.s3.amazonaws.com",
        "Range": "bytes=0-9",
        "x-amz-content-sha256": EMPTY_SHA256,
        "x-amz-date": "20130524T000000Z",
    }
    canonical, _ = aws.canonical_request("GET", "/test.txt", {}, headers, EMPTY_SHA256)
    assert canonical == (
        "GET\n/test.txt\n\nhost:examplebucket.s3.amazonaws.com\nrange:bytes=0-9\n"
        f"x-amz-content-sha256:{EMPTY_SHA256}\nx-amz-date:20130524T000000Z\n\n"
        f"host;range;x-amz-content-sha256;x-amz-date\n{EMPTY_SHA256}"
    )
    assert hashlib.sha256(canonical.encode()).hexdigest() == (
        "7344ae5b7ee6c3e7e6b0fe0640412a37625d1fbfff95c48bbb2dc43964946972"
    )
    assert aws.authorization("GET", "/test.txt", {}, headers, EMPTY_SHA256, AWS_DAY) == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,"
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date,"
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


def test_aws_example_put_object_with_a_storage_class(aws):
    payload = sha256_hex(b"Welcome to Amazon S3.")
    assert payload == "44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072"
    headers = {
        "Host": "examplebucket.s3.amazonaws.com",
        "Date": "Fri, 24 May 2013 00:00:00 GMT",
        "x-amz-date": "20130524T000000Z",
        "x-amz-storage-class": "REDUCED_REDUNDANCY",
        "x-amz-content-sha256": payload,
    }
    canonical, _ = aws.canonical_request("PUT", "/test$file.text", {}, headers, payload)
    assert canonical.splitlines()[1] == "/test%24file.text"  # the dollar sign is encoded once
    assert aws.authorization("PUT", "/test$file.text", {}, headers, payload, AWS_DAY) == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,"
        "SignedHeaders=date;host;x-amz-content-sha256;x-amz-date;x-amz-storage-class,"
        "Signature=98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"
    )


def test_aws_examples_get_bucket_lifecycle_and_list_objects(aws):
    headers = {
        "host": "examplebucket.s3.amazonaws.com",
        "x-amz-content-sha256": EMPTY_SHA256,
        "x-amz-date": "20130524T000000Z",
    }
    lifecycle = aws.authorization("GET", "/", {"lifecycle": ""}, headers, EMPTY_SHA256, AWS_DAY)
    assert lifecycle.endswith("Signature=fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543")
    listing = aws.authorization("GET", "/", {"max-keys": "2", "prefix": "J"}, headers, EMPTY_SHA256, AWS_DAY)
    assert listing.endswith("Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")


def test_aws_example_presigned_get_object(aws):
    query = aws.presign("GET", "examplebucket.s3.amazonaws.com", "/test.txt", {}, expires=86400, when=AWS_DAY)
    assert query == (
        "X-Amz-Algorithm=AWS4-HMAC-SHA256"
        "&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20130524%2Fus-east-1%2Fs3%2Faws4_request"
        "&X-Amz-Date=20130524T000000Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host"
        "&X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"
    )


def test_the_canonical_query_is_sorted_and_encoded():
    assert canonical_query({"b": "2 3", "a": "x/y", "uploads": ""}) == "a=x%2Fy&b=2%203&uploads="
    assert canonical_query([("a", "2"), ("a", "1")]) == "a=1&a=2"


# -- the storage, against a fake S3 ------------------------------------------------------------------------


class FakeS3:
    """Enough of S3 for the storage: objects and multipart uploads. It checks every signature itself."""

    def __init__(self, bucket="bucket", *, path_style=True):
        self.bucket = bucket
        self.path_style = path_style
        self.signer = SigV4(ACCESS, SECRET, "us-east-1")
        self.objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.uploads: dict[str, dict] = {}
        self.calls: list[str] = []
        self.fail: dict[str, httpx.Response] = {}  # "METHOD query-name" -> answer

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def check_signature(self, request):
        auth = request.headers["authorization"]
        found = re.fullmatch(
            r"AWS4-HMAC-SHA256 Credential=(\S+?)/(\d{8})/us-east-1/s3/aws4_request,SignedHeaders=(\S+),Signature=(\w+)",
            auth,
        )
        assert found, auth
        signed, signature = found.group(3, 4)
        assert "host" in signed.split(";")
        headers = {name: request.headers[name] for name in signed.split(";")}
        assert request.headers["x-amz-content-sha256"] == sha256_hex(request.content)
        when = datetime.strptime(request.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        path = unquote(request.url.path)
        query = parse_qsl(request.url.query.decode(), keep_blank_values=True)
        mine = self.signer.authorization(
            request.method, path, query, headers, request.headers["x-amz-content-sha256"], when
        )
        assert mine.endswith(signature), "the signature does not match the request"
        # Everything S3 treats as part of the request must be signed.
        for name in request.headers:
            if name.startswith("x-amz-") or name in ("content-type", "content-disposition"):
                assert name in signed.split(";"), f"{name} is not signed"

    def name_of(self, request):
        path = unquote(request.url.path)
        if self.path_style:
            assert path.startswith(f"/{self.bucket}/") and request.url.host == "s3.test"
            return path[len(self.bucket) + 2 :]
        assert request.url.host == f"{self.bucket}.s3.test"
        return path[1:]

    def handle(self, request):
        self.check_signature(request)
        name, query = self.name_of(request), dict(parse_qsl(request.url.query.decode(), keep_blank_values=True))
        label = f"{request.method} {name[:4]}" + "".join(
            f" {k}" for k in query if k in ("uploads", "uploadId", "partNumber")
        )
        self.calls.append(label)
        for pattern, answer in self.fail.items():
            method, _, marker = pattern.partition(" ")
            if request.method == method and (marker in query or marker == "-"):
                return answer
        if "uploads" in query or "uploadId" in query:
            return self.multipart(request, name, query)
        if request.method == "PUT":
            self.objects[name] = (request.content, dict(request.headers))
            return httpx.Response(200)
        if request.method == "GET":
            if name not in self.objects:
                return httpx.Response(404, text="<Error><Code>NoSuchKey</Code></Error>")
            return httpx.Response(200, content=self.objects[name][0])
        if request.method == "DELETE":
            self.objects.pop(name, None)
            return httpx.Response(204)
        return httpx.Response(405)

    def multipart(self, request, name, query):
        if request.method == "POST" and "uploads" in query:
            upload_id = uuid.uuid4().hex
            self.uploads[upload_id] = {"name": name, "headers": dict(request.headers), "parts": {}}
            return httpx.Response(
                200,
                text=f"<InitiateMultipartUploadResult><UploadId>{upload_id}</UploadId></InitiateMultipartUploadResult>",
            )
        if request.method == "PUT" and "partNumber" in query:
            part = self.uploads[query["uploadId"]]["parts"]
            part[int(query["partNumber"])] = request.content
            return httpx.Response(200, headers={"ETag": f'"{sha256_hex(request.content)[:32]}"'})
        if request.method == "POST" and "uploadId" in query:
            upload = self.uploads.pop(query["uploadId"])
            numbers = [int(n) for n in re.findall(rb"<PartNumber>(\d+)", request.content)]
            assert numbers == sorted(upload["parts"]) == list(range(1, len(numbers) + 1))
            data = b"".join(upload["parts"][n] for n in numbers)
            self.objects[name] = (data, upload["headers"])
            return httpx.Response(200, text="<CompleteMultipartUploadResult/>")
        if request.method == "DELETE" and "uploadId" in query:
            self.uploads.pop(query["uploadId"], None)
            return httpx.Response(204)
        return httpx.Response(405)


def storage_on(fake, **options):
    options.setdefault("endpoint_url", "https://s3.test")
    if not fake.path_style:
        options.setdefault("path_style", False)
    return S3Storage(
        fake.bucket, access_key=ACCESS, secret_key=SECRET, region="us-east-1", client=fake.client(), **options
    )


async def chunked(data: bytes, size: int = 64 * 1024):
    for start in range(0, len(data), size):
        yield data[start : start + size]


@pytest.fixture
def fake():
    return FakeS3()


async def test_a_small_file_is_one_signed_put_with_its_type_and_a_safe_disposition(fake):
    storage = storage_on(fake, prefix="up/")
    size = await storage.put(KEY, chunked(b"hello"), content_type="text/plain", name='résumé "x".txt')
    assert size == 5
    assert fake.calls == ["PUT up/0"]
    data, headers = fake.objects[f"up/{KEY}"]
    assert data == b"hello" and headers["content-type"] == "text/plain"
    assert headers["content-disposition"].startswith("inline;") and "%C3%A9" in headers["content-disposition"]
    assert unquote(headers["x-amz-meta-name"]) == 'résumé "x".txt'
    assert [chunk async for chunk in storage.open(KEY)] == [b"hello"]


async def test_a_file_that_is_not_shown_inline_downloads(fake):
    await storage_on(fake).put(KEY, chunked(b"<html>"), content_type="text/html", name="x.html")
    assert fake.objects[KEY][1]["content-disposition"].startswith("attachment;")


async def test_the_address_is_virtual_hosted_unless_the_endpoint_is_given():
    fake = FakeS3("my-bucket", path_style=False)
    storage = storage_on(fake)
    await storage.put(KEY, chunked(b"x"), content_type="text/plain", name="x")
    assert KEY in fake.objects
    assert S3Storage("a.b", access_key=ACCESS, secret_key=SECRET).path_style  # dots break the certificate
    assert S3Storage("ab", access_key=ACCESS, secret_key=SECRET, endpoint_url="http://localhost:9000").path_style
    assert not S3Storage("ab", access_key=ACCESS, secret_key=SECRET).path_style


async def test_a_large_file_is_uploaded_in_parts_of_the_set_size(fake):
    storage = storage_on(fake, part_size=MIN_PART_BYTES)
    body = os.urandom(MIN_PART_BYTES * 2 + 123)
    assert await storage.put(KEY, chunked(body, 1 << 20), content_type="application/zip", name="big.zip") == len(body)
    assert fake.calls == [
        "POST 0123 uploads",
        "PUT 0123 partNumber uploadId",
        "PUT 0123 partNumber uploadId",
        "PUT 0123 partNumber uploadId",
        "POST 0123 uploadId",
    ]
    assert fake.objects[KEY][0] == body
    assert fake.objects[KEY][1]["content-type"] == "application/zip"  # given when the upload started
    assert fake.uploads == {}


async def test_a_file_of_exactly_one_part_is_one_put(fake):
    storage = storage_on(fake, part_size=MIN_PART_BYTES)
    await storage.put(KEY, chunked(b"x" * MIN_PART_BYTES, 1 << 20), content_type="a/b", name="x")
    assert fake.calls == ["PUT 0123"]


async def test_a_failed_upload_aborts_the_multipart_upload_and_leaves_nothing(fake):
    storage = storage_on(fake, part_size=MIN_PART_BYTES)

    async def breaks():
        yield b"x" * (MIN_PART_BYTES + 10)
        raise RuntimeError("the client went away")

    with pytest.raises(RuntimeError, match="went away"):
        await storage.put(KEY, breaks(), content_type="a/b", name="x")
    assert fake.objects == {} and fake.uploads == {}
    assert fake.calls[-1].startswith("DELETE") and "uploadId" in fake.calls[-1]


async def test_a_failing_service_is_reported_and_aborts(fake):
    storage = storage_on(fake, part_size=MIN_PART_BYTES)
    fake.fail["PUT partNumber"] = httpx.Response(503, text="slow down")
    with pytest.raises(StorageError, match="503"):
        await storage.put(KEY, chunked(b"x" * (MIN_PART_BYTES + 1), 1 << 20), content_type="a/b", name="x")
    assert fake.uploads == {}
    del fake.fail["PUT partNumber"]
    fake.fail["POST uploadId"] = httpx.Response(200, text="<Error><Code>InternalError</Code></Error>")
    with pytest.raises(StorageError, match="complete"):
        await storage.put(KEY, chunked(b"x" * (MIN_PART_BYTES + 1), 1 << 20), content_type="a/b", name="x")
    assert fake.objects == {} and fake.uploads == {}


async def test_refused_credentials_are_an_error_with_the_status(fake):
    fake.fail["PUT -"] = httpx.Response(403, text="<Error><Code>SignatureDoesNotMatch</Code></Error>")
    with pytest.raises(StorageError, match="403"):
        await storage_on(fake).put(KEY, chunked(b"x"), content_type="a/b", name="x")


async def test_a_missing_file_is_file_not_found_and_delete_is_idempotent(fake):
    storage = storage_on(fake)
    with pytest.raises(FileNotFoundError):
        [chunk async for chunk in storage.open(KEY)]
    await storage.put(KEY, chunked(b"x"), content_type="a/b", name="x")
    await storage.delete(KEY)
    await storage.delete(KEY)
    assert fake.objects == {}


async def test_a_key_that_could_reach_other_objects_is_refused(fake):
    storage = storage_on(fake)
    for bad in ("../other", "a/b", "", "UPPERCASEKEY0123456789abcdef0123", KEY + "0"):
        with pytest.raises(ValueError, match="not a storage key"):
            await storage.delete(bad)
        with pytest.raises(ValueError, match="not a storage key"):
            storage.url(bad)
    assert fake.calls == []


async def test_a_presigned_link_verifies_and_honours_expiry_and_the_public_address(fake, monkeypatch):
    import rational.s3

    monkeypatch.setattr(rational.s3, "_now", lambda: AWS_DAY)
    storage = storage_on(fake, public_url="https://files.example.com:8443/", session_token="TOKEN+/=")
    link = httpx.URL(storage.url(KEY, expires=600))
    assert (link.scheme, link.host, link.port, link.path) == ("https", "files.example.com", 8443, f"/bucket/{KEY}")
    params = dict(parse_qsl(link.query.decode()))
    assert params["X-Amz-Expires"] == "600" and params["X-Amz-Security-Token"] == "TOKEN+/="
    signer = SigV4(ACCESS, SECRET, "us-east-1")
    again = signer.presign(
        "GET", "files.example.com:8443", f"/bucket/{KEY}", {}, expires=600, when=AWS_DAY, session_token="TOKEN+/="
    )
    assert link.query.decode() == again
    for bad in (0, -5, 7 * 24 * 3600 + 1):
        with pytest.raises(ValueError, match="expires"):
            storage.url(KEY, expires=bad)


def test_the_options_are_checked(monkeypatch):
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)
    with pytest.raises(ValueError, match="access_key"):
        S3Storage("b")
    with pytest.raises(ValueError, match="5 MiB"):
        S3Storage("b", access_key="a", secret_key="s", part_size=1024)
    with pytest.raises(ValueError, match="http"):
        S3Storage("b", access_key="a", secret_key="s", endpoint_url="ftp://x")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "from-env")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("AWS_REGION", "eu-west-3")
    storage = S3Storage("b")
    assert (storage.signer.access_key, storage.region) == ("from-env", "eu-west-3")


async def test_a_client_of_ones_own_is_not_closed_but_one_made_here_is(fake):
    own = fake.client()
    await S3Storage("b", access_key="a", secret_key="s", client=own).close()
    assert not own.is_closed
    made = S3Storage("b", access_key="a", secret_key="s")
    client = made._http()
    await made.close()
    assert client.is_closed
    await made.close()  # twice is fine


# -- a real server (MinIO, or any S3-compatible service) --------------------------------------------------------

REAL = os.environ.get("RATIONAL_TEST_S3")


@pytest.mark.skipif(
    not REAL, reason="set RATIONAL_TEST_S3 to the address of an S3-compatible server, e.g. http://localhost:9000"
)
class TestRealServer:
    """The same behaviour against a real service.

    Credentials: RATIONAL_TEST_S3_KEY and RATIONAL_TEST_S3_SECRET (default ``minioadmin``). The bucket is made
    if it is missing: RATIONAL_TEST_S3_BUCKET, default ``rational-test``.
    """

    @pytest.fixture
    async def storage(self):
        access = os.environ.get("RATIONAL_TEST_S3_KEY", "minioadmin")
        secret = os.environ.get("RATIONAL_TEST_S3_SECRET", "minioadmin")
        bucket = os.environ.get("RATIONAL_TEST_S3_BUCKET", "rational-test")
        storage = S3Storage(
            bucket,
            endpoint_url=REAL,
            access_key=access,
            secret_key=secret,
            region="us-east-1",
            prefix=f"t{uuid.uuid4().hex}/",
        )
        await self.make_bucket(storage, bucket)
        yield storage
        await storage.close()

    @staticmethod
    async def make_bucket(storage, bucket):
        host, path, when = storage._netloc, f"/{bucket}", datetime.now(UTC)
        headers = {"host": host, "x-amz-content-sha256": EMPTY_SHA256, "x-amz-date": f"{when:%Y%m%dT%H%M%SZ}"}
        headers["authorization"] = storage.signer.authorization("PUT", path, {}, headers, EMPTY_SHA256, when)
        async with httpx.AsyncClient() as client:
            answer = await client.put(f"{REAL}{path}", headers=headers)
        assert answer.status_code in (200, 409), answer.text  # 409: it exists

    async def test_a_small_file_round_trips_and_its_link_downloads_it_as_an_attachment(self, storage):
        key = uuid.uuid4().hex
        await storage.put(key, chunked(b"hello, minio"), content_type="text/html", name="page.html")
        assert b"".join([chunk async for chunk in storage.open(key)]) == b"hello, minio"
        async with httpx.AsyncClient() as client:
            answer = await client.get(storage.url(key, expires=60))
        assert answer.status_code == 200 and answer.content == b"hello, minio"
        assert answer.headers["content-type"] == "text/html"
        assert answer.headers["content-disposition"].startswith("attachment;")

    async def test_a_large_file_goes_up_in_parts(self, storage):
        key, body = uuid.uuid4().hex, os.urandom(MIN_PART_BYTES * 2 + 17)
        assert await storage.put(key, chunked(body, 1 << 20), content_type="application/zip", name="big.zip") == len(
            body
        )
        assert b"".join([chunk async for chunk in storage.open(key)]) == body

    async def test_a_failed_upload_leaves_no_object_and_no_open_upload(self, storage):
        key = uuid.uuid4().hex

        async def breaks():
            yield b"x" * (MIN_PART_BYTES + 5)
            raise RuntimeError("gone")

        with pytest.raises(RuntimeError):
            await storage.put(key, breaks(), content_type="a/b", name="x")
        with pytest.raises(FileNotFoundError):
            [chunk async for chunk in storage.open(key)]

    async def test_a_deleted_file_is_gone_and_its_link_stops_working(self, storage):
        key = uuid.uuid4().hex
        await storage.put(key, chunked(b"bye"), content_type="text/plain", name="x.txt")
        link = storage.url(key)
        await storage.delete(key)
        await storage.delete(key)
        async with httpx.AsyncClient() as client:
            assert (await client.get(link)).status_code == 404
