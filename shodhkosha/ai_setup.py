"""The optional AI programs: finding them and downloading a Qwen model.

No Qt here. ShodhKosha installs no programs itself: Ollama and Hermes come from
their own download pages. Models are downloaded by Ollama.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any, Iterator, Optional

from shodhkosha.paper_analysis import (
    AiError,
    AiResponseError,
    AiUnavailableError,
    create_local_client,
    translate_client_error,
)

OLLAMA_DOWNLOAD_URL = "https://ollama.com/download"
HERMES_DOWNLOAD_URL = "https://hermes-agent.nousresearch.com/docs/getting-started/installation"

# (name, what to show in the menu)
QWEN_MODELS: tuple[tuple[str, str], ...] = (
    ("qwen3.5:2b", "Small: about 3 GB, for 8 GB of memory"),
    ("qwen3.5:4b", "Medium: about 4 GB, for 8 to 16 GB of memory"),
    ("qwen3.5:9b", "Large: about 7 GB, for 16 GB of memory or more"),
    ("qwen3.5:27b", "Very large: about 18 GB, for 32 GB of memory or more"),
)


def find_ollama_application() -> Optional[Path]:
    """The Ollama application that can be opened to start it, if there is one."""
    if sys.platform == "darwin":
        candidates = [Path("/Applications/Ollama.app"), Path.home() / "Applications" / "Ollama.app"]
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        candidates = [Path(base) / "Programs" / "Ollama" / "ollama app.exe"] if base else []
    else:
        candidates = []
    return next((path for path in candidates if path.exists()), None)


def is_ollama_installed() -> bool:
    return (
        find_ollama_application() is not None
        or shutil.which("ollama") is not None
        # Applications started from the Dock do not get the terminal's PATH.
        or any(Path(p).exists() for p in ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama"))
    )


def stream_model_download(
    model_name: str, client: Optional[Any] = None
) -> Iterator[tuple[str, str]]:
    """Yield ("status", percentage or message). Close it to stop; Ollama keeps
    what it has and continues from there next time."""
    if client is None:
        client = create_local_client()
    sizes: dict[str, tuple[int, int]] = {}
    last_shown = ""
    is_complete = False
    try:
        for progress in client.pull(model_name, stream=True):
            is_complete = progress["status"] == "success"
            digest, total = progress.get("digest"), progress.get("total")
            if digest and total:
                sizes[digest] = (progress.get("completed") or 0, total)
            done, everything = (sum(column) for column in zip(*sizes.values())) if sizes else (0, 0)
            # The large file comes first, so the percentage hardly ever steps back.
            shown = f"{done * 100 // everything}%" if everything else "Starting\u2026"
            if shown != last_shown:
                last_shown = shown
                yield "status", shown
    except AiError:
        raise
    except Exception as error:
        if getattr(error, "status_code", None) is not None:
            raise AiResponseError(f"Ollama could not download {model_name}: {error}") from error
        translated = translate_client_error(error, model_name)
        if isinstance(translated, AiUnavailableError):
            raise AiUnavailableError(
                "The connection to Ollama was lost. Check that Ollama is running, then try again."
            ) from error
        raise translated from error
    if not is_complete:
        raise AiResponseError("The download ended early. Try again to continue it.")
