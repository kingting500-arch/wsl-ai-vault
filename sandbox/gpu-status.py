#!/usr/bin/python3
"""Transparent native NVIDIA CLI. WSL GPU access is not an identity boundary."""
import os
import sys

native = "/usr/lib/wsl/lib/nvidia-smi"
os.execv(native, [native, *sys.argv[1:]])
