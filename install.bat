@echo off
setlocal EnableExtensions
title 3D Offset - Fusion 360 Add-In Installer

rem ============================================================================
rem  Installs the "jamesjp thailand - 3D Offset" Fusion 360 add-in for the
rem  current Windows user. Double-click to run.
rem  Portable: copy this whole folder to any PC / user and run this file - it
rem  installs into that user's own AppData, so no admin rights are needed.
rem ============================================================================

set "SRC=%~dp0"
set "ADDINS=%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns"
set "DEST=%ADDINS%\jamesjp_thailand_3d_offset"

echo.
echo   Installing : jamesjp thailand - 3D Offset
echo   From       : %SRC%
echo   To         : %DEST%
echo.

if not exist "%ADDINS%" mkdir "%ADDINS%"

robocopy "%SRC%." "%DEST%" /E /NFL /NDL /NJH /NJS /NP /XF "install.bat" "uninstall.bat" /XD "__pycache__" >nul

if errorlevel 8 (
  echo   *** INSTALL FAILED ***  robocopy error %errorlevel%
  echo   Make sure Fusion 360 is installed, then try again.
  echo.
  pause
  exit /b 1
)

echo   Done. The add-in is installed.
echo.
echo   Next, in Fusion 360:
echo     1. Press Shift+S to open the Add-Ins dialog.
echo     2. Open the Add-Ins tab and select "3D Offset".
echo     3. Click Run.  Tip: tick "Run on Startup" to load it automatically.
echo.
echo   The "3D Offset" button then appears in the SOLID - CREATE panel.
echo.
pause
endlocal
