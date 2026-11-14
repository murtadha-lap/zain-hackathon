"""The dataset's locked test split, used by evaluation batches.

Read from data/test.jsonl; downloaded from the Hugging Face dataset the first time it is missing.
"""
from __future__ import annotations

from pathlib import Path

import httpx

from ..config import get_config
from ..logging_utils import get_logger
from .upload import UploadError, UploadRow, parse_upload

log = get_logger("dataset")

HF_DATASET = "murtadha-lap/iraqi-wallet-support-tickets"
TEST_SPLIT_URL = f"https://huggingface.co/datasets/{HF_DATASET}/resolve/main/data/test.jsonl"


class DatasetError(Exception):
    pass


def test_split_path() -> Path:
    return Path(get_config().data_dir) / "test.jsonl"


def ensure_test_split() -> Path:
    path = test_split_path()
    if path.is_file():
        return path
    log.info("test split missing, downloading from %s", TEST_SPLIT_URL)
    try:
        r = httpx.get(TEST_SPLIT_URL, timeout=60, follow_redirects=True)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise DatasetError(f"data/test.jsonl is missing and the download from Hugging Face failed: {e}") from e
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(r.content)
    return path


def load_test_split() -> list[UploadRow]:
    path = ensure_test_split()
    try:
        return parse_upload(path.name, path.read_bytes())
    except UploadError as e:
        raise DatasetError(f"{path}: {e}") from e
