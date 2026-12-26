// Laboratory only. No production caller or pixel output.
#include "target.h"
#include <d3d11.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.h>
#include <winrt/Windows.Graphics.DirectX.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <windows.graphics.capture.interop.h>
#include <atomic>
#include <chrono>
#include <memory>

namespace lab {
using namespace winrt::Windows::Graphics::Capture;
using Size = winrt::Windows::Graphics::SizeInt32;
using Clock = std::chrono::steady_clock;

bool bounded(Size s) {
    return s.Width > 0 && s.Height > 0 && s.Width <= 4096 && s.Height <= 4096 &&
           s.Width * s.Height <= 4194304;
}

bool matches(D3D11_TEXTURE2D_DESC const& d, Size s) {
    return bounded(s) && d.Width == UINT(s.Width) && d.Height == UINT(s.Height) &&
           d.Format == DXGI_FORMAT_B8G8R8A8_UNORM && d.ArraySize == 1 &&
           d.MipLevels == 1 && d.SampleDesc.Count == 1 &&
           !(d.MiscFlags & (D3D11_RESOURCE_MISC_HW_PROTECTED |
                            D3D11_RESOURCE_MISC_RESTRICTED_CONTENT |
                            D3D11_RESOURCE_MISC_RESTRICT_SHARED_RESOURCE |
                            D3D11_RESOURCE_MISC_RESTRICT_SHARED_RESOURCE_DRIVER));
}

template<class Check, class Read, class Release>
bool checkedRead(Check allowed, Read read, Release release) {
    struct Guard {
        Release& cleanup;
        ~Guard() { cleanup(); }
    } guard{release};
    return allowed() && read();
}

template<class Active>
bool opaque(D3D11_MAPPED_SUBRESOURCE const& m, Size s, Active active) {
    if (!bounded(s) || !m.pData || m.RowPitch < UINT(s.Width)*4 || m.RowPitch > 32768)
        return false;
    for (int y = 0; y < s.Height; ++y) {
        if (!active()) return false;
        auto row = static_cast<const BYTE*>(m.pData) + y*m.RowPitch;
        for (int x = 0; x < s.Width; ++x)
            if (row[4*x+3] != 255) return false;
    }
    return true;
}

template<class T> struct Scoped {
    T value;
    void close() { value.Close(); value = nullptr; }
    ~Scoped() { try { if (value) close(); } catch (...) {} }
};

struct Ticket {
    std::atomic_bool spent{false};
    std::atomic_bool cancelled{false};
    bool consume(const Ticket* confirmation) {
        return confirmation == this && !spent.exchange(true) && !cancelled.load();
    }
};

// One live object per explicit selection. Worker owns the process handle.
// No HWND lookup for a replacement item after selection.
class Selection {
    Target target;
    DWORD thread;
    GraphicsCaptureItem item{nullptr};
    Size size{};
    std::shared_ptr<std::atomic_bool> closed = std::make_shared<std::atomic_bool>(false);
    GraphicsCaptureItem::Closed_revoker subscription{};
    std::shared_ptr<Ticket> ticket = std::make_shared<Ticket>();
    Selection(Selection const&) = delete;
    Selection& operator=(Selection const&) = delete;

    bool valid(Clock::time_point until) const {
        if (ticket->cancelled || *closed || Clock::now() >= until ||
            target.validate() != thread || item.Size() != size) return false;
        return !ticket->cancelled && !*closed && Clock::now() < until;
    }

    bool run(Clock::time_point until) {
        winrt::com_ptr<ID3D11Device> dev;
        winrt::com_ptr<ID3D11DeviceContext> ctx;
        winrt::check_hresult(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0, D3D11_SDK_VERSION,
            dev.put(), nullptr, ctx.put()));
        winrt::Windows::Graphics::DirectX::Direct3D11::IDirect3DDevice device{nullptr};
        winrt::check_hresult(CreateDirect3D11DeviceFromDXGIDevice(dev.as<IDXGIDevice>().get(),
            reinterpret_cast<IInspectable**>(winrt::put_abi(device))));
        if (!valid(until)) return false;
        Scoped<Direct3D11CaptureFramePool> pool{Direct3D11CaptureFramePool::CreateFreeThreaded(
            device, winrt::Windows::Graphics::DirectX::DirectXPixelFormat::B8G8R8A8UIntNormalized, 1, size)};
        if (!valid(until)) return false;
        Scoped<GraphicsCaptureSession> session{pool.value.CreateCaptureSession(item)};
        if (!valid(until)) return false;
        session.value.StartCapture();
        while (valid(until)) {
            Scoped<Direct3D11CaptureFrame> frame{pool.value.TryGetNextFrame()};
            if (!frame.value) { Sleep(5); continue; }
            session.close();
            if (!valid(until) || frame.value.ContentSize() != size) return false;
            auto access = frame.value.Surface().as<Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess>();
            winrt::com_ptr<ID3D11Texture2D> texture;
            winrt::check_hresult(access->GetInterface(IID_PPV_ARGS(texture.put())));
            D3D11_TEXTURE2D_DESC desc{};
            texture->GetDesc(&desc);
            if (!matches(desc, size) || !valid(until)) return false;
            desc.Usage = D3D11_USAGE_STAGING;
            desc.BindFlags = desc.MiscFlags = 0;
            desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
            winrt::com_ptr<ID3D11Texture2D> staging;
            winrt::check_hresult(dev->CreateTexture2D(&desc, nullptr, staging.put()));
            if (!valid(until)) return false;
            ctx->CopyResource(staging.get(), texture.get());
            if (!valid(until)) return false;
            D3D11_MAPPED_SUBRESOURCE mapped{};
            winrt::check_hresult(ctx->Map(staging.get(), 0, D3D11_MAP_READ, 0, &mapped));
            bool ok = checkedRead(
                [&] { return frame.value.ContentSize() == size && valid(until); },
                [&] {
                    return opaque(mapped, size, [&] {
                        return !ticket->cancelled && !*closed && Clock::now() < until;
                    });
                },
                [&]() noexcept { ctx->Unmap(staging.get(), 0); });
            if (!ok || !valid(until) || frame.value.ContentSize() != size) return false;
            texture = nullptr;
            access = nullptr;
            frame.close();
            pool.close();
            return valid(until);
        }
        return false;
    }

public:
    explicit Selection(Target t) : target(t), thread(t.validate()) {
        if (!thread || !GraphicsCaptureSession::IsSupported()) throw winrt::hresult_access_denied();
        auto factory = winrt::get_activation_factory<GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
        if (target.validate() != thread) throw winrt::hresult_access_denied();
        winrt::check_hresult(factory->CreateForWindow(target.hwnd,
            winrt::guid_of<GraphicsCaptureItem>(), winrt::put_abi(item)));
        if (!item) throw winrt::hresult_access_denied();
        subscription = item.Closed(winrt::auto_revoke, [flag=closed](auto&&, auto&&) { *flag = true; });
        size = item.Size();
        if (!bounded(size) || *closed || target.validate() != thread)
            throw winrt::hresult_access_denied();
    }
    std::shared_ptr<const Ticket> request() const { return ticket; }
    void cancel() { ticket->cancelled = true; }
    bool once(std::shared_ptr<const Ticket> confirmation) noexcept;
};

bool Selection::once(std::shared_ptr<const Ticket> confirmation) noexcept {
        auto until = Clock::now() + std::chrono::seconds(3);
        if (!ticket->consume(confirmation.get())) return false;
        try { return valid(until) && run(until) && valid(until); }
        catch (...) { return false; }
}
} // namespace lab

// Only executable entry point. Never creates a Selection or a device.
int main() {
    using namespace lab;
    Ticket a, b;
    if (a.consume(&b) || !a.consume(&a) || a.consume(&a)) return 1;
    b.cancelled = true;
    if (b.consume(&b)) return 2;
    if (!bounded({4096,1024}) || bounded({4096,1025}) || bounded({4097,1}) ||
        bounded({0,1}) || bounded({1,-1})) return 3;
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
    desc.Height = 2;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    if (!matches(desc, {1,2}) || matches(desc, {2,1})) return 4;
    desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    if (matches(desc, {1,2})) return 5;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    for (auto flag : {D3D11_RESOURCE_MISC_HW_PROTECTED, D3D11_RESOURCE_MISC_RESTRICTED_CONTENT,
                      D3D11_RESOURCE_MISC_RESTRICT_SHARED_RESOURCE,
                      D3D11_RESOURCE_MISC_RESTRICT_SHARED_RESOURCE_DRIVER}) {
        desc.MiscFlags = flag;
        if (matches(desc, {1,2})) return 9;
    }
    int reads = 0, releases = 0;
    auto read = [&] { ++reads; return true; };
    auto release = [&] { ++releases; };
    if (checkedRead([&] { return !b.cancelled; }, read, release) || reads || releases != 1)
        return 10;
    try {
        checkedRead([]() -> bool { throw 1; }, read, release);
        return 11;
    } catch (int) {
        if (reads || releases != 2) return 12;
    }
    auto active = [] { return true; };
    BYTE pixels[16]{};
    pixels[3] = pixels[11] = 255;
    D3D11_MAPPED_SUBRESOURCE m{pixels, 8, 16};
    if (!opaque(m, {1,2}, active)) return 6;
    int rows = 0;
    if (opaque(m, {1,2}, [&] { return ++rows < 2; }) || rows != 2) return 13;
    pixels[11] = 0;
    if (opaque(m, {1,2}, active)) return 7;
    m.RowPitch = 3;
    if (opaque(m, {1,2}, active)) return 8;
    return 0;
}
