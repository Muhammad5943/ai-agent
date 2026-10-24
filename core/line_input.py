"""
Baris input interaktif aj-bot: Ctrl+V menempel screenshot dari clipboard.

Gambar diambil SAAT tombol ditekan, bukan saat Enter — screenshot kedua yang diambil
sebelum pesan dikirim tidak menimpa yang pertama. Tiap gambar muncul di baris input
sebagai penanda `[Gambar #n]`, seperti di Claude Code. Kalau clipboard berisi teks,
Ctrl+V menempelkan teksnya (di GNOME Terminal & sejenisnya Ctrl+V tidak menempel apa
pun; tempel bawaan terminal ada di Ctrl+Shift+V, dan itu tidak bisa membawa gambar).

Memakai prompt_toolkit bila terpasang dan stdin adalah TTY. Tanpa itu, jatuh ke
readline: Ctrl+V menyisipkan penanda yang gambarnya diambil saat Enter.
"""

import re
import sys
from typing import Callable, Optional

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.formatted_text import ANSI
    from prompt_toolkit.history import InMemoryHistory
    from prompt_toolkit.key_binding import KeyBindings
    HAVE_PTK = True
except ImportError:  # pragma: no cover - diuji lewat jalur fallback
    HAVE_PTK = False

PLACEHOLDER = "[Gambar #{n}]"
PLACEHOLDER_RE = re.compile(r"\[Gambar #(\d+)\]")
# Penanda jalur readline: tanpa nomor, karena readline tidak bisa memanggil Python
# saat tombol ditekan — gambarnya baru diambil ketika baris dikirim.
READLINE_PLACEHOLDER = "[Gambar]"


class ImageLineInput:
    """
    Membaca satu baris dari user beserta gambar yang ditempel lewat Ctrl+V / Alt+V.

    grab_image()  -> bytes gambar clipboard, atau melempar exception bila tidak ada.
    grab_text()   -> teks clipboard, atau "" bila tidak ada.
    save_image(b) -> path file tempat gambar disimpan.
    complete(text, state) -> completer gaya readline (dipakai ulang dari core.mentions).
    """

    def __init__(self, grab_image: Callable[[], bytes], save_image: Callable[[bytes], str],
                 grab_text: Callable[[], str] = lambda: "",
                 complete: Optional[Callable[[str, int], Optional[str]]] = None,
                 notify: Callable[[str], None] = lambda msg: print(msg, file=sys.stderr),
                 use_ptk: Optional[bool] = None):
        self.grab_image = grab_image
        self.save_image = save_image
        self.grab_text = grab_text
        self.complete = complete
        self.notify = notify
        self.pending: dict[int, str] = {}   # nomor penanda -> path gambar
        self._counter = 0
        if use_ptk is None:
            use_ptk = HAVE_PTK and sys.stdin.isatty() and sys.stdout.isatty()
        self.use_ptk = use_ptk
        self._session = self._build_session() if use_ptk else None

    # ------------------------------------------------------------- tempel

    def paste(self) -> str:
        """
        Isi clipboard sebagai teks yang disisipkan ke baris input.

        Gambar → disimpan dan diganti penanda bernomor. Teks → teks itu sendiri.
        Kosong → "" (dan user diberi tahu kenapa tidak ada yang masuk).
        """
        try:
            data = self.grab_image()
        except Exception:
            data = b""
        if data:
            try:
                path = self.save_image(data)
            except OSError as e:
                self.notify(f"Gagal menyimpan gambar clipboard: {e}")
                return ""
            self._counter += 1
            self.pending[self._counter] = path
            return PLACEHOLDER.format(n=self._counter) + " "
        text = self.grab_text() or ""
        if text:
            return text
        self.notify("Clipboard kosong — salin/screenshot gambar dulu (mis. tombol PrintScreen "
                    "lalu pilih 'copy to clipboard'), atau pakai /img <path>.")
        return ""

    def take_images(self, text: str) -> list[str]:
        """
        Path gambar yang penandanya MASIH ada di teks, sesuai urutan kemunculannya.

        Penanda yang dihapus user sebelum Enter berarti gambarnya dibatalkan.
        """
        if not self.use_ptk:
            return self._take_readline_images(text)
        paths = []
        for match in PLACEHOLDER_RE.finditer(text):
            path = self.pending.get(int(match.group(1)))
            if path and path not in paths:
                paths.append(path)
        self.pending.clear()
        self._counter = 0
        return paths

    def _take_readline_images(self, text: str) -> list[str]:
        count = text.count(READLINE_PLACEHOLDER)
        if not count:
            return []
        try:
            data = self.grab_image()
        except Exception as e:
            self.notify(str(e))
            return []
        if count > 1:
            self.notify("Catatan: tanpa prompt_toolkit, semua penanda [Gambar] memakai isi "
                        "clipboard saat Enter — hanya satu gambar yang terkirim.")
        return [self.save_image(data)]

    # -------------------------------------------------------------- baca

    def read(self, prompt_ansi: str) -> tuple[str, list[str]]:
        """(teks, path gambar). Melempar KeyboardInterrupt/EOFError seperti input()."""
        if self._session is None:
            text = input(prompt_ansi)
        else:
            text = self._session.prompt(ANSI(prompt_ansi))
        return text, self.take_images(text)

    def _build_session(self):
        bindings = KeyBindings()

        @bindings.add("c-v")
        @bindings.add("escape", "v")  # Alt+V: untuk terminal yang memakai Ctrl+V sendiri
        def _paste(event):
            inserted = self.paste()
            if inserted:
                event.current_buffer.insert_text(inserted)

        @bindings.add("s-tab")
        def _cycle_mode(event):
            # Sama dengan ikatan readline lama: Shift+Tab = /mode next.
            event.current_buffer.text = "/mode next"
            event.current_buffer.validate_and_handle()

        return PromptSession(
            history=InMemoryHistory(),
            key_bindings=bindings,
            completer=_ReadlineCompleter(self.complete) if self.complete else None,
            complete_while_typing=False,
            enable_suspend=True,
        )


if HAVE_PTK:
    class _ReadlineCompleter(Completer):
        """Membungkus completer gaya readline (text, state) untuk prompt_toolkit."""

        def __init__(self, func):
            self.func = func

        def get_completions(self, document, complete_event):
            before = document.text_before_cursor
            # Pemisah kata sama dengan readline.set_completer_delims(" \t\n\"'") di cli.py.
            word = re.split(r"[ \t\n\"']", before)[-1]
            state = 0
            while state < 200:
                match = self.func(word, state)
                if match is None:
                    break
                yield Completion(match, start_position=-len(word))
                state += 1
