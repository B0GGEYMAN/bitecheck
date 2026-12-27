import contextlib
import json
import signal
import stat
import subprocess
import threading
import time
import tracemalloc
from pathlib import Path

import pytest

from bitecheck import sandbox
from bitecheck.sandbox import read_output, run

pytestmark = pytest.mark.docker


def py(tmp_path, code, seconds=30, **kw):
    for name in ("src", "out"):
        (tmp_path / name).mkdir(exist_ok=True)
    return run("python:3.12-slim", ["python", "-c", code], src=tmp_path / "src",
               out=tmp_path / "out", seconds=seconds, **kw)


class Hung(Exception):    # not TimeoutError: that is an OSError, which read_output catches
    pass


@contextlib.contextmanager
def deadline(seconds):
    """Raise Hung in the block after `seconds`, so that a hang fails the test."""
    def expire(*_):
        raise Hung(f"still running after {seconds} s")

    old = signal.signal(signal.SIGALRM, expire)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True).stdout


def containers(tmp_path):
    """Ids of the containers, running or not, that mount this test's out directory."""
    mounts = "{{range .Mounts}}{{println .Source}}{{end}}"
    return [i for i in docker("ps", "-aq", "--filter", "name=bitecheck-").split()
            if str(tmp_path / "out") in docker("inspect", "-f", mounts, i).splitlines()]


@pytest.fixture(autouse=True)
def remove_leftovers(tmp_path):
    yield
    for i in containers(tmp_path):
        docker("rm", "-f", i)


def test_locked_down(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SECRET", "s3cret")
    r = py(tmp_path, "import os, socket\nprint(os.getuid(), os.environ.get('FAKE_SECRET'))\n"
                     "try:\n    socket.create_connection(('pypi.org', 443), 3); print('NET')\n"
                     "except OSError:\n    print('nonet')\n"
                     "try:\n    open('/src/x', 'w'); print('WROTE')\n"
                     "except OSError:\n    print('readonly')\n")
    assert r.log.split() == ["65534", "None", "nonet", "readonly"]


def test_time_limit_leaves_no_container(tmp_path):
    assert py(tmp_path, "import time; time.sleep(60)", seconds=2).code == 124
    left = subprocess.run(["docker", "ps", "-aq", "--filter", "name=bitecheck-"], capture_output=True, text=True)
    assert left.stdout == ""


def test_memory_limit(tmp_path):
    assert py(tmp_path, "x = b'x' * 10**9", memory="100m").code != 0


def test_memory_limit_is_not_stretched_by_swap(tmp_path):
    r = py(tmp_path, "from pathlib import Path\ng = Path('/sys/fs/cgroup')\nv2 = g / 'memory.swap.max'\n"
                     "print((v2 if v2.exists() else g / 'memory/memory.memsw.limit_in_bytes').read_text())",
           memory="100m")
    assert r.log.strip() in ("0", str(100 * 2**20))    # cgroup 2: no swap; cgroup 1: memory and swap


def test_the_container_stops_itself_at_the_limit(tmp_path):
    # not left to the host's backstop, which dies with bitecheck
    with deadline(30):
        assert py(tmp_path, "import time; time.sleep(60)", seconds=2).code == 124


def test_output_symlink_is_ignored(tmp_path):
    py(tmp_path, "import os; os.symlink('/etc/passwd', '/out/junit.xml')")
    assert read_output(tmp_path / "out", "junit.xml") is None


def test_only_out_and_tmp_are_writable(tmp_path):
    # file permissions would let the user write to /var/tmp and this src; only the mounts stop it
    (tmp_path / "src").mkdir()
    (tmp_path / "src").chmod(0o777)
    r = py(tmp_path, "for p in ('/var/tmp/x', '/src/x', '/out/x', '/tmp/x'):\n"
                     "    try:\n        open(p, 'w').close(); print(p)\n"
                     "    except OSError:\n        pass\n")
    assert r.log.split() == ["/out/x", "/tmp/x"]


def test_no_capabilities_and_no_new_privileges(tmp_path):
    r = py(tmp_path, "for line in open('/proc/self/status'):\n"
                     "    if line.startswith(('CapEff:', 'CapBnd:', 'NoNewPrivs:')):\n"
                     "        print(line.split()[1])\n")
    assert r.log.split() == ["0000000000000000", "0000000000000000", "1"]


def test_process_limit(tmp_path):
    r = py(tmp_path, "import subprocess\nkids = []\ntry:\n    for _ in range(400):\n"
                     "        kids.append(subprocess.Popen(['sleep', '20']))\n"
                     "except OSError:\n    print('stopped', len(kids))\n")
    word, count = r.log.split()
    assert word == "stopped" and int(count) < 256


def test_one_cpu(tmp_path):
    r = py(tmp_path, "from pathlib import Path\ng = Path('/sys/fs/cgroup')\n"
                     "if (g / 'cpu.max').exists():\n    print((g / 'cpu.max').read_text())\n"
                     "else:\n    for f in ('cpu.cfs_quota_us', 'cpu.cfs_period_us'):\n"
                     "        print((g / 'cpu' / f).read_text())\n")
    assert r.log.split() == ["100000", "100000"]


def test_exit_code_env_and_both_streams(tmp_path):
    r = py(tmp_path, "import os, sys\nprint(os.environ['A'], flush=True)\n"
                     "print('err', file=sys.stderr)\nsys.exit(3)", env={"A": "b c"})
    assert (r.code, sorted(r.log.splitlines())) == (3, ["b c", "err"])    # two streams, no fixed order


def test_log_is_the_last_64k(tmp_path):
    r = py(tmp_path, "print('start'); print('x' * 200_000); print('end')")
    assert len(r.log) == 65536 and r.log.endswith("x\nend\n")


def test_only_out_is_opened_up(tmp_path):
    (tmp_path / "src").mkdir(mode=0o750)
    py(tmp_path, "pass")
    assert stat.S_IMODE((tmp_path / "src").stat().st_mode) == 0o750
    assert stat.S_IMODE((tmp_path / "out").stat().st_mode) == 0o777


def test_read_output_takes_only_a_regular_file_within_the_limit(tmp_path):
    r = py(tmp_path, "import os, socket, stat\nos.chdir('/out')\n"
                     "open('real', 'w').write('abc')\nos.mkfifo('fifo'); os.mkdir('dir')\n"
                     "socket.socket(socket.AF_UNIX).bind('sock')\n"
                     "os.symlink('real', 'link'); os.symlink('nowhere', 'dangling')\n"
                     "open('huge', 'wb').truncate(500_000_000)\n"
                     "try:\n    os.mknod('dev', stat.S_IFCHR | 0o666, os.makedev(1, 5))\n"
                     "except PermissionError:\n    print('nodev')\n")
    assert r.log == "nodev\n"
    out = tmp_path / "out"
    with deadline(10):  # opening a FIFO the usual way waits for a writer for ever
        for name in ("fifo", "dir", "sock", "link", "dangling", "huge", "missing", "", ".", ".."):
            assert read_output(out, name) is None, name
    assert read_output(out, "real") == b"abc"
    assert read_output(out, "real", limit=3) == b"abc"
    assert read_output(out, "real", limit=2) is None


def test_a_file_in_tmp_can_run_and_load(tmp_path):    # extensions are built under /tmp
    r = py(tmp_path, "import _ctypes, ctypes, shutil, subprocess\n"
                     "shutil.copy(_ctypes.__file__, '/tmp/ext.so'); ctypes.CDLL('/tmp/ext.so')\n"
                     "shutil.copy('/bin/echo', '/tmp/echo'); subprocess.run(['/tmp/echo', 'ran'])\n")
    assert r.log == "ran\n"


def test_the_daemon_stores_no_copy_of_the_output(tmp_path):
    # with the default log driver, a printing loop fills the daemon's disk
    running = threading.Thread(target=py, args=(tmp_path, "import time; time.sleep(6)"))
    running.start()
    with deadline(30):
        while not (ids := containers(tmp_path)):
            time.sleep(0.2)
    driver = docker("inspect", "-f", "{{.HostConfig.LogConfig.Type}}", ids[0]).strip()
    running.join()
    assert driver == "none"


def test_file_size_is_limited(tmp_path):
    r = py(tmp_path, "try:\n    open('/out/big', 'wb').truncate(2 * 10**9); print('big')\n"
                     "except OSError:\n    print('refused')\n")
    assert r.log == "refused\n"


def test_a_flood_of_output_is_not_held_in_memory(tmp_path):
    tracemalloc.start()
    try:
        r = py(tmp_path, "import sys\nfor _ in range(200):\n    sys.stdout.write('x' * 10**6)\nprint('end')")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert r.log.endswith("xend\n") and peak < 10**7, peak


def test_host_removes_a_container_that_stops_its_own_timer(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "GRACE", 5)
    code = ("import os, signal, time\nprint('hi', flush=True)\n"
            "os.kill(os.getppid(), signal.SIGSTOP)\ntime.sleep(20)")
    with deadline(40):
        r = py(tmp_path, code, seconds=3)
    assert (r.code, r.log) == (124, "hi\n")
    assert containers(tmp_path) == []


def test_ignoring_sigterm_still_ends_with_124(tmp_path):
    code = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)"
    assert py(tmp_path, code, seconds=2).code == 124
    assert py(tmp_path, "import os; os.kill(os.getpid(), 9)").code == 137    # killed early: not a timeout


def test_interrupt_leaves_no_container(tmp_path):
    with pytest.raises(Hung), deadline(5):
        py(tmp_path, "import time; time.sleep(60)", seconds=60)
    assert containers(tmp_path) == []


def test_the_hosts_proxy_settings_stay_out(tmp_path, monkeypatch):
    # the docker client copies these into every container, password and all
    config = tmp_path / "docker-config"
    config.mkdir()
    proxies = dict.fromkeys(("httpProxy", "httpsProxy", "ftpProxy", "allProxy", "noProxy"),
                            "http://user:hunter2@proxy.invalid:3128")
    (config / "config.json").write_text(json.dumps({"proxies": {"default": proxies}}))
    monkeypatch.setenv("DOCKER_CONFIG", str(config))
    r = py(tmp_path, "import os; print(dict(os.environ))")
    assert r.code == 0 and "hunter2" not in r.log, r.log


def test_relative_paths_mount_directories_not_named_volumes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("bc-rel-src", "bc-rel-out"):
        (tmp_path / name).mkdir()
    (tmp_path / "bc-rel-src" / "a").write_text("here")
    r = run("python:3.12-slim", ["python", "-c", "print(open('/src/a').read()); open('/out/b', 'w').write('back')"],
            src=Path("bc-rel-src"), out=Path("bc-rel-out"), seconds=30)
    assert r.log == "here\n"
    assert read_output(tmp_path / "bc-rel-out", "b") == b"back"


def test_a_missing_src_is_an_error_not_an_empty_mount(tmp_path):
    (tmp_path / "out").mkdir()
    with pytest.raises(FileNotFoundError):
        run("python:3.12-slim", ["true"], src=tmp_path / "gone", out=tmp_path / "out", seconds=5)
    assert not (tmp_path / "gone").exists()


def test_read_output_takes_a_plain_name_only(tmp_path):
    py(tmp_path, "import os; os.mkdir('/out/dir'); open('/out/dir/f', 'w').write('x')\n"
                 "os.symlink('/etc', '/out/linkdir')")
    (tmp_path / "secret").write_text("host file")
    for name in ("../secret", str(tmp_path / "secret"), "dir/f", "linkdir/hostname"):
        assert read_output(tmp_path / "out", name) is None, name


def test_filling_the_disk_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_BYTES", 100_000_000)
    code = "import time\nwith open('/out/big', 'wb') as f:\n    f.write(bytes(400_000_000))\ntime.sleep(40)"
    result = py(tmp_path, code, seconds=60)
    assert result.code == 137 and "too much to disk" in result.log
    assert not containers(tmp_path)


def test_directories_the_test_leaves_in_out_are_removed(tmp_path):
    code = ("import os\nos.mkdir('/out/shut')\nopen('/out/shut/f', 'w').close()\nos.chmod('/out/shut', 0)\n"
            "os.chdir('/out')\nfor _ in range(3000):\n    os.mkdir('d')\n    os.chdir('d')\n"
            "open('/out/kept', 'w').write('x')")
    assert py(tmp_path, code).code == 0
    assert [path.name for path in (tmp_path / "out").iterdir()] == ["kept"]


def test_a_colon_in_a_path_is_refused(tmp_path):
    for name in ("a:b", "src", "out"):
        (tmp_path / name).mkdir()
    for src, out in (("a:b", "out"), ("src", "src")):
        with pytest.raises(ValueError):
            run("python:3.12-slim", ["true"], src=tmp_path / src, out=tmp_path / out, seconds=30)
