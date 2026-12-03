@echo off
setlocal
echo Stopping Neo4j (7687), backend (8000) and frontend (8080)...

for %%P in (8000 8080 7687 7474) do (
    for /f "tokens=5" %%I in ('netstat -ano ^| findstr /R /C:":%%P .*LISTENING"') do (
        taskkill /PID %%I /T /F >nul 2>nul
    )
)

echo Done.
timeout /t 2 >nul
endlocal
