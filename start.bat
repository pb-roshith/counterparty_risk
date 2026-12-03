@echo off
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

rem --- Neo4j (installed via Neo4j Desktop) ---
set "NEO4J_HOME=%USERPROFILE%\.Neo4jDesktop2\Data\dbmss\dbms-14e16e59-0adf-41b5-82cc-839aa90760ff"
set "JAVA_HOME=%USERPROFILE%\.Neo4jDesktop2\Cache\runtime\zulu21.50.19-ca-jre21.0.11-win_x64"

set "NEO4J_RUNNING="
netstat -ano | findstr /R /C:":7687 .*LISTENING" >nul && set "NEO4J_RUNNING=1"

where wt >nul 2>nul
if %errorlevel%==0 (
    rem Windows Terminal: one window, one tab per server
    if defined NEO4J_RUNNING (
        echo Neo4j already running on port 7687, skipping.
        wt -w 0 new-tab --title "Backend" -d "%ROOT%\backend" cmd /k "call ..\wait-for-neo4j.bat && call ..\setup-senzing.bat && .venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000" ; new-tab --title "Frontend" -d "%ROOT%\frontend" cmd /k "npm run dev"
    ) else (
        wt -w 0 new-tab --title "Neo4j" -d "%NEO4J_HOME%" cmd /k "bin\neo4j.bat console" ; new-tab --title "Backend" -d "%ROOT%\backend" cmd /k "call ..\wait-for-neo4j.bat && call ..\setup-senzing.bat && .venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000" ; new-tab --title "Frontend" -d "%ROOT%\frontend" cmd /k "npm run dev"
    )
) else (
    rem Fallback: separate console windows
    if not defined NEO4J_RUNNING start "Neo4j" /d "%NEO4J_HOME%" cmd /k "bin\neo4j.bat console"
    start "Backend" /d "%ROOT%\backend" cmd /k "call ..\wait-for-neo4j.bat && call ..\setup-senzing.bat && .venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"
    start "Frontend" /d "%ROOT%\frontend" cmd /k "npm run dev"
)
endlocal
