"""One locked-down docker run."""
import os
import secrets
import stat
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

GRACE = 60  # seconds past the limit before the host removes the container itself
LOG_LIMIT = 64 * 1024
POLL = 0.2
# shortcut: what a run takes from out's filesystem, whoever else writes there; a quota when runs share a host
MAX_BYTES = 4 * 1024**3
MAX_FILES = 200_000
SWEEP = """find /out -mindepth 1 -maxdepth 1 -type d -exec sh -c 'chmod -R u+rwx "$@"; rm -rf -- "$@"' _ {} +"""
# The docker client copies the proxies in its config, passwords included, into every container.
PROXY_VARS = [spelling for name in ("http_proxy", "https_proxy", "ftp_proxy", "all_proxy", "no_proxy")
              for spelling in (name, name.upper())]


@dataclass(frozen=True)
class Result:
    code: int
    log: str  # the last 64 KiB of stdout and stderr


def run(image: str, argv: list[str], *, src: Path, out: Path, seconds: int,
        memory: str = "2g", env: dict[str, str] | None = None) -> Result:
    """Run `argv` with no network and no privileges; `out` is all it can write to on the host.

    The code is 124 when the time limit ended the run, 137 when it wrote too much. `out` is scratch:
    directories in it are removed afterwards, since the caller may be unable to delete them.
    """
    read, written = src.resolve(), out.resolve()
    if seconds < 1 or ":" in f"{read}{written}" or read.is_relative_to(written) or written.is_relative_to(read):
        raise ValueError("seconds must be at least 1; src and out must be apart and have no ':' in their paths")
    name = f"bitecheck-{secrets.token_hex(8)}"
    env = dict.fromkeys(PROXY_VARS, "") | (env or {})
    out.chmod(0o777)  # the container user writes here; src is left as it is
    command = [
        *_locked(name, memory),
        "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=1g",  # extensions built here must load
        "--ulimit", "fsize=1000000000",  # per file
        # Resolved, because -v takes a bare name for a volume and creates a missing directory.
        "-v", f"{src.resolve(strict=True)}:/src:ro", "-v", f"{out.resolve()}:/out",
        *(part for key, value in env.items() for part in ("-e", f"{key}={value}")),
        image, "timeout", "-k", "10", str(seconds), *argv,
    ]
    tail = bytearray()
    free, stopped, code = _free(out), False, None
    start = time.monotonic()
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as client:
        reader = threading.Thread(target=_keep_tail, args=(client.stdout, tail), daemon=True)
        reader.start()
        try:
            while code is None and not stopped and time.monotonic() - start < seconds + GRACE:
                try:
                    code = client.wait(POLL)
                except subprocess.TimeoutExpired:
                    now = _free(out)
                    stopped = free[0] - now[0] > MAX_BYTES or free[1] - now[1] > MAX_FILES
        finally:
            # Always: a client that was killed or interrupted leaves its container running.
            client.kill()
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
            reader.join(10)
            _sweep(image, out)
    if stopped:
        return Result(137, tail.decode(errors="replace") + "\nbitecheck: stopped, it wrote too much to disk")
    # 137 after the limit: the test ignored SIGTERM, so `timeout` sent SIGKILL.
    if code is None or (code == 137 and time.monotonic() - start >= seconds):
        code = 124
    return Result(code, tail.decode(errors="replace"))


def _locked(name: str, memory: str) -> list[str]:
    return [
        "docker", "run", "--rm", "--init", "--name", name,
        "--network", "none", "--user", "65534:65534", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--pids-limit", "256", "--memory", memory, "--memory-swap", memory, "--cpus", "1",
        "--log-driver", "none",  # or the daemon writes all the output to the host's disk
    ]


def _free(path: Path) -> tuple[int, int]:
    """Bytes and inodes still free; files deleted but held open count as used."""
    disk = os.statvfs(path)
    return disk.f_bavail * disk.f_frsize, disk.f_favail


def _sweep(image: str, out: Path) -> None:
    """Remove the directories a run left in `out`, as the user that owns them."""
    with os.scandir(out) as entries:
        if not any(entry.is_dir(follow_symlinks=False) for entry in entries):
            return
    name = f"bitecheck-{secrets.token_hex(8)}"
    try:
        subprocess.run([*_locked(name, "512m"), "-v", f"{out.resolve()}:/out", image,
                        "timeout", "300", "sh", "-c", SWEEP], capture_output=True, timeout=360)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)


def _keep_tail(stream, tail: bytearray) -> None:
    """Drain `stream` to its end, holding only the last LOG_LIMIT bytes."""
    while chunk := stream.read1(LOG_LIMIT):
        tail += chunk
        del tail[:-LOG_LIMIT]


def read_output(out: Path, name: str, limit: int = 20_000_000) -> bytes | None:
    """The bytes of `out/name` if it is a regular file of at most `limit` bytes, else None.

    The test controls everything in `out`, so no link is followed and nothing is waited on.
    """
    if name != os.path.basename(name):  # a directory on the way could be a link to the host
        return None
    try:
        fd = os.open(out / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # NONBLOCK: FIFOs
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with open(fd, "rb", closefd=False) as file:
            data = file.read(limit + 1)
    finally:
        os.close(fd)
    return data if len(data) <= limit else None
