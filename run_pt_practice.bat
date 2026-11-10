@echo off
rem Windows XP and later. Needs Python 3.4+ (3.4.4 is the last version that runs on XP).
set PY=C:\Python34\pythonw.exe
if not exist "%PY%" set PY=pythonw.exe
start "" "%PY%" "%~dp0pt_practice.py" %*
