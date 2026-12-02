"""Fetch the official reference editor only for the hosted integration jobs."""

import os
from pathlib import Path

from beedazzle.save_lab import download_runtime, runtime


def main():
    target = Path(os.environ["RUNNER_TEMP"]) / runtime()["name"]
    target.write_bytes(download_runtime())
    with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as env:
        env.write(f"BEEDAZZLE_TEST_EDITOR={target}\n")


if __name__ == "__main__":
    main()
