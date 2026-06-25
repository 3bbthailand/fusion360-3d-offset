@echo off
setlocal EnableExtensions
title 3D Offset - Fusion 360 Add-In Uninstaller

rem ============================================================================
rem  Removes the "jamesjp thailand - 3D Offset" add-in for the current Windows
rem  user. Close Fusion 360 first (or Stop the add-in in Shift+S Add-Ins).
rem ============================================================================

set "DEST=%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\jamesjp_thailand_3d_offset"

echo.
echo   Remove the "3D Offset" add-in for this user?
echo   Folder: %DEST%
echo.

if not exist "%DEST%" (
  echo   It is not installed - nothing to do.
  echo.
  pause
  exit /b 0
)

choice /m "   Delete it now"
if errorlevel 2 (
  echo   Cancelled.
  echo.
  pause
  exit /b 0
)

rmdir /s /q "%DEST%"

if exist "%DEST%" (
  echo   *** Could not remove it. Is Fusion 360 open? Close it and retry. ***
) else (
  echo   Removed. Restart Fusion 360 to finish.
)
echo.
pause
endlocal
