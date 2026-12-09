"""Launch a separate, fixed-condition acceptance session."""

import argparse
from pathlib import Path

from app import launch
from storage import CONDITIONS, DEFAULT_DATA_DIR


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按指定条件启动验收。")
    parser.add_argument("condition", choices=CONDITIONS)
    parser.add_argument("--port", type=int, default=7861)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    args = parser.parse_args()
    launch(fixed_condition=args.condition, testing=True, port=args.port, data_dir=args.data_dir)
