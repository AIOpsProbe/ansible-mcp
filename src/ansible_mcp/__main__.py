"""Entry point: `python -m ansible_mcp`."""

from __future__ import annotations

import logging

import uvicorn

from .config import Settings
from .server import create_app


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger = logging.getLogger("ansible_mcp")

    if not settings.token:
        logger.warning(
            "ANSIBLE_MCP_TOKEN is not set; running without authentication. "
            "Do not expose this service to untrusted networks."
        )
    if settings.read_only:
        logger.info("read-only mode enabled; mutating tools are disabled")
    logger.info(
        "starting ansible-mcp-server on %s:%s (inventory=%s, playbooks=%s)",
        settings.host,
        settings.port,
        settings.inventory,
        settings.playbook_dir,
    )

    app = create_app(settings)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
