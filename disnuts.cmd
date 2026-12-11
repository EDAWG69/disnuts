@echo off
rem Run Disnuts from source (developers). Normal users run dist\disnuts.exe instead.
"%~dp0.venv\Scripts\python.exe" "%~dp0run_disnuts.py" %*
