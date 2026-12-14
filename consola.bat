@echo off
rem Jarvis en la terminal, sin ventana: util para ver errores.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m jarvis --consola %*
pause
