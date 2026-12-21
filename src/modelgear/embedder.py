"""Turns a prompt into numbers that capture its meaning, on this computer's CPU.

The model is bge-small-en-v1.5 by BAAI (MIT), in the compressed version published by Xenova. It is
downloaded once, checked against the checksums below and kept in modelgear's home folder. Prompts
are never sent anywhere for this.
"""

from __future__ import annotations

import hashlib
import os
import time
from functools import cache
from pathlib import Path

import httpx
import numpy as np

from modelgear.config import home

REVISION = "ea104dacec62c0de699686887e3f920caeb4f3e3"
SOURCE = f"https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/{REVISION}"
FILES = {
    "model.onnx": (
        "onnx/model_quantized.onnx",
        "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
    ),
    "tokenizer.json": (
        "tokenizer.json",
        "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    ),
}
SIZE = 384
MAX_TOKENS = 256

ATTEMPTS = 10
PAUSE = 1.0
SLOW, SLOW_AFTER = 30_000, 15.0  # bytes a second, after this many seconds


def folder() -> Path:
    return home() / "models" / "bge-small-en-v1.5"


def _matches(path: Path, checksum: str) -> bool:
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() == checksum
    except OSError:
        return False


def missing() -> list[str]:
    return [
        name for name, (_, checksum) in FILES.items() if not _matches(folder() / name, checksum)
    ]


def download() -> None:
    """Fetch what is missing or damaged, continuing where an earlier attempt stopped.

    Raises if a file is not exactly the one we expect.
    """
    for name in missing():
        remote, checksum = FILES[name]
        path = folder() / name
        part = path.with_name(f"{name}.part")
        path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(1, ATTEMPTS + 1):
            last = attempt == ATTEMPTS
            try:
                if _fetch(f"{SOURCE}/{remote}", part, patient=last):
                    break
            except httpx.TransportError:
                if last:
                    raise
                time.sleep(PAUSE)
        if not _matches(part, checksum):
            part.unlink(missing_ok=True)
            raise ValueError(f"{name} did not match its checksum")
        os.replace(part, path)


def _fetch(url: str, part: Path, patient: bool) -> bool:
    """Add to the part file. False if the connection crawled, so a new one is worth trying."""
    done = part.stat().st_size if part.exists() else 0
    headers = {"accept-encoding": "identity", "range": f"bytes={done}-"}
    with httpx.stream(
        "GET", url, headers=headers, follow_redirects=True, timeout=30, verify=_tls()
    ) as response:
        if response.status_code == 416:
            return True  # nothing left to send, so the checksum decides
        response.raise_for_status()
        start, got = time.monotonic(), 0
        with part.open("ab" if response.status_code == 206 else "wb") as file:
            for chunk in response.iter_raw():
                file.write(chunk)
                got += len(chunk)
                seconds = time.monotonic() - start
                if not patient and seconds > SLOW_AFTER and got / seconds < SLOW:
                    return False
    return True


@cache
def _tls():
    return httpx.create_ssl_context()


class Embedder:
    def __init__(self) -> None:
        # Imported here because they are slow to load, and the router can start without them.
        import onnxruntime
        from tokenizers import Tokenizer

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        options.log_severity_level = 3
        self.session = onnxruntime.InferenceSession(
            str(folder() / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file(str(folder() / "tokenizer.json"))
        self.tokenizer.enable_truncation(MAX_TOKENS)
        self.tokenizer.no_padding()

    def __call__(self, text: str) -> np.ndarray:
        # One prompt at a time: this model's results change slightly with what shares its batch.
        encoded = self.tokenizer.encode(text)
        ids = np.array([encoded.ids], dtype=np.int64)
        output = self.session.run(
            None,
            {
                "input_ids": ids,
                "attention_mask": np.ones_like(ids),
                "token_type_ids": np.zeros_like(ids),
            },
        )[0][0, 0]
        return output / np.linalg.norm(output)
