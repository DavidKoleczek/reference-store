"""Starting a run's command so that it can be ended together with every process it started.

On Windows the command goes in a job object before it runs anything, and on other systems in a process group of its
own. Ending the run ends the job or the group. A process that asks to leave, as the library's own background syncs
do, is let go, since it outlives the run on purpose.
"""

import contextlib
import os
from pathlib import Path
import signal
import subprocess
import sys
from typing import IO, Any

# How long to wait for an ended command to be gone, before carrying on without it.
GONE_SECONDS = 10

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    CREATE_SUSPENDED = 0x00000004
    PROCESS_TERMINATE = 0x0001
    PROCESS_SET_QUOTA = 0x0100
    PROCESS_SUSPEND_RESUME = 0x0800
    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

    class _BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _IoCounters(ctypes.Structure):
        _fields_ = tuple(
            (name, ctypes.c_uint64) for name in ("Reads", "Writes", "Others", "ReadBytes", "WriteBytes", "OtherBytes")
        )

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL
    # Resuming a whole process is what Windows' own tools do, since Popen keeps no handle to its first thread.
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
    _ntdll.NtResumeProcess.restype = ctypes.c_long


class Started:
    """A command that was started, and what ends it with everything it started."""

    def __init__(self, process: subprocess.Popen[bytes], job: Any) -> None:
        self._process = process
        self._job = job

    def wait(self, seconds: float) -> int | None:
        """Returns the command's exit code once it has ended, or None when it is still going after `seconds`."""
        try:
            return self._process.wait(seconds)
        except subprocess.TimeoutExpired:
            return None

    def end(self) -> None:
        """Ends the command, if it is still going, and every process it started that is."""
        if sys.platform == "win32":
            if self._job is not None:
                _kernel32.TerminateJobObject(self._job, 1)
                _kernel32.CloseHandle(self._job)
                self._job = None
            elif self._process.poll() is None:
                self._process.kill()
        else:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self._process.pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            self._process.wait(GONE_SECONDS)


def start(
    command: list[str], folder: Path, environment: dict[str, str], given: IO[bytes], printed: IO[bytes]
) -> Started:
    """Starts a command in `folder` with `given` as its stdin, and what it prints, stdout and stderr, to `printed`.

    Raises:
        OSError: It couldn't be started.
    """
    if sys.platform != "win32":
        process = subprocess.Popen(
            command,
            cwd=folder,
            env=environment,
            stdin=given,
            stdout=printed,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        return Started(process, None)
    job = _new_job()
    # Suspended until it is in the job, so nothing it starts on its first steps is outside it.
    process = subprocess.Popen(
        command,
        cwd=folder,
        env=environment,
        stdin=given,
        stdout=printed,
        stderr=subprocess.STDOUT,
        creationflags=CREATE_SUSPENDED,
    )
    handle = _kernel32.OpenProcess(PROCESS_TERMINATE | PROCESS_SET_QUOTA | PROCESS_SUSPEND_RESUME, False, process.pid)
    try:
        if job is not None and not (handle and _kernel32.AssignProcessToJobObject(job, handle)):
            # Ending the command alone is what is left without a job.
            _kernel32.CloseHandle(job)
            job = None
        if not handle or _ntdll.NtResumeProcess(handle) != 0:
            process.kill()
            process.wait()
            raise OSError(f"{command[0]} was started, but couldn't be let run.")
    finally:
        if handle:
            _kernel32.CloseHandle(handle)
    return Started(process, job)


def _new_job() -> Any:
    """Returns a new job object that ends what is in it once it is closed, or None when one can't be made."""
    if sys.platform != "win32":
        return None
    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK
    if not _kernel32.SetInformationJobObject(
        job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
    ):
        _kernel32.CloseHandle(job)
        return None
    return job
