"""Run one production in a process group and observe its private stop signal."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import urllib.error
import urllib.request


def supervise(command, requested, marker, interval=15):
    def acknowledge():
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("Stopped by user\n")

    if requested():
        acknowledge()
        return 0
    process = subprocess.Popen(command, start_new_session=True)
    while True:
        try:
            return process.wait(timeout=interval)
        except subprocess.TimeoutExpired:
            if requested() and process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    return process.wait()
                process.wait()
                acknowledge()
                return 0


if __name__ == "__main__":
    endpoint, token, *command = sys.argv[1:]

    def requested():
        request = urllib.request.Request(endpoint, headers={"Authorization": "Bearer " + token})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.load(response).get("requested") is True
        except (OSError, ValueError):
            return False

    sys.exit(supervise(command, requested, Path("/kaggle/working/results/stopped.txt")))
