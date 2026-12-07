from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


def load_dotenv_file(dotenv_path: Optional[Path] = None) -> bool:
    """Load KEY=VALUE pairs from a local .env file without overriding existing process env vars."""
    path = dotenv_path or (Path(__file__).resolve().parent.parent / ".env")
    if not path.is_file():
        return False
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if not key or not key.replace("_", "").isalnum():
                continue
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            os.environ.setdefault(key, val)
        return True
    except OSError:
        return False


load_dotenv_file()


@dataclass
class Settings:
    host: str = field(default_factory=lambda: os.getenv("AI_CARRY_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.getenv("AI_CARRY_PORT", "8790")))
    llm_base_url: str = field(
        default_factory=lambda: os.getenv("LLM_BASE_URL", "http://127.0.0.1:8080/v1").rstrip("/")
    )
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", "local-basalt"))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "deepseek-v4.1-flash"))
    llm_timeout_s: float = field(default_factory=lambda: float(os.getenv("LLM_TIMEOUT_S", "25.0")))
    llm_interval_s: float = field(default_factory=lambda: float(os.getenv("LLM_INTERVAL_S", "12.0")))
    llm_enabled: bool = field(
        default_factory=lambda: os.getenv("LLM_ENABLED", "true").lower() not in {"0", "false", "no"}
    )
    ra2_engine_url: str = field(
        default_factory=lambda: os.getenv("RA2_ENGINE_URL", "http://127.0.0.1:4000").rstrip("/")
    )
    default_lang: str = field(default_factory=lambda: os.getenv("AI_CARRY_LANG", "zh"))
    tick_hz: float = field(default_factory=lambda: float(os.getenv("AI_CARRY_TICK_HZ", "10.0")))
    data_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("AI_CARRY_DATA_DIR", str(Path(__file__).resolve().parent.parent / "data"))
        )
    )

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
