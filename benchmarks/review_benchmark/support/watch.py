"""The outermost process of a foreign program: stop it when it takes too much memory.

Usage: watch.py <bytes> <command> [argument ...]

It runs outside the sandbox, so the program cannot reach it, and measures used memory, not the
address space: the .NET runtime reserves hundreds of gigabytes that it never touches. The sum has
two parts. The first is the private memory of the command and all its descendants. The second is the
growth of the shared memory of the host since the start: files of a tmpfs, memfd and System V
segments need no process that maps them. Another process of the host can add to the second part; the
result is then an error of the repro, never a wrong verdict. It uses only stdlib and imports nothing
of the project.
"""

import os
import signal
import subprocess
import sys

INTERVAL_SECONDS = 0.05
_PRIVATE = ("RssAnon:", "VmSwap:")


def _kilobytes(path: str, names: tuple[str, ...]) -> int:
    with open(path, encoding="utf-8", errors="replace") as lines:
        return sum(int(line.split()[1]) for line in lines if line.startswith(names))


def shared_bytes() -> int:
    """The shared memory of the whole host."""
    return _kilobytes("/proc/meminfo", ("Shmem:",)) * 1024


def descendants(root: int) -> list[int]:
    """The process and everything below it; a process that ends meanwhile is left out."""
    children: dict[int, list[int]] = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat", "rb") as handle:
                    # The command name before the last bracket can hold spaces and brackets.
                    parent = int(handle.read().rpartition(b")")[2].split()[1])
            except (OSError, IndexError):
                continue
            children.setdefault(parent, []).append(int(name))
    found = [root]
    for pid in found:
        found += children.get(pid, [])
    return found


def private_bytes(pids: list[int]) -> int:
    """The anonymous memory of the processes, in RAM and in swap."""
    total = 0
    for pid in pids:
        try:
            total += _kilobytes(f"/proc/{pid}/status", _PRIVATE)
        except OSError:
            continue
    return total * 1024


def main(argv: list[str]) -> int:
    """The exit code of the command, or 128 + the number of the signal that ended it."""
    limit = int(argv[0])
    shared = shared_bytes()
    # The status descriptor of bubblewrap must reach the command.
    process = subprocess.Popen(argv[1:], close_fds=False)
    try:
        while True:
            try:
                code = process.wait(INTERVAL_SECONDS)
                return code if code >= 0 else 128 - code
            except subprocess.TimeoutExpired:
                pids = descendants(process.pid)
            if private_bytes(pids) + max(0, shared_bytes() - shared) > limit:
                print(f"watch: the program took more than {limit} bytes of memory", flush=True)
                return 128 + signal.SIGKILL
    finally:
        # Also after an error of this script: the command never runs without the limit.
        if process.poll() is None:
            for pid in descendants(process.pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    continue
            process.wait()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
