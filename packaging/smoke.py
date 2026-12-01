"""Launch the bundled desktop in a throwaway library and verify its native window."""

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def window_visible():
    if sys.platform == "win32":
        return bool(ctypes.windll.user32.FindWindowW(None, "BeeDazzle Desktop"))
    return '"BeeDazzle Desktop"' in subprocess.check_output(["xwininfo", "-root", "-tree"], text=True)


def main():
    with tempfile.TemporaryDirectory() as folder:
        binary = Path(sys.argv[1]).resolve()
        with subprocess.Popen([str(binary)], env={**os.environ, "BEEDAZZLE_LIBRARY": folder}) as proc:
            try:
                for _ in range(200):
                    if proc.poll() is not None:
                        raise RuntimeError(f"Desktop exited with status {proc.returncode}")
                    if window_visible():
                        print("BeeDazzle Desktop window opened.")
                        return
                    time.sleep(0.15)
                raise TimeoutError("Desktop window did not appear.")
            finally:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    main()
