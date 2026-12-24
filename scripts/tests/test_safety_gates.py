# -*- coding: utf-8 -*-
"""문서가 약속한 안전장치가 실제로 작동하는지 확인한다(합성 데이터만 사용)."""
import json
from pathlib import Path
import subprocess
import sys

from openpyxl import Workbook
import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import pii_guard_hook as hook
import prepare_activity
from pseudonymize import build_review_bundle, detect_stale_artifacts
from verify_seteuk import byte_limit, check_text, validate_pair_spans

TOKEN = "S-AB12"
ANSWER = "처음에는 귀찮았지만 상인의 손을 보고 생각이 바뀌었다."
DRAFT = "성찰 글쓰기에서 상인의 노동을 새롭게 이해함."


# ── 훅 ──

@pytest.fixture
def activity(tmp_path):
    root = tmp_path / "활동"
    work = root / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    for name in ("명렬.json", "매핑.json", "토큰본.json"):
        (work / name).write_text("{}", encoding="utf-8")
    for name in ("성적.xlsx", "수행평가 안내.hwpx", "10101_김가상.hwpx"):
        (root / name).write_bytes(b"")
    return root


def ask(tool, cwd="", **args):
    return hook.evaluate({"tool_name": tool, "tool_input": args, "cwd": str(cwd)})


@pytest.mark.parametrize("command", [
    "Get-Content '{w}/명렬.json'",
    "cat 명*.json",
    "cat *.json",
    "py scripts/pseudonymize.py detect --dir . ; awk 1 명렬.json",
    "py scripts/pseudonymize.py detect --dir . && awk 1 명*.json",
    "py scripts/pseudonymize.py detect --dir . | cat - 명렬.json",
    "py scripts/pseudonymize.py --x \"$(cat 명렬.json)\"",
    "py -I -c \"print(open('명렬.json').read())\"",
    "echo pseudonymize.py; cat 명렬.json",
    "cd '{r}' && awk 1 성적.xlsx",
    "grep -r 가 .",
    "rg 가",
    "ls '{r}'",
    "cd '{r}'; ls",
    "Get-ChildItem '{r}'",
])
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_shell_routes_to_private_files_are_blocked(activity, tool, command):
    work = activity / "세특 결과" / "작업파일"
    text = command.replace("{w}", work.as_posix()).replace("{r}", activity.as_posix())
    assert ask(tool, cwd=work, command=text)


@pytest.mark.parametrize("command", [
    "py scripts/pseudonymize.py roster '성적.xlsx' --out '{w}/명렬.json'",
    "cd '{r}' && py -X utf8 'C:/x y/scripts/pseudonymize.py' detect --dir . 2>&1 | tail -3",
    "& python \"scripts/verify_seteuk.py\" a.json --roster '{w}/명렬.json'",
    "cat '{w}/토큰본.json'",
    "ls '{w}'",
    "cat '{r}/수행평가 안내.hwpx'",
    "cp '{r}/성적.xlsx' '{r}/백업.xlsx'",
    "git status",
])
def test_normal_work_is_not_blocked(activity, command):
    work = activity / "세특 결과" / "작업파일"
    text = command.replace("{w}", work.as_posix()).replace("{r}", activity.as_posix())
    assert ask("Bash", cwd=SCRIPTS, command=text) is None


def test_glob_grep_and_external_tools_are_guarded(activity):
    work = activity / "세특 결과" / "작업파일"
    assert ask("Glob", path=str(activity), pattern="**/*")
    assert ask("Glob", cwd=activity.parent, pattern="활동/*.hwpx")
    assert ask("Glob", path=str(work), pattern="*.json") is None
    assert ask("Grep", path=str(work), pattern=".")
    assert ask("Grep", path=str(work), pattern=".", glob="명렬.json")
    assert ask("Grep", path=str(work), pattern=".", glob="토큰본*.json") is None
    assert ask("mcp__kordoc__parse_document", file_path=str(activity / "성적.xlsx"))
    assert ask("mcp__kordoc__parse_document", file_path=str(activity / "수행평가 안내.hwpx")) is None


def test_local_review_server_is_closed_to_ai_but_openable_for_teacher():
    url = "http://127.0.0.1:5000/?token=seteuk-" + "a" * 32
    assert ask("Bash", command=f"curl '{url}'")
    assert ask("mcp__x__navigate", url=url)
    assert ask("PowerShell", command=f"Start-Process '{url}'") is None
    assert ask("Bash", command="curl 'http://localhost:8888/?token=abc'") is None


def test_teacher_assigned_roles_decide_after_preparation(activity):
    work = activity / "세특 결과" / "작업파일"
    (activity / "우리반.xlsx").write_bytes(b"")
    (activity / "참고.xlsx").write_bytes(b"")
    (work / hook.LOCAL_MANIFEST).write_text(json.dumps({"자료배정": [
        {"경로": ["우리반.xlsx"], "roles": ["evaluation"]},
        {"경로": ["참고.xlsx"], "roles": ["reference"]},
    ]}, ensure_ascii=False), encoding="utf-8")
    assert ask("Read", file_path=str(activity / "우리반.xlsx"))
    assert ask("Read", file_path=str(activity / "참고.xlsx")) is None


def test_folder_is_guarded_from_first_command_until_destroy(tmp_path):
    raw = tmp_path / "성적.xlsx"
    Workbook().save(raw)
    assert ask("Read", file_path=str(raw)) is None  # 세특과 무관한 폴더
    prepare_activity.main(["status", "--activity", str(tmp_path)])
    assert ask("Read", file_path=str(raw))
    assert [p.name for p in detect_stale_artifacts(tmp_path)] == [hook.ACTIVITY_MARKER]
    assert prepare_activity.ACTIVITY_MARKER_NAME == hook.ACTIVITY_MARKER


def test_unreadable_payload_does_not_open_the_gate():
    for raw, denied in (('{"tool_name": "Bash", 명렬.json', True), ('{"x": ', False)):
        out = subprocess.run([sys.executable, "-I", str(SCRIPTS / "pii_guard_hook.py")],
                             input=raw, capture_output=True, text=True, encoding="utf-8").stdout
        assert ("deny" in out) is denied


# ── 짝 실재 ──

def codes(pair, answer=ANSWER, memo=None):
    return [c for _, c, _ in validate_pair_spans({"세특": DRAFT, "짝": [pair]}, answer, memo)]


def test_pair_spans_must_exist():
    good = {"세특": "상인의 노동을 새롭게 이해함", "원문": "상인의 손을 보고  생각이\n바뀌었다", "출처": "답안"}
    assert codes(good) == []
    assert codes({**good, "세특": "없는 구절"}) == ["PAIR_NOT_IN_DRAFT"]
    assert codes({**good, "원문": "없는 구절"}) == ["PAIR_NOT_IN_SOURCE"]
    assert codes({**good, "원문": ""}) == ["PAIR_EMPTY"]


def test_pair_source_label_selects_the_source():
    pair = {"세특": "새롭게 이해함", "원문": "발표를 주도함", "출처": "교사 관찰메모"}
    assert codes(pair, memo="첫 시간 발표를 주도함") == []
    assert codes(pair, memo="다른 내용") == ["PAIR_NOT_IN_SOURCE"]
    assert codes(pair) == ["PAIR_SOURCE_UNCHECKED"]
    assert codes({**pair, "출처": "채점표 문항별 점수"}) == ["PAIR_SOURCE_UNCHECKED"]


# ── 바이트 이름 ──

def test_preparation_byte_limit_is_enforced():
    assert byte_limit({"최대바이트": 150}) == 150
    assert byte_limit({"상한바이트": 200, "최대바이트": 150}) == 200
    assert byte_limit({}) == 760
    _, issues = check_text("가" * 60, {"최대바이트": 150, "목표바이트": 100})
    assert "BYTE_OVER" in [c for _, c, _ in issues]
    bundle = build_review_bundle({"classes": []}, {"map": {}}, profile={"최대바이트": 150})
    assert bundle["상한바이트"] == 150


# ── 저장 게이트 ──

def test_save_requires_semantic_review_for_flagged_students(tmp_path):
    def dump(name, value):
        path = tmp_path / name
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return str(path)

    student = {"학번": "10101", "이름": "김가상", "세특": DRAFT, "의미검수대상": True,
               "짝": [{"id": "P1", "세특": "새롭게 이해함", "원문": "바뀌었다"}]}
    roster = dump("명렬.json", {"students": [{"학번": "10101", "이름": "김가상"}]})
    profile = dump("프로파일.json", {"목표바이트": 10, "평가자료": "채점표"})
    out = tmp_path / "세특초안.xlsx"

    def save():
        drafts = dump("실명초안.json", {"classes": [{"name": "1반", "students": [student]}]})
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "verify_seteuk.py"), drafts, "--profile", profile,
             "--roster", roster, "--expected-count", "1", "--save", str(out)],
            capture_output=True, text=True, encoding="utf-8")

    blocked = save()
    assert blocked.returncode == 1 and "SEMANTIC_REVIEW_MISSING" in blocked.stdout
    assert not out.exists()
    student["의미검수"] = [{"pair_id": "P1", "verdict": "PASS", "code": None, "reason": None}]
    assert save().returncode == 0 and out.exists()


# ── 관찰 메모 ──

def test_all_memos_of_one_student_are_kept(tmp_path, monkeypatch):
    work = tmp_path / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    (work / "명렬.json").write_text(json.dumps(
        {"students": [{"학번": "10101", "이름": "김가상"}]}, ensure_ascii=False), encoding="utf-8")
    (work / "매핑.json").write_text(json.dumps({"map": {"10101": TOKEN}}), encoding="utf-8")
    for index, note in enumerate(("발표를 주도함", "질문을 함", "질문을 함"), 1):
        wb = Workbook()
        wb.active.append(["학번", "이름", "관찰메모"])
        wb.active.append(["10101", "김가상", note])
        wb.save(tmp_path / f"관찰{index}.xlsx")
    Workbook().save(tmp_path / "빈표.xlsx")
    names = ["관찰1.xlsx", "관찰2.xlsx", "관찰3.xlsx", "빈표.xlsx"]
    monkeypatch.setattr(prepare_activity, "_load_manifest_or_raise", lambda _: (
        tmp_path, {"자료배정": [{"roles": ["observation"], "경로": names, "시트": None}]}))
    result = prepare_activity.tokenize_memo_from_manifest(tmp_path)
    saved = json.loads((work / "관찰메모.json").read_text(encoding="utf-8"))
    assert saved["items"] == [{"토큰": TOKEN, "메모": "발표를 주도함\n질문을 함"}]
    assert (result["수집건수"], result["메모수"], result["읽지못한자료"]) == (1, 2, 1)


# ── 점수 구간 ──

@pytest.mark.parametrize("bands, score, expected", [
    ({"상": 14, "중": 12, "하": 9}, {"점수": 14}, "상"),
    ({"상": 14, "중": 12, "하": 9}, {"점수": 13.5}, "중"),
    ({"상": 14, "중": 12, "하": 9}, {"점수": 5}, None),
    ({"A": 18, "B": 11, "C": 0}, {"점수": 18}, "A"),
    ({"A": 18, "B": 11, "C": 0}, {"점수": 0}, "C"),
    (None, {"점수": 20}, None),
    (None, {"등급": "중"}, "중"),
    ({"상": 14, "하": 0}, {"점수": 15, "등급": "우수", "요소점수": {"근거": 4}}, "우수"),
])
def test_level_comes_only_from_teacher(tmp_path, monkeypatch, bands, score, expected):
    saved, result = _merge(tmp_path, monkeypatch, {"총점구간": bands} if bands else {}, score)
    assert saved["수준"] == expected
    assert saved.get("요소점수") == score.get("요소점수")
    missing = expected is None and "점수" in score
    assert result["점수는있고수준없음"] == int(missing) and ("안내" in result) == missing


@pytest.mark.parametrize("bands", [["상"], {"상": "14"}, {"상": True}, {"상": 14, "중": 14}])
def test_malformed_score_bands_stop_the_merge(tmp_path, monkeypatch, bands):
    with pytest.raises(ValueError, match="총점구간"):
        _merge(tmp_path, monkeypatch, {"총점구간": bands}, {"점수": 14})


def _merge(tmp_path, monkeypatch, structure, score):
    work = tmp_path / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    files = {
        "명렬.json": {"students": [{"학번": "10101", "이름": "김가상"}]},
        "매핑.json": {"map": {"10101": TOKEN}},
        "점수.json": {"items": [{"토큰": TOKEN, **score}]},
        "활동프로파일.json": {"평가구조": structure},
        "전사.json": {"items": [{"토큰": TOKEN, "본문": ANSWER}]},
    }
    for name, data in files.items():
        (work / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(prepare_activity, "_load_manifest_or_raise", lambda _: (tmp_path, {}))
    result = prepare_activity.merge_transcriptions_from_manifest(tmp_path, [str(work / "전사.json")])
    return json.loads((work / "토큰본.json").read_text(encoding="utf-8"))["items"][0], result


# ── Codex·Antigravity 형식 ──

def agy(tool, cwd, **args):
    return hook.evaluate({"toolCall": {"name": tool, "args": args}, "workspacePaths": [str(cwd)]})


def test_codex_tool_shapes(activity):
    patch = "*** Begin Patch\n*** Update File: 세특 결과/작업파일/{}\n+x\n*** End Patch"
    assert ask("apply_patch", activity, command=patch.format("명렬.json"))
    assert not ask("apply_patch", activity, command=patch.format("토큰초안.json"))
    assert ask("view_image", activity, path="세특 결과/작업파일/스캔원본/1.png")
    assert ask("Bash", activity.parent, command="cat 성적.xlsx", workdir=str(activity))
    assert ask("mcp__cua_repl__js", activity, code="const fs = 1;\nfs.readFileSync('명렬.json')")
    assert ask("mcp__kordoc__parse_document", activity, file_path="10101_김가상.hwpx")
    assert not ask("mcp__kordoc__parse_document", activity, file_path="수행평가 안내.hwpx")


def test_antigravity_tool_shapes(activity):
    assert agy("read_file", activity, Path="성적.xlsx")
    assert agy("run_command", activity, CommandLine="cat 성적.xlsx")
    assert agy("run_command", activity.parent, CommandLine="cat 성적.xlsx", Cwd=str(activity))
    assert agy("view_file", activity, AbsolutePath=str(activity / "성적.xlsx"))
    assert agy("list_dir", activity.parent, DirectoryPath=str(activity))
    target = {"file_path": str(activity / "성적.xlsx")}
    for arguments in (target, json.dumps(target, ensure_ascii=False)):
        assert agy("call_mcp_tool", activity, ServerName="kordoc", ToolName="parse_document", Arguments=arguments)
    safe = {"file_path": str(activity / "수행평가 안내.hwpx")}
    assert not agy("call_mcp_tool", activity, ServerName="kordoc", ToolName="parse_document", Arguments=safe)
    assert agy("generate_image", activity, ImagePaths=[str(activity / "세특 결과/작업파일/스캔원본/1.png")])
