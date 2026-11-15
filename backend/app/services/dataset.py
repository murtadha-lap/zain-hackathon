"""The dataset's locked test split, used by evaluation batches.

The 200 test tickets ship with the app (app/seed_data/test.jsonl), so a batch needs no download. The file is
locked: its SHA-256 is fixed below, and a file that does not match is refused. Changing the test split
therefore takes a visible change to this constant in a commit.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .upload import UploadError, UploadRow, parse_upload

TEST_SPLIT_FILE = Path(__file__).resolve().parent.parent / "seed_data" / "test.jsonl"
# SHA-256 of the file with LF line endings (.gitattributes keeps *.jsonl as LF in every checkout).
TEST_SPLIT_SHA256 = "05d616bcfc61aaa815b4a66b1d8b581314e0f0703ad34eaf8bcd9946bc0d761d"


class DatasetError(Exception):
    pass


def test_split_path() -> Path:
    return TEST_SPLIT_FILE


def test_split_sha256(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def load_test_split() -> list[UploadRow]:
    path = test_split_path()
    try:
        data = path.read_bytes()
    except OSError as e:
        raise DatasetError(f"the test split cannot be read ({path}): {e}") from e
    if path == TEST_SPLIT_FILE and test_split_sha256(data) != TEST_SPLIT_SHA256:
        raise DatasetError(f"{path.name} is not the locked test split: its checksum differs from TEST_SPLIT_SHA256")
    try:
        return parse_upload(path.name, data)
    except UploadError as e:
        raise DatasetError(f"{path}: {e}") from e
