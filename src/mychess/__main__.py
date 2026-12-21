"""Entry: uv run python -m mychess [--config path.toml]"""
import sys

import uvicorn

from mychess.api import create_app
from mychess.config import load_config


def main() -> None:
    r = load_config(argv=sys.argv[1:])
    if r.is_nothing():
        sys.exit(f"config error: {r.value}")
    cfg = r.value
    uvicorn.run(create_app(cfg), host=cfg.server.host, port=cfg.server.port)


if __name__ == "__main__":
    main()
