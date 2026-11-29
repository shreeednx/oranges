"""The Windows build's libraries: MSYS2's CLANG64 packages, fetched and unpacked into a prefix, and FFmpeg built there.

MSYS2's clang64 repository builds its packages with clang, libc++ and UCRT, as llvm-mingw does, so the program and
the libraries share one C and C++ runtime. This reads the repository's database (packages, their files' SHA-256s,
dependencies), takes the dependency closure of what is asked for, downloads each package, checks its SHA-256 against
the database and unpacks its clang64/ tree into the prefix. oranges/build.py then finds them with
ORANGES_MINGW_PREFIX=<prefix> (oranges.pkgconf reads <prefix>/lib/pkgconfig), or in the default prefix without it:
~/.local/opt/msys2-clang64, on Windows %LOCALAPPDATA%\\oranges\\msys2-clang64.

FFmpeg is not MSYS2's: theirs pulls in 124 packages (Python, llama.cpp, x265, ...), and the movie player needs three
decoders. It is built from FFmpeg's release with llvm-mingw (oranges.mingw_dir): libavcodec and libavutil as DLLs, the
VP8, VP9 and H.264 decoders and parsers only (nn_movie.c's), LGPL, with its x86 assembly (VP9 is several times slower
without), which takes nasm. On Linux the system's shell and make run its build, and nasm is built from source first,
for this machine. On Windows MSYS2's do: bash, make and the few tools FFmpeg's build uses, from MSYS2's own repository
into <prefix>/.cache/msys (nothing is installed, and no MSYS2 is needed), and the CLANG64 package of nasm. There the
prefix is /oranges to them (their fstab), so a user's folder with spaces in its name does no harm.

    python -m oranges.mingw [--prefix DIR] [--no-ffmpeg] [package ...]   (default: the libraries the build uses)

The database comes over HTTPS from repo.msys2.org; its PGP signature is not checked. The two source releases are
checked against SHA-256s pinned here (FFmpeg's was checked against its release key's signature when pinned).
Downloads and builds are kept in <prefix>/.cache, so a second run only fetches what changed. The installed packages
are listed in <prefix>/.packages.
"""

import argparse
import hashlib
import io
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from compression import zstd
from pathlib import Path

from . import NO_WINDOW, mingw_dir, tools_dir

REPO = "https://repo.msys2.org/mingw/clang64/"
MSYS_REPO = "https://repo.msys2.org/msys/x86_64/"
# (what FFmpeg's configure and make run, and the runtime they are all built on, which no package names as a dependency)
MSYS_TOOLS = ("msys2-runtime", "bash", "coreutils", "diffutils", "gawk", "grep", "make", "sed")
PREFIX = "mingw-w64-clang-x86_64-"
DEFAULT_DIR = tools_dir("msys2-clang64")   # (Windows: %LOCALAPPDATA%\oranges\msys2-clang64)
# (SDL3: the window, input and sound; the Vulkan loader; libopus: the Opus decoder; FFmpeg: the opening movie)
LIBRARIES = ("sdl3", "vulkan-loader", "vulkan-headers", "opus")
SOURCES = {   # (url, SHA-256)
    "nasm": ("https://www.nasm.us/pub/nasm/releasebuilds/3.02/nasm-3.02.tar.xz",
             "87336eba53b4acfe917424ab5d500d2b0054d9f5148d35c2273ccf2cfb712f0d"),
    "ffmpeg": ("https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz",
               "1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433"),
}
FFMPEG_DECODERS = "vp8,vp9,h264"


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "oranges-mingw-fetch"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def read_db(data: bytes) -> dict[str, dict]:
    """the repository database: {package name: {"filename", "sha256", "depends", "provides", "version"}}"""
    raw = zstd.decompress(data) if data[:4] == b"\x28\xb5\x2f\xfd" else data
    out = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        for m in tar:
            if not m.isfile() or not m.name.endswith("/desc"):
                continue
            fields, key = {}, None
            for line in tar.extractfile(m).read().decode().splitlines():
                if line.startswith("%") and line.endswith("%"):
                    key = line[1:-1]
                    fields[key] = []
                elif line and key:
                    fields[key].append(line)
            name = fields["NAME"][0]
            out[name] = {"filename": fields["FILENAME"][0], "sha256": fields["SHA256SUM"][0],
                         "version": fields["VERSION"][0], "depends": fields.get("DEPENDS", []),
                         "provides": fields.get("PROVIDES", [])}
    return out


def _bare(dep: str) -> str:
    return re.split(r"[<>=]", dep, maxsplit=1)[0]


def closure(db: dict[str, dict], wanted: list[str], start: str = PREFIX) -> list[str]:
    """the packages wanted (names without start, or with it) and everything they depend on, by name (provides
    resolved)"""
    provides = {}
    for name, p in db.items():
        for prov in p["provides"]:
            provides.setdefault(_bare(prov), name)
    seen, todo = [], [w if w.startswith(start) else start + w for w in wanted]
    while todo:
        name = todo.pop()
        name = name if name in db else provides.get(name, name)
        if name in seen:
            continue
        if name not in db:
            raise SystemExit("%s: no such package in the repository" % name)
        seen.append(name)
        todo += [_bare(d) for d in db[name]["depends"]]
    return sorted(seen)


def _package(repo: str, p: dict, cache: Path, say=print) -> bytes:
    """a package's tar, from the cache or downloaded, checked against the database's SHA-256"""
    pkg = cache / p["filename"]
    if not (pkg.exists() and hashlib.sha256(pkg.read_bytes()).hexdigest() == p["sha256"]):
        data = _get(repo + p["filename"])
        if hashlib.sha256(data).hexdigest() != p["sha256"]:
            raise SystemExit("%s: the download's SHA-256 is not the database's" % p["filename"])
        pkg.write_bytes(data)
        say("  fetched %s (%.1f MB)" % (p["filename"], len(data) / 1e6))
    raw = pkg.read_bytes()
    return zstd.decompress(raw) if raw[:4] == b"\x28\xb5\x2f\xfd" else raw


def _unpack(raw: bytes, top: str, dest: Path) -> None:
    """a package's files under top ("clang64/") into dest, without it; nothing that leaves dest. On Windows, where
    making links takes a privilege, a link is a copy of the file it names"""
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        members, links = [], []
        for m in tar:
            if not m.name.startswith(top) or m.name == top:
                continue
            m.name = m.name[len(top):]
            if os.name == "nt" and (m.issym() or m.islnk()):
                links.append((m.name, m.linkname.removeprefix(top) if m.islnk()
                              else posixpath.normpath(posixpath.join(posixpath.dirname(m.name), m.linkname))))
            else:
                members.append(m)
        tar.extractall(dest, members=members, filter="data")
    root = dest.resolve()
    for name, target in links:
        src, dst = (dest / target).resolve(), (dest / name).resolve()
        if root in src.parents and root in dst.parents and src.is_file():
            shutil.copy2(src, dst)


def install(prefix: Path, wanted: list[str], say=print) -> list[str]:
    prefix.mkdir(parents=True, exist_ok=True)
    cache = prefix / ".cache"
    cache.mkdir(exist_ok=True)
    db = read_db(_get(REPO + "clang64.db"))
    names = closure(db, wanted)
    say("%d packages: %s" % (len(names), " ".join(n.removeprefix(PREFIX) for n in names)))
    for name in names:
        _unpack(_package(REPO, db[name], cache, say), "clang64/", prefix)
    (prefix / ".packages").write_text("".join("%s %s\n" % (n, db[n]["version"]) for n in names))
    return names


def msys_tools(prefix: Path, say=print) -> Path:
    """(Windows) MSYS2's shell and make in <prefix>/.cache/msys, the prefix mounted there as /oranges, and nasm in
    <prefix>/.cache/nasm: the msys folder"""
    cache = prefix / ".cache"
    root, nasm = cache / "msys", cache / "nasm"
    db = read_db(_get(MSYS_REPO + "msys.db"))
    names = closure(db, list(MSYS_TOOLS), "")
    clang = read_db(_get(REPO + "clang64.db"))
    nasm_names = closure(clang, ["nasm"])
    say("  FFmpeg's build tools: %s" % " ".join(names + ["nasm"]))
    for folder in (root, nasm):
        shutil.rmtree(folder, ignore_errors=True)
    for name in names:   # (usr/bin only: the programs and their DLLs)
        _unpack(_package(MSYS_REPO, db[name], cache, say), "usr/bin/", root / "usr" / "bin")
    for name in nasm_names:
        _unpack(_package(REPO, clang[name], cache, say), "clang64/bin/", nasm)
    for d in ("tmp", "etc", "oranges"):
        (root / d).mkdir()
    where = str(prefix.resolve()).replace("\\", "/").replace(" ", "\\040")   # (fstab's spelling of a space)
    (root / "etc" / "fstab").write_text("%s /oranges ntfs binary,noacl,posix=0,user 0 0\n"
                                        "none / cygdrive binary,noacl,posix=0,user 0 0\n" % where,
                                        encoding="utf-8", newline="\n")
    return root


def _source(cache: Path, name: str, say=print) -> Path:
    """a source release, downloaded (checked against its pinned SHA-256) and unpacked into cache/src: its folder"""
    url, sha = SOURCES[name]
    tarball = cache / url.rsplit("/", 1)[1]
    if not (tarball.exists() and hashlib.sha256(tarball.read_bytes()).hexdigest() == sha):
        data = _get(url)
        if hashlib.sha256(data).hexdigest() != sha:
            raise SystemExit("%s: the download's SHA-256 is not the one pinned" % url)
        tarball.write_bytes(data)
        say("  fetched %s (%.1f MB)" % (tarball.name, len(data) / 1e6))
    src = cache / "src"
    folder = src / tarball.name.removesuffix(".tar.xz")
    if not folder.is_dir():
        src.mkdir(exist_ok=True)
        with tarfile.open(tarball) as tar:
            tar.extractall(src, filter="data")
    return folder


def _run(cmd: list[str], cwd: Path, env: dict, what: str):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if r.returncode:
        raise SystemExit("%s failed:\n%s%s" % (what, r.stdout[-3000:], r.stderr[-3000:]))


FFMPEG_CONFIGURE = [
    "--enable-cross-compile", "--arch=x86_64", "--target-os=mingw32", "--cross-prefix=x86_64-w64-mingw32-",
    "--cc=x86_64-w64-mingw32-clang", "--cxx=x86_64-w64-mingw32-clang++", "--x86asmexe=nasm", "--pkg-config=false",
    "--disable-everything", "--disable-autodetect", "--disable-programs", "--disable-doc", "--disable-network",
    "--disable-avdevice", "--disable-avformat", "--disable-avfilter", "--disable-swresample", "--disable-swscale",
    "--enable-shared", "--disable-static", "--enable-w32threads", "--enable-decoder=" + FFMPEG_DECODERS,
    "--enable-parser=" + FFMPEG_DECODERS]


def ffmpeg_key() -> str:
    """what <prefix>/.ffmpeg says of the FFmpeg built there: the release and how it was configured"""
    return hashlib.sha256("\0".join([SOURCES["ffmpeg"][1]] + FFMPEG_CONFIGURE).encode()).hexdigest()


def _windows_env(root: Path, mingw: Path) -> dict[str, str]:
    """the environment FFmpeg's build runs in on Windows: only its own tools on PATH, nothing that changes what they
    do"""
    drop = ("CC", "CXX", "CFLAGS", "CXXFLAGS", "CPPFLAGS", "LDFLAGS", "MAKEFLAGS", "MAKELEVEL", "SHELL", "BASH_ENV",
            "ENV", "TMPDIR", "PWD", "OLDPWD", "CDPATH", "GREP_OPTIONS")
    env = {k: v for k, v in os.environ.items() if k.upper() not in drop and not k.upper().startswith("MSYS")}
    env["MSYSTEM"] = "CLANG64"
    env["PATH"] = os.pathsep.join([str(mingw), str(root.parent / "nasm"), str(root / "usr" / "bin"),
                                   os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32")])
    return env


def build_ffmpeg(prefix: Path, say=print) -> None:
    """FFmpeg's libavcodec and libavutil for MinGW, into the prefix"""
    cache = prefix / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    mingw = mingw_dir() / "bin"
    if not shutil.which("x86_64-w64-mingw32-clang", path=str(mingw)) and (
            os.name == "nt" or not shutil.which("x86_64-w64-mingw32-clang")):
        raise SystemExit("x86_64-w64-mingw32-clang not found: %s set ORANGES_MINGW to llvm-mingw's folder" % (
            "run `python -m oranges.wintools` first, or" if os.name == "nt" else ""))
    jobs = str(os.cpu_count() or 4)
    if os.name == "nt":
        root = msys_tools(prefix, say)
        env, bash = _windows_env(root, mingw), str(root / "usr" / "bin" / "bash.exe")
        make = str(root / "usr" / "bin" / "make.exe")
    else:
        tools = cache / "tools"
        nasm = tools / "nasm"
        if not nasm.exists():
            src = _source(cache, "nasm", say)
            say("  building nasm")
            env = dict(os.environ)
            _run(["./configure", "-q"], src, env, "nasm's configure")
            _run(["make", "-j" + jobs, "nasm"], src, env, "nasm")
            tools.mkdir(exist_ok=True)
            shutil.copy2(src / "nasm", nasm)
        env = dict(os.environ, PATH=os.pathsep.join([str(mingw), str(tools), os.environ.get("PATH", "")]))
        make = "make"
    src = _source(cache, "ffmpeg", say)
    build = cache / ("build-" + src.name)
    shutil.rmtree(build, ignore_errors=True)
    say("  building %s (decoders %s)%s" % (src.name, FFMPEG_DECODERS,
                                           ": a few minutes on Windows" if os.name == "nt" else ""))
    if os.name == "nt":   # (in the sources' own folder, a copy, by the paths of the shell's mount: no spaces in any)
        shutil.copytree(src, build)
        there = "/oranges/.cache/" + build.name
        _run([bash, "-c", 'cd "$1" && shift && ./configure "$@"', "bash", there, "--prefix=/oranges",
              "--host-cc=x86_64-w64-mingw32-clang"] + FFMPEG_CONFIGURE, build, env, "FFmpeg's configure")
        for args, what in ((["-j" + jobs], "FFmpeg"), (["install"], "FFmpeg's install")):
            _run([make, "-C", there] + args, build, env, what)
    else:
        build.mkdir()
        _run([str(src / "configure"), "--prefix=" + str(prefix)] + FFMPEG_CONFIGURE, build, env, "FFmpeg's configure")
        _run([make, "-j" + jobs], build, env, "FFmpeg")
        _run([make, "install"], build, env, "FFmpeg's install")
    licenses = prefix / "share" / "licenses" / "ffmpeg"   # (where MSYS2's packages keep theirs)
    licenses.mkdir(parents=True, exist_ok=True)
    for f in ("LICENSE.md", "COPYING.LGPLv2.1"):
        shutil.copy2(src / f, licenses / f)
    (prefix / ".ffmpeg").write_text(ffmpeg_key() + "\n")


def ffmpeg(prefix: Path, say=print) -> None:
    """FFmpeg for the prefix: built, unless (on Windows, where that takes minutes) the prefix holds this one, or one
    copied from a prefix made elsewhere"""
    stamp = prefix / ".ffmpeg"
    there = any((prefix / "bin").glob("avcodec-*.dll"))
    if os.name == "nt" and there and (not stamp.exists() or stamp.read_text().strip() == ffmpeg_key()):
        say("FFmpeg: keeping the one in %s" % prefix)
    else:
        build_ffmpeg(prefix, say)
    with open(prefix / ".packages", "a") as f:
        f.write("ffmpeg (libavcodec, libavutil; %s)\n" % FFMPEG_DECODERS)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m oranges.mingw", description=__doc__.split("\n\n")[0])
    ap.add_argument("--prefix", default=os.environ.get("ORANGES_MINGW_PREFIX") or str(DEFAULT_DIR))
    ap.add_argument("--no-ffmpeg", action="store_true", help="leave FFmpeg out (the opening movie is skipped)")
    ap.add_argument("packages", nargs="*", help="package names without %s (default: %s)" % (PREFIX,
                                                                                            " ".join(LIBRARIES)))
    args = ap.parse_args(argv)
    names = install(Path(args.prefix), args.packages or list(LIBRARIES))
    if not args.no_ffmpeg and not args.packages:
        ffmpeg(Path(args.prefix))
    print("%d packages in %s: build with ORANGES_MINGW_PREFIX=%s" % (len(names), args.prefix, args.prefix))
    return 0


if __name__ == "__main__":
    sys.exit(main())
