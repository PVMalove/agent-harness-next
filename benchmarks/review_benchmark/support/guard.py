"""The first process of a repro run: apply resource limits and a seccomp filter, then watch.

Usage: guard.py <cpu seconds> <command> [argument ...]

A socket of the AF_INET or AF_INET6 family, opened by the command or any of its descendants, stops
in the kernel and wakes this process. It then ends with 128 + SIGSYS, so a network attempt has its
own outcome: the program can hide neither an exception nor the exit code of a child. The kernel also
counts a call that a signal ended before this process looked, so stopping this process hides nothing.
A process that outlives the command ends with the sandbox. The filter is the second barrier: the
sandbox also runs the command in an empty network namespace. The script fails closed (code 3) when
the filter cannot be installed. It uses only stdlib and imports nothing of the project.
"""

import ctypes
import errno
import platform
import resource
import signal
import subprocess
import sys

FILE_LIMIT_BYTES = 64 * 1024 * 1024
EXIT_GUARD_FAILED = 3

PR_SET_DUMPABLE = 4
PR_SET_NO_NEW_PRIVS = 38
SECCOMP_SET_MODE_FILTER = 1
SECCOMP_FILTER_FLAG_NEW_LISTENER = 1 << 3
# _IOWR('!', 0, struct seccomp_notif); the structure takes 80 bytes.
SECCOMP_IOCTL_NOTIF_RECV = 0xC0502100
NOTIFICATION_BYTES = 80
INTERVAL_SECONDS = 0.02
# struct seccomp_data: nr at 0, arch at 4, the low half of the first argument at 16.
OFFSET_NR, OFFSET_ARCH, OFFSET_ARG0 = 0, 4, 16
LOAD, JUMP_EQUAL, JUMP_GREATER_EQUAL, RETURN = 0x20, 0x15, 0x35, 0x06
ALLOW, NOTIFY = 0x7FFF0000, 0x7FC00000
ERRNO_ENOSYS = 0x00050000 | 38
AF_INET, AF_INET6 = 2, 10
IO_URING_SETUP = 425
X32_SYSCALL_BIT = 0x40000000
# machine: (audit architecture, number of the socket syscall, number of the seccomp syscall)
ARCHITECTURES = {"x86_64": (0xC000003E, 41, 317), "aarch64": (0xC00000B7, 198, 277)}


class Instruction(ctypes.Structure):
    """struct sock_filter"""

    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint32),
    ]


class Program(ctypes.Structure):
    """struct sock_fprog"""

    _fields_ = [("length", ctypes.c_ushort), ("filter", ctypes.POINTER(Instruction))]


def network_filter(machine: str) -> list[tuple[int, int, int, int]]:
    """The BPF program as (code, jump if true, jump if false, k)."""
    arch, socket_call, _ = ARCHITECTURES[machine]
    return [
        (LOAD, 0, 0, OFFSET_ARCH),
        (JUMP_EQUAL, 0, 9, arch),  # a foreign ABI has other syscall numbers: notify
        (LOAD, 0, 0, OFFSET_NR),
        (JUMP_GREATER_EQUAL, 7, 0, X32_SYSCALL_BIT),
        (JUMP_EQUAL, 5, 0, IO_URING_SETUP),  # io_uring opens sockets past the filter
        (JUMP_EQUAL, 0, 3, socket_call),
        (LOAD, 0, 0, OFFSET_ARG0),
        (JUMP_EQUAL, 3, 0, AF_INET),
        (JUMP_EQUAL, 2, 0, AF_INET6),
        (RETURN, 0, 0, ALLOW),
        (RETURN, 0, 0, ERRNO_ENOSYS),
        (RETURN, 0, 0, NOTIFY),
    ]


def install_filter() -> int:
    """Install the filter for this process and its descendants; return its listener descriptor.

    The listener counts the calls that the filter reports.
    """
    machine = platform.machine()
    rows = network_filter(machine)
    instructions = (Instruction * len(rows))(*[Instruction(*row) for row in rows])
    program = Program(len(rows), instructions)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS")
    listener = libc.syscall(
        ctypes.c_long(ARCHITECTURES[machine][2]),
        ctypes.c_long(SECCOMP_SET_MODE_FILTER),
        ctypes.c_long(SECCOMP_FILTER_FLAG_NEW_LISTENER),
        ctypes.byref(program),
    )
    if listener < 0:
        raise OSError(ctypes.get_errno(), "SECCOMP_SET_MODE_FILTER")
    # The command runs as the same user: it must not trace this process or take the listener.
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "PR_SET_DUMPABLE")
    return int(listener)


def attempted(listener: int) -> bool:
    """Wait for a reported call until the next tick of the timer; True when there was one."""
    libc = ctypes.CDLL(None, use_errno=True)
    notification = ctypes.create_string_buffer(NOTIFICATION_BYTES)
    request = ctypes.c_ulong(SECCOMP_IOCTL_NOTIF_RECV)
    if libc.ioctl(listener, request, notification) == 0:
        return True
    code = ctypes.get_errno()
    if code == errno.EINTR:
        return False
    if code == errno.ENOENT:  # counted, but a signal ended the call or its process meanwhile
        return True
    raise OSError(code, "SECCOMP_IOCTL_NOTIF_RECV")


def watch(command: list[str], listener: int) -> int:
    """Run the command; 128 + SIGSYS after a network attempt, otherwise how the command ended."""
    # The handler does nothing: the signal only interrupts the wait for a reported call.
    signal.signal(signal.SIGALRM, lambda *_: None)
    process = subprocess.Popen(command)
    signal.setitimer(signal.ITIMER_REAL, INTERVAL_SECONDS, INTERVAL_SECONDS)
    try:
        while True:
            # Asked before the listener: every attempt of the command is counted when it has ended.
            code = process.poll()
            if attempted(listener):
                process.kill()
                print("guard: the program tried to use the network", file=sys.stderr)
                return 128 + signal.SIGSYS
            if code is not None:
                return code if code >= 0 else 128 - code
    finally:
        # Python drops the handler when it exits: a later tick would kill this process.
        signal.setitimer(signal.ITIMER_REAL, 0)


def main(argv: list[str]) -> int:
    """Set the limits, install the filter and watch the command."""
    try:
        cpu = int(argv[0])
        # The soft limit sends SIGXCPU, the hard one kills a process that ignores it.
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
        resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_LIMIT_BYTES, FILE_LIMIT_BYTES))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        return watch(argv[1:], install_filter())
    except (OSError, KeyError, ValueError, IndexError) as exc:
        print(f"guard: {exc!r}", file=sys.stderr)
    return EXIT_GUARD_FAILED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
