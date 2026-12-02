@echo off
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
set "OUTPUT_NAME=QuotaHUD.exe"
if not "%~1"=="" set "OUTPUT_NAME=%~nx1"

where cl.exe >nul 2>nul
if errorlevel 1 (
    set "VISUAL_STUDIO="
    for /f "usebackq delims=" %%I in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VISUAL_STUDIO=%%I"
    if not defined VISUAL_STUDIO (
        echo MSVC with Desktop development with C++ is required.
        exit /b 1
    )
    call :setup
    if errorlevel 1 exit /b 1
)
if not exist out mkdir out
set "CFLAGS=/nologo /std:c17 /utf-8 /W4 /WX /O2 /MT /DUNICODE /D_UNICODE /D_WIN32_WINNT=0x0A00"
cl %CFLAGS% /c /Fo:out\ data.c hud.c test.c
if errorlevel 1 exit /b 1
cl /nologo /std:c++17 /utf-8 /W4 /WX /O2 /MT /EHsc /DUNICODE /D_UNICODE /D_WIN32_WINNT=0x0A00 /c /Fo:out\ text_renderer.cpp
if errorlevel 1 exit /b 1
link /nologo /subsystem:windows "/out:out\%OUTPUT_NAME%" out\hud.obj out\data.obj out\text_renderer.obj user32.lib gdi32.lib shell32.lib comctl32.lib advapi32.lib ole32.lib windowscodecs.lib winhttp.lib crypt32.lib d2d1.lib d3d11.lib dwrite.lib dwmapi.lib
if errorlevel 1 exit /b 1
link /nologo /subsystem:console /out:out\quota-test.exe out\test.obj out\data.obj winhttp.lib crypt32.lib
if errorlevel 1 exit /b 1
popd
exit /b 0

:setup
call "%VISUAL_STUDIO%\Common7\Tools\VsDevCmd.bat" -no_logo -arch=x64
exit /b %errorlevel%
