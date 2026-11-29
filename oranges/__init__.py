"""Static recompilation of the game to a native PC program."""

import os
import subprocess
from pathlib import Path

# (for subprocess: a console program started by one without a console, pythonw under the setup GUI, opens a console
# window of its own; with this it gets a hidden one, which the programs it starts share)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def tools_dir(name: str) -> Path:
    """where oranges keeps a set of tools it downloads (oranges.mingw's libraries, oranges.wintools'): on Windows
    %LOCALAPPDATA%\\oranges\\<name> (machine-local: not copied with a roaming profile, unlike %APPDATA%, which holds
    the saves and options), elsewhere ~/.local/opt/<name>"""
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "oranges" / name
    return Path.home() / ".local" / "opt" / name


def mingw_dir() -> Path:
    """llvm-mingw's folder: ORANGES_MINGW, else on Windows the one oranges.wintools fetched (when it is there), else
    /opt/llvm-mingw"""
    if os.environ.get("ORANGES_MINGW"):
        return Path(os.environ["ORANGES_MINGW"])
    if os.name == "nt":
        fetched = tools_dir("wintools") / "llvm-mingw"
        if fetched.is_dir():
            return fetched
    return Path("/opt/llvm-mingw")
