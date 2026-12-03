@echo off
rem Sets up Senzing and the virtual environment. Starts nothing.
rem No setlocal here, so the settings stay in the calling window.

set "SZ_PROJECT=C:\senzing"
set "VENV=%~dp0backend\.venv"

if not exist "%SZ_PROJECT%\setupEnv.bat" (
    echo ERROR: %SZ_PROJECT%\setupEnv.bat not found
    exit /b 1
)
if not exist "%VENV%\Scripts\activate.bat" (
    echo ERROR: virtual environment not found at %VENV%
    exit /b 1
)

call "%SZ_PROJECT%\setupEnv.bat" || exit /b 1
call "%VENV%\Scripts\activate.bat" || exit /b 1
set "SENZING_INI=%SZ_PROJECT%\etc\sz_engine_config.ini"
set "SENZING_PROVIDER=senzing"
echo Senzing environment ready. VENV=%VENV%
exit /b 0
