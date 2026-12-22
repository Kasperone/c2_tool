"""Screenshot capture — cross-platform screen capture.
Linux: uses scrot, gnome-screenshot, or xdotool as fallback
macOS: uses screencapture
Windows: uses ctypes/ctypes.wintypes for GDI capture; the pixels are saved as a
PNG when Pillow happens to be installed and as a real BMP file when it is not"""

import os
import sys
import struct
import subprocess
import tempfile
import base64


def capture_screenshot(output_path: str = None) -> str:
    """Capture a screenshot and return the file path.

    Returns the path to the captured image, or raises an error.
    """
    if output_path is None:
        output_path = os.path.join(
            tempfile.gettempdir(), f"screencap_{os.getpid()}.png"
        )

    if sys.platform == "darwin":
        return _capture_macos(output_path)
    elif sys.platform == "win32":
        return _capture_windows(output_path)
    else:
        return _capture_linux(output_path)


def _capture_macos(output_path: str) -> str:
    result = subprocess.run(
        ["screencapture", "-x", output_path],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        raise RuntimeError(f"screencapture failed: {result.stderr}")
    return output_path


def _capture_linux(output_path: str) -> str:
    # Try scrot first (most common)
    for cmd in [
        ["scrot", "-z", output_path],
        ["gnome-screenshot", "-f", output_path],
        ["import", "-window", "root", output_path],  # ImageMagick
    ]:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode == 0 and os.path.exists(output_path):
                return output_path
        except FileNotFoundError:
            continue

    raise RuntimeError("No screenshot tool found (install scrot or imagemagick)")


def encode_bmp(bgra: bytes, width: int, height: int) -> bytes:
    """Build a complete 32-bit BMP file from top-down BGRA pixel bytes.

    `GetDIBits` fills a bottom-up-or-top-down pixel buffer; with a negative
    `biHeight` it is top-down, which is what `_capture_windows` asks for. BMP
    stores rows bottom-up unless the header says otherwise, so this reverses
    them and writes the canonical bottom-up file every viewer accepts.
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid image size {width}x{height}")
    stride = width * 4  # 32 bpp rows are always 4-byte aligned
    expected = stride * height
    if len(bgra) != expected:
        raise ValueError(f"expected {expected} bytes of BGRA for {width}x{height}, got {len(bgra)}")

    pixels = bytearray()
    for row in range(height - 1, -1, -1):
        pixels += bgra[row * stride:(row + 1) * stride]

    file_header = struct.pack("<2sIHHI", b"BM", 14 + 40 + len(pixels), 0, 0, 54)
    info_header = struct.pack(
        "<IiiHHIIiiII",
        40,           # biSize
        width,        # biWidth
        height,       # biHeight, positive: rows run bottom-up
        1,            # biPlanes
        32,           # biBitCount
        0,            # biCompression = BI_RGB
        len(pixels),  # biSizeImage
        0,            # biXPelsPerMeter
        0,            # biYPelsPerMeter
        0,            # biClrUsed
        0,            # biClrImportant
    )
    return file_header + info_header + bytes(pixels)


def _with_extension(path: str, extension: str) -> str:
    """Return `path` with `extension`, so the name never lies about the content."""
    stem, current = os.path.splitext(path)
    if current.lower() == extension:
        return path
    return stem + extension


def _save_capture(output_path: str, bgra: bytes, width: int, height: int) -> str:
    """Write captured BGRA pixels as PNG, or as BMP when Pillow is not installed.

    Returns the path actually written, whose extension matches the content.
    """
    try:
        from PIL import Image
    except ImportError:
        bmp_path = _with_extension(output_path, ".bmp")
        with open(bmp_path, "wb") as f:
            f.write(encode_bmp(bgra, width, height))
        return bmp_path

    png_path = _with_extension(output_path, ".png")
    img = Image.frombytes("RGBA", (width, height), bgra, "raw", "BGRA")
    img.save(png_path, "PNG")
    return png_path


def _capture_windows(output_path: str) -> str:
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32

        hdc_screen = user32.GetDC(0)
        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)

        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
        gdi32.SelectObject(hdc_mem, hbmp)
        gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, 0, 0, 0x00CC0020)

        # GetDIBits needs a BITMAPINFOHEADER describing the buffer it fills
        import ctypes.wintypes
        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB

        buf_size = width * height * 4
        buf = ctypes.create_string_buffer(buf_size)

        gdi32.GetDIBits(hdc_screen, hbmp, 0, height, buf, ctypes.byref(bmi), 0)

        try:
            return _save_capture(output_path, buf.raw, width, height)
        finally:
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(0, hdc_screen)

    except Exception as e:
        raise RuntimeError(f"Windows screenshot failed: {e}")


def encode_base64(filepath: str) -> str:
    """Read and base64-encode a file for transmission."""
    with open(filepath, "rb") as f:
        return base64.b64encode(f.read()).decode()


def run(args: list[str]) -> str:
    """Module entry point. Usage: screenshot [output_path]"""
    output_path = args[0] if args else None

    try:
        path = capture_screenshot(output_path)
        size_kb = os.path.getsize(path) / 1024
        return f"Screenshot saved: {path} ({size_kb:.1f} KB)"
    except Exception as e:
        return f"Screenshot failed: {e}"
