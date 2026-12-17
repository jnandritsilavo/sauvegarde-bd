@echo off
rem Double-cliquez sur ce fichier pour installer SauvegardeBD (sans droits administrateur).
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer.ps1" %*
echo.
pause
