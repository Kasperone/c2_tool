"""The Windows screenshot fallback must produce an openable file, not raw pixels.

`_capture_windows` captures with GDI, then used to write the `GetDIBits` buffer
straight into the `.png` output path when Pillow was absent. That buffer is raw
BGRA pixels, not a PNG and not a BMP, so `client screenshot` uploaded a file
with no reader anywhere (#78). Pillow is in no dependency list, so this was the
path every stock install took.

The GDI half needs a Windows host, so the saving half is a pure function —
`encode_bmp(bgra, width, height)` — and is tested directly here, the same way
`tests/test_lint_regressions.py` pins the other Windows-only code.
"""
import struct
import sys

import pytest

from c2.modules import screenshot


def _pixels(width: int, height: int) -> bytes:
    """Top-down BGRA with a distinct, checkable value in every pixel."""
    out = bytearray()
    for row in range(height):
        for col in range(width):
            out += bytes([col, row, 0x40, 0xFF])  # B, G, R, A
    return bytes(out)


class TestEncodeBmp:
    def test_starts_with_the_bmp_signature(self):
        """The whole defect: the old fallback had no file header at all."""
        data = screenshot.encode_bmp(_pixels(4, 3), 4, 3)
        assert data[:2] == b"BM"

    def test_declares_its_size_and_pixel_offset(self):
        width, height = 4, 3
        data = screenshot.encode_bmp(_pixels(width, height), width, height)
        bf_size, _res1, _res2, bf_off_bits = struct.unpack("<IHHI", data[2:14])
        assert bf_size == len(data), "bfSize must cover the whole file"
        assert bf_off_bits == 54, "14-byte file header + 40-byte info header"
        assert len(data) == 54 + width * height * 4

    def test_info_header_describes_a_valid_32_bit_rgb_image(self):
        width, height = 5, 2
        data = screenshot.encode_bmp(_pixels(width, height), width, height)
        fields = struct.unpack("<IiiHHIIiiII", data[14:54])
        bi_size, bi_width, bi_height = fields[0], fields[1], fields[2]
        bi_planes, bi_bit_count, bi_compression = fields[3], fields[4], fields[5]
        bi_size_image = fields[6]
        assert bi_size == 40
        assert (bi_width, bi_height) == (width, height)
        assert (bi_planes, bi_bit_count, bi_compression) == (1, 32, 0)
        assert bi_size_image == width * height * 4

    def test_rows_are_stored_bottom_up(self):
        """A positive biHeight means the first stored row is the bottom one."""
        width, height = 2, 3
        data = screenshot.encode_bmp(_pixels(width, height), width, height)
        stride = width * 4
        top_down_first_row = data[54:54 + stride]
        top_down_last_row = data[54 + stride * (height - 1):54 + stride * height]
        # The top-down input's last row (G=2) must come first in the file.
        assert top_down_first_row[1] == 2
        assert top_down_last_row[1] == 0

    def test_a_1x1_image_is_complete(self):
        data = screenshot.encode_bmp(bytes([0x11, 0x22, 0x33, 0xFF]), 1, 1)
        assert data[:2] == b"BM"
        assert len(data) == 58
        assert data[54:] == bytes([0x11, 0x22, 0x33, 0xFF])

    @pytest.mark.parametrize("width,height", [(0, 4), (4, 0), (-1, 4)])
    def test_an_impossible_size_raises_instead_of_writing_a_broken_file(self, width, height):
        with pytest.raises(ValueError, match="invalid image size"):
            screenshot.encode_bmp(b"", width, height)

    def test_a_buffer_of_the_wrong_length_raises(self):
        """Silently truncating would put a short pixel block behind a full header."""
        with pytest.raises(ValueError, match="expected 48 bytes"):
            screenshot.encode_bmp(b"\x00" * 8, 3, 4)


class TestSaveCaptureWithoutPillow:
    """Pillow is absent on a stock install, so this is the shipped Windows path."""

    @pytest.fixture(autouse=True)
    def no_pillow(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "PIL", None)

    def test_writes_a_bmp_and_names_it_bmp(self, tmp_path):
        target = str(tmp_path / "screencap.png")
        written = screenshot._save_capture(target, _pixels(2, 2), 2, 2)

        assert written == str(tmp_path / "screencap.bmp")
        with open(written, "rb") as f:
            assert f.read(2) == b"BM"

    def test_the_named_file_is_the_one_on_disk(self, tmp_path):
        target = str(tmp_path / "screencap.png")
        written = screenshot._save_capture(target, _pixels(2, 2), 2, 2)
        assert written != target, "the .png name must not survive a BMP write"
        assert not (tmp_path / "screencap.png").exists()
        assert (tmp_path / "screencap.bmp").stat().st_size == 54 + 2 * 2 * 4

    def test_a_bmp_target_is_left_alone(self, tmp_path):
        target = str(tmp_path / "screencap.bmp")
        assert screenshot._save_capture(target, _pixels(1, 1), 1, 1) == target

    def test_the_extension_check_is_case_insensitive(self, tmp_path):
        target = str(tmp_path / "screencap.BMP")
        assert screenshot._save_capture(target, _pixels(1, 1), 1, 1) == target


class TestSaveCaptureWithPillow:
    def test_a_pillow_capture_stays_png(self, tmp_path, monkeypatch):
        """When Pillow is present the output keeps its .png name and content."""

        class _FakeImage:
            saved = None

            @staticmethod
            def frombytes(mode, size, data, decoder_name="raw", *args):
                # Mirrors the real signature: Image.frombytes(mode, size, data, "raw", "BGRA")
                assert (mode, size, decoder_name, args) == ("RGBA", (1, 1), "raw", ("BGRA",))
                return _FakeImage()

            def save(self, path, fmt):
                _FakeImage.saved = (path, fmt)
                with open(path, "wb") as f:
                    f.write(b"\x89PNG\r\n\x1a\n")

        class _FakePIL:
            Image = _FakeImage

        monkeypatch.setitem(sys.modules, "PIL", _FakePIL)
        monkeypatch.setitem(sys.modules, "PIL.Image", _FakeImage)

        target = str(tmp_path / "shot.png")
        written = screenshot._save_capture(target, bytes([1, 2, 3, 255]), 1, 1)

        assert written == target
        assert _FakeImage.saved == (target, "PNG")
        with open(written, "rb") as f:
            assert f.read(8) == b"\x89PNG\r\n\x1a\n"

    def test_a_misnamed_png_target_is_corrected(self, tmp_path, monkeypatch):
        class _FakeImage:
            @staticmethod
            def frombytes(*args):
                return _FakeImage()

            def save(self, path, fmt):
                with open(path, "wb") as f:
                    f.write(b"png")

        class _FakePIL:
            Image = _FakeImage

        monkeypatch.setitem(sys.modules, "PIL", _FakePIL)
        monkeypatch.setitem(sys.modules, "PIL.Image", _FakeImage)

        target = str(tmp_path / "shot.dat")
        assert screenshot._save_capture(target, bytes(4), 1, 1) == str(tmp_path / "shot.png")
