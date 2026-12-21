"""Install in a private virtual environment and print configuration. No client files are edited."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import venv

root = Path(__file__).resolve().parent
env = root / ".venv"
python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("client", choices=["codex", "claude-code", "claude-desktop", "gemini",
                                       "antigravity", "opencode", "local"])
parser.add_argument("--check", action="store_true", help="Run the isolated MCP cross-client test")
parser.add_argument("--upgrade", action="store_true", help="Reinstall dependencies after updating")
args = parser.parse_args()
if sys.version_info < (3, 11):
    sys.exit("Install Python 3.11 or newer.")
marker = env / ".memgw-ready"
requirements = root / "requirements.txt"
if not python.exists() or not marker.exists() or marker.read_bytes() != requirements.read_bytes() or args.upgrade:
    venv.create(env, with_pip=True)
    subprocess.run([python, "-m", "pip", "install", "-q", "-r", requirements], check=True, stdout=sys.stderr)
    marker.write_bytes(requirements.read_bytes())
if args.check:
    subprocess.run([python, root / "check.py"], check=True, stdout=sys.stderr)
subprocess.run([python, root / "memory.py", "--config", args.client], check=True)
