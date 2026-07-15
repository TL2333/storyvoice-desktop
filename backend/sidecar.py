from __future__ import annotations

import argparse

import uvicorn

from backend.database.migrate import upgrade_database


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.host != "127.0.0.1":
        parser.error("StoryVoice sidecar only accepts --host 127.0.0.1")
    upgrade_database()
    uvicorn.run("backend.main:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
