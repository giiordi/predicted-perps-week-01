#!/usr/bin/env python3
"""Sandbox entrypoint for Meridian Perp Balance (predicted-perps-week-01).

The graded sandbox is network-isolated and holds no secrets. Its only job
is to hand the bind receipt to the scorer byte-for-byte, so this program
copies PREDICTED.json from beside itself (mounted at /bot in the sandbox)
into /output/PREDICTED.json and does nothing else. Running it twice must
produce identical bytes, which a plain copy guarantees.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path


def source_path() -> Path:
    """Locate PREDICTED.json: /bot in the sandbox, else next to this file."""
    mounted = Path("/bot/PREDICTED.json")
    if mounted.is_file():
        return mounted
    return Path(__file__).resolve().parent / "PREDICTED.json"


def destination_path() -> Path:
    """Where the scorer reads the receipt; overridable only for local tests."""
    override = os.environ.get("PREDICTED_OUTPUT_PATH", "").strip()
    if override:
        return Path(override)
    return Path("/output/PREDICTED.json")


MAX_RECEIPT_BYTES = 16_384  # scorer's bind_file size gate


def check_receipt(src: Path) -> None:
    """Fail loudly on a malformed receipt instead of scoring zero.

    The bind_file gate wants UTF-8 JSON within 16,384 bytes holding a
    handle and a signed receipt; verifying that here turns a silent
    zero into an obvious local error before submission.
    """
    raw = src.read_bytes()
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError(f"receipt is {len(raw)} bytes, gate is {MAX_RECEIPT_BYTES}")
    doc = json.loads(raw.decode("utf-8"))
    if not isinstance(doc, dict) or not doc.get("handle"):
        raise ValueError("receipt JSON has no handle")
    receipt = doc.get("receipt")
    if not isinstance(receipt, dict) or not receipt.get("signature"):
        raise ValueError("receipt JSON has no signed receipt.signature")


def copy_receipt(src: Path, dst: Path) -> int:
    """Copy the receipt verbatim and return its size in bytes."""
    if not src.is_file():
        raise FileNotFoundError(f"bind receipt not found: {src}")
    check_receipt(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    return dst.stat().st_size


def main() -> int:
    src = source_path()
    dst = destination_path()
    try:
        size = copy_receipt(src, dst)
    except (OSError, ValueError) as exc:
        print(f"main.py: {exc}", file=sys.stderr)
        return 1
    print(f"copied {src} -> {dst} ({size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
