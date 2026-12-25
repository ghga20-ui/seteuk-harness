@echo off
rem Seteuk Harness installer for Windows. Administrator rights are not needed.
rem   1. Puts the official Python (signed by the Python Software Foundation) in %USERPROFILE%\.seteuk-harness\python
rem   2. Downloads the skill from GitHub
rem   3. Runs scripts\install.py, which copies the skill and registers the privacy hook
rem Student files are never touched and nothing is uploaded.
setlocal
set "BASE=%USERPROFILE%\.seteuk-harness"
set "PY=%BASE%\python\python.exe"
set "WORK=%BASE%\tmp"
set "SYS=%SystemRoot%\System32"
set "PY_URL=https://api.nuget.org/v3-flatcontainer/python/3.13.17/python.3.13.17.nupkg"
set "PY_SHA=dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5"
set "SRC_URL=https://codeload.github.com/ghga20-ui/seteuk-harness/zip/refs/heads/master"
if defined SETEUK_SOURCE set "SRC_URL=%SETEUK_SOURCE%"

if exist "%WORK%" rmdir /s /q "%WORK%"
mkdir "%WORK%" 2>nul
if not exist "%WORK%" (set "WHY=Cannot create %WORK%" & goto fail)

if exist "%PY%" goto source
echo [1/3] Downloading Python (15 MB)
"%SYS%\curl.exe" -fsSL --retry 2 --ssl-revoke-best-effort -o "%WORK%\python.zip" "%PY_URL%"
if errorlevel 1 (set "WHY=Python download failed. Check the internet connection or whether the school network blocks api.nuget.org" & goto fail)
"%SYS%\certutil.exe" -hashfile "%WORK%\python.zip" SHA256 | "%SYS%\findstr.exe" /i "%PY_SHA%" >nul
if errorlevel 1 (set "WHY=The downloaded Python file is damaged or was changed. Run the installer again" & goto fail)
"%SYS%\tar.exe" -xf "%WORK%\python.zip" -C "%WORK%" tools
if errorlevel 1 (set "WHY=Python could not be unpacked" & goto fail)
if exist "%BASE%\python" rmdir /s /q "%BASE%\python"
move "%WORK%\tools" "%BASE%\python" >nul
if not exist "%PY%" (set "WHY=Python could not be placed in %BASE%\python" & goto fail)

:source
echo [2/3] Downloading the skill
"%SYS%\curl.exe" -fsSL --retry 2 --ssl-revoke-best-effort -o "%WORK%\skill.zip" "%SRC_URL%"
if errorlevel 1 (set "WHY=Skill download failed. Check the internet connection or whether the school network blocks github.com" & goto fail)
"%PY%" -I -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "%WORK%\skill.zip" "%WORK%\skill"
if errorlevel 1 (set "WHY=The skill could not be unpacked" & goto fail)

echo [3/3] Installing
for /d %%d in ("%WORK%\skill\*") do set "SKILL=%%d"
"%PY%" -I "%SKILL%\scripts\install.py" %*
set "CODE=%ERRORLEVEL%"
rmdir /s /q "%WORK%" 2>nul
exit /b %CODE%

:fail
echo [FAILED] %WHY%
if exist "%WORK%" rmdir /s /q "%WORK%" 2>nul
exit /b 1
