"""The serialised operator output path (#86).

Every operator-facing message goes through `c2.server.console`, because the
server prints from several threads at once: one per HTTP request
(`ThreadingMixIn`), the `serve_forever` thread, one per WebSocket connection, and
the console thread blocked in `input()`. Before this module a bare `print()` let
two of them interleave *within* one message, so a command's result could appear
inside the prompt or between the two lines of another message.

The tests drive the writer through an injected stream, so none of them needs a
terminal: `isatty()` is the only thing the writer asks of a stream, and a fake
answers it either way.
"""
import io
import json
import threading

from conftest import FakeStream
from c2.server import console as console_module
from c2.server.console import ERASE_LINE, Console


class TestOneMessageIsOneWrite:
    def test_a_message_is_written_atomically(self):
        stream = FakeStream()
        Console(stream).say("one")
        assert stream.text == "one\n"

    def test_a_multiline_payload_stays_one_block(self):
        """Implant output routinely contains newlines; it is one message."""
        stream = FakeStream()
        Console(stream).say("first\nsecond\nthird")
        assert stream.text == "first\nsecond\nthird\n"

    def test_a_payload_that_already_ends_in_a_newline_is_not_doubled(self):
        stream = FakeStream()
        Console(stream).say("output\n")
        assert stream.text == "output\n"

    def test_an_empty_message_is_one_blank_line(self):
        stream = FakeStream()
        Console(stream).say()
        assert stream.text == "\n"

    def test_every_message_flushes(self):
        stream = FakeStream()
        writer = Console(stream)
        writer.say("a")
        writer.say("b")
        assert stream.flushes == 2


class TestMessagesStayContiguous:
    """The definition of done from the issue: no interleaving within a message."""

    def test_two_threads_cannot_interleave_within_a_message(self):
        # A slow stream is the whole point: it holds the writer mid-message long
        # enough for the other thread to get scheduled, which is exactly the
        # window a bare print() leaves open.
        stream = FakeStream(slow=True)
        writer = Console(stream)
        messages = 40
        threads = [
            threading.Thread(
                target=lambda name=name: [
                    writer.say(f"{name}-{i}-line1\n{name}-{i}-line2") for i in range(messages)
                ]
            )
            for name in ("alpha", "beta")
        ]

        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        # Every message contributes exactly two lines, and each pair must be
        # adjacent: interleaving would separate a message's two lines.
        lines = stream.lines()
        assert len(lines) == 2 * messages * 2
        for index in range(0, len(lines), 2):
            first, second = lines[index], lines[index + 1]
            assert first.split("-")[0] == second.split("-")[0], (first, second)
            assert first.endswith("-line1")
            assert second.endswith("-line2")

    def test_each_thread_keeps_its_own_message_order(self):
        stream = FakeStream(slow=True)
        writer = Console(stream)
        messages = 25

        def run(name):
            for i in range(messages):
                writer.say(f"{name}-{i}")

        threads = [threading.Thread(target=run, args=(name,)) for name in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        for name in ("a", "b"):
            seen = [line for line in stream.lines() if line.startswith(f"{name}-")]
            assert seen == [f"{name}-{i}" for i in range(messages)]


class TestPromptRedraw:
    def test_a_message_redraws_the_prompt_on_a_terminal(self):
        stream = FakeStream(tty=True)
        writer = Console(stream)
        writer.begin_prompt("op@host:~$ ")
        stream.clear()  # the prompt itself is not under test here

        writer.say("implant says hi")

        assert stream.text == f"{ERASE_LINE}implant says hi\nop@host:~$ "

    def test_a_message_without_a_prompt_has_no_escape_sequence(self):
        stream = FakeStream(tty=True)
        writer = Console(stream)
        writer.say("implant says hi")
        assert stream.text == "implant says hi\n"

    def test_a_redirected_stream_never_gets_an_escape_sequence(self):
        """A pipe is not a terminal: the CSI bytes would land in the file verbatim."""
        stream = FakeStream(tty=False)
        writer = Console(stream)
        writer.begin_prompt("op@host:~$ ")
        writer.say("implant says hi")
        assert "\x1b" not in stream.text

    def test_the_prompt_is_redrawn_after_every_message_while_armed(self):
        stream = FakeStream(tty=True)
        writer = Console(stream)
        writer.begin_prompt("$ ")
        stream.clear()

        writer.say("one")
        writer.say("two")

        assert stream.text == f"{ERASE_LINE}one\n$ {ERASE_LINE}two\n$ "

    def test_ending_the_prompt_stops_the_redraw(self):
        stream = FakeStream(tty=True)
        writer = Console(stream)
        writer.begin_prompt("$ ")
        writer.end_prompt()
        stream.clear()

        writer.say("done")

        assert stream.text == "done\n"

    def test_an_empty_prompt_writes_nothing_and_arms_nothing(self):
        stream = FakeStream(tty=True)
        writer = Console(stream)
        writer.begin_prompt("")
        assert stream.text == ""

        writer.say("headless output")
        assert stream.text == "headless output\n"

    def test_a_headless_console_prints_the_prompt_but_never_redraws(self):
        """stdin can be a tty while stdout is redirected; the prompt still shows."""
        stream = FakeStream(tty=False)
        writer = Console(stream)
        writer.begin_prompt("$ ")
        assert stream.text == "$ "

        writer.say("output")
        assert stream.text == "$ output\n"


class TestEndPromptNewline:
    def test_eof_ends_the_line_the_prompt_left_open(self):
        stream = FakeStream(tty=True)
        writer = Console(stream)
        writer.begin_prompt("$ ")
        stream.clear()

        writer.end_prompt(newline=True)

        assert stream.text == "\n"

    def test_no_prompt_means_no_stray_blank_line(self):
        """`end_prompt` runs on every path, including ones with no prompt shown."""
        stream = FakeStream(tty=True)
        Console(stream).end_prompt(newline=True)
        assert stream.text == ""

    def test_a_second_call_is_harmless(self):
        stream = FakeStream(tty=True)
        writer = Console(stream)
        writer.begin_prompt("$ ")
        stream.clear()
        writer.end_prompt(newline=True)
        writer.end_prompt(newline=True)
        assert stream.text == "\n"


class TestInjectedStreamAndDefaults:
    def test_a_console_without_a_stream_uses_the_current_stdout(self, capsys):
        """Resolved per write, so a reassigned `sys.stdout` is honoured."""
        Console().say("hello")
        assert capsys.readouterr().out == "hello\n"

    def test_module_helpers_write_through_the_default_console(self, monkeypatch):
        stream = FakeStream()
        monkeypatch.setattr(console_module, "default_console", Console(stream))
        console_module.say("via the helper")
        assert stream.text == "via the helper\n"

    def test_the_helpers_share_the_prompt_state(self, monkeypatch):
        stream = FakeStream(tty=True)
        monkeypatch.setattr(console_module, "default_console", Console(stream))
        console_module.begin_prompt("$ ")
        stream.clear()
        console_module.say("out")
        assert stream.text == f"{ERASE_LINE}out\n$ "


class TestStreamWithoutIsatty:
    def test_a_plain_stringio_is_treated_as_headless(self):
        """The handler and the tests can hand over any text stream."""
        stream = io.StringIO()
        writer = Console(stream)
        writer.begin_prompt("$ ")
        writer.say("out")
        assert stream.getvalue() == "$ out\n"


class TestCallSitesGoThroughTheConsole:
    """Every operator-facing write in the server routes through this module.

    The lock only helps if nothing writes around it, so these drive the real
    call sites — the HTTP handler's output path and the WebSocket server's frame
    handler — and assert the text arrives in the injected stream.
    """

    @staticmethod
    def _writer(monkeypatch, tty=False):
        stream = FakeStream(tty=tty)
        monkeypatch.setattr(console_module, "default_console", Console(stream))
        return stream

    def test_implant_output_is_one_atomic_message(self, monkeypatch, minimal_config):
        from c2.crypto.encryption import create_cipher
        from c2.server.handler import C2Handler
        from c2.server.sessions import SessionManager

        stream = self._writer(monkeypatch)
        cipher = create_cipher("test-key")
        sessions = SessionManager()

        class FakeRequest(C2Handler):
            def __init__(self):
                self.config = minimal_config
                self.profile = None
                self.session_mgr = sessions
                self.activity_log = None
                self._cipher = cipher
                self.headers = {"Content-Length": "0"}
                self.rfile = io.BytesIO(b"")

            def _handle_post_data(self, request_type="response"):
                return "line one\nline two\n"

            def _http_response(self, code):
                self.status = code

        FakeRequest()._record_output("response")

        assert stream.text == "line one\nline two\n"
        assert stream.flushes == 1, "one message must be one flush"

    def test_a_handler_diagnostic_is_a_clean_line_while_the_prompt_is_up(
        self, monkeypatch, minimal_config
    ):
        from c2.server.handler import C2Handler

        stream = self._writer(monkeypatch, tty=True)
        console_module.begin_prompt("op@host:~$ ")
        stream.clear()

        C2Handler.uri_map = None
        C2Handler.config = minimal_config
        handler = object.__new__(C2Handler)
        handler.path = "/book?isbn=bogus"
        handler.client_address = ("127.0.0.1", 40000)
        handler._http_response = lambda code, *args, **kwargs: None
        try:
            handler.do_GET()
        finally:
            C2Handler.uri_map = None
            C2Handler.config = None

        assert stream.text.startswith(ERASE_LINE)
        assert stream.text.endswith("op@host:~$ ")

    def test_websocket_output_is_one_atomic_message(self, monkeypatch):
        """The WebSocket server prints from a per-connection thread, same as HTTP.

        Built with `__new__` on purpose: `__init__` calls `require_websockets()`,
        and the frame handler under test needs neither the library nor a socket,
        so this runs on a bare install instead of skipping.
        """
        from c2.crypto.encryption import create_cipher
        from c2.server.sessions import SessionManager
        from c2.transport.websocket import WebSocketServer

        stream = self._writer(monkeypatch)
        cipher = create_cipher("test-key")
        server = WebSocketServer.__new__(WebSocketServer)
        server.cipher = cipher
        server.session_mgr = SessionManager()
        server.session_mgr.register_client("user@host@1")
        server.session_mgr.active_session_id = 1
        server.activity_log = None

        frame = json.dumps({"type": "output", "output": cipher.encrypt(b"two\nlines\n").decode()})
        server._handle_frame(None, 1, frame)

        assert stream.text == "two\nlines\n"
        assert stream.flushes == 1
