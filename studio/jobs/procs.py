"""Starting a program so that it, and everything it starts, can be ended together.
SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_jobs.md section 5, ARCHITECTURE.md "Cancel" and "Crash". Used twice: the runner starts the job host
with it, and the host starts the engine with it.

    tree = procs.Tree([python, "-u", script], env=env, cwd=folder)
    tree.stdout, tree.stderr, tree.stdin       # pipes (bytes)
    tree.kill()                                 # the program and every process under it
    tree.close()                                # let go of it (also ends whatever is still running)

Windows: the program starts inside a Job Object set to "kill on close". Every process it starts joins the same
Job Object. kill() ends the Job Object; and when the process that holds the Job Object dies, Windows closes it
and ends them all, which is how a job stops when the app itself is killed. The program is started suspended,
put in the Job Object, then let run, so nothing it starts can slip out. If the Job Object cannot be made,
`taskkill /T /F` is the fallback (the trial's kill test).

Mac and Linux: the program starts as the head of its own process group. kill() sends SIGTERM to the group,
then SIGKILL. A process group does not die with the process that made it, so the host also watches for its
parent going away (host.py) and writes the engine's process id where the runner can find it.

Plain Python, no Qt.
"""
import atexit
from contextlib import contextmanager
import os
import signal
import subprocess
import sys
import threading
import time

WINDOWS = sys.platform == "win32"

if WINDOWS:
    import ctypes
    from ctypes import wintypes as w

    _k = ctypes.WinDLL("kernel32", use_last_error=True)

    class _BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]

    class _IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]

    class _EXTENDED(ctypes.Structure):
        _fields_ = [("Basic", _BASIC), ("Io", _IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class _ACCOUNTING(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                    ("ThisPeriodTotalUserTime", ctypes.c_longlong), ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                    ("TotalPageFaultCount", w.DWORD), ("TotalProcesses", w.DWORD), ("ActiveProcesses", w.DWORD),
                    ("TotalTerminatedProcesses", w.DWORD)]

    class _THREADENTRY(ctypes.Structure):
        _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ThreadID", w.DWORD),
                    ("th32OwnerProcessID", w.DWORD), ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long),
                    ("dwFlags", w.DWORD)]

    class _PROCESSENTRY(ctypes.Structure):
        _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD),
                    ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", w.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    _k.CreateJobObjectW.restype = w.HANDLE; _k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    _k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    _k.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
    _k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    _k.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    _k.CloseHandle.argtypes = [w.HANDLE]
    _k.OpenProcess.restype = w.HANDLE; _k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    _k.WaitForSingleObject.restype = w.DWORD; _k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    _k.CreateToolhelp32Snapshot.restype = w.HANDLE; _k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    _k.Thread32First.argtypes = [w.HANDLE, ctypes.POINTER(_THREADENTRY)]
    _k.Thread32Next.argtypes = [w.HANDLE, ctypes.POINTER(_THREADENTRY)]
    _k.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(_PROCESSENTRY)]
    _k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(_PROCESSENTRY)]
    _k.OpenThread.restype = w.HANDLE; _k.OpenThread.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    _k.ResumeThread.restype = w.DWORD; _k.ResumeThread.argtypes = [w.HANDLE]

    _KILL_ON_CLOSE = 0x2000
    _CREATE_SUSPENDED = 0x00000004
    _INVALID = w.HANDLE(-1).value

    def _new_job():
        h = _k.CreateJobObjectW(None, None)
        if not h: return None
        info = _EXTENDED()
        info.Basic.LimitFlags = _KILL_ON_CLOSE
        if not _k.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):      # 9: extended limits
            _k.CloseHandle(h); return None
        return h

    def _resume(pid, handle):
        """Let a process that was started suspended run. Its threads are found and resumed one by one."""
        resumed = 0
        snap = _k.CreateToolhelp32Snapshot(0x4, 0)                                             # 4: threads
        if snap and snap != _INVALID:
            te = _THREADENTRY(); te.dwSize = ctypes.sizeof(te)
            more = _k.Thread32First(snap, ctypes.byref(te))
            while more:
                if te.th32OwnerProcessID == pid:
                    th = _k.OpenThread(0x0002, False, te.th32ThreadID)                         # THREAD_SUSPEND_RESUME
                    if th:
                        if _k.ResumeThread(th) != 0xFFFFFFFF: resumed += 1
                        _k.CloseHandle(th)
                more = _k.Thread32Next(snap, ctypes.byref(te))
            _k.CloseHandle(snap)
        if not resumed:
            try:
                nt = ctypes.WinDLL("ntdll")
                nt.NtResumeProcess.argtypes = [w.HANDLE]
                resumed = 1 if nt.NtResumeProcess(handle) == 0 else 0
            except (OSError, AttributeError):
                resumed = 0
        return resumed

    def _process_table():
        """{pid: parent pid} of every process running now."""
        table = {}
        snap = _k.CreateToolhelp32Snapshot(0x2, 0)                                             # 2: processes
        if not snap or snap == _INVALID: return table
        pe = _PROCESSENTRY(); pe.dwSize = ctypes.sizeof(pe)
        more = _k.Process32FirstW(snap, ctypes.byref(pe))
        while more:
            table[pe.th32ProcessID] = pe.th32ParentProcessID
            more = _k.Process32NextW(snap, ctypes.byref(pe))
        _k.CloseHandle(snap)
        return table

def alive(pid):
    """Is a process with this id running now?"""
    if not pid or pid < 0: return False
    if WINDOWS:
        h = _k.OpenProcess(0x00100000 | 0x1000, False, int(pid))            # SYNCHRONIZE, QUERY_LIMITED_INFORMATION
        if not h: return ctypes.get_last_error() == 5                        # 5: it is there but not ours to open
        try: return _k.WaitForSingleObject(h, 0) == 0x102                    # WAIT_TIMEOUT: still running
        finally: _k.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                                                     # a dead child nobody waited for is not alive
        done, _ = os.waitpid(int(pid), os.WNOHANG)
        return done == 0
    except (ChildProcessError, OSError):
        return True


def read_input(fd, size=4096, every=0.02):
    """What has arrived on this input, as soon as there is something. b"" when it has closed.

    On Windows a thread that waits inside a read of a pipe holds that pipe. A library that looks at the program's input
    while it is loaded then waits for the same pipe, for good: numpy's and scipy's OpenBLAS do. So a pipe is only read
    when something is in it."""
    try:
        if WINDOWS:
            import _winapi
            import msvcrt
            handle = msvcrt.get_osfhandle(fd)
            if _winapi.GetFileType(handle) == _winapi.FILE_TYPE_PIPE:
                while not _winapi.PeekNamedPipe(handle, 0)[0]: time.sleep(every)
        return os.read(fd, size)
    except OSError:
        return b""


def descendants(pid):
    """The ids of every process under `pid` that is running now (children, their children, and so on)."""
    if WINDOWS:
        table = _process_table()
    else:
        table = {}
        try:
            out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout
            for row in out.splitlines():
                a, b = row.split()[:2]; table[int(a)] = int(b)
        except (OSError, ValueError):
            pass
    found, frontier = [], [int(pid)]
    while frontier:
        parent = frontier.pop()
        for child, its_parent in table.items():
            if its_parent == parent and child not in found and child != pid:
                found.append(child); frontier.append(child)
    return found


_starts = threading.Condition()
_starting, _leaving = 0, False


@contextmanager
def _start():
    """Around a program's start. Windows can take seconds over it, and a program whose starter ends in the meantime stays
    for good: it never ran, so it ends by nothing. So this program does not end before the start is done."""
    global _starting
    with _starts:
        if _leaving: raise OSError("the Studio is closing")
        _starting += 1
    try: yield
    finally:
        with _starts:
            _starting -= 1
            _starts.notify_all()


def _finish_starts(seconds=20):
    """At the end of this program, while threads still get their turn: no new starts, and those under way are finished."""
    global _leaving
    with _starts:
        _leaving = True
        _starts.wait_for(lambda: not _starting, seconds)


atexit.register(_finish_starts)


class Tree:
    """One started program and everything under it."""

    def __init__(self, argv, env=None, cwd=None, stdin=True):
        self.argv, self.job, self._closed = list(argv), None, False
        kw = dict(stdin=subprocess.PIPE if stdin else subprocess.DEVNULL, stdout=subprocess.PIPE,
                  stderr=subprocess.PIPE, env=env, cwd=cwd, bufsize=0)
        with _start(): self._begin(kw)
        self.pid, self.stdin, self.stdout, self.stderr = self.p.pid, self.p.stdin, self.p.stdout, self.p.stderr

    def _begin(self, kw):
        if WINDOWS:
            # Never attach a host or engine to the caller's console, even when
            # Studio was started in a terminal. Control and logs use the pipes.
            flags = subprocess.CREATE_NO_WINDOW
            self.job = _new_job()
            if self.job:
                self.p = subprocess.Popen(self.argv, creationflags=flags | _CREATE_SUSPENDED, **kw)
                handle = int(self.p._handle)
                if not _k.AssignProcessToJobObject(self.job, handle):
                    _k.CloseHandle(self.job); self.job = None
                if not _resume(self.p.pid, handle):
                    self.p.kill()
                    raise OSError("the program was started but could not be let run")
            else:
                self.p = subprocess.Popen(self.argv, creationflags=flags, **kw)
        else:
            self.p = subprocess.Popen(self.argv, start_new_session=True, **kw)

    def poll(self): return self.p.poll()

    def wait(self, timeout=None):
        try: return self.p.wait(timeout)
        except subprocess.TimeoutExpired: return None

    def active(self):
        """How many processes of this tree are running now. Windows: the Job Object's own count."""
        if WINDOWS and self.job and not self._closed:
            info = _ACCOUNTING()
            if _k.QueryInformationJobObject(self.job, 1, ctypes.byref(info), ctypes.sizeof(info), None):
                return int(info.ActiveProcesses)
        return (1 if self.p.poll() is None else 0) + sum(1 for c in descendants(self.pid) if alive(c))

    def kill(self, grace=1.0, wait=5.0):
        """End the program and every process under it. Returns True when nothing of it is left running."""
        if WINDOWS:
            if self.job and not self._closed:
                _k.TerminateJobObject(self.job, 1)
            else:
                try:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.pid)], capture_output=True, timeout=20,
                                   creationflags=0x08000000)                 # CREATE_NO_WINDOW
                except (OSError, subprocess.SubprocessError):
                    pass
                if self.p.poll() is None:
                    try: self.p.kill()
                    except OSError: pass
        else:
            for sig, pause in ((signal.SIGTERM, grace), (signal.SIGKILL, 0.0)):
                try: os.killpg(self.pid, sig)
                except (ProcessLookupError, PermissionError): pass
                end = time.time() + pause
                while time.time() < end and (self.p.poll() is None or _group_alive(self.pid)): time.sleep(0.02)
        end = time.time() + wait
        while time.time() < end:
            if self.p.poll() is not None and self.active() == 0: return True
            time.sleep(0.02)
        return self.p.poll() is not None and self.active() == 0

    def close_stdin(self):
        try:
            if self.stdin: self.stdin.close()
        except OSError:
            pass

    def close(self):
        """Let go. Whatever is still running under it is ended (Windows closes the Job Object; elsewhere kill())."""
        if self._closed: return
        if self.p.poll() is None or not WINDOWS: self.kill(wait=2.0)
        self._closed = True
        if WINDOWS and self.job:
            _k.CloseHandle(self.job); self.job = None
        for pipe in (self.stdin, self.stdout, self.stderr):
            try:
                if pipe: pipe.close()
            except OSError:
                pass


def tied(argv, flags=0, **kw):
    """A subprocess.Popen for a helper that must not outlive this program, however this program ends. On Windows the helper
    is in a Job Object that this program holds; elsewhere the caller ends it. It must read its stdin and end when that closes:
    it is not started suspended, because this program can end before the helper is in the job, and a helper that was never
    let run would then stay for good."""
    global _helpers
    with _start():
        if not WINDOWS: return subprocess.Popen(argv, **kw)
        if _helpers is None: _helpers = _new_job()
        p = subprocess.Popen(argv, creationflags=flags, **kw)
        if _helpers: _k.AssignProcessToJobObject(_helpers, int(p._handle))      # refused: it still runs, and close ends it
        return p


_helpers = None


def _group_alive(pgid):
    try:
        os.killpg(pgid, 0); return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


def kill_group(pgid, grace=1.0):
    """Mac and Linux: end a process group by its id (the runner uses it for an engine whose host has died).
    Does nothing on Windows, where the Job Object has already done it."""
    if WINDOWS or not pgid: return
    for sig, pause in ((signal.SIGTERM, grace), (signal.SIGKILL, 0.0)):
        try: os.killpg(int(pgid), sig)
        except (ProcessLookupError, PermissionError, OSError): return
        end = time.time() + pause
        while time.time() < end and _group_alive(int(pgid)): time.sleep(0.02)
