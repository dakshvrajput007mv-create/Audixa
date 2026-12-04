"""One-time setup script to download the local Faster-Whisper Small model."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import transcriber


def main() -> None:
    model_dir = transcriber.resolve_model_dir()
    if transcriber.check_model_files(model_dir):
        print(f"Model already present at: {model_dir}")
        return
    print(f"Downloading faster-whisper 'small' model to: {model_dir}")
    transcriber.ensure_model_files(model_dir, auto_download=True)
    print(f"Model ready at: {model_dir}")


if __name__ == "__main__":
    main()
