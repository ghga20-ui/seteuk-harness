# -*- coding: utf-8 -*-
"""설치 프로그램 검증. 모두 가짜 사용자 폴더에서 돌리므로 실제 설정은 바뀌지 않는다."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import install  # noqa: E402
import prepare_activity  # noqa: E402
import setup_guard  # noqa: E402

NAME = "seteuk-harness"


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "홍 길동"
    (folder / ".gemini").mkdir(parents=True)
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(folder))
    for key in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.delenv(key, raising=False)
    return folder


def run(*args):
    done = subprocess.run([sys.executable, "-I", str(REPO / "scripts" / "install.py"), *args], capture_output=True, timeout=120)
    return done.returncode, done.stdout.decode("utf-8") + done.stderr.decode("utf-8", "replace")


def test_install_update_and_remove(home):
    (home / ".claude").mkdir()
    (home / ".codex").mkdir()
    own = {"hooks": {"PreToolUse": [{"matcher": "X", "hooks": [{"type": "command", "command": "기존 훅"}]}]}}
    codex = home / ".codex" / "hooks.json"
    codex.write_text(json.dumps(own, ensure_ascii=False), encoding="utf-8")

    code, out = run()
    assert code == 0, out
    claude, shared = home / ".claude" / "skills" / NAME, home / ".agents" / "skills" / NAME
    wiki = home / f".{NAME}" / "wiki"
    for skill in (claude, shared):
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        assert f"- 성장 기록 폴더: `{wiki.as_posix()}`" in text
        assert not (skill / "scripts" / "tests").exists()
        assert (skill / "examples").is_dir()
    for app in ("Claude", "ChatGPT(Codex)", "Antigravity"):
        assert f"- {app}: " in out.split("사용자에게 알릴 다음 할 일")[1]
    assert setup_guard.registered("codex") and setup_guard.registered("antigravity")

    # 업데이트: 승인한 훅 설정과 성장 기록은 그대로, 사용자가 고친 파일은 따로 남는다
    approved = codex.read_bytes()
    (wiki / "성장" / "문체관찰.md").write_text("승인한 규칙", encoding="utf-8")
    (shared / "wiki" / "규칙정본.md").write_text("내가 고친 규칙", encoding="utf-8")
    code, out = run()
    assert code == 0 and "직접 고친 파일 1개" in out
    assert codex.read_bytes() == approved
    assert (wiki / "성장" / "문체관찰.md").read_text(encoding="utf-8") == "승인한 규칙"
    kept = list((home / f".{NAME}" / "이전 파일").rglob("규칙정본.md"))
    assert [k.read_text(encoding="utf-8") for k in kept] == ["내가 고친 규칙"]
    assert (shared / "wiki" / "규칙정본.md").read_bytes() == (REPO / "wiki" / "규칙정본.md").read_bytes()

    (shared / "내 메모.txt").write_text("지우면 안 됨", encoding="utf-8")
    code, out = run("remove")
    assert code == 0, out
    assert not claude.exists()
    assert [p.name for p in shared.iterdir()] == ["내 메모.txt"]
    assert json.loads(codex.read_text(encoding="utf-8")) == own
    assert (wiki / "성장" / "문체관찰.md").is_file()


def test_leaves_git_folder_and_links_alone(home, tmp_path):
    mine = home / ".claude" / "skills" / NAME
    (mine / ".git").mkdir(parents=True)
    (mine / "SKILL.md").write_text("개발 중", encoding="utf-8")
    link = home / ".gemini" / "config" / "skills" / NAME
    link.parent.mkdir(parents=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(mine), str(link))
    else:
        link.symlink_to(mine, target_is_directory=True)
    for args in ((), ("remove",)):
        code, out = run(*args)
        assert code == 0, out
        assert sorted(p.name for p in mine.iterdir()) == [".git", "SKILL.md"]
        assert (mine / "SKILL.md").read_text(encoding="utf-8") == "개발 중"
        assert os.path.samefile(link, mine)
    assert not (home / ".gemini" / "config" / "hooks.json").exists()


def test_old_copy_keeps_its_growth_records(home):
    """git이나 zip으로 받아 쓰던 폴더의 성장 기록을 새 자리로 옮겨 적는다."""
    old = home / ".gemini" / "config" / "skills" / NAME
    (old / "wiki" / "성장").mkdir(parents=True)
    (old / "SKILL.md").write_text("예전 판", encoding="utf-8")
    (old / "wiki" / "성장" / "규칙개정.md").write_text("예전 기록", encoding="utf-8")
    code, out = run()
    assert code == 0, out
    assert (home / f".{NAME}" / "wiki" / "성장" / "규칙개정.md").read_text(encoding="utf-8") == "예전 기록"
    assert "세특 하네스" in (old / "SKILL.md").read_text(encoding="utf-8")  # 쓰던 자리를 새것으로 바꾼다
    assert not (home / ".agents").exists()


def test_personal_records_are_never_distributed(home, tmp_path, monkeypatch):
    source = tmp_path / "source"
    for name in install.FILES:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes((REPO / name).read_bytes())
    for name in ("규칙.md", "성장/_템플릿.md", "성장/내 기록.md", "활동이력/활동.md"):
        (source / "wiki" / name).parent.mkdir(parents=True, exist_ok=True)
        (source / "wiki" / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(install, "SOURCE", source)
    assert {n for n in install.program() if n.startswith("wiki/")} == {"wiki/규칙.md", "wiki/성장/_템플릿.md"}


def test_register_repairs_entry_pointing_to_missing_files(home, tmp_path):
    (home / ".codex").mkdir()
    path = home / ".codex" / "hooks.json"
    dead = f'python -I "{(tmp_path / "없는 곳" / setup_guard.HOOK_NAME).as_posix()}"'
    group = {"matcher": "Bash", "hooks": [{"type": "command", "command": dead}]}
    path.write_text(json.dumps({"hooks": {"PreToolUse": [group]}}, ensure_ascii=False), encoding="utf-8")
    assert not setup_guard.registered("codex")
    assert setup_guard.main(["register", "--host", "codex"]) == 0
    groups = json.loads(path.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert len(groups) == 1 and setup_guard.registered("codex")


def test_check_tells_whether_only_approval_is_left(home, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup_guard.tempfile, "gettempdir", lambda: str(tmp_path))
    setup_guard.main(["check"])
    assert "register --host codex" in capsys.readouterr().out
    setup_guard.main(["register", "--host", "codex"])
    capsys.readouterr()
    setup_guard.main(["check"])
    out = capsys.readouterr().out
    assert "register --host codex" not in out and "설정 > Hooks" in out


def test_installer_scripts_keep_their_line_endings():
    cmd, sh = (REPO / "docs" / "install.cmd").read_bytes(), (REPO / "docs" / "install.sh").read_bytes()
    assert cmd.isascii() and cmd.count(b"\n") == cmd.count(b"\r\n")
    assert b"\r" not in sh


def test_practice_material_columns_are_suggested():
    folder = REPO / "examples" / "환경 문제 해결 제안서 쓰기"
    details = [{"roles": roles, "열목록": prepare_activity._inspect_xlsx_headers(folder / f"{name}.xlsx", "1반")}
               for name, roles in (("제안서 답안", ["answer"]), ("제안서 채점표", ["population", "evaluation"]))]
    got = prepare_activity._suggest_columns(details)
    assert got["총점"]["이름"].startswith("합계") and got["답안"]["이름"] == "답안"
    assert [c["이름"].split("(")[0].strip() for c in got["요소"]] == ["문제 분석", "해결 방안", "글 구성"]
