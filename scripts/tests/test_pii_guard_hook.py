# -*- coding: utf-8 -*-
"""온점 PII 가드 훅 및 pseudonymize 신규 옵션 검증."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from openpyxl import Workbook

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))
import pii_guard_hook


def _run_hook(payload: dict) -> dict:
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS_DIR / "pii_guard_hook.py")],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(proc.stdout or "{}")


def _denied(payload: dict) -> bool:
    return "deny" in json.dumps(_run_hook(payload))


def test_name_rules_apply_only_inside_seteuk_folder(tmp_path):
    plain = tmp_path / "일반"
    act = tmp_path / "활동"
    plain.mkdir()
    (act / "세특 결과").mkdir(parents=True)  # 파기 뒤처럼 작업파일이 없는 상태
    names = ("명렬.json", "검수본(실명·보관용).json", "검수.html", "확인사항.html", "세특초안.xlsx",
             "소설 비평 세특 초안.xlsx", "소설 비평 세특 확정본.xlsx", "소설 비평 세특 확정본 (1).xlsx",
             "검수diff(AI용).json")
    for name in names:
        for folder in (plain, act, act / "세특 결과"):
            (folder / name).write_text("{}", encoding="utf-8")
        read = lambda p: {"tool_name": "Read", "tool_input": {"file_path": str(p)}}
        assert not _denied(read(plain / name)), name
        assert _denied(read(act / name)), name
        assert _denied(read(act / "세특 결과" / name)), name

    def sh(cmd, cwd):
        return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd)}

    p, a = plain.as_posix(), act.as_posix()
    assert not _denied(sh("git log -- 검수.html", plain))
    assert not _denied(sh("cat 검수본.json", plain))
    assert not _denied(sh(f'cat "{p}/검수.html"', tmp_path))
    for cmd in (
        f'cat "{a}/검수.html"',
        f'cat "{a}/세특 결과/검수.html"',
        f"cat {a}/세특\\ 결과/검수.html",
        f'py -c "open(\'{a}/소설 비평 세특 확정본 (1).xlsx\')"',
        f"py x.py {a}/소설\\ 비평\\ 세특\\ 초안.xlsx",
        f'cd "{a}" && cat 검수.html',
        f'D="{a}/세특 결과"; cat "$D"/검수.html',
        'cat "$D/검수.html"',
        'cd "$D" && cat 검수.html',
        "cat ../활동/검수.html",
        f"python -c \"print(open('{a}/검수.html').read())\"",
    ):
        assert _denied(sh(cmd, plain)), cmd
    assert _denied(sh("cat 검수.html", act))

    def write(p):
        return {"tool_name": "Write", "tool_input": {"file_path": str(p), "content": "x"}}
    assert not _denied(write(plain / "검수.html"))
    assert _denied(write(act / "검수.html"))

    def code(text):
        return {"tool_name": "mcp__x__run", "tool_input": {"code": text}, "cwd": str(plain)}
    assert not _denied(code("open('검수.html')"))
    assert _denied(code(f"open('{a}/검수.html')"))


def test_blocks_sensitive_internal_files_both_hosts(tmp_path):
    (tmp_path / "세특 결과").mkdir()
    for name in (
        "명렬.json",
        "매핑.json",
        "활동준비(로컬전용).json",
        "실명초안.json",
        "검수번들.json",
        "검수본(실명·보관용).json",
        "검수.html",
        "세특초안.xlsx",
    ):
        target = str(tmp_path / name)
        ag = _run_hook({"toolCall": {"name": "read_file", "args": {"Path": target}}})
        assert ag["decision"] == "deny", f"Antigravity should deny {name}"
        cl = _run_hook({"tool_name": "Read", "tool_input": {"file_path": target}})
        assert cl["hookSpecificOutput"]["permissionDecision"] == "deny", f"Claude should deny {name}"


def test_allows_raw_scoresheet_outside_active_seteuk_and_blocks_when_active(tmp_path):
    score_xlsx = tmp_path / "수행평가 채점표.xlsx"
    score_xlsx.write_bytes(b"")
    # 활성 세특 작업파일이 없으면 허용 (일반 수업 작업 방해 금지)
    ag_free = _run_hook({"toolCall": {"name": "read_file", "args": {"Path": str(score_xlsx)}}})
    assert "decision" not in ag_free

    # 세특 작업파일(명렬.json)이 생기면 차단
    work = tmp_path / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    (work / "명렬.json").write_text("{}", encoding="utf-8")
    ag_blocked = _run_hook({"toolCall": {"name": "read_file", "args": {"Path": str(score_xlsx)}}})
    assert ag_blocked["decision"] == "deny"


def test_review_diff_requires_verified_stamp(tmp_path):
    res_dir = tmp_path / "세특 결과"
    work_dir = res_dir / "작업파일"
    work_dir.mkdir(parents=True)
    diff_path = res_dir / "검수diff(AI용).json"
    diff_path.write_text('{"변경":[]}', encoding="utf-8")

    # 스탬프 없으면 차단
    denied = _run_hook({"toolCall": {"name": "read_file", "args": {"Path": str(diff_path)}}})
    assert denied["decision"] == "deny"

    # check-review-diff 통과 스탬프 일치하면 허용
    sha = hashlib.sha256(diff_path.read_bytes()).hexdigest()
    (work_dir / ".review_diff_verified.json").write_text(
        json.dumps({"sha256": sha}), encoding="utf-8"
    )
    allowed = _run_hook({"toolCall": {"name": "read_file", "args": {"Path": str(diff_path)}}})
    assert "decision" not in allowed


def test_shell_allows_official_cli_and_blocks_bypass(tmp_path):
    work = tmp_path / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    (work / "명렬.json").write_text("{}", encoding="utf-8")

    ok = _run_hook({
        "toolCall": {
            "name": "run_command",
            "args": {"CommandLine": f'python scripts/pseudonymize.py score "채점표.xlsx" --roster "{work}\\명렬.json"'},
        },
        "cwd": str(tmp_path),
    })
    assert "decision" not in ok

    bad = _run_hook({
        "toolCall": {
            "name": "run_command",
            "args": {"CommandLine": f'Get-Content "{work}\\명렬.json"'},
        },
        "cwd": str(tmp_path),
    })
    assert bad["decision"] == "deny"

    bad_inline = _run_hook({
        "toolCall": {
            "name": "run_command",
            "args": {"CommandLine": 'python -c "import openpyxl; openpyxl.load_workbook(\'채점표.xlsx\')"'},
        },
        "cwd": str(tmp_path),
    })
    assert bad_inline["decision"] == "deny"


def test_wiki_write_blocks_tokens_and_student_ids():
    wiki_file = r"C:\Users\teacher\.claude\skills\seteuk-harness\wiki\활동이력\2026-12_테스트.md"
    bad_tok = _run_hook({
        "toolCall": {"name": "write_file", "args": {"Path": wiki_file, "Content": "학생 S-19E8 우수"}}
    })
    assert bad_tok["decision"] == "deny"

    bad_sid = _run_hook({
        "toolCall": {"name": "write_file", "args": {"Path": wiki_file, "Content": "학번 10701 우수"}}
    })
    assert bad_sid["decision"] == "deny"

    clean = _run_hook({
        "toolCall": {"name": "write_file", "args": {"Path": wiki_file, "Content": "2026-12-23 익명 통계: 58명"}}
    })
    assert "decision" not in clean


def test_pseudonymize_new_flags_and_diff_stamp(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "7반"
    ws.append(["학번", "이름", "제목", "본문", "비고 및 주요 내용"])
    ws.append(["10701", "김가상", "나의 제목", "김가상의 본문 내용입니다.", "주요 메모 내용"])
    ws.append(["10702", "이가상", "", "", ""])
    xlsx = tmp_path / "답안.xlsx"
    wb.save(xlsx)

    work = tmp_path / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    roster_p = work / "명렬.json"
    map_p = work / "매핑.json"
    tok_p = work / "토큰본.json"
    memo_p = work / "메모.json"

    for cmd in (
        ["roster", str(xlsx), "--out", str(roster_p)],
        ["issue", "--roster", str(roster_p), "--submitted-from-answers", str(xlsx), "--out", str(map_p)],
        ["answers", str(xlsx), "--roster", str(roster_p), "--mapping", str(map_p), "--title-column", "제목", "--out", str(tok_p)],
        ["memo", str(xlsx), "--roster", str(roster_p), "--mapping", str(map_p), "--column", "E", "--out", str(memo_p)],
    ):
        r = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "pseudonymize.py"), *cmd],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        assert r.returncode == 0

    tok_data = json.loads(tok_p.read_text(encoding="utf-8"))
    assert len(tok_data["items"]) == 1
    assert tok_data["items"][0]["본문"].startswith("[제목] 나의 제목\n\n")
    assert "김가상" not in tok_data["items"][0]["본문"]

    memo_data = json.loads(memo_p.read_text(encoding="utf-8"))
    assert len(memo_data["items"]) == 1
    assert memo_data["items"][0]["메모"] == "주요 메모 내용"

    # check-review-diff 스탬프 생성 확인
    diff_p = tmp_path / "세특 결과" / "검수diff(AI용).json"
    diff_p.write_text(json.dumps({"변경": []}), encoding="utf-8")
    subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "pseudonymize.py"), "check-review-diff", str(diff_p), "--roster", str(roster_p)],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    assert (work / ".review_diff_verified.json").is_file()


def test_codex_tools_are_guarded(tmp_path):
    work = tmp_path / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    (work / "명렬.json").write_text("{}", encoding="utf-8")

    # Codex exec_command reading sensitive file -> deny
    bad_cmd = _run_hook({
        "tool_name": "exec_command",
        "tool_input": {"cmd": f'Get-Content "{work}\\명렬.json"'},
        "cwd": str(tmp_path),
    })
    assert bad_cmd["hookSpecificOutput"]["permissionDecision"] == "deny"

    # Codex apply_patch writing token into wiki -> deny
    bad_patch = _run_hook({
        "tool_name": "apply_patch",
        "tool_input": {
            "patch": "*** Begin Patch\n*** Update File: C:\\Users\\teacher\\.claude\\skills\\seteuk-harness\\wiki\\활동이력\\test.md\n+학생 S-AB12 우수\n*** End Patch"
        },
    })
    assert bad_patch["hookSpecificOutput"]["permissionDecision"] == "deny"


def _skill_denied(payload: dict, project: Path) -> bool:
    """SKILL.md의 훅처럼 --skill로, 준비 명령을 아직 실행하지 않은 폴더에서 돌린다."""
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS_DIR / "pii_guard_hook.py"), "--skill"],
        input=json.dumps(payload, ensure_ascii=False), capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)}, check=True)
    return "deny" in proc.stdout


def test_skill_session_protects_folder_before_any_prepare_command(tmp_path):
    act, other = tmp_path / "활동", tmp_path / "다른 폴더"
    for folder in (act, other):
        (folder / "2반").mkdir(parents=True)
        for name in ("채점표.xlsx", "독서 답안.xlsx", "2반/10101_가나다.hwpx", "수행평가 안내.pdf", "메모.md"):
            (folder / name).write_text("x", encoding="utf-8")
    skill = act / ".claude" / "skills" / "seteuk-harness" / "wiki"
    skill.mkdir(parents=True)

    def call(tool, **args):
        return {"tool_name": tool, "tool_input": args, "cwd": str(act)}

    leaks = [
        call("Bash", command="ls"), call("Bash", command="find . -type f"), call("Bash", command="ls 2반"),
        call("PowerShell", command="Get-ChildItem -Recurse"), call("Glob", pattern="**/*"),
        call("Read", file_path=str(act / "채점표.xlsx")), call("Read", file_path=str(act / "독서 답안.xlsx")),
        call("Bash", command="cat 2반/*.hwpx"),
        call("Bash", command="python -c \"import openpyxl; openpyxl.load_workbook('독서 답안.xlsx')\""),
        call("Bash", command="python - <<'E'\nimport pandas as pd\npd.read_excel('독서 답안.xlsx')\nE"),
        call("Bash", command="python -c \"import os; print(os.listdir('.'))\""),
    ]
    allowed = [
        call("Bash", command="python scripts/prepare_activity.py scan --activity ."),
        call("Bash", command="ls .claude/skills/seteuk-harness/wiki"), call("Bash", command="git status"),
        call("PowerShell", command='Get-Content "$k/requirements.txt"'),
        call("Read", file_path=str(act / "수행평가 안내.pdf")), call("Read", file_path=str(act / "메모.md")),
        call("Read", file_path=str(other / "채점표.xlsx")), call("Bash", command=f'ls "{other.as_posix()}"'),
    ]
    for payload in leaks:
        assert _skill_denied(payload, act), payload
        assert not _denied(payload), payload  # 스킬을 부르지 않은 대화는 그대로 통과
    for payload in allowed:
        assert not _skill_denied(payload, act), payload

    # 산출 폴더의 토큰본은 열 수 있어야 한다.
    work = act / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    (work / "전사 사본.png").write_text("x", encoding="utf-8")
    assert not _skill_denied(call("Read", file_path=str(work / "전사 사본.png")), act)
    assert not _skill_denied(call("Bash", command='ls "세특 결과/작업파일"'), act)
    assert _skill_denied(call("Bash", command="ls"), act)


def test_skill_session_ignores_home_and_skill_folder(monkeypatch):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    home = Path.home()
    for wide in (home, home.parent, Path(home.anchor), SCRIPTS_DIR.parent / "seteuk-harness"):
        assert pii_guard_hook._session_root(str(wide)) is None, wide
    assert pii_guard_hook._session_root(str(home / "활동")) == home / "활동"


def test_inline_code_cannot_open_active_answers(tmp_path):
    work = tmp_path / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    (work / ".세특활동진행중.json").write_text("{}", encoding="utf-8")
    (tmp_path / "독서 답안.xlsx").write_text("x", encoding="utf-8")
    (work / "토큰본.json").write_text("{}", encoding="utf-8")

    def sh(cmd):
        return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(tmp_path)}

    for cmd in ("py -c \"import openpyxl; openpyxl.load_workbook('독서 답안.xlsx')\"",
                "py -c 'import pandas; pandas.read_excel(\"독서 답안.xlsx\")'",
                "py -c \"import glob; print(glob.glob('*.xlsx'))\"",
                "py -c \"from pathlib import Path; print(list(Path('.').iterdir()))\""):
        assert _denied(sh(cmd)), cmd
    assert not _denied(sh("py -c \"import json; print(json.load(open('세특 결과/작업파일/토큰본.json')))\""))


def _started_activity(tmp_path):
    act = tmp_path / "활동"
    work = act / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    for name in ("독서 답안.xlsx", "학습 활동지.hwpx", "평가 문항.docx", "수업 안내.pdf",
                 "나중에 넣은 자료.pdf", "응답.html"):
        (act / name).write_text("x", encoding="utf-8")
    (work / "토큰본.json").write_text("{}", encoding="utf-8")
    (work / pii_guard_hook.ACTIVITY_MARKER).write_text("{}", encoding="utf-8")
    return act, work


def test_worksheet_like_names_are_not_assumed_safe(tmp_path):
    act, work = _started_activity(tmp_path)

    def denied(name):
        return _denied({"tool_name": "Read", "tool_input": {"file_path": str(act / name)}})

    for name in ("학습 활동지.hwpx", "평가 문항.docx", "응답.html", "독서 답안.xlsx"):
        assert denied(name), name
    assert not denied("수업 안내.pdf")

    # 준비가 끝나면 교사가 '참고'로 정한 파일이 열린다. 역할이 없는 파일은 그대로 막는다.
    (work / pii_guard_hook.LOCAL_MANIFEST).write_text(json.dumps({"자료배정": [
        {"경로": ["학습 활동지.hwpx"], "roles": ["reference"]},
        {"경로": ["수업 안내.pdf"], "roles": ["answer"]},
        {"경로": ["평가 문항.docx"], "roles": []},
    ]}, ensure_ascii=False), encoding="utf-8")
    assert not denied("학습 활동지.hwpx")
    for name in ("수업 안내.pdf", "평가 문항.docx", "나중에 넣은 자료.pdf"):
        assert denied(name), name


def test_shell_detours_are_blocked(tmp_path):
    act, _work = _started_activity(tmp_path)
    outside = tmp_path / "밖"
    outside.mkdir()
    out = outside.as_posix()

    def sh(cmd):
        return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(act)}

    for cmd in ("cmd /c dir", 'cmd.exe /c "dir /b"', "bash -c 'ls'", "(Get-ChildItem).Name", "$x = gci; $x",
                'powershell -NoProfile -Command "Get-ChildItem"',
                f'cp "독서 답안.xlsx" "{out}"', f'Copy-Item "독서 답안.xlsx" -Destination "{out}"',
                f'mv *.xlsx "{out}/"', 'python scripts/extract_sources.py "독서 답안.xlsx"'):
        assert _denied(sh(cmd)), cmd
    for cmd in (f'cp "세특 결과/작업파일/토큰본.json" "{out}"', 'mv "독서 답안.xlsx" "2반 답안.xlsx"',
                f'cp "{out}/x.txt" .', "cmd /c ver"):
        assert not _denied(sh(cmd)), cmd
