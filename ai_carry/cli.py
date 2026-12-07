from __future__ import annotations

import argparse
import uvicorn

from ai_carry.config import Settings
from ai_carry.server import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Carry (AI 代打) — Local LLM Dual-Loop Game Pilot & War Room")
    parser.add_argument("--host", default=None, help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default: 8790)")
    parser.add_argument("--llm-url", default=None, help="OpenAI-compatible LLM base URL (default: http://127.0.0.1:8080/v1)")
    parser.add_argument("--model", default=None, help="LLM model ID (default: deepseek-v4.1-flash)")
    parser.add_argument("--no-llm", action="store_true", help="Disable LLM calls (fast tactical loop only)")
    args = parser.parse_args()

    settings = Settings()
    if args.host:
        settings.host = args.host
    if args.port:
        settings.port = args.port
    if args.llm_url:
        settings.llm_base_url = args.llm_url.rstrip("/")
    if args.model:
        settings.llm_model = args.model
    if args.no_llm:
        settings.llm_enabled = False

    app = create_app(settings=settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", ws_max_size=524288)


if __name__ == "__main__":
    main()
