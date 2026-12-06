"""Start a program in a box the operating system keeps closed (Windows only).

Run by the Python that `drawsmith setup python` installs, never by drawsmith's
own Python: a Python installed from the Microsoft Store runs with the identity
of its package, and a box made from such a process is a child of that package,
which can write the package's own folders (its site-packages included). This
Python has no package identity, so the box it makes is a box of its own.

The box is three things together:

- an AppContainer with no capabilities: the operating system refuses the
  network (loopback and name lookups included) and every file and folder that
  was not granted to this box;
- a job object: one process only, a memory limit, and everything in it ended
  when the job's last handle (held here, never inherited) is closed;
- the child-process policy: creating a process is refused even through the
  operating system directly.

Standalone on purpose: it imports nothing from drawsmith, so the box never
depends on code it could not read. Two commands:

    python _box_launcher.py prepare <runtime folder> <work folder>
    python _box_launcher.py run <job.json>

`prepare` creates the box's profile and lets the box read the runtime and the
work folder. `run` starts one program and writes what happened as JSON on
stdout. Everything the program prints goes to the file the job names.

Every run gets a box of its own (a profile named by the caller, deleted when
the run ends), granted its own folders only: a script cannot read another
run's inputs or write another run's figures, even while both are running.
The runtime is readable by every AppContainer (ALL APPLICATION PACKAGES):
it is the public Python and packages, with nothing of the user's in it, and
granting it to each run's box would rewrite permissions on thousands of files.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from ctypes import wintypes as w

ALL_APPLICATION_PACKAGES = "S-1-15-2-1"
OLD_SHARED_PROFILE = "drawsmith.render"  # one box for every run, before boxes were per run

PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY = 0x0002000E
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
PROCESS_CREATION_CHILD_PROCESS_RESTRICTED = 0x01
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
# No console: a console program otherwise gets a conhost.exe started for it,
# which the child-process policy refuses, and the program dies at start (0xC0000142).
DETACHED_PROCESS = 0x00000008
STARTF_USESTDHANDLES = 0x00000100
HANDLE_FLAG_INHERIT = 0x00000001
TOKEN_QUERY = 0x0008
TokenIsAppContainer = 29
JobObjectExtendedLimitInformation = 9
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
CREATE_ALWAYS = 2
FILE_ATTRIBUTE_NORMAL = 0x80
WAIT_TIMEOUT = 0x00000102
HRESULT_ALREADY_EXISTS = 0x800700B7


class SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.c_void_p),
                ("CapabilityCount", w.DWORD), ("Reserved", w.DWORD)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                ("hStdError", w.HANDLE)]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", w.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", w.BOOL)]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rt", "wt", "ot")]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", w.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _api():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    uenv = ctypes.WinDLL("userenv", use_last_error=True)
    uenv.CreateAppContainerProfile.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    uenv.CreateAppContainerProfile.restype = ctypes.c_long
    uenv.DeriveAppContainerSidFromAppContainerName.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    uenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    uenv.DeleteAppContainerProfile.argtypes = [w.LPCWSTR]
    uenv.DeleteAppContainerProfile.restype = ctypes.c_long
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
    adv.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    adv.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    k32.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p,
                                   w.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(PROCESS_INFORMATION)]
    k32.CreateFileW.restype = w.HANDLE
    k32.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    k32.CreateJobObjectW.restype = w.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k32.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k32.IsProcessInJob.argtypes = [w.HANDLE, w.HANDLE, ctypes.POINTER(w.BOOL)]
    k32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    k32.ResumeThread.argtypes = [w.HANDLE]
    k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k32.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    k32.CloseHandle.argtypes = [w.HANDLE]
    k32.GetCurrentPackageFullName.argtypes = [ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    return k32, adv, uenv


def _has_package_identity(k32) -> bool:
    length = ctypes.c_uint32(0)
    return k32.GetCurrentPackageFullName(ctypes.byref(length), None) != 15700  # APPMODEL_ERROR_NO_PACKAGE


def _sid(uenv, adv, name: str):
    """A new box. A name already taken is refused: a box is never shared with another run."""
    if not name.startswith("drawsmith.render."):
        raise OSError(f"箱の名前が違う（{name}）")
    sid = ctypes.c_void_p()
    hr = uenv.CreateAppContainerProfile(name, "drawsmith", "Draws one matplotlib figure in a closed box", None, 0, ctypes.byref(sid))
    if hr != 0:
        raise OSError(f"箱を作れない（HRESULT {hr & 0xFFFFFFFF:#x}）")
    text = w.LPWSTR()
    if not adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error())
    return sid, text.value


def _grant(folder: str, sid_text: str, rights: str, tree: bool = False) -> None:
    """Let the box use one folder: RX (read and run) or M (also write), inherited by what is inside."""
    icacls = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
    command = [icacls, folder, "/grant", f"*{sid_text}:(OI)(CI){rights}", "/Q"] + (["/T"] if tree else [])
    done = subprocess.run(command, capture_output=True)
    if done.returncode != 0:
        raise OSError(f"箱に {folder} を許せない（icacls の終了コード {done.returncode}）")


LEFT_BEHIND_AFTER = 24 * 3600  # seconds: a run older than this is not running any more


def sweep(work: str) -> int:
    """Remove the boxes and work folders of runs that were killed before they could clean up.

    A box and its run's folder share a token (drawsmith.render.<t>, run-<t>).
    Only what is older than a day goes, so a run still drawing is never touched.
    """
    import shutil
    import time

    _, _, uenv = _api()
    now = time.time()
    removed = 0
    packages = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages")
    tokens = set()
    if os.path.isdir(work):
        for name in os.listdir(work):
            path = os.path.join(work, name)
            if name.startswith("run-") and now - os.path.getmtime(path) > LEFT_BEHIND_AFTER:
                tokens.add(name[4:])
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
    if os.path.isdir(packages):
        for name in os.listdir(packages):
            if not name.startswith("drawsmith.render."):
                continue
            token = name[len("drawsmith.render."):]
            orphan = not os.path.isdir(os.path.join(work, f"run-{token}"))
            old = now - os.path.getmtime(os.path.join(packages, name)) > LEFT_BEHIND_AFTER
            if token in tokens or (orphan and old):
                uenv.DeleteAppContainerProfile(name)
    return removed


def prepare(runtime: str, work: str) -> dict:
    k32, adv, uenv = _api()
    if _has_package_identity(k32):
        raise OSError("この Python はパッケージとして動いている（その箱はパッケージのフォルダを書き換えられる）。setup python で入れた Python で動かす")
    os.makedirs(work, exist_ok=True)
    sweep(work)
    _grant(runtime, ALL_APPLICATION_PACKAGES, "RX", tree=True)
    # The shared box of earlier versions: its grant on the work folder and its profile go.
    old = ctypes.c_void_p()
    if uenv.DeriveAppContainerSidFromAppContainerName(OLD_SHARED_PROFILE, ctypes.byref(old)) == 0:
        text = w.LPWSTR()
        if adv.ConvertSidToStringSidW(old, ctypes.byref(text)):
            icacls = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
            subprocess.run([icacls, work, "/remove:g", f"*{text.value}", "/Q"], capture_output=True)
    uenv.DeleteAppContainerProfile(OLD_SHARED_PROFILE)
    return {"boxes": "per run"}


def _environment_block(env: dict) -> ctypes.Array:
    text = "".join(f"{key}={value}\0" for key, value in sorted(env.items())) + "\0"
    return ctypes.create_unicode_buffer(text, len(text))


def _job(k32, memory_mb: int):
    job = k32.CreateJobObjectW(None, None)  # not inheritable: only this process holds it
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = (JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                                             | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION | JOB_OBJECT_LIMIT_PROCESS_MEMORY)
    info.BasicLimitInformation.ActiveProcessLimit = 1
    info.ProcessMemoryLimit = memory_mb * 1024 * 1024
    if not k32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)):
        error = ctypes.WinError(ctypes.get_last_error())
        k32.CloseHandle(job)
        raise error
    return job


def run(job_path: str) -> dict:
    with open(job_path, encoding="utf-8") as f:
        spec = json.load(f)
    k32, adv, uenv = _api()
    if _has_package_identity(k32):
        raise OSError("この Python はパッケージとして動いている。setup python で入れた Python で動かす")
    if spec.get("work_root"):
        sweep(spec["work_root"])
    name = spec["profile"]
    sid, sid_text = _sid(uenv, adv, name)
    try:
        return _run_in(spec, k32, adv, sid, sid_text)
    finally:
        uenv.DeleteAppContainerProfile(name)


def _run_in(spec: dict, k32, adv, sid, sid_text: str) -> dict:
    for folder in spec.get("readable", []):
        _grant(folder, sid_text, "RX")
    for folder in spec.get("writable", []):
        _grant(folder, sid_text, "M")

    # Everything the program prints goes to one file; the handle is the only one it inherits.
    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    output = k32.CreateFileW(spec["output"], GENERIC_WRITE, FILE_SHARE_READ, ctypes.byref(sa), CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, None)
    if output in (None, w.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())

    job = _job(k32, int(spec.get("memory_mb", 2048)))
    caps = SECURITY_CAPABILITIES(sid, None, 0, 0)
    policy = w.DWORD(PROCESS_CREATION_CHILD_PROCESS_RESTRICTED)
    size = ctypes.c_size_t()
    k32.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
    attrs = ctypes.create_string_buffer(size.value)
    if not k32.InitializeProcThreadAttributeList(attrs, 3, 0, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    # The output file is the one handle the program inherits. Without this list it
    # would inherit every inheritable handle of this process, among them the pipes
    # drawsmith reads this launcher's report from.
    handles = (w.HANDLE * 1)(output)
    for attribute, value in ((PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, caps), (PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY, policy),
                             (PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles)):
        if not k32.UpdateProcThreadAttribute(attrs, 0, attribute, ctypes.byref(value), ctypes.sizeof(value), None, None):
            raise ctypes.WinError(ctypes.get_last_error())

    si = STARTUPINFOEXW()
    si.StartupInfo.cb = ctypes.sizeof(si)
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
    si.StartupInfo.hStdOutput = output
    si.StartupInfo.hStdError = output
    si.lpAttributeList = ctypes.addressof(attrs)
    pi = PROCESS_INFORMATION()
    command = ctypes.create_unicode_buffer(subprocess.list2cmdline([spec["exe"], *spec["args"]]))
    environment = _environment_block(spec["env"])
    flags = CREATE_SUSPENDED | DETACHED_PROCESS | EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
    started = k32.CreateProcessW(spec["exe"], command, None, None, True, flags, environment, spec["cwd"], ctypes.byref(si), ctypes.byref(pi))
    k32.CloseHandle(output)
    k32.DeleteProcThreadAttributeList(attrs)
    if not started:
        error = ctypes.get_last_error()
        k32.CloseHandle(job)
        raise OSError(f"箱の中で起動できない（{ctypes.FormatError(error).strip()}、{error}）")
    try:
        # Nothing of the program runs until it is checked to be in the job and in the box.
        if not k32.AssignProcessToJobObject(job, pi.hProcess):
            raise OSError(f"ジョブに入れられない（{ctypes.get_last_error()}）")
        inside = w.BOOL()
        k32.IsProcessInJob(pi.hProcess, job, ctypes.byref(inside))
        token = w.HANDLE()
        boxed = w.DWORD()
        got = w.DWORD()
        if not adv.OpenProcessToken(pi.hProcess, TOKEN_QUERY, ctypes.byref(token)):
            raise OSError("箱の中のプロセスのトークンを読めない")
        adv.GetTokenInformation(token, TokenIsAppContainer, ctypes.byref(boxed), 4, ctypes.byref(got))
        k32.CloseHandle(token)
        if not inside.value or not boxed.value:
            raise OSError("ジョブか箱に入っていない")
    except BaseException:
        k32.TerminateProcess(pi.hProcess, 1)
        k32.CloseHandle(pi.hThread)
        k32.CloseHandle(pi.hProcess)
        k32.CloseHandle(job)
        raise

    k32.ResumeThread(pi.hThread)
    waited = k32.WaitForSingleObject(pi.hProcess, int(float(spec["timeout"]) * 1000))
    timed_out = waited == WAIT_TIMEOUT
    # The last handle on the job: closing it ends the program and anything left in the job.
    k32.CloseHandle(job)
    k32.WaitForSingleObject(pi.hProcess, 5000)
    code = w.DWORD()
    k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
    k32.CloseHandle(pi.hThread)
    k32.CloseHandle(pi.hProcess)
    return {"exit": code.value, "timed_out": timed_out, "in_job": True, "boxed": True}


def main() -> int:
    try:
        if sys.platform != "win32":
            raise OSError("箱は Windows だけ")
        if len(sys.argv) == 4 and sys.argv[1] == "prepare":
            result = prepare(sys.argv[2], sys.argv[3])
        elif len(sys.argv) == 3 and sys.argv[1] == "run":
            result = run(sys.argv[2])
        else:
            raise OSError("使い方: prepare <runtime> <work> | run <job.json>")
    except OSError as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
