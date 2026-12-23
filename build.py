#!/usr/bin/env python3
import subprocess, sys
cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
       "--name", "puppy-draw", "--collect-all", "drawcore", "puppy_draw.py"]
print("Running:", " ".join(cmd)); raise SystemExit(subprocess.call(cmd))
