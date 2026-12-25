:; # Runs the PII hook declared in SKILL.md. Lines starting with ":;" are for sh (macOS, Linux); the rest is for Windows cmd.
:; # When Python is missing or the hook fails, it answers "deny" instead of letting the tool run.
:; dir=$(cd "$(dirname "$0")" && pwd)
:; for python in "$HOME/.seteuk-harness/python/bin/python3" python3 python; do command -v "$python" >/dev/null 2>&1 && break; done
:; out=$("$python" -I "$dir/pii_guard_hook.py" --skill 2>/dev/null) && [ -n "$out" ] && { printf '%s\n' "$out"; exit 0; }
:; printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"\uac1c\uc778\uc815\ubcf4 \ubcf4\ud638 \ucc28\ub2e8: \ud30c\uc774\uc36c\uc744 \uc2e4\ud589\ud558\uc9c0 \ubabb\ud574 \uac1c\uc778\uc815\ubcf4 \ud6c5\uc774 \uc791\ub3d9\ud558\uc9c0 \uc54a\uc2b5\ub2c8\ub2e4. \uc0ac\uc6a9\uc790\uc5d0\uac8c Python 3.10 \uc774\uc0c1\uc744 \uc9c1\uc811 \uc124\uce58(https://www.python.org/downloads/)\ud55c \ub4a4 \uc0c8 \ub300\ud654\uc5d0\uc11c \ub2e4\uc2dc \uc2dc\uc791\ud558\ub3c4\ub85d \uc548\ub0b4\ud558\uc138\uc694."}}'; exit 0
@echo off
setlocal
set "PY=python"
where py >nul 2>nul && set "PY=py"
if exist "%USERPROFILE%\.seteuk-harness\python\python.exe" set PY="%USERPROFILE%\.seteuk-harness\python\python.exe"
%PY% -I "%~dp0pii_guard_hook.py" --skill 2>nul
if errorlevel 1 echo {"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"\uac1c\uc778\uc815\ubcf4 \ubcf4\ud638 \ucc28\ub2e8: \ud30c\uc774\uc36c\uc744 \uc2e4\ud589\ud558\uc9c0 \ubabb\ud574 \uac1c\uc778\uc815\ubcf4 \ud6c5\uc774 \uc791\ub3d9\ud558\uc9c0 \uc54a\uc2b5\ub2c8\ub2e4. \uc0ac\uc6a9\uc790\uc5d0\uac8c Python 3.10 \uc774\uc0c1\uc744 \uc9c1\uc811 \uc124\uce58(https://www.python.org/downloads/)\ud55c \ub4a4 \uc0c8 \ub300\ud654\uc5d0\uc11c \ub2e4\uc2dc \uc2dc\uc791\ud558\ub3c4\ub85d \uc548\ub0b4\ud558\uc138\uc694."}}
exit /b 0
