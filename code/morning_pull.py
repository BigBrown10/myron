"""Morning pull-and-exam — run when TRAINING DONE lands.

1. scp adapter_final from the box (coords in session log / traj_launch_steps.md)
2. verify it loads + row count
3. kill the box (user rule: kill when not needed) — classifier may block; ask user
4. open-book exam, base arm + traj arm (raw generations now archived in results)
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
ADAPTER_DST = HERE / "night_lora_traj"


def scp_adapter(host_args):
    # host_args = ["-p", "10369", "-i", "C:/Users/edogu/.ssh/myron_vast"]
    ADAPTER_DST.mkdir(exist_ok=True)
    dst = "root@41.138.66.130:/workspace/adapter_final/*"
    cmd = ["scp"] + host_args + [dst, str(ADAPTER_DST) + "/"]
    print(" ".join(cmd))
    subprocess.run(cmd, check=True)
    files = sorted(p.name for p in ADAPTER_DST.iterdir())
    print("adapter files:", files)
    cfg = ADAPTER_DST / "adapter_config.json"
    if cfg.exists():
        c = json.loads(cfg.read_text())
        print("r =", c.get("r"), "alpha =", c.get("lora_alpha"))


def exam():
    env_key = "ADAPTER_DIR"
    print(f"expect {env_key}={ADAPTER_DST} set in the calling shell")
    print("run:  set ADAPTER_DIR=<path> && python exam_context_runner.py base")
    print("then: set ADAPTER_DIR=<path> && set EXAM_TAG=traj && "
          "python exam_context_runner.py adapter")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "pull":
        scp_adapter(sys.argv[2:])
    else:
        exam()
