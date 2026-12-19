from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

TOKEN_URL = "https://github.com/settings/tokens?type=beta"


@dataclass(frozen=True)
class Settings:
    github_token: str | None = None
    ollama_url: str = "http://localhost:11434"
    model: str = "llama3.2:3b"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        token = os.environ.get("GITHUB_TOKEN", "").strip() or None
        return cls(
            github_token=token,
            ollama_url=os.environ.get("LANDFALL_OLLAMA_URL", "http://localhost:11434"),
            model=os.environ.get("LANDFALL_MODEL", "llama3.2:3b"),
        )
