# -*- coding: utf-8 -*-
"""로컬 활동 준비실의 다중 반·다중 파일·개인정보 분리 계약."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prepare_activity
import pseudonymize


SCRIPT = str(Path(__file__).resolve().parents[1] / "prepare_activity.py")


def _xlsx(path: Path, sheets: dict[str, list[tuple]]) -> Path:
    wb = Workbook()
    first = True
    for title, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = title
        for row in rows:
            ws.append(row)
    wb.save(path)
    return path


def _touch(path: Path, text: str = "가상 답안") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_filename_identity_supports_full_id_and_id_name():
    assert prepare_activity.parse_filename_identity("20301_김가상.hwpx")["student_id"] == "20301"
    assert prepare_activity.parse_filename_identity("20302.hwpx")["student_id"] == "20302"
    assert prepare_activity.parse_filename_identity("시비평_안내.hwpx")["student_id"] is None
    assert prepare_activity.parse_filename_identity("2학년1반_시비평.hwpx")["student_id"] is None
    assert prepare_activity.parse_filename_identity("2-1_시비평.hwpx")["student_id"] is None


def test_scan_groups_individual_answers_by_class_and_folder(tmp_path):
    for sid in ("20101", "20102"):
        _touch(tmp_path / "2-1" / f"{sid}_가상학생.txt")
    for sid in ("20201", "20202", "20203"):
        _touch(tmp_path / "2-2" / f"{sid}.txt")

    scan = prepare_activity.scan_activity(tmp_path)
    groups = [s for s in scan["sources"] if s["kind"] == "individual-files"]
    assert {(g["class_label"], g["file_count"]) for g in groups} == {("2-1", 2), ("2-2", 3)}
    assert all("answer" in g["suggested_roles"] for g in groups)


def test_multiple_files_for_one_student_are_one_student_with_all_sources(tmp_path):
    _touch(tmp_path / "2-1" / "20101_초안.txt")
    _touch(tmp_path / "2-1" / "20101_수정본.txt")
    scan = prepare_activity.scan_activity(tmp_path, include_private=True)
    group = next(s for s in scan["sources"] if s["kind"] == "individual-files")
    assert group["file_count"] == 2
    assert group["student_count"] == 1
    merged, codes = prepare_activity._merge_students([group])
    assert codes == []
    assert len(merged["20101"]["출처들"]) == 2


def test_score_sheet_can_be_population_and_evaluation(tmp_path):
    _xlsx(
        tmp_path / "시비평_채점표.xlsx",
        {"2-1": [("학번", "이름", "총점"), (20101, "김가상", 15), (20102, "이가상", 13)]},
    )
    scan = prepare_activity.scan_activity(tmp_path)
    sheet = next(s for s in scan["sources"] if s["kind"] == "table-sheet")
    assert {"population", "evaluation"}.issubset(sheet["suggested_roles"])
    assert sheet["student_count"] == 2


def test_finalize_two_classes_with_score_as_roster_and_individual_answers(tmp_path):
    _xlsx(
        tmp_path / "채점표.xlsx",
        {
            "2-1": [("학번", "이름", "총점"), (20101, "김가상", 15), (20102, "이가상", 13)],
            "2-2": [("학번", "이름", "총점"), (20201, "박가상", 14), (20202, "최가상", 12)],
        },
    )
    _touch(tmp_path / "2-1" / "20101_김가상.txt")
    _touch(tmp_path / "2-2" / "20201_박가상.txt")
    _touch(tmp_path / "2-2" / "20202_최가상.txt")

    scan = prepare_activity.scan_activity(tmp_path)
    assignments = []
    for source in scan["sources"]:
        roles = []
        if source["kind"] == "table-sheet":
            roles = ["population", "evaluation"]
        elif source["kind"] == "individual-files":
            roles = ["answer"]
        if roles:
            assignments.append({"source_id": source["source_id"], "roles": roles,
                                "class_label": source["class_label"]})

    result = prepare_activity.finalize_preparation(tmp_path, {
        "activity_name": "시 비평하기",
        "opening_phrase": "시 비평하기 활동에서",
        "target_bytes": 1200,
        "max_bytes": 1500,
        "evaluation_complete": True,
        "evaluation_date": "2026-08-11",
        "non_submit_policy": "초안 생성 제외",
        "banned_terms": "",
        "assignments": assignments,
    })

    assert result["ok"] is True
    summary = json.loads((tmp_path / "세특 결과" / "작업파일" / "활동준비요약(AI용).json").read_text(encoding="utf-8"))
    by_class = {row["반"]: row for row in summary["반별현황"]}
    assert by_class["2-1"]["대상"] == 2
    assert by_class["2-1"]["개별답안연결"] == 1
    assert by_class["2-1"]["미제출추정"] == 1
    assert by_class["2-2"]["미제출추정"] == 0

    # AI용 파일에는 실명·학번·원본 경로가 없어야 한다.
    safe_text = (tmp_path / "세특 결과" / "작업파일" / "활동준비요약(AI용).json").read_text(encoding="utf-8")
    for pii in ("김가상", "이가상", "박가상", "최가상", "20101", "20201", str(tmp_path)):
        assert pii not in safe_text

    local_text = (tmp_path / "세특 결과" / "작업파일" / "활동준비(로컬전용).json").read_text(encoding="utf-8")
    assert "김가상" in local_text
    assert "20101" in local_text


def test_answers_only_cannot_claim_non_submitters(tmp_path):
    _touch(tmp_path / "2-1" / "20101_김가상.txt")
    _touch(tmp_path / "2-1" / "20102_이가상.txt")
    scan = prepare_activity.scan_activity(tmp_path)
    group = next(s for s in scan["sources"] if s["kind"] == "individual-files")
    result = prepare_activity.finalize_preparation(tmp_path, {
        "activity_name": "시 비평하기",
        "opening_phrase": "시 비평하기 활동에서",
        "target_bytes": 1200,
        "max_bytes": 1500,
        "evaluation_complete": True,
        "evaluation_date": "2026-08-11",
        "non_submit_policy": "초안 생성 제외",
        "banned_terms": "",
        "assignments": [{"source_id": group["source_id"], "roles": ["answer", "population"],
                         "class_label": "2-1"}],
    })
    assert result["ok"] is True
    summary = json.loads((tmp_path / "세특 결과" / "작업파일" / "활동준비요약(AI용).json").read_text(encoding="utf-8"))
    assert summary["반별현황"][0]["미제출추정"] is None
    assert "POPULATION_FROM_ANSWERS" in summary["확인코드"]


def test_unified_answer_is_normal_source_not_confirmation_code(tmp_path):
    _xlsx(
        tmp_path / "채점표.xlsx",
        {"2-1": [("학번", "이름", "총점"), (20101, "김가상", 15)]},
    )
    _touch(tmp_path / "2-1_시비평_전체답안.txt")
    scan = prepare_activity.scan_activity(tmp_path)
    assignments = []
    for source in scan["sources"]:
        if source["kind"] == "table-sheet":
            assignments.append({"source_id": source["source_id"], "roles": ["population", "evaluation"], "class_label": "2-1"})
        elif source["kind"] == "document":
            assignments.append({"source_id": source["source_id"], "roles": ["answer"], "class_label": "2-1"})
    prepare_activity.finalize_preparation(tmp_path, {
        "activity_name": "시 비평하기", "target_bytes": 1200, "max_bytes": 1500,
        "evaluation_complete": True, "evaluation_date": "2026-08-11",
        "non_submit_policy": "초안 생성 제외", "banned_terms": "", "assignments": assignments,
    })
    summary = json.loads((tmp_path / "세특 결과" / "작업파일" / "활동준비요약(AI용).json").read_text(encoding="utf-8"))
    assert summary["준비상태"] == "인터뷰 가능"
    assert "UNIFIED_ANSWER_PENDING_SPLIT" not in summary["확인코드"]
    assert summary["반별현황"][0]["통합답안자료"] == 1


def test_writing_contract_records_date_and_uses_fixed_missing_policy(tmp_path):
    _xlsx(
        tmp_path / "채점표.xlsx",
        {"2-1": [("학번", "이름", "총점"), (20101, "김가상", 15)]},
    )
    _touch(tmp_path / "2-1" / "20101_김가상.txt")
    scan = prepare_activity.scan_activity(tmp_path)
    assignments = []
    for source in scan["sources"]:
        roles = (["population", "evaluation"] if source["kind"] == "table-sheet"
                 else ["answer"] if source["kind"] == "individual-files" else [])
        if roles:
            assignments.append({"source_id": source["source_id"], "roles": roles,
                                "class_label": source["class_label"]})
    prepare_activity.finalize_preparation(tmp_path, {
        "activity_name": "시 비평하기", "target_bytes": 900, "max_bytes": 1100,
        "evaluation_complete": True, "assignments": assignments,
        # 예전 화면 값은 보내더라도 새 계약에 들어가면 안 된다.
        "evaluation_date": "2000-01-01", "non_submit_policy": "임의 처리",
        "banned_terms": "매우",
    })
    summary = json.loads((tmp_path / "세특 결과" / "작업파일" / "활동준비요약(AI용).json").read_text(encoding="utf-8"))
    settings = summary["작성설정"]
    assert summary["schema_version"] == 2
    assert settings["평가확인일"] != "2000-01-01"
    assert "교사 관찰 근거" in settings["미제출처리"]
    assert "금지표현" not in settings
    assert "임의 처리" not in json.dumps(summary, ensure_ascii=False)


def test_preparation_status_skips_unchanged_and_reopens_changed_input(tmp_path):
    _xlsx(
        tmp_path / "채점표.xlsx",
        {"2-1": [("학번", "이름", "총점"), (20101, "김가상", 15)]},
    )
    answer = _touch(tmp_path / "2-1" / "20101_김가상.txt")
    scan = prepare_activity.scan_activity(tmp_path)
    assignments = []
    for source in scan["sources"]:
        roles = (["population", "evaluation"] if source["kind"] == "table-sheet"
                 else ["answer"] if source["kind"] == "individual-files" else [])
        if roles:
            assignments.append({"source_id": source["source_id"], "roles": roles,
                                "class_label": source["class_label"]})
    prepare_activity.finalize_preparation(tmp_path, {
        "activity_name": "시 비평하기", "target_bytes": 900, "max_bytes": 1100,
        "evaluation_complete": True, "assignments": assignments,
    })
    assert prepare_activity.preparation_status(tmp_path) == {"ready": True, "reason": "UNCHANGED"}
    answer.write_text("바뀐 가상 답안", encoding="utf-8")
    assert prepare_activity.preparation_status(tmp_path) == {"ready": False, "reason": "INPUT_CHANGED"}
    rescanned = prepare_activity.scan_activity(tmp_path)
    assert rescanned["previous"]["available"] is True
    assert rescanned["previous"]["unchanged"] is False
    assert rescanned["previous"]["assignments"]
    assert rescanned["previous"]["changed_source_ids"]


def test_scan_offers_activity_picker_only_for_two_clear_top_folders(tmp_path):
    _touch(tmp_path / "시 비평하기" / "2-1_답안.txt")
    _touch(tmp_path / "소설 비평하기" / "2-1_답안.txt")
    grouped = prepare_activity.scan_activity(tmp_path)
    assert {group["name"] for group in grouped["activity_groups"]} == {"시 비평하기", "소설 비평하기"}

    one = tmp_path / "한 활동"
    _touch(one / "2-1" / "20101_가상학생.txt")
    assert prepare_activity.scan_activity(one)["activity_groups"] == []


def test_preparation_page_is_one_screen_without_long_guides():
    """역할 고르기와 작성 기준을 한 화면에 두고, 읽어야 하는 설명은 두지 않는다."""
    html = prepare_activity.PREP_HTML.read_text(encoding="utf-8")
    script = prepare_activity.PREP_JS.read_text(encoding="utf-8")
    assert "자료 연결" in html and "작성 기준" in html
    for role in ("답안", "채점표", "명단", "참고"):
        assert f'"{role}"' in script
    body = re.sub(r"<[^>]+>", "\n", html.split("<body>")[1])
    assert [line for line in map(str.strip, body.splitlines()) if len(line) > 25] == []
    assert "추천 연결" not in html
    assert "name=\"non_submit_policy\"" not in html
    assert "name=\"banned_terms\"" not in html
    assert "name=\"evaluation_date\"" not in html


def test_cli_scan_stdout_never_prints_filenames_or_student_identity(tmp_path):
    _touch(tmp_path / "2-1" / "20101_김가상.txt")
    proc = subprocess.run(
        [sys.executable, SCRIPT, "scan", "--activity", str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert proc.returncode == 0
    assert "김가상" not in proc.stdout
    assert "20101" not in proc.stdout
    assert "파일" in proc.stdout


def test_local_preparation_manifest_is_in_destroy_net():
    assert "활동준비(로컬전용)*.json" in pseudonymize.SENSITIVE_GLOBS


def test_local_server_requires_token_and_finishes_after_save(tmp_path):
    _xlsx(
        tmp_path / "채점표.xlsx",
        {"2-1": [("학번", "이름", "총점"), (20101, "김가상", 15)]},
    )
    _touch(tmp_path / "2-1" / "20101_김가상.txt")
    token = "test-token"
    server = prepare_activity._PreparationServer(("127.0.0.1", 0), tmp_path, token)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urllib.request.urlopen(f"{base}/?token={token}", timeout=3) as response:
            assert response.status == 200
            assert "자료 연결" in response.read().decode("utf-8")
        with urllib.request.urlopen(f"{base}/%ED%99%9C%EB%8F%99%EC%A4%80%EB%B9%84.css", timeout=3) as response:
            assert response.status == 200
            assert "--ink" in response.read().decode("utf-8")
        with urllib.request.urlopen(f"{base}/fonts/WantedSans.woff2", timeout=3) as response:
            assert response.read(4) == b"wOF2"
        with urllib.request.urlopen(f"{base}/%ED%99%9C%EB%8F%99%EC%A4%80%EB%B9%84.js", timeout=3) as response:
            assert response.status == 200
            assert "function scan" in response.read().decode("utf-8")
        try:
            urllib.request.urlopen(f"{base}/api/scan", timeout=3)
            assert False, "token 없는 요청이 성공하면 안 된다"
        except urllib.error.HTTPError as exc:
            assert exc.code == 404

        scan = prepare_activity.scan_activity(tmp_path)
        assignments = []
        for source in scan["sources"]:
            roles = (["population", "evaluation"] if source["kind"] == "table-sheet"
                     else ["answer"] if source["kind"] == "individual-files" else [])
            if roles:
                assignments.append({"source_id": source["source_id"], "roles": roles,
                                    "class_label": source["class_label"]})
        body = json.dumps({
            "activity_name": "시 비평하기", "opening_phrase": "시 비평하기 활동에서",
            "target_bytes": 1200, "max_bytes": 1500, "evaluation_complete": True,
            "evaluation_date": "2026-08-11", "non_submit_policy": "초안 생성 제외",
            "banned_terms": "", "assignments": assignments,
        }, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{base}/api/finalize", data=body, method="POST",
            headers={"Content-Type": "application/json", "X-Seteuk-Token": token},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            saved = json.loads(response.read().decode("utf-8"))
            assert saved["ok"] is True
        thread.join(timeout=3)
        assert not thread.is_alive()
        assert (tmp_path / "세특 결과" / "작업파일" / "활동준비요약(AI용).json").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_output_folder_is_not_scanned_as_input(tmp_path):
    """결과 폴더의 파일이 다음 실행에서 입력 자료로 잡히면 안 된다."""
    import prepare_activity as prep

    (tmp_path / "답안.txt").write_text("본문", encoding="utf-8")
    before = prep._input_fingerprint(tmp_path)
    work = tmp_path / "세특 결과" / "작업파일"
    work.mkdir(parents=True)
    (work / "아무거나.txt").write_text("x", encoding="utf-8")
    (tmp_path / "세특 결과" / "메모.txt").write_text("y", encoding="utf-8")

    assert prep._input_fingerprint(tmp_path) == before


def test_inspect_and_manifest_bridge_zero_pii(tmp_path):
    """inspect는 파일명·실명·학번을 절대 노출하지 않고 열 헤더·PDF 판정만 출력한다."""
    import pymupdf

    _xlsx(
        tmp_path / "비밀채점표_원본.xlsx",
        {
            "2-1": [
                ("학번", "이름", "내용점수", "총점", "관찰 메모"),
                (20101, "김가상", 10, 20, "김가상 발표 태도 좋음"),
                (20102, "이가상", 8, 16, "핵심 근거 제시"),
            ],
        },
    )
    # 2쪽짜리 스캔형 PDF 생성(텍스트 없음)
    pdf_path = tmp_path / "2-1_스캔답안_원본.pdf"
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page(width=595, height=842)
    doc.save(str(pdf_path))
    doc.close()

    scan = prepare_activity.scan_activity(tmp_path)
    assignments = []
    for source in scan["sources"]:
        if source["kind"] == "table-sheet":
            assignments.append({"source_id": source["source_id"], "roles": ["population", "evaluation"], "class_label": "2-1"})
        elif source["kind"] == "document":
            assignments.append({"source_id": source["source_id"], "roles": ["answer"], "class_label": "2-1"})
    prepare_activity.finalize_preparation(tmp_path, {
        "activity_name": "연설문 작성", "target_bytes": 600, "max_bytes": 700,
        "evaluation_complete": True, "assignments": assignments,
    })

    inspected = prepare_activity.inspect_prepared_activity(tmp_path)
    dumped = json.dumps(inspected, ensure_ascii=False)
    for secret in ("김가상", "이가상", "20101", "20102", "비밀채점표", "스캔답안"):
        assert secret not in dumped, f"inspect 출력에 민감정보 노출: {secret}"

    pdf_detail = next(d for d in inspected["자료상세"] if ".pdf" in d["파일형식"])
    assert pdf_detail["PDF요약"][0]["판정"] == "pdf-scan"
    assert pdf_detail["PDF요약"][0]["페이지수"] == 2

    xlsx_detail = next(d for d in inspected["자료상세"] if ".xlsx" in d["파일형식"])
    headers = [c["헤더"] for c in xlsx_detail["열목록"]]
    assert "총점" in headers
    assert "내용점수" in headers

    # roster 동기화 + 스캔 PDF preview + mask-pages + score/memo 토큰화 + destroy 확인
    roster_res = prepare_activity.sync_roster_from_manifest(tmp_path)
    assert roster_res["총인원"] == 2

    prev_res = prepare_activity.mask_pages_from_manifest(tmp_path, preview_only=True)
    assert Path(prev_res["미리보기화면"]).is_file()

    mask_res = prepare_activity.mask_pages_from_manifest(
        tmp_path, mask_boxes=["0.0,0.0,1.0,0.15"], pages_per_student=1
    )
    assert mask_res["결과"][0]["상태"] == "완료"
    assert mask_res["결과"][0]["마스킹파일수"] == 2
    assert Path(mask_res["대조화면"]).is_file()

    score_res = prepare_activity.tokenize_score_from_manifest(
        tmp_path, column="총점", element_columns=["내용=C"]
    )
    assert score_res["수집인원"] == 2

    memo_res = prepare_activity.tokenize_memo_from_manifest(tmp_path, column="관찰 메모")
    assert memo_res["수집건수"] == 2
    memo_text = (tmp_path / "세특 결과" / "작업파일" / "관찰메모.json").read_text(encoding="utf-8")
    assert "김가상" not in memo_text

    # destroy가 마스킹사본·인적크롭·스캔원본까지 모두 파기해야 한다.
    pseudonymize.destroy_artifacts(tmp_path)
    work = tmp_path / "세특 결과" / "작업파일"
    assert not (work / "마스킹사본").exists()
    assert not (work / "인적크롭").exists()
    assert not (work / "스캔원본").exists()
    assert not (tmp_path / "세특 결과" / "확인_마스킹.html").exists()
