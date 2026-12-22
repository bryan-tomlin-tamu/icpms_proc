"""CLI entry point for launching the local icpms_proc Flask web UI."""

from __future__ import annotations

import argparse

from .app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run local icpms_proc web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--db-path", default="icpms_proc.sqlite3")
    parser.add_argument("--storage-dir", default="icpms_storage")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    app = create_app(db_path=args.db_path, storage_dir=args.storage_dir)
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
