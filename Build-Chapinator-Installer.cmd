@echo off
setlocal EnableExtensions DisableDelayedExpansion
title I Suppose Chapinator - installer BUILD LAUNCHER
cd /d "%~dp0"
set "LOG=%~dp0launcher.log"
>"%LOG%" echo Chapinator build launcher - %DATE% %TIME%

echo ==================================================================
echo   I Suppose Chapinator 1.8.0 - SETUP/BUILD LAUNCHER
echo   This is NOT the app itself. It builds Chapinator-Setup.exe on
echo   this PC, then offers to run it. Takes about 15-25 minutes and
echo   downloads about 900 MB. No administrator rights are needed.
echo ==================================================================
echo.

if not exist "%~dp0build\build.py" goto :not_extracted
if /i not "%PROCESSOR_ARCHITECTURE%"=="AMD64" goto :not_x64
where curl.exe >nul 2>&1
if errorlevel 1 goto :old_windows
where tar.exe >nul 2>&1
if errorlevel 1 goto :old_windows

set "WORK=%LOCALAPPDATA%\ChapinatorBuild"
set "PYVER=3.13.17"
set "PYDIR=%WORK%\python313"
set "PYINST=%WORK%\downloads\python-%PYVER%-amd64.exe"
set "PYURL=https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-amd64.exe"
set "UVDIR=%WORK%\uv"
set "UVURL=https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
rem uv keeps its Python private to the build folder: no registry entries, no PATH changes.
set "UV_PYTHON_INSTALL_DIR=%WORK%\uv-python"
set "UV_CACHE_DIR=%WORK%\uv-cache"
set "UV_PYTHON_INSTALL_BIN=false"
set "UV_PYTHON_INSTALL_REGISTRY=false"
set "UV_PYTHON_PREFERENCE=only-managed"
set "PY="
set "PYKIND="
if not exist "%WORK%\downloads" mkdir "%WORK%\downloads"

echo [setup] Looking for a usable Python...
rem --- 1. Private Python left by an earlier run
call :find_uv_python
if not defined PY if exist "%PYDIR%\python.exe" call :try_python "%PYDIR%\python.exe" pyorg

rem --- 2. An official Python that is already installed (only read, never changed)
for %%V in (3.13 3.12 3.14 3.11) do if not defined PY call :find_registry_python HKCU %%V
for %%V in (3.13 3.12 3.14 3.11) do if not defined PY call :find_registry_python HKLM %%V

rem --- 3. A standalone Python unpacked into the build folder (no installer involved)
if not defined PY call :get_uv_python

rem --- 4. Last resort: private copy from the python.org installer
if not defined PY call :get_pyorg_python

if not defined PY goto :pyfail

echo [setup] Using Python: "%PY%"
>>"%LOG%" echo build starting with "%PY%" [%PYKIND%]
echo.
"%PY%" "%~dp0build\build.py" --work "%WORK%" --out "%~dp0." %*
if errorlevel 1 goto :fail

echo.
echo [cleanup] Removing build-only files...
if "%PYKIND%"=="pyorg" if exist "%PYINST%" start "" /wait "%PYINST%" /quiet /uninstall
rd /s /q "%WORK%" 2>nul

echo.
echo ==================================================================
echo   DONE. Your installer is:  %~dp0Chapinator-Setup.exe
echo   You can share or keep that one file. The rest of this folder
echo   is no longer needed.
echo ==================================================================
explorer.exe /select,"%~dp0Chapinator-Setup.exe"
choice /c YN /m "Run Chapinator-Setup.exe now"
if not errorlevel 2 start "" "%~dp0Chapinator-Setup.exe"
endlocal
exit /b 0


rem ======================================================== subroutines
:try_python
rem %1 = python.exe, %2 = kind. Accept only 64-bit Python 3.10+ with Tkinter and venv.
if not exist "%~1" exit /b 0
"%~1" -c "import sys, tkinter, venv, ensurepip; assert sys.version_info >= (3, 10) and sys.maxsize > 2**32" >nul 2>&1
if errorlevel 1 goto :try_python_no
set "PY=%~1"
set "PYKIND=%~2"
>>"%LOG%" echo accepted "%~1" [%~2]
exit /b 0
:try_python_no
>>"%LOG%" echo rejected "%~1" [%~2] - missing tkinter/venv, 32-bit, or too old
exit /b 0

:find_registry_python
for /f "tokens=2,*" %%A in ('reg query "%~1\Software\Python\PythonCore\%~2\InstallPath" /v ExecutablePath 2^>nul ^| find "ExecutablePath"') do call :try_python "%%B" existing
exit /b 0

:find_uv_python
if not exist "%UVDIR%\uv.exe" exit /b 0
if not exist "%UV_PYTHON_INSTALL_DIR%" exit /b 0
for /f "usebackq delims=" %%P in (`"%UVDIR%\uv.exe" python find 3.13 2^>nul`) do call :try_python "%%P" uv
exit /b 0

:get_uv_python
echo [setup] Downloading a standalone Python 3.13 into the build folder - no installer needed...
if exist "%UVDIR%\uv.exe" goto :uv_have
if not exist "%UVDIR%" mkdir "%UVDIR%"
curl.exe -L --fail --retry 3 --progress-bar -o "%WORK%\downloads\uv.zip" "%UVURL%"
if errorlevel 1 goto :uv_fail
tar -xf "%WORK%\downloads\uv.zip" -C "%UVDIR%"
if errorlevel 1 goto :uv_fail
:uv_have
if not exist "%UVDIR%\uv.exe" goto :uv_fail
"%UVDIR%\uv.exe" python install 3.13 >>"%LOG%" 2>&1
if errorlevel 1 goto :uv_fail
call :find_uv_python
if defined PY exit /b 0
:uv_fail
>>"%LOG%" echo standalone Python route failed
echo [setup] That did not work; trying the python.org installer instead...
exit /b 0

:get_pyorg_python
echo [setup] Downloading official Python %PYVER% from python.org...
if exist "%PYINST%" goto :pyorg_install
curl.exe -L --fail --retry 3 --progress-bar -o "%PYINST%.part" "%PYURL%"
if errorlevel 1 exit /b 0
move /y "%PYINST%.part" "%PYINST%" >nul
:pyorg_install
echo [setup] Installing it privately into "%PYDIR%" - not added to PATH...
start "" /wait "%PYINST%" /quiet InstallAllUsers=0 TargetDir="%PYDIR%" Include_launcher=0 InstallLauncherAllUsers=0 Include_test=0 Include_doc=0 Include_dev=0 Include_tcltk=1 Include_pip=1 PrependPath=0 Shortcuts=0 AssociateFiles=0 CompileAll=0
call :try_python "%PYDIR%\python.exe" pyorg
if defined PY exit /b 0
set "PYLOG="
for /f "delims=" %%L in ('dir /b /o-d "%TEMP%\Python*.log" 2^>nul') do if not defined PYLOG set "PYLOG=%TEMP%\%%L"
if not defined PYLOG exit /b 0
>>"%LOG%" echo --- last lines of the newest Python setup log ---
powershell.exe -NoProfile -Command "Get-Content -LiteralPath $env:PYLOG -Tail 40" >>"%LOG%" 2>&1
exit /b 0


rem ======================================================== messages
:not_extracted
echo The other files are missing. You probably opened this from inside the zip.
echo Right-click the zip file, choose "Extract All...", then run this file
echo from the extracted folder.
goto :fail

:not_x64
echo This builder needs 64-bit x64 Windows. This PC reports: %PROCESSOR_ARCHITECTURE%
goto :fail

:old_windows
echo curl.exe or tar.exe was not found. Windows 10 version 1809 or newer is required.
goto :fail

:pyfail
echo.
echo Could not get a working Python for the build, even after three methods.
echo Please send launcher.log from this folder; it says what each method reported.
goto :fail

:fail
echo.
echo ==================================================================
echo   The build stopped. Details are in launcher.log and, if it got
echo   that far, build.log - both next to this file.
echo   Running this file again resumes with the downloads already done.
echo ==================================================================
pause
endlocal
exit /b 1
