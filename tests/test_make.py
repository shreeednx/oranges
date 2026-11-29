import json
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fakes import make_nso, make_nup

from oranges import build, make
from oranges.__main__ import main


@pytest.fixture
def nup(tmp_path):
    path = tmp_path / "game.nup"
    path.write_bytes(make_nup({"exefs/main": make_nso(), "exefs/sdk": make_nso(), "romfs/a.bin": b"abc",
                               "romfs/d/b.bin": b"defg"}))
    return path


@pytest.fixture
def pipeline(monkeypatch):
    """make.run_lift and build.build replaced: they record their calls and write what the real ones would"""
    calls = []

    def fake_lift(exefs, work, say):
        calls.append("lift")
        (work / "gen").mkdir(parents=True, exist_ok=True)
        (work / "gen" / "code_000.c").write_text("int x;\n")
        say("image: fake")
        say("discover: fake")
        say("emit: fake")

    def fake_build(work, jobs=None, say=print, target_name=None, progress=None):
        calls.append("build")
        progress(0, 2, "", 0, 10)
        progress(2, 2, "code_000.c", 10, 10)
        say("link: fake")
        exe = build.out_dir(work) / build.exe_name()
        (exe.parent / "obj").mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"exe")
        return exe

    monkeypatch.setattr(make, "run_lift", fake_lift)
    monkeypatch.setattr(build, "build", fake_build)
    return calls


def events(out: str) -> list[dict]:
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def test_make_builds_and_resumes(nup, tmp_path, pipeline, capsys, monkeypatch):
    monkeypatch.setattr(make, "_watch_stdin", lambda rep: None)
    folder = tmp_path / "port"
    assert main(["make", str(nup), "--dir", str(folder), "--progress", "json"]) == 0
    ev = events(capsys.readouterr().out)
    assert ev[0]["event"] == "stages" and [s["id"] for s in ev[0]["stages"]] == [s for s, _ in make.STAGES]
    assert [e["id"] for e in ev if e["event"] == "stage"] == ["check", "extract", "lift", "compile", "link"]
    assert ev[-1]["event"] == "done"
    assert (folder / "romfs" / "d" / "b.bin").read_bytes() == b"defg"
    assert (folder / "exefs" / "main").is_file()
    info = json.loads((folder / "oranges.json").read_text())
    assert info["exe"] == ev[-1]["exe"] and info["nup"] == str(nup.resolve())
    assert any(e["event"] == "progress" and e["id"] == "compile" and e["count"] == 2 for e in ev)
    assert "oranges make" in (folder / "make.log").read_text()
    assert pipeline == ["lift", "build"]
    # again: the lift's stamp matches, so only the build runs (it compiles only what it lacks)
    assert main(["make", str(nup), "--dir", str(folder), "--clean"]) == 0
    assert pipeline == ["lift", "build", "build"]
    assert "up to date" in capsys.readouterr().err
    assert not (folder / "gen").exists() and not (build.out_dir(folder) / "obj").exists()
    # cleaned: the next run lifts again
    assert main(["make", str(nup), "--dir", str(folder)]) == 0
    assert pipeline[-2:] == ["lift", "build"]


def test_make_refuses_another_build(tmp_path, pipeline, capsys, monkeypatch):
    monkeypatch.setattr(make, "_watch_stdin", lambda rep: None)
    other = tmp_path / "other.nup"
    other.write_bytes(make_nup({"exefs/main": make_nso()}, build_id="00" * 16))
    assert main(["make", str(other), "--dir", str(tmp_path / "p"), "--progress", "json"]) == 3
    ev = events(capsys.readouterr().out)
    assert ev[-1]["event"] == "error" and ev[-1]["kind"] == "game" and "not the one oranges supports" in \
        ev[-1]["message"]
    assert pipeline == []


def test_make_checks_the_room(nup, tmp_path, pipeline, capsys, monkeypatch):
    monkeypatch.setattr(make, "_watch_stdin", lambda rep: None)
    monkeypatch.setattr(make, "free_bytes", lambda folder: 1000)
    assert main(["make", str(nup), "--dir", str(tmp_path / "p"), "--progress", "json"]) == 4
    ev = events(capsys.readouterr().out)
    assert ev[-1]["kind"] == "space" and "Not enough free space" in ev[-1]["message"]
    assert pipeline == []


def test_make_reports_a_killed_compile_as_memory(nup, tmp_path, pipeline, capsys, monkeypatch):
    monkeypatch.setattr(make, "_watch_stdin", lambda rep: None)

    def oom(*a, **kw):
        raise build.CompileError("code_001.c failed (exit -9):\n", killed=True)

    monkeypatch.setattr(build, "build", oom)
    assert main(["make", str(nup), "--dir", str(tmp_path / "p"), "--progress", "json"]) == 5
    assert events(capsys.readouterr().out)[-1]["kind"] == "memory"


def test_needed_bytes_counts_what_is_missing(tmp_path):
    (tmp_path / "romfs").mkdir()
    (tmp_path / "romfs" / "a").write_bytes(b"12")
    files = [("a", 2), ("b", 5)]
    assert make.needed_bytes(tmp_path, files, True, True) == 5 + (256 << 20)
    assert make.needed_bytes(tmp_path, files, False, False) == 5 + make.GEN_BYTES + make.OBJ_BYTES + (256 << 20)


def test_cancel_kills_running_compiles():
    import sys
    build._cancelled.clear()
    t = threading.Timer(0.3, build.cancel)
    t.start()
    with pytest.raises(build.Cancelled):
        build._run([sys.executable, "-c", "import time; time.sleep(30)"])
    assert not build._running
    build._cancelled.clear()


def test_run_hands_over_lines_as_they_come():
    import sys
    build._cancelled.clear()
    lines = []
    r = build._run([sys.executable, "-c", "import sys; print('a'); print('b', file=sys.stderr); sys.exit(3)"],
                   line=lines.append)
    assert r.returncode == 3 and sorted(lines) == ["a", "b"]


@pytest.fixture
def fake_compiles(monkeypatch, tmp_path):
    """four sources to compile, and a compiler (build._run) whose results a test chooses: run(result) of each command
    and how many run at once; the link always works"""
    gen = tmp_path / "gen"
    gen.mkdir()
    srcs = [gen / ("code_%03d.c" % i) for i in range(4)]
    for s in srcs:
        s.write_text("int x;\n")
    build._cancelled.clear()
    monkeypatch.setenv("ORANGES_TARGET", "linux")
    monkeypatch.delenv("ORANGES_PREFIX", raising=False)
    monkeypatch.setattr(build, "sources", lambda gen: [(s, []) for s in srcs])
    monkeypatch.setattr(build, "host_libraries", lambda: ([], []))
    monkeypatch.setattr(build, "cc", lambda: "cc")
    monkeypatch.setattr(build, "cxx", lambda: "cxx")

    def install(result):
        lock, running = threading.Lock(), [0]

        def run(cmd, **kw):
            out = Path(cmd[cmd.index("-o") + 1])
            if "-c" not in cmd:
                out.write_bytes(b"exe")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            with lock:
                running[0] += 1
            time.sleep(0.05)
            with lock:
                code, err = result(running[0])
                running[0] -= 1
            if not code:
                out.write_bytes(b"o")
            return subprocess.CompletedProcess(cmd, code, "", err)

        monkeypatch.setattr(build, "_run", run)
        return tmp_path

    return install


def test_compiles_out_of_memory_are_tried_again_fewer_at_a_time(fake_compiles):
    said = []
    work = fake_compiles(lambda running: (1, "LLVM ERROR: out of memory\n") if running > 1 else (0, ""))
    assert build.build(work, 4, say=said.append).is_file()
    assert len(list((work / "build" / "obj").glob("*.key"))) == 4
    assert [int(s.split(": ")[1].split()[0]) for s in said if "at a time from here" in s] == [2, 1]


@pytest.mark.parametrize("code, err, killed", [(1, "LLVM ERROR: out of memory\nAllocation failed\n", True),
                                               (-9, "", True), (0xC0000017, "", True),
                                               (0xC0000409, "Assertion failed\n", False),
                                               (1, "code_000.c:1:1: error: expected ';'\n", False)])
def test_a_compile_that_fails_alone_ends_the_build(fake_compiles, code, err, killed):
    tries = []
    work = fake_compiles(lambda running: tries.append(running) or (code, err))
    with pytest.raises(build.CompileError) as e:
        build.build(work, 4, say=lambda s: None)
    assert e.value.killed == killed and err.strip() in str(e.value)
    if "error: expected" in err:   # (an ordinary error is not tried again)
        assert len(tries) <= 4


def test_the_link_names_the_objects_in_a_response_file(fake_compiles, monkeypatch):
    work = fake_compiles(lambda running: (0, ""))
    run, links = build._run, []
    monkeypatch.setattr(build, "_run", lambda cmd, **kw: ("-c" in cmd or links.append(cmd)) and None or run(cmd, **kw))
    build.build(work, 2, say=lambda s: None)
    rsp = next(a for a in links[0] if a.startswith("@"))[1:]
    assert len(Path(rsp).read_text().splitlines()) == 4 and not any(a.endswith(".o") for a in links[0])


def test_make_exits_cleanly_with_stdin_open(tmp_path):
    import sys
    (tmp_path / "x.nup").write_bytes(b"no package")
    p = subprocess.Popen([sys.executable, "-m", "oranges", "make", str(tmp_path / "x.nup"), "--dir", str(tmp_path),
                          "--progress", "json"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, cwd=make.ROOT)
    out = p.stdout.read().decode()   # (stdin stays open: the GUI's end of a run that was not cancelled)
    assert p.wait(60) == 3 and "Fatal" not in out, out
    p.stdin.close()
    p.stdout.close()


def test_long_compiler_messages_keep_their_start_and_end():
    text = build._excerpt("LLVM ERROR: out of memory\n" + "x" * 9000 + "end")
    assert text.startswith("LLVM ERROR") and text.endswith("end") and len(text) < 4100


def test_default_jobs_fit_in_the_memory_left(monkeypatch):
    monkeypatch.setattr(build.toolchain, "default_jobs", lambda gb: 9)
    for free, jobs in ((None, 9), (40 << 30, 9), (8 << 30, 4), (1 << 30, 1)):
        monkeypatch.setattr(build, "free_commit", lambda free=free: free)
        assert build.default_jobs() == jobs
