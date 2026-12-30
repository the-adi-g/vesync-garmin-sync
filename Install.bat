@echo off
rem Double-click this file to set up the sync on Windows. Open it again to
rem update, log in again, or turn the daily sync off.
setlocal
title VeSync to Garmin
set "here=%~dp0"
set "data=%LOCALAPPDATA%\vesync-garmin"
set "app=%data%\app"

if exist "%here%pyproject.toml" goto extracted
echo Please unzip the download first: right-click it and choose "Extract All".
echo Then open Install.bat in the new folder.
goto failed

:extracted
rem A developer's checkout runs where it is. Otherwise keep a copy, so the
rem download can be deleted.
if exist "%here%.git" set "app=%here:~0,-1%"
if exist "%here%.git" goto finduv
if not exist "%app%" mkdir "%app%" || goto failed
if exist "%app%\vesync_garmin" rmdir /s /q "%app%\vesync_garmin"
xcopy /e /i /q /y "%here%vesync_garmin" "%app%\vesync_garmin" >nul || goto failed
for %%f in (pyproject.toml uv.lock README.md LICENSE THIRD_PARTY_NOTICES.md) do copy /y "%here%%%f" "%app%\" >nul || goto failed

:finduv
set "uv=%data%\uv\uv.exe"
if exist "%uv%" goto ready
set "uv=uv"
where uv >nul 2>nul && goto ready
echo Downloading uv, which installs Python and everything else this needs...
set "UV_UNMANAGED_INSTALL=%data%\uv"
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex" || goto failed
set "uv=%data%\uv\uv.exe"

:ready
echo Getting things ready. The first time takes about a minute...
"%uv%" sync --quiet --locked --no-dev --python 3.14 --project "%app%" || goto failed
echo.
"%app%\.venv\Scripts\python.exe" -m vesync_garmin setup || goto failed
pause
exit /b 0

:failed
echo.
echo Setup didn't finish. The message above says why.
pause
exit /b 1
