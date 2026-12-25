# -*- coding: utf-8 -*-
"""개인정보 훅의 실행 파일·점검·등록 도구 검증."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import setup_guard  # noqa: E402

LAUNCHER = SCRIPTS / "pii_guard.cmd"


def _shells():
    if os.name != "nt":
        return [["sh", "-c"], *([["bash", "-c"]] if shutil.which("bash") else [])]
    return [["powershell", "-NoProfile", "-Command"]]


def _launch(shell, payload, env=None):
    quoted = f'"{LAUNCHER.as_posix()}"'
    command = f"& {quoted}" if os.name == "nt" else quoted
    proc = subprocess.run([shutil.which(shell[0]), *shell[1:], command], env=env, capture_output=True,
                          input=json.dumps(payload, ensure_ascii=False).encode("utf-8"), timeout=60)
    return json.loads(proc.stdout.decode("utf-8"))


@pytest.mark.parametrize("shell", _shells(), ids=lambda s: s[0])
def test_launcher_blocks_canary_and_fails_closed(shell, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup_guard.tempfile, "gettempdir", lambda: str(tmp_path))
    assert setup_guard.main(["check"]) == 0
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    canary = re.search(r"점검 파일: (.+)", capsys.readouterr().out).group(1)
    assert setup_guard.OPEN_NOTICE in Path(canary).read_text(encoding="utf-8")

    def read(path):
        return {"tool_name": "Read", "tool_input": {"file_path": str(path)}, "cwd": str(tmp_path)}

    denied = _launch(shell, read(canary))["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny" and "로컬 전용" in denied["permissionDecisionReason"]
    assert _launch(shell, read(tmp_path / "a.md")) == {}
    # 준비 명령을 아직 실행하지 않은 작업 폴더의 원본도 막는다(--skill 전달 확인)
    assert "deny" in json.dumps(_launch(shell, read(tmp_path / "답안.xlsx")))

    # 파이썬을 찾지 못하면 통과가 아니라 차단. 설치 프로그램이 받은 전용 파이썬도 없는 상황으로 만든다
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    if os.name == "nt":
        # py.exe가 C:\Windows에 설치된 PC도 있어 System32만 남긴다
        env = {**os.environ, "PATH": os.path.join(os.environ["SystemRoot"], "System32")}
    else:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (bin_dir / "dirname").symlink_to(shutil.which("dirname"))
        env = {**os.environ, "PATH": str(bin_dir)}
    denied = _launch(shell, read(tmp_path / "a.md"), env)["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny" and "파이썬" in denied["permissionDecisionReason"]


def test_launcher_is_lf_and_matches_skill_frontmatter():
    assert b"\r" not in LAUNCHER.read_bytes()
    front = (SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
    assert "scripts/pii_guard.cmd" in front and "onFailure: block" in front
    assert setup_guard.MATCHERS["claude"] in front


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
def test_register_keeps_existing_settings_and_is_idempotent(host, tmp_path, monkeypatch):
    path = tmp_path / "conf" / "hooks.json"
    monkeypatch.setattr(setup_guard, "config_path", lambda _host: path)
    path.parent.mkdir()
    other = {"matcher": "X", "hooks": [{"type": "command", "command": "기존 훅"}]}
    before = {"other": {"PreToolUse": [other]}} if host == "antigravity" else {
        "model": "m", "hooks": {"PreToolUse": [other], "Stop": [other]}}
    path.write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")

    assert setup_guard.main(["register", "--host", host]) == 0
    after = json.loads(path.read_text(encoding="utf-8"))
    backup = path.with_name("hooks.json.seteuk-backup")
    assert json.loads(backup.read_text(encoding="utf-8")) == before
    if host == "antigravity":
        added = after.pop("seteuk-pii-guard")["PreToolUse"][0]
    else:
        assert after["hooks"]["PreToolUse"][0] == other  # 기존 항목의 순서를 지킨다
        added = after["hooks"]["PreToolUse"].pop()
    assert after == before
    assert "pii_guard_hook.py" in added["hooks"][0]["command"]
    assert added["matcher"] == setup_guard.MATCHERS[host]

    once = path.read_bytes()
    assert setup_guard.main(["register", "--host", host]) == 0
    assert path.read_bytes() == once


def test_register_creates_missing_file_and_refuses_broken_json(tmp_path, monkeypatch):
    path = tmp_path / "new" / "hooks.json"
    monkeypatch.setattr(setup_guard, "config_path", lambda _host: path)
    assert setup_guard.main(["register", "--host", "codex"]) == 0
    assert json.loads(path.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    for broken in ("{ 깨짐", "[]", '{"hooks": []}'):
        path.write_text(broken, encoding="utf-8")
        assert setup_guard.main(["register", "--host", "codex"]) == 1
        assert path.read_text(encoding="utf-8") == broken


def test_practice_material_is_fictional_and_ready_to_use():
    """연습용 자료에는 정해 둔 가상 학생만 있고, 답안 열을 자동으로 알아볼 수 있어야 한다."""
    from openpyxl import load_workbook
    folder = SCRIPTS.parent / "examples" / "환경 문제 해결 제안서 쓰기"
    fictional = {"강가상", "김연습", "나견본", "도모의", "문시범", "박표본", "신가공", "윤허구"}
    rows = {}
    for path in folder.iterdir():
        assert path.name in {"제안서 답안.xlsx", "제안서 채점표.xlsx"}
        rows[path.stem] = list(load_workbook(path)["1반"].iter_rows(values_only=True))
    assert rows["제안서 답안"][0] == ("학번", "이름", "답안")
    assert {r[1] for r in rows["제안서 채점표"][1:]} == fictional
    assert fictional - {r[1] for r in rows["제안서 답안"][1:]} == {"윤허구"}  # 미제출 예시
