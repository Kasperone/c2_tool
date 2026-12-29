"""Result delivery in the implant's HTTP post_output (#138).

`requests` raises only on a transport failure; an HTTP 413/400/404 is a normal
return value. `post_output()` used to discard the response, so a capped result
(413) was dropped on the server and never noticed on the implant. The extracted
helpers must report the real status and classify only 2xx as delivered.
"""
from c2.client.client import _deliver_result, _status_is_success


class FakeResponse:
    def __init__(self, status):
        self.status_code = status


class FakeSession:
    def __init__(self, status):
        self.status = status
        self.post_calls = []

    def post(self, **kwargs):
        self.post_calls.append(kwargs)
        return FakeResponse(self.status)


class TestDeliverResult:
    def test_returns_the_http_status_not_a_bool(self):
        assert _deliver_result(FakeSession(413), "http://x", "/inventory", "index", b"e", {}, None) == 413
        assert _deliver_result(FakeSession(200), "http://x", "/inventory", "index", b"e", {}, None) == 200

    def test_posts_the_encrypted_body_to_the_result_endpoint(self):
        session = FakeSession(200)
        _deliver_result(session, "http://x", "/inventory", "index", b"ENC", {"UA": "t"}, None)
        call = session.post_calls[0]
        assert call["url"] == "http://x/inventory"
        assert call["data"] == {"index": b"ENC"}
        assert call["headers"] == {"UA": "t"}


class TestStatusIsSuccess:
    def test_2xx_is_success(self):
        assert _status_is_success(200)
        assert _status_is_success(201)
        assert _status_is_success(204)

    def test_413_and_other_non_2xx_are_not_success(self):
        assert not _status_is_success(413)
        assert not _status_is_success(400)
        assert not _status_is_success(404)
        assert not _status_is_success(500)
