@echo off
cd /d "%~dp0\.."
echo Starting Agent Bus HTTP Server + Live Monitor UI (http://127.0.0.1:8765/) ...
start "" http://127.0.0.1:8765/
python server.py --http
pause
