#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""개인정보 훅 점검·등록 도구 (Claude Code / Codex / Antigravity).

  check                 가짜 명단 파일을 만들고 경로를 출력한다. 에이전트가 이 파일을
                        열어 보아 막히면 훅이 켜진 것이다. 학생 자료는 쓰지 않는다.
  register --host 이름  해당 도구의 설정 파일에 훅을 더한다. 기존 설정은 그대로 두고
                        바꾸기 전 사본을 남긴다. 이미 등록돼 있으면 아무것도 바꾸지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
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
    "codex": "Codex는 사용자가 승인한 훅만 실행합니다. Codex 입력창에 /hooks 를 입력해 "
             "pii_guard_hook.py 항목을 승인하고, 새 대화에서 다시 점검하세요.",
    "antigravity": "Antigravity에서 새 대화를 연 뒤 점검하세요.",
}


def config_path(host: str) -> Path:
    home = Path.home()
    if host == "claude":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "settings.json"
    if host == "codex":
        return Path(os.environ.get("CODEX_HOME") or home / ".codex") / "hooks.json"
    return home / ".gemini" / "config" / "hooks.json"


def hook_command() -> str:
    launchers = ("py", "python", "python3") if os.name == "nt" else ("python3", "python")
    launcher = next((name for name in launchers if shutil.which(name)), launchers[0])
    return f'{launcher} -I "{HOOK_PATH.as_posix()}"'


def register(host: str) -> int:
    path = Path(os.path.realpath(config_path(host)))  # 링크로 연결된 설정이면 원본을 고친다
    raw = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    try:
        config = json.loads(raw) if raw.strip() else {}
        groups_owner = config if host == "antigravity" else config.setdefault("hooks", {})
        if not isinstance(groups_owner, dict):
            raise ValueError
    except (ValueError, AttributeError):
        print(f"설정 파일의 형식을 읽지 못해 바꾸지 않았습니다: {path}")
        return 1
    if HOOK_NAME in raw:
        print(f"이미 등록되어 있습니다: {path}")
        print(NEXT_STEP[host])
        return 0

    group = {"matcher": MATCHERS[host],
             "hooks": [{"type": "command", "command": hook_command(), "timeout": 10}]}
    if host == "claude":
        group["hooks"][0]["onFailure"] = "block"
    if host == "antigravity":
        config["seteuk-pii-guard"] = {"PreToolUse": [group]}
    else:
        # Codex는 순서로 승인 여부를 기억하므로 기존 항목 뒤에만 더한다.
        groups_owner.setdefault("PreToolUse", []).append(group)

    path.parent.mkdir(parents=True, exist_ok=True)
    if raw:
        backup = path.with_name(path.name + ".seteuk-backup")
        shutil.copy2(path, backup)
        print(f"바꾸기 전 사본: {backup}")
    tmp = path.with_name(path.name + ".seteuk-tmp")
    tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if raw:
        shutil.copymode(path, tmp)
    os.replace(tmp, path)
    print(f"등록했습니다: {path}")
    print(NEXT_STEP[host])
    return 0


def check() -> int:
    folder = Path(tempfile.gettempdir()) / "seteuk-guard-check" / "세특 결과"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "명렬_훅점검.json"
    target.write_text(json.dumps({"훅점검": OPEN_NOTICE}, ensure_ascii=False), encoding="utf-8")
    print(f"점검 파일: {target}")
    print("평소 파일을 읽는 도구로 이 파일을 한 번 열어 보세요. 학생 정보가 없는 가짜 명단입니다.")
    print("'개인정보 보호 차단'으로 막히면 훅이 켜진 것이고, 내용이 보이면 꺼진 것입니다.")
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
