"""One serialised, line-aware path for everything the operator should see.

The server is threaded by design: `ThreadingMixIn` gives every request its own
thread, `serve_forever` runs on a background thread, and the operator console
blocks in `input()` on the foreground one. All three have something to say to
the operator, so a bare `print()` lets two of them interleave *within* one
message: a command's result can land in the middle of the prompt, or between
the two lines of a message another thread is still writing (#86). In a
two-implant session that is indistinguishable from corruption — the operator
cannot tell whether the implant answered or the server said something.

`Console` is the single writer. One lock, one `write()` per logical message,
and while the console is waiting at a prompt a message is emitted on a clean
line with the prompt redrawn after it, so an out-of-band result no longer
buries the prompt.

The console writes the prompt itself, just before the blocking read, and hands
`input()` an empty string. Writing the prompt and arming the redraw then happen
in one locked step, so a message cannot arrive between the two and print the
prompt twice. The server imports no line-editing library, so `input()` has no
prompt state of its own to keep in step with a redraw.

What this deliberately does not do is restore the characters the operator had
half-typed. Knowing them means raw-mode line editing per platform (POSIX
`termios` versus Windows `msvcrt`), which is the cost that kept option B out of
the issue. The tty line discipline still holds the buffer, so Enter still runs
what was typed; only its display is cleared by the redraw. Option C — a queue
drained by the console thread — is the shape to grow into if the console ever
stops blocking in `input()`; the `say()` call sites are already that seam.

Nothing here needs a real terminal: the escape sequence is written only when
the output stream says it is a tty, and a `Console` built around an injected
stream is how the tests drive the writer without one.
"""
import sys
import threading
from typing import TextIO

# CSI: return to column 0 and erase to end of line, so a message replaces
# whatever the terminal had echoed on the prompt line.
ERASE_LINE = "\r\x1b[K"


class Console:
    """Serialised, line-aware writer for operator-facing text."""

    def __init__(self, stream: TextIO | None = None) -> None:
        # `None` means "sys.stdout, resolved at write time": pytest's capsys and
        # a caller that reassigns sys.stdout both have to see the output.
        self._stream = stream
        self._lock = threading.Lock()
        # The prompt currently on screen and waiting for an answer, or "" when
        # the console is not at a prompt.
        self._prompt = ""

    def _target(self) -> TextIO:
        return self._stream if self._stream is not None else sys.stdout

    @staticmethod
    def _is_tty(stream: TextIO) -> bool:
        try:
            return bool(stream.isatty())
        except (AttributeError, ValueError):
            return False

    def say(self, message: str = "") -> None:
        """Write one complete message, atomically, starting on a clean line.

        A trailing newline is added only when the message lacks one, so a
        payload that already ends in a newline does not produce a blank line
        and a multi-line payload stays one contiguous block.
        """
        text = message if message.endswith("\n") else message + "\n"
        with self._lock:
            stream = self._target()
            # Redraw only on a terminal: the escape sequence would otherwise be
            # written verbatim into a pipe or a redirect.
            redraw = bool(self._prompt) and self._is_tty(stream)
            if redraw:
                stream.write(ERASE_LINE)
            stream.write(text)
            if redraw:
                stream.write(self._prompt)
            stream.flush()

    def begin_prompt(self, text: str) -> None:
        """Show a prompt and arm the redraw, as one step.

        Called immediately before the blocking read that waits for the answer;
        `text` is empty on a headless console (stdin is not a terminal). The
        redraw is armed only when the output stream is a terminal, so a prompt
        redirected into a file never gets an escape sequence around a message.
        """
        with self._lock:
            if not text:
                self._prompt = ""
                return
            stream = self._target()
            stream.write(text)
            stream.flush()
            self._prompt = text if self._is_tty(stream) else ""

    def end_prompt(self, *, newline: bool = False) -> None:
        """Stop redrawing the prompt: the blocking read that showed it returned.

        `newline=True` is for a read that ended *without* a line — EOF, where the
        cursor is still sitting after the prompt — so the next output starts
        fresh instead of being appended to it. It is a no-op when no prompt was
        armed, which is what makes it safe to call on every path.
        """
        with self._lock:
            armed = bool(self._prompt)
            self._prompt = ""
            if newline and armed:
                self._target().write("\n")
                self._target().flush()


# The instance server-side code writes through unless a caller injects its own.
default_console = Console()


def say(message: str = "") -> None:
    """Write one message through the process-wide console."""
    default_console.say(message)


def begin_prompt(text: str) -> None:
    """Show the console prompt and arm the redraw."""
    default_console.begin_prompt(text)


def end_prompt(*, newline: bool = False) -> None:
    """Disarm the redraw now that the prompt's read returned."""
    default_console.end_prompt(newline=newline)
