"""`client upload` must post a result on every outcome (#136).

Upload was the only file-transfer command that stayed silent on success, so the
activity log's FIFO pairing attached the *next* command's output to the upload
row. Every outcome — success, a refused PUT (413/400), an undeliverable one, or
an unreadable file — must produce exactly one result POST.
"""
from requests import RequestException

from c2.client.client import _upload_file
from c2.crypto.encryption import create_cipher


class FakeResponse:
    def __init__(self, status):
        self.status_code = status


class FakeSession:
    def __init__(self, status=None, exc=None):
        self.status = status
        self.exc = exc
        self.put_calls = []

    def put(self, url, **kwargs):
        self.put_calls.append({"url": url, **kwargs})
        if self.exc is not None:
            raise self.exc
        return FakeResponse(self.status)


class Collector:
    def __init__(self):
        self.messages = []

    def __call__(self, message):
        self.messages.append(message)


def _drive(tmp_path, session, name="notes.txt", content=b"payload"):
    f = tmp_path / name
    f.write_bytes(content)
    out = Collector()
    _upload_file(
        session, "http://x", str(f), create_cipher("test-key"),
        lambda key: "/reviews", lambda key: {}, None, out,
    )
    return out


class TestUploadResult:
    def test_successful_upload_posts_exactly_one_result(self, tmp_path):
        session = FakeSession(200)
        out = _drive(tmp_path, session)
        assert len(out.messages) == 1
        assert "notes.txt has been written to the server" in out.messages[0]
        assert session.put_calls[0]["url"].startswith("http://x/reviews/")

    def test_refused_upload_reports_the_status(self, tmp_path):
        session = FakeSession(413)
        out = _drive(tmp_path, session)
        assert len(out.messages) == 1
        assert "refused" in out.messages[0] and "413" in out.messages[0]

    def test_undeliverable_upload_reports_delivery_failure(self, tmp_path):
        session = FakeSession(exc=RequestException("boom"))
        out = _drive(tmp_path, session)
        assert len(out.messages) == 1
        assert "could not be delivered" in out.messages[0]

    def test_missing_file_reports_access_error(self, tmp_path):
        session = FakeSession(200)
        out = Collector()
        _upload_file(
            session, "http://x", str(tmp_path / "nope.txt"), create_cipher("test-key"),
            lambda key: "/reviews", lambda key: {}, None, out,
        )
        assert len(out.messages) == 1
        assert "Unable to access" in out.messages[0]
        assert session.put_calls == []
