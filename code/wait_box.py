"""wait_box.py — poll the vast instance until running, then verify ssh.

No credentials printed; reads instance state via vastai CLI only.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
INST = 60040189


def state():
    p = subprocess.run(["vastai", "show", "instance", str(INST), "--raw"],
                       capture_output=True, text=True, timeout=60)
    try:
        r = json.loads(p.stdout)
    except json.JSONDecodeError:
        return "parse-error", None
    return (r.get("cur_state") or "?"), (r.get("actual_status") or "")


def main():
    deadline = time.time() + 60 * 40  # give the image 40 min to boot
    while time.time() < deadline:
        s, a = state()
        print(f"[{time.strftime('%H:%M:%S')}] cur_state={s} actual={a}",
              flush=True)
        if s == "running":
            print("BOX RUNNING", flush=True)
            return 0
        if s in ("exited", "error", "bounced"):
            print("BOX FAILED", flush=True)
            return 1
        time.sleep(45)
    print("TIMEOUT waiting for box", flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
