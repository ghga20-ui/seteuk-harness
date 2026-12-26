# -*- coding: utf-8 -*-
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_seteuk import (
    check_text,
    find_name_intrusions,
    name_issues,
    unpaired_sentences,
    validate_pair_coverage,
    validate_pair_spans,
    save_xlsx,
    verify_drafts,
    xlsx_path,
)

PROFILE = {"활동명": "가상 활동", "문두": "가상 활동에서", "목표바이트": 700, "상한바이트": 760,
           "평가자료": "가상 채점표(테스트)"}


def codes(issues):
    return [(lv, code) for lv, code, _ in issues]


def test_banned_word_detected():
    text = "가상 활동에서 작품을 읽고 또한 감상을 정리함."
    _, issues = check_text(text, PROFILE, exempt=True)
    assert ("FAIL", "BANNED_WORD") in codes(issues)


def test_ineun_word_boundary_no_false_positive():
    ok = "가상 활동에서 완벽해 보이는 존재를 분석함."
    _, issues = check_text(ok, PROFILE, exempt=True)
    assert ("FAIL", "BANNED_WORD") not in codes(issues)


def test_ineun_detected_as_word():
    bad = "가상 활동에서 분석함. 이는 큰 문제임을 밝힘."
    _, issues = check_text(bad, PROFILE, exempt=True)
    assert ("FAIL", "BANNED_WORD") in codes(issues)


def test_banned_char_hyphen():
    text = "가상 활동에서 두-세 가지 관점을 정리함."
    _, issues = check_text(text, PROFILE, exempt=True)
    assert ("FAIL", "BANNED_CHAR") in codes(issues)


def test_banned_char_straight_double_quote():
    text = '가상 활동에서 "인용문"을 정리함.'
    _, issues = check_text(text, PROFILE, exempt=True)
    assert ("FAIL", "BANNED_CHAR") in codes(issues)


def test_single_quote_allowed_for_book_title():
    text = "가상 활동에서 '가상의 책(작가)'을 읽고 감상을 정리함."
    _, issues = check_text(text, PROFILE, exempt=True)
    assert ("FAIL", "BANNED_CHAR") not in codes(issues)


def test_byte_over_fails():
    text = "가상 활동에서 " + "분석함. " * 80  # 760바이트 초과 유도
    _, issues = check_text(text, PROFILE)
    assert ("FAIL", "BYTE_OVER") in codes(issues)


def test_byte_under_warns_not_fails():
    text = "가상 활동에서 작품을 읽고 감상을 정리함."
    _, issues = check_text(text, PROFILE)
    assert ("WARN", "BYTE_UNDER") in codes(issues)
    assert not any(lv == "FAIL" and c == "BYTE_UNDER" for lv, c in codes(issues))


def test_opening_prefix_enforced():
    text = "이 학생은 작품을 열심히 분석함." + " 서술을 이어감." * 40
    _, issues = check_text(text, PROFILE)
    assert ("FAIL", "OPENING") in codes(issues)


def test_exempt_skips_opening_and_under():
    text = "가상 활동에 참여함."
    _, issues = check_text(text, PROFILE, exempt=True)
    assert ("FAIL", "OPENING") not in codes(issues)
    assert ("WARN", "BYTE_UNDER") not in codes(issues)


def test_name_intrusion_detected():
    assert find_name_intrusions("김가상 학생이 발표함.", ["김가상", "이허구"]) == ["김가상"]
    assert find_name_intrusions("작품을 분석함.", ["김가상", "이허구"]) == []


GOOD_TEXT = (
    "가상 활동에서 '가상의 책(작가)'을 선정하여 인물의 갈등에 주목하며 감상문을 작성함. "
    "서술 시점의 효과를 짚고 인물의 내적 갈등이 심화되는 과정을 정리함. "
    "작품에 반영된 사회 현실을 비판적으로 읽어냄. "
    "자신의 경험과 견주어 삶의 태도를 성찰하는 다짐을 밝힘. "
    "감상의 근거를 본문에서 찾아 제시하는 태도가 돋보임. "
    "작품을 자기 이해의 계기로 삼는 모습을 보임."
)


def make_drafts(text=GOOD_TEXT, exempt=False):
    return {
        "classes": [
            {
                "name": "1반",
                "students": [
                    {
                        "학번": "10101",
                        "이름": "김가상",
                        "핵심소재": "가상의 책(작가)",
                        "톤등급": "중",
                        "세특": text,
                        "짝없음": text.split(". "),
                        "비고": "",
                        "예외": exempt,
                    }
                ],
            }
        ]
    }


ROSTER = {"students": [{"학번": "10101", "이름": "김가상"}]}


def test_verify_drafts_pass():
    report = verify_drafts(make_drafts(), PROFILE)
    assert report["fail"] == 0


def test_verify_drafts_counts_fail():
    report = verify_drafts(make_drafts(text=GOOD_TEXT + " 또한 정리함."), PROFILE)
    assert report["fail"] >= 1


def test_save_xlsx_writes_file(tmp_path):
    drafts = make_drafts()
    report = verify_drafts(drafts, PROFILE)
    out = tmp_path / "out.xlsx"
    save_xlsx(drafts, report, str(out))
    assert out.exists()


def test_saved_xlsx_byte_column_is_live_formula(tmp_path):
    from openpyxl import load_workbook

    drafts = make_drafts()
    report = verify_drafts(drafts, PROFILE)
    out = tmp_path / "out.xlsx"
    save_xlsx(drafts, report, str(out))
    ws = load_workbook(str(out))["1반"]
    value = ws["D2"].value
    assert isinstance(value, str) and value.startswith("=")
    assert "LENB(C2)" in value and "LEN(C2)" in value


def test_cli_blocks_save_on_fail(tmp_path):
    drafts_path = tmp_path / "d.json"
    profile_path = tmp_path / "p.json"
    roster_path = tmp_path / "r.json"
    out = tmp_path / "out.xlsx"
    drafts_path.write_text(
        json.dumps(make_drafts(text=GOOD_TEXT + " 또한 정리함."), ensure_ascii=False),
        encoding="utf-8",
    )
    profile_path.write_text(json.dumps(PROFILE, ensure_ascii=False), encoding="utf-8")
    roster_path.write_text(json.dumps(ROSTER, ensure_ascii=False), encoding="utf-8")
    script = str(Path(__file__).resolve().parents[1] / "verify_seteuk.py")
    proc = subprocess.run(
        [sys.executable, script, str(drafts_path), "--profile", str(profile_path),
         "--roster", str(roster_path), "--save", str(out)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 1
    assert not out.exists()
    assert "FAIL" in proc.stdout
    assert "저장 차단" in proc.stdout


def test_cli_rejects_empty_drafts(tmp_path):
    drafts_path = tmp_path / "d.json"
    profile_path = tmp_path / "p.json"
    out = tmp_path / "out.xlsx"
    drafts_path.write_text(json.dumps({"classes": []}, ensure_ascii=False), encoding="utf-8")
    profile_path.write_text(json.dumps(PROFILE, ensure_ascii=False), encoding="utf-8")
    script = str(Path(__file__).resolve().parents[1] / "verify_seteuk.py")
    proc = subprocess.run(
        [sys.executable, script, str(drafts_path), "--profile", str(profile_path), "--save", str(out)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert proc.returncode == 1
    assert not out.exists()


def test_cli_success_path_saves(tmp_path):
    drafts_path = tmp_path / "d.json"
    profile_path = tmp_path / "p.json"
    roster_path = tmp_path / "r.json"
    out = tmp_path / "out.xlsx"
    drafts_path.write_text(json.dumps(make_drafts(), ensure_ascii=False), encoding="utf-8")
    profile_path.write_text(json.dumps(PROFILE, ensure_ascii=False), encoding="utf-8")
    roster_path.write_text(json.dumps(ROSTER, ensure_ascii=False), encoding="utf-8")
    script = str(Path(__file__).resolve().parents[1] / "verify_seteuk.py")
    proc = subprocess.run(
        [sys.executable, script, str(drafts_path), "--profile", str(profile_path),
         "--roster", str(roster_path), "--save", str(out), "--expected-count", "1"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert proc.returncode == 0
    assert out.exists()
    assert "저장 완료" in proc.stdout


def _run_cli(tmp_path, drafts, profile=PROFILE, roster=None, save=False):
    drafts_path = tmp_path / "d.json"
    profile_path = tmp_path / "p.json"
    drafts_path.write_text(json.dumps(drafts, ensure_ascii=False), encoding="utf-8")
    profile_path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
    script = str(Path(__file__).resolve().parents[1] / "verify_seteuk.py")
    cmd = [sys.executable, script, str(drafts_path), "--profile", str(profile_path)]
    if roster is not None:
        roster_path = tmp_path / "r.json"
        roster_path.write_text(json.dumps(roster, ensure_ascii=False), encoding="utf-8")
        cmd += ["--roster", str(roster_path)]
    if save:
        cmd += ["--save", str(tmp_path / "out.xlsx")]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")


def test_missing_submission_stdout_has_no_name_and_no_id(tmp_path):
    """미제출 보고에는 이름은 물론 학번도 나오면 안 된다(stdout 비식별화) — 건수만."""
    roster = {"students": [{"학번": "10101", "이름": "김가상"}, {"학번": "30103", "이름": "최유진"}]}
    proc = _run_cli(tmp_path, make_drafts(), roster=roster)
    assert proc.returncode == 0
    assert "미제출 1명" in proc.stdout
    assert "30103" not in proc.stdout
    assert "최유진" not in proc.stdout


def test_roster_mismatch_stdout_has_no_names_and_no_ids(tmp_path):
    """명렬 불일치 보고에는 이름·학번 모두 stdout에 나오면 안 된다(코드 집계만)."""
    roster = {"students": [{"학번": "10101", "이름": "김가상"}]}
    drafts = make_drafts()
    drafts["classes"][0]["students"][0]["이름"] = "김거짓"
    proc = _run_cli(tmp_path, drafts, roster=roster)
    assert "ROSTER" in proc.stdout
    assert "10101" not in proc.stdout
    assert "김가상" not in proc.stdout
    assert "김거짓" not in proc.stdout


def test_cli_save_without_roster_rejected(tmp_path):
    """--save에 --roster가 없으면 저장을 거부하고 exit 1(적대적 감사 FINDING 2)."""
    proc = _run_cli(tmp_path, make_drafts(), save=True)
    assert proc.returncode == 1
    assert not (tmp_path / "out.xlsx").exists()
    assert "--roster" in proc.stdout


def test_cli_no_save_no_roster_still_allowed(tmp_path):
    """--save 없이 검사만 할 때는 --roster가 없어도 exit 0 + NO_ROSTER 경고(회귀)."""
    proc = _run_cli(tmp_path, make_drafts())
    assert proc.returncode == 0
    assert "NO_ROSTER" in proc.stdout


def test_xlsx_has_only_class_sheets_and_plain_columns(tmp_path):
    """표지 시트와 핵심소재·평가수준 열이 없고, 값이 제목과 같은 열에 놓인다."""
    from openpyxl import load_workbook

    drafts = make_drafts()
    drafts["classes"][0]["students"][0].update(평가수준="상", 비고="확인 필요")
    out = tmp_path / "out.xlsx"
    save_xlsx(drafts, {}, str(out))
    wb = load_workbook(str(out))
    assert wb.sheetnames == ["1반"]
    header, row = wb["1반"].iter_rows(values_only=True)
    assert header == ("학번", "이름", "세특", "바이트수", "비고")
    assert row[:3] == ("10101", "김가상", GOOD_TEXT) and row[4] == "확인 필요"


def test_xlsx_name_comes_from_activity(tmp_path):
    folder = str(tmp_path)
    name = lambda activity: Path(xlsx_path(folder, {"활동명": activity}, "초안"))
    assert name("소설 비평하기") == tmp_path / "소설 비평하기 세특 초안.xlsx"
    assert name("시/소설: 비교?") == tmp_path / "시 소설 비교 세특 초안.xlsx"
    assert name("..\\밖") .parent == tmp_path
    assert name(None) == tmp_path / "세특 초안.xlsx"
    assert xlsx_path("a/b.xlsx", {"활동명": "x"}, "초안") == "a/b.xlsx"


def test_cli_save_into_folder_uses_activity_name(tmp_path):
    files = {"d": make_drafts(), "p": PROFILE, "r": ROSTER}
    for key, value in files.items():
        (tmp_path / f"{key}.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    script = str(Path(__file__).resolve().parents[1] / "verify_seteuk.py")
    proc = subprocess.run(
        [sys.executable, script, str(tmp_path / "d.json"), "--profile", str(tmp_path / "p.json"),
         "--roster", str(tmp_path / "r.json"), "--save", str(tmp_path), "--expected-count", "1"],
        capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (tmp_path / "가상 활동 세특 초안.xlsx").exists()


def test_export_final_uses_same_format_and_keeps_names_out_of_stdout(tmp_path):
    from openpyxl import load_workbook

    reviewed = {"classes": [{"name": "1반", "students": [
        {"학번": "10101", "이름": "김가상", "핵심소재": "가상의 책", "톤등급": "상",
         "세특": "교사가 고친 문장임.", "비고": "", "예외": False, "재작성요청": None}]}]}
    script = str(Path(__file__).resolve().parents[1] / "pseudonymize.py")
    src, roster = tmp_path / "r.json", tmp_path / "m.json"
    out = tmp_path / "가상 활동 세특 확정본.xlsx"
    profile = tmp_path / "p.json"
    profile.write_text(json.dumps(PROFILE, ensure_ascii=False), encoding="utf-8")
    roster.write_text(json.dumps(ROSTER, ensure_ascii=False), encoding="utf-8")

    def run(*extra):
        src.write_text(json.dumps(reviewed, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, script, "export-final", str(src), "--roster", str(roster),
             "--profile", str(profile), "--out", str(tmp_path), *extra],
            capture_output=True, text=True, encoding="utf-8")
        assert "김가상" not in proc.stdout and "10101" not in proc.stdout
        return proc

    student = reviewed["classes"][0]["students"][0]
    student["재작성요청"] = {"방식": "일부", "지시": "다시"}
    assert run().returncode == 1 and not out.exists()
    student["재작성요청"] = None
    student["이름"] = "이가상"
    assert run().returncode == 1 and not out.exists()
    student["이름"] = "김가상"
    assert "검수를 마쳤는지 알 수 없는" in run().stdout and not out.exists()  # 예전 검수본
    student.update({"검수완료": False, "미확인": 2})
    assert "마치지 않은 학생 1명, 교사가 정하지 않은 문장 2건" in run().stdout and not out.exists()
    student.update({"검수완료": True, "미확인": 0, "세특": "김가상은 문장을 고침."})
    assert run().returncode == 1 and not out.exists()  # 이름이 남으면 막는다
    student["세특"] = "교사가 고친 문장임."
    proc = run()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    wb = load_workbook(str(out))
    assert wb.sheetnames == ["1반"]
    assert [c.value for c in wb["1반"][1]] == ["학번", "이름", "세특", "바이트수", "비고"]
    assert wb["1반"]["C2"].value == "교사가 고친 문장임."
    before = out.read_bytes()
    assert run().returncode == 1 and out.read_bytes() == before  # 교사가 고친 확정본을 덮어쓰지 않는다
    out.unlink()
    student["검수완료"] = False
    assert run().returncode == 1 and not out.exists()
    assert run("--teacher-confirmed").returncode == 0 and out.exists()


def test_cli_handles_bom_prefixed_json_inputs(tmp_path):
    """메모장·PowerShell 기본 저장(UTF-8 BOM)으로 만든 초안·프로파일 JSON도
    조용히 실패하지 않고 정상 처리되어야 한다."""
    drafts_path = tmp_path / "d.json"
    profile_path = tmp_path / "p.json"
    roster_path = tmp_path / "r.json"
    out = tmp_path / "out.xlsx"
    drafts_path.write_bytes(json.dumps(make_drafts(), ensure_ascii=False).encode("utf-8-sig"))
    profile_path.write_bytes(json.dumps(PROFILE, ensure_ascii=False).encode("utf-8-sig"))
    roster_path.write_bytes(json.dumps(ROSTER, ensure_ascii=False).encode("utf-8-sig"))
    script = str(Path(__file__).resolve().parents[1] / "verify_seteuk.py")
    proc = subprocess.run(
        [sys.executable, script, str(drafts_path), "--profile", str(profile_path),
         "--roster", str(roster_path), "--save", str(out), "--expected-count", "1"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert proc.returncode == 0
    assert out.exists()
    assert "저장 완료" in proc.stdout


def test_every_sentence_needs_a_pair_or_an_explicit_gap():
    text = "표를 직접 만듦. 비용은 3.5배로 계산함. 결론을 다시 씀."
    student = {"세특": text, "짝": [{"세특": "표를 직접 만듦", "원문": "표를 만들었다"}],
               "짝없음": [{"id": "N01", "세특": "결론을 다시 씀"}]}
    assert unpaired_sentences(student) == ["비용은 3.5배로 계산함."]
    assert codes(validate_pair_coverage(student)) == [("FAIL", "UNPAIRED_SENTENCE")]
    assert codes(validate_pair_coverage({**student, "예외": True})) == [("WARN", "UNPAIRED_SENTENCE")]
    student["짝"].append({"세특": "비용은 3.5배", "원문": "비용을 계산했다"})
    assert validate_pair_coverage(student) == []


def test_too_short_pairs_do_not_count_as_evidence():
    student = {"세특": "표를 직접 만듦.", "짝": [{"세특": "표를", "원문": "표를"}]}
    found = codes(validate_pair_spans(student, answer="표를 만들고 결과를 비교했다"))
    assert ("FAIL", "PAIR_TOO_SHORT") in found
    assert unpaired_sentences(student)


def test_two_letter_names_match_whole_words_only():
    assert find_name_intrusions("과정을 이수하고 정리함.", ["이수"]) == []
    assert codes(name_issues("이수는 정리함.", ["이수"])) == [("WARN", "NAME_MAYBE")]
    assert codes(name_issues("허균은 정리함.", ["허균"])) == [("FAIL", "NAME")]
