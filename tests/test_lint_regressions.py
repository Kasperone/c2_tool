"""Regression tests for the defects the lint gate surfaced.

Turning on `ruff check` with the pyflakes rules found 72 findings. Most were dead
imports and locals, but four were real bugs that no existing test could see, because
the code paths need a Windows domain, a privileged kernel read, a SOCKS client that
refuses no-auth, or a macOS camera. Each is pinned here without needing that host.

See `FEATURE_ROADMAP.md` → "Fixed" for the narrative.
"""
import socket
import struct
import sys

import pytest


class TestAdEnumFormatCrash:
    """`_enum_domain()` formatted a cmd.exe string with `%` (ruff F509)."""

    def test_enum_domain_survives_a_windows_platform(self, monkeypatch):
        """With the platform forced to win32, the module must still answer with a string.

        The crash was invisible on Linux because the whole block sits behind
        `sys.platform == "win32"`. `"nltest /dclist:%USERDNSDOMAIN%" % value`
        raises `ValueError: unsupported format character 'w'` before any
        subprocess runs, so this path never produced a domain controller.
        """
        from c2.modules import ad_enum

        monkeypatch.setattr(ad_enum.sys, "platform", "win32")
        monkeypatch.setattr(ad_enum, "_run_cmd", lambda *a, **k: "")

        out = ad_enum._enum_domain()
        assert isinstance(out, str)

    def test_domain_controller_lookup_passes_the_variable_through(self, monkeypatch):
        """cmd.exe expands %USERDNSDOMAIN% itself, so the command must stay literal."""
        from c2.modules import ad_enum

        seen = []

        def fake_run(cmd, shell=False):
            seen.append(cmd)
            return ""

        monkeypatch.setattr(ad_enum.sys, "platform", "win32")
        monkeypatch.setattr(ad_enum, "_run_cmd", fake_run)

        ad_enum._enum_domain()

        nltest = [c for c in seen if "nltest" in c]
        assert nltest, f"no nltest call was made; saw {seen!r}"
        assert "%USERDNSDOMAIN%" in nltest[0], (
            f"the domain variable was expanded in Python instead of by cmd.exe: {nltest[0]!r}"
        )


class TestPrivescKernelFindings:
    """`_check_kernel_privesc()` accumulated findings into a list it then ignored.

    The same strings were also appended to the output list, so the report was correct
    by accident. These tests pin that the CVE section keeps appearing after the dead
    accumulator was removed.
    """

    def test_known_cves_reach_the_report(self, monkeypatch):
        """The list was appended to a local that was never joined, so it was always empty."""
        from c2.modules import privesc_detect

        monkeypatch.setattr(privesc_detect.sys, "platform", "linux")
        monkeypatch.setattr(privesc_detect, "_run_cmd", lambda *a, **k: "6.18.67+")

        out = privesc_detect._check_kernel_privesc()

        for expected in ("DirtyCow", "CVE-2016-5195", "DirtyPipe", "CVE-2022-0847"):
            assert expected in out, f"{expected} missing from the kernel report:\n{out}"

    def test_report_includes_the_detected_kernel(self, monkeypatch):
        from c2.modules import privesc_detect

        monkeypatch.setattr(privesc_detect.sys, "platform", "linux")
        monkeypatch.setattr(privesc_detect, "_run_cmd", lambda *a, **k: "5.4.0-42-generic")

        out = privesc_detect._check_kernel_privesc()
        assert "5.4.0-42-generic" in out

    def test_non_linux_still_short_circuits(self, monkeypatch):
        from c2.modules import privesc_detect

        monkeypatch.setattr(privesc_detect.sys, "platform", "darwin")
        assert "only supported on Linux" in privesc_detect._check_kernel_privesc()


class TestSocksAuthNegotiation:
    """The greeting read the client's methods and then answered regardless."""

    @pytest.fixture
    def tunnel(self):
        from c2.transport.socks_proxy import Tunnel

        return Tunnel(None)  # client_sock is set per test

    def _negotiate(self, tunnel, methods: bytes) -> bytes:
        client, server = socket.socketpair()
        try:
            tunnel.client_sock = server
            client.sendall(bytes([0x05, len(methods)]) + methods)
            assert tunnel.handle_socks5_handshake() == (b"\x00" in methods)
            return client.recv(2)
        finally:
            client.close()
            server.close()

    def test_offering_no_auth_is_accepted(self, tunnel):
        assert self._negotiate(tunnel, b"\x00") == b"\x05\x00"

    def test_refusing_no_auth_is_rejected(self, tunnel):
        """RFC 1928: answer 0xFF when no acceptable method was offered."""
        assert self._negotiate(tunnel, b"\x01") == b"\x05\xff"

    def test_no_auth_still_accepted_alongside_others(self, tunnel):
        assert self._negotiate(tunnel, b"\x01\x00") == b"\x05\x00"

    def test_a_wrong_socks_version_is_refused(self, tunnel):
        client, server = socket.socketpair()
        try:
            tunnel.client_sock = server
            client.sendall(b"\x04\x01\x00")
            assert tunnel.handle_socks5_handshake() is False
        finally:
            client.close()
            server.close()

    def test_empty_method_list_is_refused(self, tunnel):
        client, server = socket.socketpair()
        try:
            tunnel.client_sock = server
            client.sendall(struct.pack("!BB", 0x05, 0))
            assert tunnel.handle_socks5_handshake() is False
        finally:
            client.close()
            server.close()


class TestWebcamCaptureBranches:
    """The macOS branch imported numpy/PIL only to check they existed.

    With Pillow and numpy installed but OpenCV absent, the old code fell through to
    "requires numpy", which was misleading — numpy was present. It also had an
    unreachable `try: from PIL import Image` block on Windows that always returned
    "requires a camera library" regardless of what was installed.
    """

    def test_macos_without_opencv_names_opencv(self, monkeypatch, tmp_path):
        from c2.modules import webcam_capture

        monkeypatch.setattr(webcam_capture.sys, "platform", "darwin")
        # Make every camera-related import unavailable, as on a bare macOS host.
        for name in ("cv2", "numpy", "PIL", "PIL.Image"):
            monkeypatch.setitem(sys.modules, name, None)

        out = webcam_capture._capture_photo(str(tmp_path / "x.png"))
        assert "opencv-python" in out, (
            f"macOS without a camera library should name opencv-python, got: {out!r}"
        )

    def test_no_fswebcam_in_list_does_not_report_the_error_as_a_camera(self, monkeypatch):
        """The listing command must not merge stderr into stdout.

        `fswebcam --list-devices 2>&1` put "/bin/sh: 1: fswebcam: not found" on
        stdout, and the old filter matched the substring "found", so the shell's
        error line was printed as if it were a device:

            Available cameras:
              /bin/sh: 1: fswebcam: not found
        """
        from c2.modules import webcam_capture

        monkeypatch.setattr(webcam_capture.sys, "platform", "linux")
        seen = []

        def fake_run(cmd, shell=False):
            seen.append(cmd)
            return ""

        monkeypatch.setattr(webcam_capture, "_run_cmd", fake_run)

        out = webcam_capture.run(["list"])
        listing = [c for c in seen if "fswebcam" in c and "--list-devices" in c]
        assert listing, f"fswebcam listing was never attempted; saw {seen!r}"
        assert "2>&1" not in listing[0], (
            f"stderr is merged into stdout, so a missing binary looks like output: "
            f"{listing[0]!r}"
        )
        assert "No cameras detected" in out, out

    def test_a_shell_error_line_is_never_reported_as_a_camera(self, monkeypatch):
        """Even if a command still leaks its error to stdout, it must be filtered."""
        from c2.modules import webcam_capture

        monkeypatch.setattr(webcam_capture.sys, "platform", "linux")
        monkeypatch.setattr(
            webcam_capture,
            "_run_cmd",
            lambda cmd, **k: "" if "ls /dev/video" in cmd else "/bin/sh: 1: fswebcam: not found",
        )

        out = webcam_capture.run(["list"])
        assert "fswebcam: not found" not in out, out

    def test_windows_without_a_capture_tool_does_not_claim_pillow(self, monkeypatch, tmp_path):
        from c2.modules import webcam_capture

        monkeypatch.setattr(webcam_capture.sys, "platform", "win32")
        monkeypatch.setattr(webcam_capture, "_run_cmd", lambda *a, **k: "")
        out = webcam_capture._capture_photo(str(tmp_path / "x.png"))
        assert "ffmpeg" in out
