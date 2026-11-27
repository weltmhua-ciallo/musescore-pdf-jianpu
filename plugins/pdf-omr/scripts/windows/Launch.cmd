@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 2
chcp 65001 >nul
set "PYTHONUTF8=1"
set "python_bin=%ETHNIC_OMR_PYTHON%"
if not defined python_bin if exist runtime-python.txt set /p "python_bin="<runtime-python.txt
if defined python_bin goto configured
where py.exe >nul 2>&1
if errorlevel 1 goto fallback
py.exe -3 windows_tool.py "%~n0"
goto done
:fallback
where python.exe >nul 2>&1
if errorlevel 1 goto missing
python.exe windows_tool.py "%~n0"
goto done
:configured
"%python_bin%" windows_tool.py "%~n0"
goto done
:missing
echo Install Python 3 with Tcl/Tk, then open this tool again.
cmd /c exit 2
:done
set "result=%errorlevel%"
popd
pause
exit /b %result%
