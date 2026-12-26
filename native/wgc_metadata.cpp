// Metadata only. No frame pool, session, enumeration or desktop fallback.
#define NOMINMAX
#include <windows.h>
#include <dwmapi.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <windows.graphics.capture.interop.h>
#include <charconv>
#include <string_view>

using namespace winrt::Windows::Graphics::Capture;

template<class T>
bool parse(std::string_view text, T& value) {
    auto end = text.data() + text.size();
    auto result = std::from_chars(text.data(), end, value);
    return result.ec == std::errc{} && result.ptr == end && value != 0;
}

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

bool probe(const Target& target, DWORD thread) {
    if (!GraphicsCaptureSession::IsSupported()) return false;
    auto factory = winrt::get_activation_factory<GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
    GraphicsCaptureItem item{nullptr};
    if (target.validate() != thread) return false;
    winrt::check_hresult(factory->CreateForWindow(
        target.hwnd, winrt::guid_of<GraphicsCaptureItem>(), winrt::put_abi(item)));
    if (!item || target.validate() != thread) return false;
    const auto size = item.Size();
    return size.Width > 0 && size.Height > 0 && size.Width <= 4096 && size.Height <= 4096 &&
           size.Width * size.Height <= 4194304 && target.validate() == thread;
}

int main(int argc, char** argv) {
    uintptr_t hwnd{};
    DWORD pid{};
    ULONGLONG creation{};
    if (argc != 4 || !parse(argv[1], hwnd) || !parse(argv[2], pid) ||
        !parse(argv[3], creation)) return 2;
    try {
        winrt::handle process{OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid)};
        if (!process) return 3;
        Target target{reinterpret_cast<HWND>(hwnd), pid, creation, process.get()};
        DWORD thread = target.validate();
        if (!thread) return 3;
        winrt::init_apartment();
        struct Apartment { ~Apartment() { winrt::uninit_apartment(); } } apartment;
        return probe(target, thread) ? 0 : 3;
    } catch (...) {
        return 3;
    }
}
