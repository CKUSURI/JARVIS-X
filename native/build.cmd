@echo off
setlocal
for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSROOT=%%i"
if not defined VSROOT exit /b 1
call "%VSROOT%\Common7\Tools\VsDevCmd.bat" -arch=x64 -host_arch=x64
if errorlevel 1 exit /b 1
if defined WGC_BUILD_DIR cd /d "%WGC_BUILD_DIR%" || exit /b 1
cl.exe /nologo /std:c++17 /EHsc /permissive- /W4 "%~dp0wgc_metadata.cpp" /link windowsapp.lib user32.lib dwmapi.lib
exit /b %errorlevel%
