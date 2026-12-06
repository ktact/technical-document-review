"""Byte-faithful text handling: BOM, line endings and trailing newline are preserved."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

BOM = b"\xef\xbb\xbf"


class TextFileError(Exception):
    pass


@dataclass
class TextFile:
    bom: bool
    eol: str  # "\n" or "\r\n"
    text: str  # decoded content without BOM, original EOLs kept

    @classmethod
    def from_bytes(cls, raw: bytes) -> "TextFile":
        bom = raw.startswith(BOM)
        body = raw[3:] if bom else raw
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError as e:
            raise TextFileError(f"not valid UTF-8 ({e.reason} at byte {e.start}); refusing to modify")
        crlf = text.count("\r\n")
        lf = text.count("\n") - crlf
        eol = "\r\n" if crlf > lf else "\n"
        return cls(bom=bom, eol=eol, text=text)

    def to_bytes(self) -> bytes:
        return (BOM if self.bom else b"") + self.text.encode("utf-8")


def sha256(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()
