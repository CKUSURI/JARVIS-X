#pragma once
#define NOMINMAX
#include <windows.h>
#include <dwmapi.h>
struct Target {
    HWND hwnd;
    DWORD pid;
    ULONGLONG creation;
    HANDLE process;

    DWORD validate() const {
        DWORD owner = 0, cloaked = 0, affinity = 0;
        FILETIME start{}, exitTime{}, kernel{}, user{};
        DWORD thread = GetWindowThreadProcessId(hwnd, &owner);
        if (!thread || owner != pid || GetProcessId(process) != pid ||
            !GetProcessTimes(process, &start, &exitTime, &kernel, &user) ||
            ((ULONGLONG(start.dwHighDateTime) << 32) | start.dwLowDateTime) != creation ||
            WaitForSingleObject(process, 0) != WAIT_TIMEOUT ||
            hwnd == GetDesktopWindow() || hwnd == GetShellWindow() ||
            GetAncestor(hwnd, GA_ROOTOWNER) != hwnd ||
            !IsWindowVisible(hwnd) || IsIconic(hwnd) ||
            FAILED(DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, &cloaked, sizeof cloaked)) ||
            cloaked || !GetWindowDisplayAffinity(hwnd, &affinity) || affinity != WDA_NONE)
            return 0;
        return thread;
    }
};
