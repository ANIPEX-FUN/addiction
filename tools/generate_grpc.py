"""Regenerate the checked-in Python bindings from the versioned wire contract."""

import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
subprocess.run(
    [
        sys.executable,
        "-m",
        "grpc_tools.protoc",
        "-Iapp/generated=proto/addiction/v1",
        "--python_out=.",
        "--pyi_out=.",
        "--grpc_python_out=.",
        "proto/addiction/v1/api.proto",
    ],
    cwd=root,
    check=True,
)
