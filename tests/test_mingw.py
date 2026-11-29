"""oranges.mingw's repository database reading and dependency closure, on a synthetic database (no network)."""

import io
import tarfile
from compression import zstd
from pathlib import Path
from types import SimpleNamespace

import pytest

from oranges import mingw, mingw_dir

P = mingw.PREFIX


def make_db(packages: dict[str, dict]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, p in packages.items():
            lines = ["%NAME%", name, "", "%VERSION%", p.get("version", "1.0-1"), "",
                     "%FILENAME%", name + "-1.0-1-any.pkg.tar.zst", "", "%SHA256SUM%", "00" * 32, ""]
            for key in ("DEPENDS", "PROVIDES"):
                if p.get(key.lower()):
                    lines += ["%" + key + "%"] + p[key.lower()] + [""]
            data = "\n".join(lines).encode()
            info = tarfile.TarInfo("%s-1.0-1/desc" % name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return zstd.compress(buf.getvalue())


def test_read_db_and_closure():
    db = mingw.read_db(make_db({
        P + "sdl3": {"depends": [P + "libiconv>=1.0", P + "cc-libs"]},
        P + "libiconv": {"version": "1.19.1-1"},
        P + "libc++": {"provides": [P + "cc-libs"]},
        P + "opus": {},
        P + "unrelated": {"depends": [P + "opus"]},
    }))
    assert db[P + "libiconv"]["version"] == "1.19.1-1"
    assert db[P + "sdl3"]["depends"] == [P + "libiconv>=1.0", P + "cc-libs"]
    assert mingw.closure(db, ["sdl3"]) == [P + "libc++", P + "libiconv", P + "sdl3"]   # (version cut, provides)
    assert mingw.closure(db, ["opus", P + "sdl3"]) == [P + "libc++", P + "libiconv", P + "opus", P + "sdl3"]
    with pytest.raises(SystemExit):
        mingw.closure(db, ["nothing"])


def test_llvm_mingw_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("ORANGES_MINGW", str(tmp_path))
    assert mingw_dir() == tmp_path
    monkeypatch.delenv("ORANGES_MINGW")
    assert mingw_dir() == Path("/opt/llvm-mingw") or mingw.os.name == "nt"


def test_closure_of_the_msys_tools():
    db = mingw.read_db(make_db({"bash": {"depends": ["libreadline>=8"], "provides": ["sh"]},
                                "libreadline": {"depends": ["ncurses"]}, "ncurses": {}, "make": {"depends": ["sh"]},
                                "msys2-runtime": {}}))
    assert mingw.closure(db, ["msys2-runtime", "make"], "") == ["bash", "libreadline", "make", "msys2-runtime",
                                                                 "ncurses"]


def package(files: dict[str, bytes], links: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, target in links.items():   # (before what they name: the order is the package's)
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize("system", ["nt", mingw.os.name])
def test_unpack_takes_one_tree_and_links(tmp_path, monkeypatch, system):
    monkeypatch.setattr(mingw, "os", SimpleNamespace(name=system))
    outside = tmp_path / "secret"
    outside.write_bytes(b"s")
    links = {"usr/bin/awk.exe": "gawk.exe"}
    if system == "nt":   # (copies: one that leaves the folder is left out)
        links["usr/bin/out"] = "../secret"
    raw = package({"usr/bin/gawk.exe": b"gawk", "usr/share/doc": b"d", ".PKGINFO": b"p"}, links)
    dest = tmp_path / "bin"
    mingw._unpack(raw, "usr/bin/", dest)
    assert (dest / "awk.exe").read_bytes() == b"gawk" and (dest / "gawk.exe").is_file()
    assert sorted(f.name for f in dest.iterdir()) == ["awk.exe", "gawk.exe"]


def test_package_is_checked_against_the_database(tmp_path, monkeypatch):
    monkeypatch.setattr(mingw, "_get", lambda url: b"not it")
    with pytest.raises(SystemExit, match="SHA-256"):
        mingw._package("https://x/", {"filename": "a.pkg.tar.zst", "sha256": "00" * 32}, tmp_path)
    assert not list(tmp_path.iterdir())


def test_windows_build_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CC", "cl")
    monkeypatch.setenv("MSYS2_ARG_CONV_EXCL", "*")
    env = mingw._windows_env(tmp_path / "msys", tmp_path / "llvm")
    assert "CC" not in env and "MSYS2_ARG_CONV_EXCL" not in env and env["MSYSTEM"] == "CLANG64"
    path = env["PATH"].split(mingw.os.pathsep)
    assert path[:3] == [str(tmp_path / "llvm"), str(tmp_path / "nasm"), str(tmp_path / "msys" / "usr" / "bin")]
    assert len(path) == 4


def test_ffmpeg_is_kept_on_windows_until_its_recipe_changes(monkeypatch, tmp_path):
    built, said = [], []

    def build(prefix, say):
        built.append(prefix)
        (tmp_path / "bin").mkdir(exist_ok=True)
        (tmp_path / "bin" / "avcodec-63.dll").write_bytes(b"")
        (tmp_path / ".ffmpeg").write_text(mingw.ffmpeg_key() + "\n")

    monkeypatch.setattr(mingw, "build_ffmpeg", build)
    monkeypatch.setattr(mingw, "os", SimpleNamespace(name="nt"))
    mingw.ffmpeg(tmp_path, said.append)
    assert len(built) == 1
    mingw.ffmpeg(tmp_path, said.append)
    assert len(built) == 1 and "keeping" in said[-1]
    (tmp_path / ".ffmpeg").write_text("another\n")
    mingw.ffmpeg(tmp_path, said.append)
    assert len(built) == 2
    (tmp_path / ".ffmpeg").unlink()   # (copied from a prefix made elsewhere)
    mingw.ffmpeg(tmp_path, said.append)
    assert len(built) == 2
    monkeypatch.setattr(mingw, "os", SimpleNamespace(name="posix"))
    mingw.ffmpeg(tmp_path, said.append)
    assert len(built) == 3
    assert "ffmpeg" in (tmp_path / ".packages").read_text()
