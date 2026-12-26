// Lab only. The only worker is this executable's synthetic self-test.
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <atomic>
#include <string_view>
#include <vector>
#include <thread>
#include <winrt/base.h>

int frameSelfTest();

namespace {
enum class Result { ok, denied, launch, timeout, cancelled, invalid, cleanup };

struct Attributes {
    std::vector<unsigned char> storage;
    LPPROC_THREAD_ATTRIBUTE_LIST list{};
    ~Attributes() { if (list) DeleteProcThreadAttributeList(list); }

    bool bind(HANDLE& job) {
        SIZE_T bytes = 0;
        InitializeProcThreadAttributeList(nullptr, 1, 0, &bytes);
        if (!bytes) return false;
        storage.resize(bytes);
        auto ptr = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(storage.data());
        if (!InitializeProcThreadAttributeList(ptr, 1, 0, &bytes)) return false;
        list = ptr;
        return UpdateProcThreadAttribute(list, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                                         &job, sizeof job, nullptr, nullptr) != FALSE;
    }
};

bool regularImage(DWORD flags) {
    return !(flags & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT));
}

struct Request {
    std::atomic_bool spent{false};
    bool resumed = false;  // Observed only after run returns in the self-test.
    winrt::handle stop{CreateEventW(nullptr, TRUE, FALSE, nullptr)};
    const ULONGLONG deadline;
    explicit Request(DWORD budget = 3000) : deadline(GetTickCount64() + budget) {}
    bool cancel() { return SetEvent(stop.get()) != FALSE; }

    // Internal fixtures only. No executable path, PID or command line from the caller.
    enum class Test { normal, hang, malformed, oversized, missing, cancelBeforeResume };
    Result run(const Request& token, Test test = Test::normal) {
        if (&token != this || spent.exchange(true) || !stop) return Result::denied;
        if (WaitForSingleObject(stop.get(), 0) != WAIT_TIMEOUT) return Result::cancelled;
        if (GetTickCount64() >= deadline) return Result::timeout;

        winrt::handle job{CreateJobObjectW(nullptr, nullptr)};
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags =
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS;
        limits.BasicLimitInformation.ActiveProcessLimit = 1;
        if (!job || !SetInformationJobObject(job.get(), JobObjectExtendedLimitInformation,
                                              &limits, sizeof limits)) return Result::launch;
        HANDLE raw = job.get();
        Attributes attributes;
        if (!attributes.bind(raw)) return Result::launch;
        STARTUPINFOEXW start{};
        start.StartupInfo.cb = sizeof start;
        start.lpAttributeList = attributes.list;
        wchar_t path[32768]{};
        DWORD n = GetModuleFileNameW(nullptr, path, 32768);
        if (!n || n >= 32768) return Result::launch;
        // Keep the local image locked against write/delete through launch.
        // Parent directories must still be trusted.
        HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, nullptr,
            OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
        BY_HANDLE_FILE_INFORMATION info{};
        if (file == INVALID_HANDLE_VALUE) return Result::launch;
        winrt::handle image{file};
        if (GetFileType(image.get()) != FILE_TYPE_DISK ||
            !GetFileInformationByHandle(image.get(), &info) ||
            !regularImage(info.dwFileAttributes)) return Result::launch;
        wchar_t command[] = L"lab 0";
        command[4] = wchar_t(L'0' + static_cast<int>(test));
        PROCESS_INFORMATION pi{};
        if (!CreateProcessW(test == Test::missing ? L"?:\\invalid" : path, command, nullptr, nullptr,
                            FALSE, EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW,
                            nullptr, nullptr, &start.StartupInfo, &pi)) return Result::launch;
        winrt::handle process{pi.hProcess}, thread{pi.hThread};
        auto abort = [&](Result reason) {
            // Only this private job, attached atomically before any child code runs.
            job.close();
            return WaitForSingleObject(process.get(), 1000) == WAIT_OBJECT_0
                ? reason : Result::cleanup;
        };
        BOOL member = FALSE;
        if (!IsProcessInJob(process.get(), raw, &member) || !member) return abort(Result::cleanup);
        if (test == Test::cancelBeforeResume && !cancel()) return abort(Result::cleanup);
        if (WaitForSingleObject(stop.get(), 0) != WAIT_TIMEOUT) return abort(Result::cancelled);
        if (GetTickCount64() >= deadline) return abort(Result::timeout);
        if (ResumeThread(thread.get()) != 1) return abort(Result::launch);
        resumed = true;
        HANDLE events[]{stop.get(), process.get()};
        auto now = GetTickCount64();
        if (now >= deadline) return abort(Result::timeout);
        DWORD status = WaitForMultipleObjects(2, events, FALSE, DWORD(deadline - now));
        if (status == WAIT_OBJECT_0) return abort(Result::cancelled);
        if (status == WAIT_TIMEOUT) return abort(Result::timeout);
        if (status != WAIT_OBJECT_0 + 1) return abort(Result::cleanup);
        DWORD code{};
        if (!GetExitCodeProcess(process.get(), &code) || code != 0x57474301)
            return Result::invalid;
        if (WaitForSingleObject(stop.get(), 0) != WAIT_TIMEOUT) return Result::cancelled;
        return GetTickCount64() < deadline ? Result::ok : Result::timeout;
    }
};
} // namespace

int wmain(int argc, wchar_t** argv) {
    if (argc == 2) {
        std::wstring_view mode(argv[1]);
        if (mode == L"0") return frameSelfTest() == 0 ? 0x57474301 : 1;
        if (mode == L"1") { Sleep(5000); return 1; }
        if (mode == L"2") return 0;
        if (mode == L"3") return -1;
        return 2;
    }
    if (argc != 1) return 2;
    using Test = Request::Test;
    if (regularImage(FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_ARCHIVE) ||
        regularImage(FILE_ATTRIBUTE_DIRECTORY)) return 7;
    Request stopped;
    if (stopped.run(stopped, Test::cancelBeforeResume) != Result::cancelled || stopped.resumed) return 8;
    Request first, other;
    if (first.run(other) != Result::denied || first.run(first) != Result::ok ||
        first.run(first) != Result::denied) return 1;
    Request expired(0);
    if (expired.run(expired) != Result::timeout) return 2;
    Request missing;
    if (missing.run(missing, Test::missing) != Result::launch) return 3;
    for (auto mode : {Test::malformed, Test::oversized}) {
        Request invalid;
        if (invalid.run(invalid, mode) != Result::invalid) return 4;
    }
    Request hung(300);
    if (hung.run(hung, Test::hang) != Result::timeout) return 5;
    Request pending;
    std::jthread cancel([&] { Sleep(150); pending.cancel(); });
    if (pending.run(pending, Test::hang) != Result::cancelled) return 6;
    return 0;
}
