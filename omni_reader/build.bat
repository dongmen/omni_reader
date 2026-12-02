@echo off
REM OmniReader 构建脚本
REM 必须使用安装了 PyQt6 的 venv Python 来打包
REM 否则会出现 ModuleNotFoundError: No module named 'PyQt6'

cd /d "%~dp0"

REM 优先使用项目内 venv（需已安装 PyQt6），找不到则回退到 PATH 上的 python
set "PYTHON=%~dp0venv\Scripts\python.exe"
set "PYINSTALLER=%~dp0venv\Scripts\pyinstaller.exe"
if not exist "%PYTHON%" set "PYTHON=python"
if not exist "%PYINSTALLER%" set "PYINSTALLER=pyinstaller"

echo ========================================
echo  OmniReader Build Script
echo  Python: %PYTHON%
echo ========================================

REM 验证 PyQt6 可用
%PYTHON% -c "import PyQt6; print('PyQt6 OK:', PyQt6.__file__)" || (
    echo ERROR: PyQt6 not found in this Python environment!
    echo Please install: pip install PyQt6
    pause
    exit /b 1
)

REM 清理旧构建
if exist dist rmdir /s /q dist
if exist build rmdir /s /q build

REM 执行打包
%PYINSTALLER% build.spec --noconfirm

if %errorlevel% neq 0 (
    echo.
    echo BUILD FAILED!
    pause
    exit /b 1
)

echo.
echo ========================================
echo  Build complete!
echo  Output: dist\OmniReader\
echo  Run:   dist\OmniReader\OmniReader.exe
echo ========================================
pause
