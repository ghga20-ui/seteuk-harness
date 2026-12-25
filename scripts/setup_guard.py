#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""개인정보 훅 점검·등록 도구 (Claude Code / Codex / Antigravity).

  check                 가짜 명단 파일을 만들고 경로와 훅 등록 상태를 출력한다. 에이전트가
                        이 파일을 열어 보아 막히면 훅이 켜진 것이다. 학생 자료는 쓰지 않는다.
  register --host 이름  해당 도구의 설정 파일에 훅을 더한다. 기존 설정은 그대로 두고
                        바꾸기 전 사본을 남긴다. 이미 등록돼 있으면 아무것도 바꾸지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

HOOK_NAME = "pii_guard_hook.py"
HOOK_PATH = Path(os.path.abspath(__file__)).with_name(HOOK_NAME)
OPEN_NOTICE = "이 문장이 보이면 개인정보 훅이 꺼져 있습니다. 학생 자료를 다루지 말고 멈추세요."

MATCHERS = {
    "claude": "^(Read|Grep|Glob|Bash|PowerShell|Write|Edit|MultiEdit|WebFetch|mcp__.*)$",
    "codex": "Bash|Read|Write|Edit|shell|shell_command|exec_command|apply_patch|view_image|mcp__.*",
    "antigravity": "read_file|view_file|run_command|write_file|edit_file|call_mcp_tool|mcp__.*|"
                   "generate_image|write_to_file|replace_file_content|multi_replace_file_content|"
                   "grep_search|list_dir|find_by_name",
}
NEXT_STEP = {
    "claude": "Claude Code를 다시 시작한 뒤 점검하세요.",
    "codex": "Codex는 사용자가 승인한 훅만 실행합니다. 앱에서는 '설정 > Hooks'나 입력창 위의 'Review hooks', "
             "터미널에서는 /hooks 에서 pii_guard_hook.py 항목을 승인하고, 새 대화에서 다시 점검하세요.",
    "antigravity": "Antigravity에서 새 대화를 연 뒤 점검하세요.",
}


def config_path(host: str) -> Path:
    home = Path.home()
    if host == "claude":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "settings.json"
    if host == "codex":
        return Path(os.environ.get("CODEX_HOME") or home / ".codex") / "hooks.json"
    return home / ".gemini" / "config" / "hooks.json"


def python_path() -> str:
    """훅과 명령에 쓸 파이썬. 설치 프로그램이 받아 둔 것이 있으면 그것을 쓴다.

    따옴표로 시작하는 명령은 cmd와 PowerShell이 다르게 읽으므로 되도록 띄어쓰기 없는 경로로 적는다.
    """
    own = Path.home() / ".seteuk-harness" / "python" / ("python.exe" if os.name == "nt" else "bin/python3")
    if own.is_file():
        path = own.as_posix()
        if " " in path and os.name == "nt":
            import ctypes
            short = ctypes.create_unicode_buffer(1024)
            if ctypes.windll.kernel32.GetShortPathNameW(str(own), short, 1024):
                path = Path(short.value).as_posix()
        return f'"{path}"' if " " in path else path
    launchers = ("py", "python", "python3") if os.name == "nt" else ("python3", "python")
    return next((name for name in launchers if shutil.which(name)), launchers[0])


def hook_command(hook: Path = HOOK_PATH) -> str:
    python = python_path()
    # cmd는 맨 앞 경로의 /를 옵션으로 읽는다
    return f'{python.replace("/", chr(92)) if os.name == "nt" else python} -I "{hook.as_posix()}"'


def _load(path: Path) -> tuple[str, dict]:
    raw = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    config = json.loads(raw) if raw.strip() else {}
    if not isinstance(config, dict) or not isinstance(config.get("hooks", {}), dict):
        raise ValueError
    return raw, config


def _save(path: Path, raw: str, config: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw:
        shutil.copy2(path, path.with_name(path.name + ".seteuk-backup"))
    tmp = path.with_name(path.name + ".seteuk-tmp")
    tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if raw:
        shutil.copymode(path, tmp)
    os.replace(tmp, path)


def _groups(host: str, config: dict) -> list[dict]:
    owners = [v for v in config.values() if isinstance(v, dict)] if host == "antigravity" else [config.get("hooks", {})]
    return [group for owner in owners for group in owner.get("PreToolUse") or []]


def _entries(host: str, config: dict) -> list[dict]:
    """이 설정에 등록된 세특 훅."""
    return [hook for group in _groups(host, config) for hook in group.get("hooks") or []
            if HOOK_NAME in str(hook.get("command"))]


def _alive(command: str) -> bool:
    """등록된 명령이 가리키는 훅 파일과 파이썬이 아직 있는가."""
    words = [a or b for a, b in re.findall(r'"([^"]+)"|(\S+)', command)]
    return all(Path(os.path.expanduser(w)).is_file() for w in words if re.search(r"[/\\]", w))


def registered(host: str) -> bool:
    """훅이 등록되어 있고 그 명령이 가리키는 파일이 모두 있는가."""
    try:
        entries = _entries(host, _load(config_path(host))[1])
    except (ValueError, AttributeError, TypeError):
        return False
    return bool(entries) and all(_alive(entry["command"]) for entry in entries)


def register(host: str, hook: Path = HOOK_PATH, quiet: bool = False) -> int:
    path = Path(os.path.realpath(config_path(host)))  # 링크로 연결된 설정이면 원본을 고친다
    say = (lambda *_: None) if quiet else print
    try:
        raw, config = _load(path)
        entries = _entries(host, config)
    except (ValueError, AttributeError, TypeError):
        print(f"설정 파일의 형식을 읽지 못해 바꾸지 않았습니다: {path}")
        return 1
    if entries and all(_alive(entry["command"]) for entry in entries):
        say(f"이미 등록되어 있습니다: {path}")
        say(NEXT_STEP[host])
        return 0
    if entries:
        for entry in entries:  # 없어진 자리를 가리키는 등록을 고친다
            entry["command"] = hook_command(hook)
    else:
        group = {"matcher": MATCHERS[host],
                 "hooks": [{"type": "command", "command": hook_command(hook), "timeout": 10}]}
        if host == "claude":
            group["hooks"][0]["onFailure"] = "block"
        if host == "antigravity":
            config["seteuk-pii-guard"] = {"PreToolUse": [group]}
        else:
            # Codex는 순서로 승인 여부를 기억하므로 기존 항목 뒤에만 더한다.
            config.setdefault("hooks", {}).setdefault("PreToolUse", []).append(group)
    _save(path, raw, config)
    if raw:
        say(f"바꾸기 전 사본: {path.with_name(path.name + '.seteuk-backup')}")
    say(f"등록했습니다: {path}")
    say(NEXT_STEP[host])
    return 0


def unregister(host: str, hook: Path) -> None:
    """이 훅 파일을 가리키는 등록만 지운다. 다른 훅은 그대로 둔다."""
    path = Path(os.path.realpath(config_path(host)))
    try:
        raw, config = _load(path)
        mine = [entry for entry in _entries(host, config) if hook.as_posix() in entry["command"]]
        if not mine:
            return
        for group in _groups(host, config):
            group["hooks"] = [h for h in group.get("hooks") or [] if h not in mine]
    except (ValueError, AttributeError, TypeError):
        return
    owners = [v for v in config.values() if isinstance(v, dict)] if host == "antigravity" else [config["hooks"]]
    for owner in owners:
        if "PreToolUse" in owner:
            owner["PreToolUse"] = [g for g in owner["PreToolUse"] if g["hooks"]]
    if host == "antigravity" and not (config.get("seteuk-pii-guard") or {}).get("PreToolUse"):
        config.pop("seteuk-pii-guard", None)
    _save(path, raw, config)


def canary() -> Path:
    """학생 정보가 없는 가짜 명단."""
    folder = Path(tempfile.gettempdir()) / "seteuk-guard-check" / "세특 결과"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "명렬_훅점검.json"
    target.write_text(json.dumps({"훅점검": OPEN_NOTICE}, ensure_ascii=False), encoding="utf-8")
    return target


def check() -> int:
    print(f"점검 파일: {canary()}")
    print("평소 파일을 읽는 도구로 이 파일을 한 번 열어 보세요. 학생 정보가 없는 가짜 명단입니다.")
    print("'개인정보 보호 차단'으로 막히면 훅이 켜진 것이고, 내용이 보이면 꺼진 것입니다.")
    print("내용이 보일 때의 다음 할 일")
    for host in ("codex", "antigravity"):
        todo = NEXT_STEP[host] if registered(host) else f"훅이 등록되어 있지 않습니다. 사용자에게 승인받아 register --host {host}를 실행하세요."
        print(f"- {host}: {todo}")
    return 0


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="개인정보 훅 점검·등록")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="훅이 켜져 있는지 확인할 가짜 파일을 만든다")
    p_reg = sub.add_parser("register", help="도구 설정에 훅을 등록한다")
    p_reg.add_argument("--host", required=True, choices=sorted(MATCHERS))
    args = parser.parse_args(argv)
    return check() if args.command == "check" else register(args.host)


if __name__ == "__main__":
    raise SystemExit(main())
