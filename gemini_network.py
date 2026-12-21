"""Transport-only Gemini check. No credential or HTTP request is used."""
import ctypes
from ctypes import wintypes
import json
import os
import socket
import ssl
import subprocess
from urllib.request import getproxies, proxy_bypass


HOST = "generativelanguage.googleapis.com"


class ProxyInfo(ctypes.Structure):
    _fields_ = [("access", wintypes.DWORD), ("proxy", ctypes.c_void_p), ("bypass", ctypes.c_void_p)]


def winhttp_direct():
    info = ProxyInfo()
    winhttp = ctypes.WinDLL("winhttp")
    default_proxy = winhttp.WinHttpGetDefaultProxyConfiguration
    default_proxy.argtypes = [ctypes.POINTER(ProxyInfo)]
    default_proxy.restype = wintypes.BOOL
    release = ctypes.WinDLL("kernel32").GlobalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    if not default_proxy(ctypes.byref(info)):
        return None
    try:
        return info.access == 1
    finally:
        for pointer in (info.proxy, info.bypass):
            if pointer:
                release(pointer)


def direct_transport():
    result = {"dns": "not_run", "tcp": "not_run", "tls": "not_run"}
    try:
        addresses = socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        result["dns"] = "failed"
        return result
    result["dns"] = "ok" if addresses else "failed"
    if not addresses:
        return result
    result["tcp"] = "failed"
    result["tls"] = "not_run"
    for family, kind, protocol, _, address in addresses[:2]:
        try:
            with socket.socket(family, kind, protocol) as connection:
                connection.settimeout(4)
                connection.connect(address)
                result["tcp"] = "ok"
                try:
                    with ssl.create_default_context().wrap_socket(connection, server_hostname=HOST) as secure:
                        result["tls"] = secure.version()
                        result["address"] = address[0]
                        return result
                except ssl.SSLCertVerificationError:
                    result["tls"] = "certificate_error"
                except TimeoutError:
                    result["tls"] = "timeout"
                except OSError:
                    result["tls"] = "failed"
        except TimeoutError:
            if result["tcp"] != "ok":
                result["tcp"] = "timeout"
        except OSError:
            pass
    return result


def windows_metadata(address):
    command = (
        "$ErrorActionPreference='Stop'; "
        "$x=@(Get-NetAdapter -IncludeHidden | Where-Object {"
        "$_.Status -eq 'Up' -and $_.InterfaceDescription -match 'VPN|WireGuard|TAP|TUN|OpenVPN|Wintun|Tailscale'}); "
        "$selected=$null; "
        "if($env:JARVIS_ROUTE_TARGET){"
        "$route=Find-NetRoute -RemoteIPAddress $env:JARVIS_ROUTE_TARGET -ErrorAction SilentlyContinue | "
        "Where-Object {$_.PSObject.Properties.Name -contains 'DestinationPrefix'} | Select-Object -First 1; "
        "if($route){$adapter=Get-NetAdapter -InterfaceIndex $route.InterfaceIndex -IncludeHidden -ErrorAction SilentlyContinue; "
        "if($adapter){$selected=[bool]($adapter.InterfaceDescription -match 'VPN|WireGuard|TAP|TUN|OpenVPN|Wintun|Tailscale')}}}; "
        "@{vpn_candidates=$x.Count;selected_route_vpn=$selected} | ConvertTo-Json -Compress"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, timeout=7, creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "JARVIS_ROUTE_TARGET": address or ""},
        )
        if result.returncode == 0:
            return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return {"vpn_candidates": None, "selected_route_vpn": None}


def supervisor(job):
    return "plan", "Check DNS, direct TCP 443, verified TLS, proxy and local VPN metadata without HTTP."


def developer(job):
    proxy = getproxies()
    result = direct_transport()
    address = result.pop("address", None)
    result.update(
        https_proxy=bool(proxy.get("https")),
        proxy_bypass=proxy_bypass(HOST),
        winhttp_direct=winhttp_direct(),
        **windows_metadata(address),
    )
    return "draft", json.dumps(result)


def reviewer(job):
    data = json.loads(job["draft"])
    if not ({"dns", "tcp", "tls", "https_proxy", "proxy_bypass", "vpn_candidates"} <= data.keys()):
        return "revise", "The transport diagnostic did not report all layers."
    vpn = "метаданные недоступны" if data["vpn_candidates"] is None else str(data["vpn_candidates"])
    route = {True: "адаптер похож на VPN", False: "адаптер не похож на VPN"}.get(
        data.get("selected_route_vpn"), "нет данных"
    )
    return "done", (
        "# Сетевая диагностика Gemini\n\n"
        f"Узел: {HOST}. DNS: {data['dns']}. TCP 443: {data['tcp']}. TLS: {data['tls']}.\n\n"
        f"HTTPS-прокси процесса задан: {data['https_proxy']}. Исключение для узла: {data['proxy_bypass']}. "
        f"Прямой доступ WinHTTP: {data.get('winhttp_direct')}. Активные адаптеры, похожие по имени на VPN: {vpn}. "
        f"Выбранный маршрут для проверенного адреса: {route}. Это описание текущего маршрута, без вывода о прошлом сбое.\n\n"
        "Тест открывал TCP/TLS напрямую. HTTP-запрос, ключ и авторизация не использовались.\n"
    )
