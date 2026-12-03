@echo off
rem Blocks until Neo4j's Bolt port (7687) is accepting connections.
echo Waiting for Neo4j on port 7687...
:loop
netstat -ano | findstr /R /C:":7687 .*LISTENING" >nul && goto ready
timeout /t 2 /nobreak >nul
goto loop
:ready
echo Neo4j is up.
