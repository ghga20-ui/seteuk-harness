# -*- coding: utf-8 -*-
"""손글씨 답안이 스캔에서 검수 화면까지 빠짐없이 이어지는지 확인한다(합성 데이터만 사용)."""
import json
from pathlib import Path
import sys
import threading
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from openpyxl import Workbook
from PIL import Image, ImageDraw
import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import prepare_activity as pa
import pseudonymize
import serve_review

CLS = "1학년 1반"
KIM, LEE = "10101", "10102"
TOKENS = {KIM: "S-AA11", LEE: "S-BB22"}
NAME, ANSWER = [0.0, 0.0, 1.0, 0.2], [0.1, 0.3, 0.9, 0.9]


@pytest.fixture
def activity(tmp_path, monkeypatch):
    """학생 둘, 이름은 빨간 띠·답안은 파란 상자로 그린 두 쪽짜리 답안 네 장."""
    monkeypatch.setenv("SETEUK_HOME", str(tmp_path / "home"))
    root = tmp_path / "활동"
    work = pa._work_dir(root)
    work.mkdir(parents=True)
    students = [{"학번": KIM, "이름": "김가상", "반": CLS}, {"학번": LEE, "이름": "이가상", "반": CLS}]
    pseudonymize._write_json({"students": students}, work / "명렬.json")
    pseudonymize._write_json({"map": TOKENS, "created": "2026-12-24"}, work / "매핑.json")
    pages = []
    for i in range(4):
        img = Image.new("RGB", (200, 300), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle((0, 0, 199, 55), fill=(255, 0, 0))
        draw.rectangle((30, 100, 170, 260), fill=(0, 0, 255))
        pages.append(root / f"IMG_{i + 9}.png")
        img.save(pages[-1])
    return root, {CLS: {"pages": pages, "hints": [None] * 4,
                        "students": [{"sid": KIM, "name": "김가상"}, {"sid": LEE, "name": "이가상"}]}}


def assign(*owners):
    return [{"class_label": CLS, "page_index": i, "student_id": o, "exclude": o is None} for i, o in enumerate(owners)]


def form(answers=(), names=(NAME,), later=None):
    return pa._normalize_form({"첫쪽": {"답안": list(answers), "이름": list(names)}, "다음쪽": later})


def colors(path):
    with Image.open(path) as img:
        return {c for _, c in img.convert("RGB").getcolors(100000)}


# ── 마스킹 ──

def test_answer_box_sends_only_that_region_and_name_box_wins_on_overlap(activity):
    root, pages = activity
    out = pa._commit_mask_assignments(root, pages, form(answers=[[0, 0.1, 1, 0.9]]), assign(KIM, KIM, LEE, LEE))
    first = pa._work_dir(root) / out["마스킹파일목록"][0]["파일"]
    with Image.open(first) as img:
        assert img.size == (200, 240)
    assert (255, 0, 0) not in colors(first) and (0, 0, 255) in colors(first)
    assert out["보내는범위"] == "답안 칸만"


def test_several_answer_boxes_are_stacked_and_later_pages_use_their_own_form(activity):
    root, pages = activity
    shape = form(answers=[[0.1, 0.4, 0.9, 0.6], [0.1, 0.6, 0.9, 0.8]], later={"답안": [], "이름": [NAME]})
    out = pa._commit_mask_assignments(root, pages, shape, assign(KIM, KIM, LEE, LEE))
    sizes = [Image.open(pa._work_dir(root) / f["파일"]).size for f in out["마스킹파일목록"]]
    assert sizes == [(160, 60 + 32 + 60), (200, 300)] * 2
    assert all((255, 0, 0) not in colors(pa._work_dir(root) / f["파일"]) for f in out["마스킹파일목록"])


def test_reassigning_removes_the_previous_students_copy(activity):
    root, pages = activity
    folder = pa._work_dir(root) / "마스킹사본" / CLS
    pa._commit_mask_assignments(root, pages, form(), assign(KIM, KIM, LEE, LEE))
    (folder / "메모.png").write_bytes(b"keep")
    out = pa._commit_mask_assignments(root, pages, form(), assign(KIM, KIM, KIM, None))
    assert {p.name for p in folder.iterdir()} == {"S-AA11_p01.png", "S-AA11_p02.png", "S-AA11_p03.png", "메모.png"}
    assert out["제외한쪽수"] == 1


@pytest.mark.parametrize("assignments", [
    assign(KIM, KIM, LEE),
    assign(KIM, KIM, LEE, "10999"),
    assign(KIM, KIM, LEE, LEE) + assign(KIM),
    assign(KIM, KIM, LEE, LEE, LEE),
])
def test_commit_refuses_pages_left_over_repeated_or_given_to_strangers(activity, assignments):
    root, pages = activity
    with pytest.raises(ValueError):
        pa._commit_mask_assignments(root, pages, form(), assignments)
    assert not (pa._work_dir(root) / "마스킹사본").exists()


@pytest.mark.parametrize("raw", [None, {}, {"첫쪽": {"답안": [], "이름": []}}, {"첫쪽": {"이름": [[0, 0, 2, 1]]}}])
def test_form_without_a_usable_box_is_refused(raw):
    with pytest.raises(ValueError):
        pa._normalize_form(raw)


def test_mask_server_serves_previews_and_keeps_forms_for_other_activities(activity):
    root, pages = activity
    server = pa._MaskServer(("127.0.0.1", 0), root, "tok", pages, None, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def get(path):
        return urlopen(Request(base + path, headers={"X-Seteuk-Token": "tok"}), timeout=5).read()

    def post(path, body):
        return json.loads(urlopen(Request(base + path, json.dumps(body).encode(), {"X-Seteuk-Token": "tok"}), timeout=5).read())

    try:
        assert "__SETEUK_TOKEN__" not in get("/").decode("utf-8")
        shape = quote(json.dumps(form(answers=[ANSWER])))
        for path in ("page", "crop", "masked"):
            assert get(f"/api/{path}?cls={quote(CLS)}&idx=0&rot=90&form={shape}").startswith(b"\x89PNG")
        with pytest.raises(HTTPError) as missing:
            get(f"/api/page?cls={quote(CLS)}&idx=-1")
        assert missing.value.code == 404
        with pytest.raises(HTTPError) as denied:
            urlopen(base + "/api/mask-init", timeout=5)
        assert denied.value.code == 403
        post("/api/form", {"name": "원고지", "form": form(answers=[ANSWER])})
        assert json.loads(get("/api/mask-init"))["saved_forms"]["원고지"]["첫쪽"]["답안"] == [ANSWER]
    finally:
        server.shutdown()
        server.server_close()


def test_reopened_screen_starts_from_the_confirmed_assignment(activity):
    root, pages = activity
    work = pa._work_dir(root)
    assert pa._load_mask_plan(work, pages) == {}
    given = assign(LEE, KIM, None, KIM)
    given[1]["rotate"] = 90
    pa._commit_mask_assignments(root, pages, form(), given)
    assert pa._load_mask_plan(work, pages)[CLS] == [
        {"sid": LEE, "out": False, "rot": 0}, {"sid": KIM, "out": False, "rot": 90},
        {"sid": None, "out": True, "rot": 0}, {"sid": KIM, "out": False, "rot": 0}]
    assert work / pa.MASK_PLAN_NAME in pseudonymize.detect_stale_artifacts(root)  # 매핑과 함께 파기된다

    fewer = {CLS: {**pages[CLS], "students": pages[CLS]["students"][:1]}}
    assert pa._load_mask_plan(work, fewer) == {}  # 명단에서 빠진 학생이 있으면 쓰지 않는다
    Image.new("RGB", (200, 300), (0, 0, 0)).save(pages[CLS]["pages"][0])
    assert pa._load_mask_plan(work, pages) == {}  # 스캔이 바뀌면 쓰지 않는다


def test_handwriting_practice_material_is_fictional():
    from openpyxl import load_workbook
    folder = SCRIPTS.parent / "examples" / "손글씨 제안서 쓰기"
    assert {p.name for p in folder.iterdir()} == {"제안서 답안 스캔.pdf", "제안서 채점표.xlsx"}
    rows = list(load_workbook(folder / "제안서 채점표.xlsx")["1반"].iter_rows(values_only=True))
    assert {r[1] for r in rows[1:]} == {"강가상", "김연습", "나견본", "도모의", "문시범", "박표본", "신가공", "윤허구"}
    assert pa._inspect_pdf_file(folder / "제안서 답안 스캔.pdf")["판정"] == "pdf-scan"


def test_changed_pdf_is_rendered_again(tmp_path):
    fitz = pytest.importorskip("fitz")

    def make(width):
        doc = fitz.open()
        doc.new_page(width=width, height=100)
        (tmp_path / "a.pdf").write_bytes(doc.tobytes())
        page = pa._render_pdf_to_pngs(tmp_path / "a.pdf", tmp_path / "out", dpi=72)[0]
        return Image.open(page).size[0]

    assert [make(100), make(200)] == [100, 200]


# ── 전사 병합 ──

def merge(root, items):
    path = root / "전사.json"
    path.write_text(json.dumps({"items": items}, ensure_ascii=False), encoding="utf-8")
    result = pa.merge_transcriptions_from_manifest(root, [str(path)])
    saved = json.loads((pa._work_dir(root) / "토큰본.json").read_text(encoding="utf-8"))
    return {it["토큰"]: it for it in saved["items"]}, result


@pytest.fixture
def masked(activity, monkeypatch):
    root, pages = activity
    pa._commit_mask_assignments(root, pages, form(), assign(KIM, KIM, LEE, LEE))
    monkeypatch.setattr(pa, "_load_manifest_or_raise", lambda d: (Path(d), {"자료배정": [], "반별연결": []}))
    return root


def test_pages_are_joined_in_order_and_missing_page_is_reported(masked):
    items, result = merge(masked, [
        {"토큰": "S-AA11", "쪽": 2, "본문": "이어지는 글 [?]"},
        {"토큰": "S-AA11", "쪽": 1, "본문": "첫 쪽 글", "신뢰도": "낮음"},
        {"토큰": "S-BB22", "파일": "S-BB22_p02.png", "본문": "¶새 문단"},
    ])
    assert items["S-AA11"]["본문"] == "첫 쪽 글\n이어지는 글 [?]"
    assert items["S-AA11"]["신뢰도"] == "낮음"
    assert items["S-AA11"]["판독주의"] == ["못 읽은 글자 1곳"]
    assert items["S-BB22"]["본문"] == "새 문단"
    assert items["S-BB22"]["판독주의"] == ["1쪽 전사 없음"]
    assert result["빠진쪽"] == 1


def test_paragraph_and_item_marks_start_a_new_paragraph(masked):
    items, _ = merge(masked, [{"토큰": "S-AA11", "쪽": 1, "본문": "앞"}, {"토큰": "S-AA11", "쪽": 2, "본문": "■ 근거\n뒤"}])
    assert items["S-AA11"]["본문"] == "앞\n\n■ 근거\n뒤"


@pytest.mark.parametrize("second", [{"쪽": 1, "본문": "다른 글"}, {"본문": "쪽 번호 없음"}])
def test_conflicting_or_unnumbered_pages_stop_instead_of_dropping_text(masked, second):
    with pytest.raises(ValueError):
        merge(masked, [{"토큰": "S-AA11", "쪽": 1, "본문": "글"}, {"토큰": "S-AA11", **second}])


def test_typed_answers_already_tokenized_survive_the_merge(masked):
    typed = {"토큰": "S-BB22", "본문": "타자로 낸 글"}
    pseudonymize._write_json({"items": [typed]}, pa._work_dir(masked) / "토큰본.json")
    items, result = merge(masked, [{"토큰": "S-AA11", "쪽": 1, "본문": "글"}, {"토큰": "S-ZZ99", "쪽": 1, "본문": "?"}])
    assert items["S-BB22"] == typed
    assert (result["병합인원"], result["토큰본전체인원"], result["모르는토큰"]) == (1, 2, 1)


def test_transcripts_and_copies_are_destroyed(masked):
    work = pa._work_dir(masked)
    (work / "전사_1반.json").write_text("{}", encoding="utf-8")
    pseudonymize.destroy_artifacts(masked)
    assert not list(work.glob("전사*")) and not list(work.glob("마스킹*"))


# ── 파일 이름과 자료 탐색 ──

@pytest.mark.parametrize("name, sid", [
    ("IMG_1234.jpg", None), ("20261102_153000.jpg", None), ("KakaoTalk_20261102_153000123.jpg", None),
    ("스캔0001.png", None), ("IMG_20715.jpg", "20715"), ("20715_김가상.hwpx", "20715"), ("1403 김가상.pdf", "1403"),
    ("6_2학년3반_스캔.pdf", None),
])
def test_camera_numbers_and_dates_are_not_student_ids(name, sid):
    assert pa.parse_filename_identity(name)["student_id"] == sid


def test_photos_without_ids_become_one_source_in_natural_order(tmp_path):
    folder = tmp_path / "1학년 1반"
    folder.mkdir()
    for n in (10, 2, 1):
        Image.new("RGB", (4, 4)).save(folder / f"IMG_{n}.png")
    found = [s for s in pa.scan_activity(tmp_path)["sources"] if s["kind"] == "document"]
    assert [Path(p).name for p in found[0]["relative_paths"]] == ["IMG_1.png", "IMG_2.png", "IMG_10.png"]
    assert len(found) == 1 and found[0]["suggested_roles"] == ["answer"]


# ── answer-reader(찬찬) 엑셀 ──

def export(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "한눈에 보기"
    ws.append(["글로 옮긴 답안 1반"])
    ws.append(["학번", "이름", "주장 1", "근거", "본문", "본문 글자 수", "비고"])
    ws.append([KIM, "김가상", "찬성한다", "평가 기준을 근거로 들었다", "이어 쓴 글 [?]", 9, "못 읽은 글자 1곳, 안 옮긴 쪽 있음"])
    ws.append([LEE, "이가상", "항목만 쓴 답", "", "", 0, ""])
    ws.append(["10103", "박가상", "", "", "", 0, "아직 안 옮김"])
    wb.create_sheet("답안지 모양").append(["김가상 답안"])
    wb.save(path)


def test_transcript_export_keeps_items_and_notes(tmp_path):
    export(tmp_path / "글로 옮긴 답안_1반.xlsx")
    rows = pa._read_transcript_sheet(tmp_path / "글로 옮긴 답안_1반.xlsx", "한눈에 보기")
    assert rows[0]["본문"] == "■ 주장 1\n찬성한다\n\n■ 근거\n평가 기준을 근거로 들었다\n\n■ 본문\n이어 쓴 글 [?]"
    assert rows[0]["비고"] == ["못 읽은 글자 1곳", "안 옮긴 쪽 있음"]
    assert rows[1]["본문"] == "■ 주장 1\n항목만 쓴 답"
    assert rows[2]["비고"] == ["아직 안 옮김"]


def test_transcript_export_is_suggested_as_answer_not_evaluation(tmp_path):
    export(tmp_path / "글로 옮긴 답안_1반.xlsx")
    source = next(s for s in pa.scan_activity(tmp_path)["sources"] if s.get("sheet") == "한눈에 보기")
    assert "answer" in source["suggested_roles"] and "evaluation" not in source["suggested_roles"]


def test_transcript_export_reaches_token_file_with_notes(activity, monkeypatch):
    root, _ = activity
    export(root / "답안.xlsx")
    manifest = {"자료배정": [{"roles": ["answer"], "반": CLS, "종류": "table-sheet", "경로": ["답안.xlsx"], "시트": "한눈에 보기"}],
                "반별연결": []}
    monkeypatch.setattr(pa, "_load_manifest_or_raise", lambda d: (Path(d), manifest))
    pa.tokenize_answers_from_manifest(root)
    items = {i["토큰"]: i for i in json.loads((pa._work_dir(root) / "토큰본.json").read_text(encoding="utf-8"))["items"]}
    assert items["S-AA11"]["판독주의"] == ["안 옮긴 쪽 있음", "못 읽은 글자 1곳"]
    assert "■ 주장 1" in items["S-AA11"]["본문"] and "김가상" not in items["S-AA11"]["본문"]


# ── 검수 번들과 원본 그림 ──

def test_bundle_carries_reading_notes_and_scan_pages(masked):
    work = pa._work_dir(masked)
    sources = {"items": [{"토큰": "S-AA11", "본문": "글", "신뢰도": "자동전사", "판독주의": ["2쪽 전사 없음"]},
                         {"토큰": "S-BB22", "본문": "글", "신뢰도": "자동전사", "판독주의": []}]}
    pseudonymize._write_json(sources, work / "토큰본.json")
    drafts = {"classes": [{"name": CLS, "students": [
        {"학번": sid, "이름": "가상", "세특": "글을 씀."} for sid in (KIM, LEE)]}]}
    bundle = pseudonymize.build_review_bundle(
        drafts, pseudonymize.load_mapping(work / "매핑.json"), sources=sources,
        scan_pages=pseudonymize._scan_pages_beside(work / "토큰본.json"))
    kim, lee = sorted(bundle["students"], key=lambda s: s["학번"])
    assert kim["판독주의"] == ["2쪽 전사 없음"]
    assert [Path(p).name for p in kim["원본쪽"]] == ["S-AA11_p01.png", "S-AA11_p02.png"]
    assert "LOW_CONFIDENCE" in {r["code"] for r in kim["우선검수사유"]}
    assert "LOW_CONFIDENCE" not in {r["code"] for r in lee["우선검수사유"]}


def test_review_server_only_serves_masked_copies(masked):
    result = masked / "세특 결과"
    server = serve_review._ReviewServer(("127.0.0.1", 0), result, "tok")
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def status(path, token="tok"):
        try:
            return urlopen(f"http://127.0.0.1:{server.server_port}/api/scan?token={token}&path={quote(path)}", timeout=5).status
        except HTTPError as exc:
            return exc.code

    try:
        copy = f"마스킹사본/{CLS}/S-AA11_p01.png"
        assert status(copy) == 200
        assert status(copy, "x") == 403
        for path in (f"인적크롭/{CLS}/S-AA11_p01_crop.png", "마스킹사본/../명렬.json",
                     f"마스킹사본/../인적크롭/{CLS}/S-AA11_p01_crop.png", "../../IMG_9.png", ""):
            assert status(path) == 404
    finally:
        server.shutdown()
        server.server_close()


# ── serve-mask 명령 전체 ──

def test_serve_mask_combines_split_class_files_and_uses_filename_ids(tmp_path, monkeypatch):
    pymupdf = pytest.importorskip("pymupdf")
    monkeypatch.setenv("SETEUK_HOME", str(tmp_path / "home"))
    root = tmp_path / "활동"
    root.mkdir()
    wb = Workbook()
    for row in (("학번", "이름", "총점"), (KIM, "김가상", 10), (LEE, "이가상", 9)):
        wb.active.append(row)
    wb.save(root / "채점표.xlsx")
    for name, count in ((f"{KIM}_김가상.pdf", 2), (f"{LEE}_이가상.pdf", 1)):
        doc = pymupdf.open()
        for _ in range(count):
            doc.new_page(width=200, height=300)
        (root / name).write_bytes(doc.tobytes())
    scan = pa.scan_activity(root)
    pa.finalize_preparation(root, {
        "activity_name": "글쓰기", "target_bytes": 600, "max_bytes": 700, "evaluation_complete": True,
        "assignments": [{"source_id": s["source_id"], "class_label": "1-1",
                         "roles": ["population", "evaluation"] if s["kind"] == "table-sheet" else ["answer"]}
                        for s in scan["sources"]]})
    seen = {}

    def teacher(server, poll_interval=0):
        info = next(iter(server.class_pages.values()))
        seen.update(hints=info["hints"], classes=len(server.class_pages))
        cls = next(iter(server.class_pages))
        server.commit_result = pa._commit_mask_assignments(root, server.class_pages, form(), [
            {"class_label": cls, "page_index": i, "student_id": h} for i, h in enumerate(info["hints"])])

    monkeypatch.setattr(pa._MaskServer, "serve_forever", teacher)
    assert pa.serve_mask_ui(root, open_browser=False, dpi=72) == 0
    assert seen == {"hints": [KIM, KIM, LEE], "classes": 1}
    summary = json.loads((pa._work_dir(root) / pa.MASK_SUMMARY_NAME).read_text(encoding="utf-8"))
    assert summary["총마스킹파일수"] == 3 and "김가상" not in json.dumps(summary, ensure_ascii=False)
