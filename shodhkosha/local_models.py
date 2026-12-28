"""Choosing which locally installed Ollama model to use.

Nothing here needs a GUI. An empty model name means "automatic": the usual
default if it is installed, otherwise another chat model that is.
"""

from __future__ import annotations

from typing import Any, Sequence

AUTOMATIC_MODEL = ""
DEFAULT_MODEL_NAME = "llama3.2"
# Models that turn text into vectors cannot hold a conversation.
_EMBEDDING_NAME_PARTS = ("embed", "minilm", "bge-", "reranker")


def is_cloud_model(model_name: str) -> bool:
    """True for Ollama models that run on ollama.com instead of this computer."""
    tag = model_name.casefold().partition(":")[2]
    return tag == "cloud" or tag.endswith("-cloud")


def is_embedding_model(model_name: str) -> bool:
    return any(part in model_name.casefold() for part in _EMBEDDING_NAME_PARTS)


def list_local_chat_models(client: Any) -> list[str]:
    """Installed models that can chat and run on this computer, by name."""
    names = []
    for model in client.list()["models"]:
        name = str(model["model"] or "")
        if not name or is_cloud_model(name) or is_embedding_model(name):
            continue
        names.append(name)
    return sorted(names, key=str.casefold)


def choose_model(requested: str, installed: Sequence[str]) -> str:
    """The model to use: the requested one, or the best installed one if automatic."""
    if requested.strip():
        return requested.strip()
    for name in installed:
        if name == DEFAULT_MODEL_NAME or name.startswith(f"{DEFAULT_MODEL_NAME}:"):
            return name
    # With nothing installed, the default's name gives a helpful "ollama pull" message.
    return installed[0] if installed else DEFAULT_MODEL_NAME


def resolve_model(client: Any, requested: str) -> str:
    """Like :func:`choose_model`, asking Ollama what is installed only if needed."""
    if requested.strip():
        return requested.strip()
    return choose_model(requested, list_local_chat_models(client))
