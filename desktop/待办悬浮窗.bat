@echo off
rem LitLib todo floating window - double-click me (spawns detached; console flashes <1s)
start "" /min python "%~dp0launcher.py" --bootstrap --float
