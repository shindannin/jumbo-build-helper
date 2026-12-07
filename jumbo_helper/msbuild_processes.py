"""Sample compiler processes belonging to one Windows MSBuild invocation."""
import ctypes
import os
from ctypes import wintypes


class ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD),
        ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
        ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
        ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260),
    ]


def compiler_count(root_pid):
    if os.name != "nt":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    snapshot.restype = wintypes.HANDLE
    handle = snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if handle == ctypes.c_void_p(-1).value:
        return None
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    try:
        first, following = kernel.Process32FirstW, kernel.Process32NextW
        for function in (first, following):
            function.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
        entry = ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        children = {}
        available = first(handle, ctypes.byref(entry))
        while available:
            children.setdefault(entry.parent, []).append((entry.pid, entry.name.lower()))
            available = following(handle, ctypes.byref(entry))
        if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            return None
    finally:
        kernel.CloseHandle(handle)

    # /MP can leave a coordinator cl.exe above the individual compiler workers.
    seen = set()
    def count(pid, name):
        if pid in seen:
            return 0
        seen.add(pid)
        descendants = sum(count(child, exe) for child, exe in children.get(pid, ()))
        return descendants or int(name in {"cl.exe", "clang-cl.exe"})
    return count(root_pid, "")
