"""Fetch network inputs with bounded, backed-off retries (J06 failure analysis, class 7).

Usage: python3 e2e/fetch.py pull IMAGE...
"""
import subprocess
import sys
import time

ATTEMPTS = 4
FIRST_DELAY = 5  # seconds; doubles after each failure


def retried(operation, attempts=ATTEMPTS, sleep=time.sleep, log=print):
    """Run operation until it returns; every failure but the last is logged and retried."""
    delay = FIRST_DELAY
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except (OSError, RuntimeError, subprocess.SubprocessError) as failure:
            if attempt == attempts:
                raise
            log(f"fetch attempt {attempt}/{attempts} failed: {failure}; retrying in {delay} s", flush=True)
            sleep(delay)
            delay *= 2


def pull(image, run=subprocess.run, **retry):
    """Pull one container image; returns docker's output."""
    def once():
        result = run(["docker", "pull", image], capture_output=True, text=True, timeout=900)
        if result.returncode:
            raise RuntimeError(f"docker pull {image}: {result.stderr.strip()[-600:]}")
        return result.stdout
    return retried(once, **retry)


def main(argv):
    if len(argv) < 2 or argv[0] != "pull":
        raise SystemExit(__doc__)
    for image in argv[1:]:
        print(pull(image), end="", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
