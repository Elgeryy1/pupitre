@echo off
rem Pide permiso de administrador y lanza preparar.ps1, que esta al lado.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File \"%~dp0preparar.ps1\" ARGUMENTO'"
