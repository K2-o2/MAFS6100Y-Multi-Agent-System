"""Hold a temporary Windows execution request until one research process exits."""

import argparse
import ctypes
import os
import time
from ctypes import wintypes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--max-seconds", type=int, default=7200)
    args = parser.parse_args()
    if os.name != "nt" or args.pid <= 0 or not 1 <= args.max_seconds <= 7200:
        raise ValueError("requires Windows, a positive process ID and a bounded lifetime")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    kernel.SetThreadExecutionState.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x00100000, False, args.pid)  # Synchronize only.
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.WaitForSingleObject(handle, 0) == 0:
            return
        # ES_CONTINUOUS | ES_SYSTEM_REQUIRED; the display and lock behavior are untouched.
        if not kernel.SetThreadExecutionState(0x80000001):
            raise ctypes.WinError(ctypes.get_last_error())
        print(f"Temporary execution request active for process {args.pid}.", flush=True)
        deadline = time.monotonic() + args.max_seconds
        while time.monotonic() < deadline:
            state = kernel.WaitForSingleObject(handle, 20000)
            if state == 0:
                break
            if state != 258:
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.SetThreadExecutionState(0x80000000)
        kernel.CloseHandle(handle)
        print("Temporary execution request released.", flush=True)


if __name__ == "__main__":
    main()
