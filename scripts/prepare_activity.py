#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""세특 활동 준비실 — 로컬 자료 분류·학생 연결·AI용 요약 분리.

브라우저는 교사의 컴퓨터에서만 열리고 서버는 127.0.0.1에만 바인드된다.
실명·학번·원본 경로는 ``활동준비(로컬전용).json``에만 기록한다. stdout과
``활동준비요약(AI용).json``에는 파일명, 실명, 학번을 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_mod
import json
import math
import os
import re
import secrets
import sys
import threading
import webbrowser
from collections import Counter, defaultdict
from datetime import date, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import extract_sources
import mask_images
import pseudonymize


SCRIPT_DIR = Path(__file__).resolve().parent
TOOLS_DIR = SCRIPT_DIR.parent / "tools"
PREP_HTML = TOOLS_DIR / "활동준비.html"
PREP_CSS = TOOLS_DIR / "활동준비.css"
PREP_JS = TOOLS_DIR / "활동준비.js"
FONT_PATH = "/fonts/WantedSans.woff2"
FONT_FILE = TOOLS_DIR / "fonts" / "WantedSans.woff2"
LOCAL_MANIFEST_NAME = "활동준비(로컬전용).json"
SAFE_SUMMARY_NAME = "활동준비요약(AI용).json"
PROFILE_DRAFT_NAME = "활동프로파일_초안.json"
# 준비 전부터 개인정보 훅이 이 폴더의 원본을 막게 하는 표식. destroy가 함께 지운다.
ACTIVITY_MARKER_NAME = ".세특활동진행중.json"
# 산출물 위치: 교사가 여는 파일은 결과 폴더에, 나머지는 그 안의 작업 폴더에 둔다.
OUTPUT_DIR_NAME = "세특 결과"
WORK_DIR_NAME = "작업파일"

SUPPORTED_SUFFIXES = {
    ".xlsx", ".xls", ".hwpx", ".hwp", ".txt", ".html", ".htm",
    ".docx", ".pdf", ".png", ".jpg", ".jpeg",
}
SKIP_NAMES = {
    LOCAL_MANIFEST_NAME, SAFE_SUMMARY_NAME, PROFILE_DRAFT_NAME,
}
SKIP_PREFIXES = ("~$", ".")
OUTPUT_MARKERS = (
    "검수", "토큰본", "토큰초안", "매핑", "명렬", "세특실행", "생성계약", "실명초안",
)
EVALUATION_WORDS = ("채점", "점수", "평가", "성적", "총점", "등급")
POPULATION_WORDS = ("명단", "명렬", "출석", "학생목록")
REFERENCE_WORDS = ("안내", "과제", "루브릭", "평가기준", "참고", "문항")
OBSERVATION_WORDS = ("관찰", "메모", "기록")
ANSWER_WORDS = ("답안", "제출", "학생", "원본", "산출물", "보고서", "비평")

ROLE_LABELS = {
    "population": "대상 학생 기준",
    "answer": "학생 답안",
    "evaluation": "교사 평가",
    "reference": "활동 안내·루브릭",
    "observation": "교사 관찰 기록",
}


def _safe_rel(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _source_id(kind: str, relative_paths: list[str], sheet: str = "", class_label: str = "") -> str:
    raw = "\0".join([kind, *sorted(relative_paths), sheet, class_label])
    return "SRC-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12].upper()


def normalize_student_id(value) -> str | None:
    text = str(value or "").strip().replace(",", "")
    if text.endswith(".0"):
        text = text[:-2]
    digits = re.sub(r"\D", "", text)
    return digits or None


def class_from_student_id(student_id: str | None) -> str | None:
    sid = normalize_student_id(student_id)
    if not sid:
        return None
    if len(sid) == 5 and sid[0] in "123":
        return f"{sid[0]}-{int(sid[1:3])}"
    if len(sid) == 4 and sid[0] in "123":
        return f"{sid[0]}-{int(sid[1])}"
    return None


def infer_class_label(*texts: str, student_id: str | None = None) -> str | None:
    for text in texts:
        compact = str(text or "")
        match = re.search(r"([1-3])\s*학년\D{0,6}(\d{1,2})\s*반", compact)
        if match:
            return f"{match.group(1)}-{int(match.group(2))}"
        match = re.search(r"(?<!\d)([1-3])\s*[-_]\s*(\d{1,2})(?!\d)", compact)
        if match:
            return f"{match.group(1)}-{int(match.group(2))}"
    return class_from_student_id(student_id)


# 카메라·스캐너·메신저가 붙인 이름. 뒤의 번호는 일련번호이지 학번이 아니다.
CAMERA_NAME_RE = re.compile(
    r"^(?:img|dsc[nf]?|pxl|mvimg|photo|scan|image|kakaotalk|screenshot|스크린샷|사진|스캔|캡처)(?![a-z가-힣])",
    re.IGNORECASE)
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}


def _natural_key(path) -> list:
    """IMG_2가 IMG_10보다 앞에 오도록 숫자는 숫자로 비교한다."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part)
            for part in re.split(r"(\d+)", str(path).casefold()) if part]


def parse_filename_identity(filename: str) -> dict:
    """학생별 파일명에서 학번과 이름 후보를 뽑는다.

    연도·회차를 학생 번호로 오인하지 않도록 4~6자리 숫자를 우선하며, 1~3자리
    출석번호는 파일명 맨 앞에 있을 때만 후보로 둔다. 짧은 번호는 반 정보 없이는
    전역 식별자로 쓰지 않고 준비 화면에서 확인 코드가 붙는다.
    """
    stem = Path(filename).stem
    # 촬영 날짜·시각(20261102_153000)과 0으로 시작하는 일련번호는 학번이 아니다.
    undated = re.sub(r"(?<!\d)20\d{6}(?:[_\-\s]?\d{6}(?!\d))?", " ", stem)
    candidates = [c for c in re.findall(r"(?<!\d)(\d{4,6})(?!\d)", undated) if not c.startswith("0")]
    if CAMERA_NAME_RE.match(stem):
        candidates = [c for c in candidates if re.fullmatch(r"[1-3]\d{4}", c)]
    student_id = candidates[0] if candidates else None
    if student_id and re.fullmatch(r"20\d{2}", student_id) and not re.match(r"20[1-3]\d{2}", student_id):
        student_id = None
    if student_id is None and not re.match(r"^\s*[1-3]\s*[-_]\s*\d{1,2}(?:\D|$)", stem):
        short = re.match(r"^\s*(\d{1,3})(?:[_\-\s]|$)", stem)
        student_id = short.group(1) if short else None
        # '6_2학년3반_스캔.pdf'의 6은 자료 번호다. 반 전체를 묶은 PDF로 본다.
        if student_id and Path(filename).suffix.lower() == ".pdf" and re.search(r"학년.{0,3}\d{1,2}\s*반", stem):
            student_id = None

    name = None
    without_id = stem
    if student_id:
        without_id = re.sub(re.escape(student_id), " ", without_id, count=1)
    words = re.findall(r"[가-힣]{2,5}", without_id)
    stop = set(ANSWER_WORDS + REFERENCE_WORDS + OBSERVATION_WORDS + EVALUATION_WORDS)
    for word in words:
        if word not in stop and not any(marker in word for marker in ("초안", "수정본", "최종", "성찰")):
            name = word
            break
    return {"student_id": normalize_student_id(student_id), "name": name}


def _is_skipped(path: Path, root: Path) -> bool:
    rel_parts = path.relative_to(root).parts
    if OUTPUT_DIR_NAME in rel_parts[:-1]:
        return True
    if any(part.startswith(".") or part in {"__pycache__", "node_modules"} for part in rel_parts[:-1]):
        return True
    if path.name in SKIP_NAMES or path.name.startswith(SKIP_PREFIXES):
        return True
    return any(marker in path.stem for marker in OUTPUT_MARKERS)


def _candidate_files(root: Path) -> list[Path]:
    files = []
    for path in root.rglob("*"):
        if not path.is_file() or _is_skipped(path, root):
            continue
        if path.suffix.lower() in SUPPORTED_SUFFIXES:
            files.append(path)
    return sorted(files, key=lambda p: _safe_rel(p, root).casefold())


def _unreadable_count(root: Path) -> int:
    """준비실이 읽지 못하는 형식이라 목록에서 빠진 파일 수(.csv 등). 이름은 밝히지 않는다."""
    return sum(1 for path in root.rglob("*") if path.is_file() and not _is_skipped(path, root)
               and path.suffix and path.suffix.lower() not in SUPPORTED_SUFFIXES)


def _file_signature(path: Path, root: Path) -> str:
    stat = path.stat()
    raw = f"{_safe_rel(path, root)}\0{stat.st_size}\0{stat.st_mtime_ns}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _input_fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    for path in _candidate_files(root):
        digest.update(_file_signature(path, root).encode("ascii"))
    return digest.hexdigest()


def _source_signature(source: dict, root: Path) -> str:
    digest = hashlib.sha256()
    for relative in sorted(source.get("relative_paths", [])):
        path = root / relative
        if path.is_file():
            digest.update(_file_signature(path, root).encode("ascii"))
    digest.update(str(source.get("sheet") or "").encode("utf-8"))
    return digest.hexdigest()


def _work_dir(root: Path) -> Path:
    return root / OUTPUT_DIR_NAME / WORK_DIR_NAME


def _load_local_manifest(root: Path) -> dict | None:
    path = _work_dir(root) / LOCAL_MANIFEST_NAME
    if not path.is_file():
        path = root / LOCAL_MANIFEST_NAME  # 예전 위치(활동 폴더 바로 아래)
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) and value.get("로컬전용") is True else None


def preparation_status(activity_dir) -> dict:
    """경로·실명을 출력하지 않고 준비실을 다시 열어야 하는지만 판정한다."""
    root = Path(activity_dir).resolve()
    if not root.is_dir():
        raise ValueError("활동 폴더를 찾을 수 없습니다.")
    manifest = _load_local_manifest(root)
    current = _input_fingerprint(root)
    if not manifest:
        return {"ready": False, "reason": "NOT_PREPARED"}
    unchanged = manifest.get("입력지문") == current
    return {
        "ready": unchanged and manifest.get("준비완료") is True,
        "reason": "UNCHANGED" if unchanged else "INPUT_CHANGED",
    }


def _activity_groups(sources: list[dict]) -> list[dict]:
    """뚜렷한 상위 폴더가 둘 이상일 때만 활동 선택기를 만든다."""
    grouped: dict[str, list[str]] = defaultdict(list)
    for source in sources:
        relative_paths = source.get("relative_paths") or []
        if not relative_paths:
            continue
        first_parts = {Path(relative).parts[0] for relative in relative_paths if Path(relative).parts}
        if len(first_parts) != 1:
            continue
        label = next(iter(first_parts))
        if re.fullmatch(r"[1-3]\s*[-_]\s*\d{1,2}", label) or label in {"답안", "채점표", "명단", "자료"}:
            continue
        grouped[label].append(source["source_id"])
    if len(grouped) < 2:
        return []
    return [
        {"group_id": "ACT-" + hashlib.sha256(label.encode("utf-8")).hexdigest()[:8].upper(),
         "name": label, "source_ids": source_ids, "source_count": len(source_ids)}
        for label, source_ids in sorted(grouped.items())
    ]


def _class_for_students(students: list[dict], *fallback_texts: str) -> str | None:
    labels = {class_from_student_id(s.get("학번")) for s in students}
    labels.discard(None)
    if len(labels) == 1:
        return next(iter(labels))
    return infer_class_label(*fallback_texts)


def _table_sources(path: Path, root: Path, include_private: bool) -> list[dict]:
    relative = _safe_rel(path, root)
    sources = []
    try:
        sheets = pseudonymize._sheets_from_xlsx(path)
    except Exception as exc:
        return [{
            "source_id": _source_id("table-error", [relative]),
            "kind": "table-error", "display_name": relative, "relative_paths": [relative],
            "class_label": infer_class_label(relative), "suggested_roles": [],
            "student_count": 0, "file_count": 1,
            "warnings": [f"표를 읽지 못했습니다: {type(exc).__name__}"],
        }]

    for sheet_name, rows in sheets:
        result = pseudonymize._detect_from_rows(rows)
        students = result.get("students", [])
        if not students:
            continue
        # 첫 학생 줄부터는 머리글이 아니다. 학생 글 속의 '평가' 같은 말로 역할을 정하지 않는다.
        first = str(students[0].get("이름") or "").strip()
        end = next((i for i, row in enumerate(rows[:8]) if first and first in [str(c or "").strip() for c in row]), 8)
        headers = " ".join(str(c) for row in rows[:end] for c in row if c)
        haystack = f"{path.stem} {sheet_name} {headers}".replace(" ", "")
        roles = ["population"]
        if any(word in haystack for word in EVALUATION_WORDS):
            roles.append("evaluation")
        if pseudonymize._memo_has_data(rows, pseudonymize.ANSWER_HEADER_ALIASES):
            roles.append("answer")
        class_label = _class_for_students(students, sheet_name, relative)
        source = {
            "source_id": _source_id("table-sheet", [relative], sheet_name, class_label or ""),
            "kind": "table-sheet", "display_name": f"{relative} · {sheet_name}",
            "relative_paths": [relative], "sheet": sheet_name,
            "class_label": class_label or "", "suggested_roles": roles,
            "student_count": len(students), "file_count": 1,
            "warnings": list(result.get("확인사유", [])),
        }
        if include_private:
            source["_students"] = students
        sources.append(source)
    return sources


def _document_roles(path: Path) -> list[str]:
    name = path.stem.replace(" ", "")
    if any(word in name for word in OBSERVATION_WORDS):
        return ["observation"]
    if any(word in name for word in REFERENCE_WORDS) and not any(
            word in name for word in ("답안", "제출", "산출물", "보고서")):
        return ["reference"]  # "과제 제출물"은 참고 자료가 아니라 답안이다
    if any(word in name for word in EVALUATION_WORDS):
        return ["evaluation"]
    return ["answer"]


def scan_activity(activity_dir, include_private: bool = False) -> dict:
    root = Path(activity_dir).resolve()
    if not root.is_dir():
        raise ValueError("활동 폴더를 찾을 수 없습니다.")

    files = _candidate_files(root)
    individual_groups: dict[tuple[str, str], list[tuple[Path, dict]]] = defaultdict(list)
    documents: list[Path] = []
    table_sources: list[dict] = []

    for path in files:
        identity = parse_filename_identity(path.name)
        explicit_non_answer = any(word in path.stem.replace(" ", "") for word in
                                  POPULATION_WORDS + EVALUATION_WORDS + REFERENCE_WORDS + OBSERVATION_WORDS)
        if identity["student_id"] and not explicit_non_answer:
            class_label = infer_class_label(_safe_rel(path.parent, root), path.name,
                                            student_id=identity["student_id"]) or ""
            individual_groups[(_safe_rel(path.parent, root), class_label)].append((path, identity))
            continue
        if path.suffix.lower() == ".xlsx":
            found = _table_sources(path, root, include_private)
            if found:
                table_sources.extend(found)
                continue
        documents.append(path)

    sources = list(table_sources)
    for (parent, class_label), members in sorted(individual_groups.items()):
        rels = [_safe_rel(path, root) for path, _ in members]
        students = [{"학번": ident["student_id"], "이름": ident.get("name") or "",
                     "출처": rel} for rel, (_, ident) in zip(rels, members)]
        unique_student_count = len({student["학번"] for student in students if student["학번"]})
        short_ids = sum(1 for s in students if len(s["학번"] or "") <= 3)
        warnings = []
        if short_ids:
            warnings.append(f"반 정보가 필요한 짧은 번호 파일 {short_ids}개")
        source = {
            "source_id": _source_id("individual-files", rels, class_label=class_label),
            "kind": "individual-files",
            "display_name": f"{parent or '현재 폴더'} · 학생별 파일 {len(members)}개",
            "relative_paths": rels, "class_label": class_label,
            "suggested_roles": ["answer"], "student_count": unique_student_count,
            "file_count": len(members), "warnings": warnings,
        }
        if include_private:
            source["_students"] = students
        sources.append(source)

    # 학번 없는 사진이 여러 장이면 폴더별로 한 자료로 묶는다. 학생 연결은 마스킹 확인 화면에서 한다.
    photo_groups: dict[Path, list[Path]] = defaultdict(list)
    for path in documents:
        if path.suffix.lower() in IMAGE_SUFFIXES and _document_roles(path) == ["answer"]:
            photo_groups[path.parent].append(path)
    for folder, members in photo_groups.items():
        if len(members) < 2:
            continue
        members.sort(key=lambda p: _natural_key(p.name))
        documents = [path for path in documents if path not in set(members)]
        rels = [_safe_rel(path, root) for path in members]
        folder_name = _safe_rel(folder, root)
        sources.append({
            "source_id": _source_id("document", rels), "kind": "document",
            "display_name": f"{'현재 폴더' if folder_name in ('', '.') else folder_name} · 사진 {len(rels)}장",
            "relative_paths": rels, "class_label": infer_class_label(folder_name) or "",
            "suggested_roles": ["answer"], "student_count": None, "file_count": len(rels),
            "warnings": ["사진 이름에 학번이 없어 순서대로 학생에게 나눕니다. 마스킹 확인 화면에서 맞춰 주세요."],
        })

    for path in documents:
        relative = _safe_rel(path, root)
        roles = _document_roles(path)
        sources.append({
            "source_id": _source_id("document", [relative]), "kind": "document",
            "display_name": relative, "relative_paths": [relative],
            "class_label": infer_class_label(relative) or "", "suggested_roles": roles,
            "student_count": None, "file_count": 1,
            "warnings": (["한 파일 안의 학생 구분은 정규화 단계에서 확인합니다."]
                         if "answer" in roles else []),
        })

    sources.sort(key=lambda s: (s.get("class_label") or "ZZZ", s["display_name"].casefold()))
    fingerprint = _input_fingerprint(root)
    signatures = {source["source_id"]: _source_signature(source, root) for source in sources}
    previous_manifest = _load_local_manifest(root)
    previous = {"available": False, "unchanged": False, "assignments": [], "settings": {},
                "changed_source_ids": []}
    if previous_manifest:
        saved_signatures = previous_manifest.get("자료지문", {})
        previous = {
            "available": True,
            "unchanged": previous_manifest.get("입력지문") == fingerprint,
            "assignments": [
                {"source_id": item.get("source_id"), "roles": item.get("roles", []),
                 "class_label": item.get("반", "")}
                for item in previous_manifest.get("자료배정", [])
                if item.get("source_id") in signatures
            ],
            "settings": {
                "activity_name": previous_manifest.get("활동명", ""),
                "target_bytes": previous_manifest.get("작성설정", {}).get("목표바이트"),
                "max_bytes": previous_manifest.get("작성설정", {}).get("최대바이트"),
                "evaluation_date": previous_manifest.get("작성설정", {}).get("평가확인일", ""),
            },
            "changed_source_ids": [
                source_id for source_id, signature in signatures.items()
                if saved_signatures.get(source_id) != signature
            ],
        }
    return {
        "activity_dir": str(root), "file_count": len(files), "source_count": len(sources),
        "sources": sources, "today": date.today().isoformat(), "input_fingerprint": fingerprint,
        "activity_groups": _activity_groups(sources), "previous": previous,
    }


def _merge_students(sources: list[dict]) -> tuple[dict[str, dict], list[str]]:
    merged: dict[str, dict] = {}
    codes = []
    for source in sources:
        for raw in source.get("_students", []):
            sid = normalize_student_id(raw.get("학번"))
            if not sid:
                continue
            origin = raw.get("출처") or source.get("display_name", "")
            student = {"학번": sid, "이름": str(raw.get("이름") or "").strip(),
                       "출처": origin, "출처들": [origin]}
            if sid in merged and merged[sid].get("이름") and student["이름"] \
                    and merged[sid]["이름"] != student["이름"]:
                codes.append("IDENTITY_CONFLICT")
                continue
            if sid in merged:
                if origin not in merged[sid].setdefault("출처들", []):
                    merged[sid]["출처들"].append(origin)
                if not merged[sid].get("이름") and student["이름"]:
                    merged[sid]["이름"] = student["이름"]
            else:
                merged[sid] = student
    return merged, codes


def _atomic_json(path: Path, value: dict) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def finalize_preparation(activity_dir, config: dict) -> dict:
    root = Path(activity_dir).resolve()
    scan = scan_activity(root, include_private=True)
    by_id = {source["source_id"]: source for source in scan["sources"]}

    activity_name = str(config.get("activity_name") or "").strip()
    if not activity_name:
        return {"ok": False, "message": "활동명을 입력해 주세요."}
    if not config.get("evaluation_complete"):
        return {"ok": False, "message": "교사 평가 완료를 확인해 주세요."}
    try:
        target_bytes = int(config.get("target_bytes"))
        max_bytes = int(config.get("max_bytes"))
    except (TypeError, ValueError):
        return {"ok": False, "message": "목표·최대 바이트를 숫자로 입력해 주세요."}
    if target_bytes <= 0 or max_bytes < target_bytes:
        return {"ok": False, "message": "최대 바이트는 목표 바이트 이상이어야 합니다."}

    class_sources: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    local_assignments = []
    unknown_sources = []
    for assignment in config.get("assignments", []):
        source = by_id.get(str(assignment.get("source_id") or ""))
        if not source:
            unknown_sources.append(str(assignment.get("source_id") or ""))
            continue
        class_label = str(assignment.get("class_label") or source.get("class_label") or "반 미지정").strip()
        roles = [role for role in assignment.get("roles", []) if role in ROLE_LABELS]
        for role in roles:
            class_sources[class_label][role].append(source)
        local_assignments.append({
            "source_id": source["source_id"], "roles": roles, "반": class_label,
            "종류": source["kind"], "경로": source["relative_paths"],
            "시트": source.get("sheet"), "학생": source.get("_students", []),
        })

    if unknown_sources:
        return {"ok": False, "message": "자료 목록이 바뀌었습니다. 준비 화면을 새로 고쳐 주세요."}
    if not class_sources:
        return {"ok": False, "message": "사용할 자료의 역할을 하나 이상 선택해 주세요."}

    class_summaries = []
    all_codes: list[str] = []
    local_classes = []
    has_evaluation = False
    has_answer = False
    for class_index, class_label in enumerate(sorted(class_sources), start=1):
        roles = class_sources[class_label]
        if not any(roles.get(role) for role in ("population", "answer", "evaluation")):
            continue
        pop_sources = roles.get("population", [])
        answer_sources = roles.get("answer", [])
        eval_sources = roles.get("evaluation", [])
        has_evaluation = has_evaluation or bool(eval_sources)
        has_answer = has_answer or bool(answer_sources)

        population, pop_codes = _merge_students(pop_sources)
        answers, answer_codes = _merge_students(
            [s for s in answer_sources if s.get("kind") == "individual-files"]
        )
        codes = pop_codes + answer_codes
        authoritative_population = any(s.get("kind") != "individual-files" for s in pop_sources)
        unified_answers = sum(1 for s in answer_sources if s.get("kind") != "individual-files")

        if not population:
            codes.append("NO_POPULATION_SOURCE")
        elif not authoritative_population:
            codes.append("POPULATION_FROM_ANSWERS")
        if not eval_sources:
            codes.append("NO_EVALUATION_SOURCE")
        if not answer_sources:
            codes.append("NO_ANSWER_SOURCE")
        # 반 전체 답안이 한 파일인 것은 흔한 정상 입력이다. 이 단계에서는 파일의
        # 역할과 반만 확정하고, 학생별 경계는 뒤의 정규화 단계가 처리한다. 교사에게
        # 개별 파일로 쪼개라고 요구하거나 확인코드로 격상하지 않는다.

        unmatched_ids = sorted(set(answers) - set(population)) if population else sorted(answers)
        for sid in sorted(set(answers) & set(population)):
            left = population[sid].get("이름")
            right = answers[sid].get("이름")
            if left and right and left != right:
                codes.append("IDENTITY_CONFLICT")

        if population and authoritative_population and not unified_answers:
            missing_count = len(set(population) - set(answers))
        else:
            missing_count = None

        codes = sorted(set(codes))
        all_codes.extend(codes)
        safe_class_label = class_label
        normalized_class = infer_class_label(class_label)
        if normalized_class:
            safe_class_label = normalized_class
        elif class_label not in {"전체", "반 미지정"}:
            safe_class_label = f"자료묶음-{class_index:02d}"
        answer_exts = sorted({
            Path(rel).suffix.lower()
            for source in answer_sources
            for rel in source.get("relative_paths", [])
            if Path(rel).suffix
        })
        class_summaries.append({
            "반": safe_class_label, "대상": len(population), "개별답안연결": len(answers),
            "통합답안자료": unified_answers, "답안형식": answer_exts,
            "미제출추정": missing_count,
            "대상밖답안": len(unmatched_ids), "평가자료": len(eval_sources),
            "확인코드": codes,
        })
        local_classes.append({
            "반": class_label, "대상학생": list(population.values()),
            "개별답안학생": list(answers.values()), "대상밖답안학번": unmatched_ids,
            "통합답안자료수": unified_answers, "확인코드": codes,
        })

    all_codes = sorted(set(all_codes))
    blocking_codes = {
        "NO_POPULATION_SOURCE", "NO_EVALUATION_SOURCE", "NO_ANSWER_SOURCE",
        "IDENTITY_CONFLICT", "UNMAPPABLE_ANSWER", "DUPLICATE_STUDENT_ID",
        "ROSTER_EXTERNAL_STUDENT",
    }
    interview_ready = has_evaluation and has_answer and not (set(all_codes) & blocking_codes)

    opening_phrase = str(config.get("opening_phrase") or "").strip()
    checked_at = datetime.now().astimezone().isoformat(timespec="seconds")
    override_date = str(config.get("evaluation_date_override") or "").strip()
    if override_date:
        checked_at = override_date
    local_writing_settings = {
        "목표바이트": target_bytes, "최대바이트": max_bytes,
        "평가완료": True, "평가확인일": checked_at,
        "미제출처리": "답안이 없으면 초안을 만들지 않되, 명시적으로 연결한 교사 관찰 근거가 있을 때만 그 근거로 작성하고 우선 검수",
    }
    if opening_phrase:
        local_writing_settings["문두"] = opening_phrase
    source_signatures = {source_id: _source_signature(source, root) for source_id, source in by_id.items()}
    local_manifest = {
        "schema_version": 2, "로컬전용": True, "준비완료": True,
        "활동폴더": str(root), "입력지문": scan["input_fingerprint"], "자료지문": source_signatures,
        "활동명": activity_name, "작성설정": local_writing_settings,
        "자료배정": local_assignments, "반별연결": local_classes,
    }
    role_counts = defaultdict(int)
    for assignment in local_assignments:
        for role in assignment["roles"]:
            role_counts[role] += 1
    safe_summary = {
        "schema_version": 2, "활동명": activity_name,
        "준비상태": "인터뷰 가능" if interview_ready else "확인 필요",
        "작성설정": dict(local_writing_settings),
        "반별현황": class_summaries, "확인코드": all_codes,
        "자료현황": {
            "답안": role_counts["answer"], "채점표": role_counts["evaluation"],
            "명단": role_counts["population"],
            "추가자료": role_counts["reference"] + role_counts["observation"],
        },
        "다음단계": "세특 구조·문체 인터뷰" if interview_ready else "확인코드 해결",
    }
    profile_draft = {
        "활동명": activity_name,
        "목표바이트": target_bytes, "상한바이트": max_bytes, "최대바이트": max_bytes,
        "평가자료확인일": safe_summary["작성설정"]["평가확인일"],
        "예외": {"미제출": safe_summary["작성설정"]["미제출처리"]},
        "입력준비상태": safe_summary["준비상태"],
    }
    if opening_phrase:
        profile_draft["문두"] = opening_phrase

    work = _work_dir(root)
    work.mkdir(parents=True, exist_ok=True)
    _atomic_json(work / LOCAL_MANIFEST_NAME, local_manifest)
    _atomic_json(work / SAFE_SUMMARY_NAME, safe_summary)
    _atomic_json(work / PROFILE_DRAFT_NAME, profile_draft)
    return {"ok": True, "ready": interview_ready, "summary": safe_summary,
            "message": "활동 준비를 저장했습니다."}


class _PreparationServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address, activity_dir: Path, token: str):
        super().__init__(server_address, _PreparationHandler)
        self.activity_dir = activity_dir
        self.token = token


class _PreparationHandler(BaseHTTPRequestHandler):
    server: _PreparationServer

    def log_message(self, format, *args):  # noqa: A003 - BaseHTTPRequestHandler API
        return

    def _headers(self, content_type: str, length: int):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; "
                         "style-src 'self'; script-src 'self'; img-src 'self' data:; "
                         "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()

    def _send_bytes(self, body: bytes, content_type: str):
        self._headers(content_type, len(body))
        self.wfile.write(body)

    def _send_json(self, value: dict, status=HTTPStatus.OK):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        parsed = urlparse(self.path)
        query_token = parse_qs(parsed.query).get("token", [""])[0]
        header_token = self.headers.get("X-Seteuk-Token", "")
        return secrets.compare_digest(query_token or header_token, self.server.token)

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path == "/" and self._authorized():
            html = PREP_HTML.read_text(encoding="utf-8").replace("__SETEUK_TOKEN__", self.server.token)
            self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/활동준비.css":
            self._send_bytes(PREP_CSS.read_bytes(), "text/css; charset=utf-8")
            return
        if path == "/활동준비.js":
            self._send_bytes(PREP_JS.read_bytes(), "text/javascript; charset=utf-8")
            return
        if path == FONT_PATH and FONT_FILE.is_file():
            self._send_bytes(FONT_FILE.read_bytes(), "font/woff2")
            return
        if path == "/api/scan" and self._authorized():
            self._send_json(scan_activity(self.server.activity_dir))
            return
        self._send_json({"ok": False, "message": "찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlparse(self.path)
        if not self._authorized():
            self._send_json({"ok": False, "message": "세션이 만료되었습니다."}, HTTPStatus.FORBIDDEN)
            return
        if parsed.path not in {"/api/finalize", "/api/cancel"}:
            self._send_json({"ok": False, "message": "찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)
            return
        if parsed.path == "/api/cancel":
            self._send_json({"ok": True, "message": "준비를 취소했습니다."})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 1_000_000:
                raise ValueError("요청이 너무 큽니다.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            result = finalize_preparation(self.server.activity_dir, payload)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json({"ok": False, "message": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self._send_json(result, HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST)
        if result.get("ok"):
            timer = threading.Timer(1.0, self.server.shutdown)
            timer.daemon = True
            timer.start()


def serve_preparation(activity_dir, open_browser=True, port=0, force=False) -> int:
    root = Path(activity_dir).resolve()
    if not root.is_dir():
        print("활동 폴더를 찾을 수 없습니다.")
        return 1
    for asset in (PREP_HTML, PREP_CSS, PREP_JS):
        if not asset.is_file():
            print("활동 준비 화면 파일이 없습니다. 스킬을 다시 설치해 주세요.")
            return 1
    if not force:
        status = preparation_status(root)
        if status["ready"]:
            print("활동 준비가 이미 끝났고 입력 자료도 바뀌지 않았습니다. 문장 인터뷰를 이어가세요.")
            return 0
    token = "seteuk-" + secrets.token_urlsafe(24)  # 훅이 AI 접속을 알아보는 접두어
    server = _PreparationServer(("127.0.0.1", int(port)), root, token)
    url = f"http://127.0.0.1:{server.server_port}/?token={token}"
    print(f"세특 활동 준비실을 열었습니다: {url}")
    print("화면에서 [준비 완료]를 누르면 이 실행은 자동으로 끝납니다.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.15)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _col_letter(index: int) -> str:
    """0-indexed 열 번호를 엑셀 열 문자(A, B, ..., AA)로 바꾼다."""
    result = []
    n = index + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result.append(chr(ord("A") + rem))
    return "".join(reversed(result))


def _safe_class_name(raw_label: str, index: int = 1) -> str:
    label = str(raw_label or "").strip()
    norm = infer_class_label(label)
    if norm:
        return norm
    if label in {"전체", "반 미지정", ""}:
        return label or "반 미지정"
    return f"자료묶음-{index:02d}"


def _load_manifest_or_raise(activity_dir) -> tuple[Path, dict]:
    root = Path(activity_dir).resolve()
    if not root.is_dir():
        raise ValueError("활동 폴더를 찾을 수 없습니다.")
    manifest = _load_local_manifest(root)
    if not manifest or manifest.get("준비완료") is not True:
        raise ValueError("활동 준비가 완료되지 않았습니다. 먼저 prepare_activity.py serve로 자료를 확정해 주세요.")
    return root, manifest


def _pdf_page_texts(path: Path) -> tuple[list[str], list[tuple[float, float]]]:
    """PDF 페이지별 텍스트와 (width, height)를 로컬에서 추출한다."""
    try:
        import pymupdf

        doc = pymupdf.open(str(path))
        try:
            texts = [page.get_text("text") or "" for page in doc]
            sizes = [(float(page.rect.width), float(page.rect.height)) for page in doc]
        finally:
            doc.close()
        return texts, sizes
    except ImportError:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        texts = [(page.extract_text() or "") for page in reader.pages]
        sizes = [
            (float(page.mediabox.width), float(page.mediabox.height))
            for page in reader.pages
        ]
        return texts, sizes


def _match_student_in_text(text: str, students: list[dict]) -> str | None:
    """텍스트 안에서 학번(우선) 또는 고유 실명을 찾아 학번을 반환한다(로컬 전용)."""
    if not text or not students:
        return None
    compact = re.sub(r"\s+", "", text)
    # 1) 학번 정확 일치(4~6자리 숫자)
    id_hits = []
    for s in students:
        sid = normalize_student_id(s.get("학번"))
        if sid and len(sid) >= 4 and re.search(rf"(?<!\d){re.escape(sid)}(?!\d)", text):
            id_hits.append(sid)
    if len(set(id_hits)) == 1:
        return id_hits[0]
    # 2) 이름 일치(2자 이상, 해당 반 안에서 유일 일치)
    name_hits = []
    for s in students:
        sid = normalize_student_id(s.get("학번"))
        name = str(s.get("이름") or "").strip()
        if sid and len(name) >= 2 and name in compact:
            name_hits.append(sid)
    if len(set(name_hits)) == 1:
        return name_hits[0]
    return None


def _inspect_pdf_file(path: Path, students: list[dict] | None = None) -> dict:
    """PDF의 페이지 수·텍스트/스캔 판정·인식 인원 수만 익명으로 반환한다."""
    texts, sizes = _pdf_page_texts(path)
    page_count = len(texts)
    char_counts = [len(re.sub(r"\s+", "", t)) for t in texts]
    text_pages = sum(1 for c in char_counts if c >= 30)
    avg_chars = round(sum(char_counts) / page_count, 1) if page_count else 0.0
    is_text = page_count > 0 and text_pages >= max(1, (page_count + 1) // 2) and avg_chars >= 40.0
    orientations = {"세로" if h >= w else "가로" for w, h in sizes}
    orientation = next(iter(orientations)) if len(orientations) == 1 else ("혼합" if orientations else "미상")

    info: dict = {
        "페이지수": page_count,
        "텍스트페이지수": text_pages,
        "평균텍스트문자수": avg_chars,
        "판정": "pdf-text" if is_text else "pdf-scan",
        "페이지방향": orientation,
    }
    if is_text and students:
        matched_sids = set()
        unmatched_pages = 0
        for t in texts:
            sid = _match_student_in_text(t, students)
            if sid:
                matched_sids.add(sid)
            else:
                unmatched_pages += 1
        info["인식학생수"] = len(matched_sids)
        info["미인식페이지수"] = unmatched_pages
    return info


def _inspect_xlsx_headers(path: Path, sheet: str | None, students: list[dict] | None = None) -> list[dict]:
    """엑셀 지정 시트의 헤더 열(열 문자 + 헤더 라벨)만 실명 없이 반환한다."""
    sheets = pseudonymize._sheets_from_xlsx(path)
    target_rows = None
    for sname, rows in sheets:
        if sheet is None or sname == sheet:
            target_rows = rows
            break
    if not target_rows:
        return []

    student_names = {
        str(s.get("이름") or "").strip()
        for s in (students or [])
        if len(str(s.get("이름") or "").strip()) >= 2
    }
    # 첫 학생 데이터 행(4~6자리 학번 또는 2자 이상 학생 실명 포함)을 찾는다.
    first_data_row = len(target_rows)
    for r_idx, row in enumerate(target_rows[:25]):
        for cell in row[:6]:
            s = str(cell or "").strip()
            if re.fullmatch(r"[1-3]\d{3,4}", s) or (s and s in student_names):
                first_data_row = r_idx
                break
        if first_data_row != len(target_rows):
            break
    header_end = min(first_data_row, 6)
    if header_end == 0:
        return []
    header_rows = target_rows[:header_end]
    max_cols = max((len(r) for r in header_rows), default=0)
    cols = []
    for c_idx in range(max_cols):
        parts = []
        for r in header_rows:
            val = str(r[c_idx]).strip() if c_idx < len(r) and r[c_idx] is not None else ""
            if not val:
                continue
            # 혹시라도 학생 실명/학번이 헤더에 섞였으면 차단한다.
            if re.search(r"(?<!\d)[1-3]\d{3,4}(?!\d)", val) or val in student_names:
                continue
            if val not in parts:
                parts.append(val)
        if parts:
            cols.append({"열": _col_letter(c_idx), "헤더": " / ".join(parts)})
    return cols


def _suggest_columns(details: list[dict]) -> dict:
    """머리글로 짐작한 열. 교사에게 확인받을 때 추천안으로만 쓴다."""
    found: dict[str, list[dict]] = {"answer": [], "evaluation": [], "observation": []}
    for item in details:
        for role in found:
            if role in item["roles"]:
                found[role] += [c for c in item.get("열목록") or [] if c not in found[role]]
    label = lambda c: c["헤더"].split(" / ")[-1].strip()  # noqa: E731
    skip = re.compile(r"^(학번|번호|이름|성명|반|순번|연번|학년)$")
    for role in found:
        found[role] = [c for c in found[role] if not skip.match(label(c))]

    def pick(cols, pattern):
        return next(({"열": c["열"], "이름": label(c)} for c in cols if re.search(pattern, c["헤더"])), None)

    scores = found["evaluation"]
    total = pick(scores, r"총점|합계|총계") or pick(scores, r"점수")
    return {
        "총점": total,
        "요소": [{"열": c["열"], "이름": label(c)} for c in scores
               if c["열"] != (total or {}).get("열") and re.search(r"\(\s*\d+\s*점?\s*\)", c["헤더"])],
        "등급": pick(scores, r"등급|수준|성취도"),
        "메모": pick(found["observation"] or scores, r"관찰|메모|특기|비고"),
        "답안": pick(found["answer"], r"답안|본문|작성|응답|내용"),
    }


def inspect_prepared_activity(activity_dir) -> dict:
    """활동준비(로컬전용).json을 로컬에서 읽어 100% 비식별 자료 상세 요약을 반환한다.

    파일명·경로·실명·학번·학생 원문은 절대 포함하지 않는다.
    """
    root, manifest = _load_manifest_or_raise(activity_dir)
    class_students: dict[str, list[dict]] = {}
    class_counts: list[dict] = []
    for idx, cls in enumerate(manifest.get("반별연결", []), start=1):
        raw_cls = cls.get("반", "")
        safe_cls = _safe_class_name(raw_cls, idx)
        students = cls.get("대상학생", [])
        class_students[raw_cls] = students
        class_counts.append({"반": safe_cls, "대상학생수": len(students)})

    details = []
    for idx, item in enumerate(manifest.get("자료배정", []), start=1):
        roles = list(item.get("roles") or [])
        if not roles:
            continue
        raw_cls = item.get("반", "")
        safe_cls = _safe_class_name(raw_cls, idx)
        rel_paths = list(item.get("경로") or [])
        exts = sorted({Path(p).suffix.lower() for p in rel_paths if Path(p).suffix})
        students = class_students.get(raw_cls, [])
        entry: dict = {
            "source_id": item.get("source_id"),
            "반": safe_cls,
            "roles": roles,
            "종류": item.get("종류"),
            "파일수": len(rel_paths),
            "파일형식": exts,
        }
        kind = item.get("종류")
        if kind == "table-sheet" and rel_paths:
            fpath = root / rel_paths[0]
            if fpath.is_file():
                try:
                    entry["열목록"] = _inspect_xlsx_headers(fpath, item.get("시트"), students)
                except Exception as exc:
                    entry["읽기오류"] = type(exc).__name__
        elif ".pdf" in exts:
            pdf_summaries = []
            for p_idx, rel in enumerate(rel_paths, start=1):
                fpath = root / rel
                if fpath.is_file() and fpath.suffix.lower() == ".pdf":
                    try:
                        info = _inspect_pdf_file(fpath, students)
                        info["순번"] = p_idx
                        pdf_summaries.append(info)
                    except Exception as exc:
                        pdf_summaries.append({"순번": p_idx, "읽기오류": type(exc).__name__})
            entry["PDF요약"] = pdf_summaries
        elif set(exts) & {".png", ".jpg", ".jpeg"}:
            entry["판정"] = "image"
            entry["이미지수"] = sum(
                1 for rel in rel_paths if Path(rel).suffix.lower() in {".png", ".jpg", ".jpeg"}
            )
        else:
            entry["판정"] = "text-doc"
        details.append(entry)

    return {
        "활동명": manifest.get("활동명", ""),
        "작성설정": manifest.get("작성설정", {}),
        "반별현황": class_counts,
        "자료상세": details,
        "추천열": _suggest_columns(details),
    }


def _roster_from_manifest(root: Path, manifest: dict) -> dict:
    """활동준비(로컬전용).json의 population 자료에서 표준 명렬 구조를 만든다."""
    students: list[dict] = []
    seen_ids: set[str] = set()
    class_names: list[str] = []
    for idx, cls in enumerate(manifest.get("반별연결", []), start=1):
        safe_cls = _safe_class_name(cls.get("반", ""), idx)
        if safe_cls not in class_names:
            class_names.append(safe_cls)
        for s in cls.get("대상학생", []):
            sid = normalize_student_id(s.get("학번"))
            name = str(s.get("이름") or "").strip()
            if not sid or sid in seen_ids:
                continue
            seen_ids.add(sid)
            students.append({"학번": sid, "이름": name, "반": safe_cls})
    return {
        "students": students,
        "방식": "활동준비실",
        "시트합침": class_names if len(class_names) > 1 else [],
        "건너뜀": 0,
        "중복": 0,
    }


def _write_private_text(text: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pseudonymize._open_private(path) as f:
        f.write(text)


def sync_roster_from_manifest(activity_dir) -> dict:
    """준비실 선택 결과로 명렬.json·활동프로파일.json·확인.html을 일괄 생성한다."""
    root, manifest = _load_manifest_or_raise(activity_dir)
    work = _work_dir(root)
    out_dir = root / OUTPUT_DIR_NAME
    work.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    roster = _roster_from_manifest(root, manifest)
    if not roster["students"]:
        raise ValueError("준비실의 대상 학생(population)에서 학생을 찾지 못했습니다.")

    roster_path = work / "명렬.json"
    pseudonymize._write_json(roster, roster_path)

    # 활동프로파일_초안.json 내용을 활동프로파일.json에 병합(기존 확정값 보존)
    profile_path = work / "활동프로파일.json"
    profile: dict = {}
    previous_max = None
    if profile_path.is_file():
        try:
            profile = json.loads(profile_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            profile = {}
        previous_max = profile.get("최대바이트")
    draft_path = work / PROFILE_DRAFT_NAME
    if draft_path.is_file():
        try:
            draft = json.loads(draft_path.read_text(encoding="utf-8-sig"))
            for k, v in draft.items():
                if k not in profile or not profile[k]:
                    profile[k] = v
        except (OSError, json.JSONDecodeError):
            pass
    profile["활동명"] = manifest.get("활동명", profile.get("활동명", ""))
    ws = manifest.get("작성설정", {})
    if ws.get("목표바이트"):
        profile["목표바이트"] = ws["목표바이트"]
    if ws.get("최대바이트"):
        # 검증기가 읽는 이름은 상한바이트다. 교사가 검수 뒤 따로 올린 상한은 지키고,
        # 준비실의 값이 새로 바뀌었을 때만 따라간다.
        if not profile.get("상한바이트") or previous_max not in (None, ws["최대바이트"]):
            profile["상한바이트"] = ws["최대바이트"]
        profile["최대바이트"] = ws["최대바이트"]
    if ws.get("평가확인일"):
        profile["평가자료확인일"] = ws["평가확인일"]
    _atomic_json(profile_path, profile)

    confirm_path = out_dir / "확인.html"
    mapping = pseudonymize.load_mapping(work / "매핑.json")
    confirm_html = pseudonymize._build_confirm_html(roster, mapping=mapping)
    _write_private_text(confirm_html, confirm_path)

    per_class = defaultdict(int)
    for s in roster["students"]:
        per_class[s.get("반") or "미지정"] += 1
    return {
        "총인원": len(roster["students"]),
        "반별인원": dict(per_class),
        "명렬경로": str(roster_path),
        "확인화면": str(confirm_path),
    }


def _extract_text_from_file(path: Path) -> str:
    """개별 파일에서 텍스트를 추출한다(텍스트 PDF·hwpx·xlsx·html·txt)."""
    fmt = extract_sources.sniff_format(path)
    if fmt == "pdf":
        texts, _ = _pdf_page_texts(path)
        return "\n\n".join(t.strip() for t in texts if t.strip())
    _, text = extract_sources.extract(path)
    return text


def _read_transcript_sheet(path: Path, sheet: str | None) -> list[dict] | None:
    """answer-reader(찬찬)가 내려받은 '한눈에 보기' 시트를 읽는다. 그 모양이 아니면 None.

    항목별 칸은 '■ 항목 이름' 머리를 붙여 본문 앞에 잇고, 비고는 판독주의로 옮긴다.
    """
    for name, rows in pseudonymize._sheets_from_xlsx(path):
        if sheet and name != sheet:
            continue
        for index, row in enumerate(rows[:5]):
            header = [pseudonymize._normalize_header(c) for c in row]
            if header[:2] != ["학번", "이름"] or not {"본문", "본문글자수", "비고"} <= set(header):
                continue
            body, note = header.index("본문"), header.index("비고")
            out = []
            for cells in rows[index + 1:]:
                cells = list(cells) + [""] * (len(header) - len(cells))
                sid = normalize_student_id(cells[0])
                if not sid:
                    continue
                parts = [f"■ {row[c]}\n{cells[c]}" for c in range(2, body) if str(cells[c] or "").strip()]
                if str(cells[body] or "").strip():
                    parts.append(("■ 본문\n" if parts else "") + str(cells[body]))
                out.append({"학번": sid, "본문": "\n\n".join(parts),
                            "비고": [n.strip() for n in str(cells[note] or "").split(",") if n.strip()]})
            return out
    return None


UNREAD_RE = re.compile(r"\[(?:\?|판독\s*불가)\]")


def _reading_notes(body: str, notes) -> list[str]:
    """판독주의를 목록으로 맞추고, 본문에 남은 못 읽은 자리를 센다."""
    if isinstance(notes, str):
        notes = [notes]
    out = [str(n).strip() for n in (notes or []) if str(n).strip()]
    out = [n for n in dict.fromkeys(out) if not n.startswith("못 읽은 글자")]
    unread = len(UNREAD_RE.findall(body))
    if unread:
        out.append(f"못 읽은 글자 {unread}곳")
    return out


def tokenize_answers_from_manifest(
    activity_dir,
    body_column: str | None = None,
    title_column: str | None = None,
) -> dict:
    """활동준비(로컬전용).json에 연결된 학생 답안을 로컬에서 일괄 가명화한다."""
    root, manifest = _load_manifest_or_raise(activity_dir)
    work = _work_dir(root)
    roster_path = work / "명렬.json"
    if not roster_path.is_file():
        sync_roster_from_manifest(root)
    roster = pseudonymize._read_json(roster_path)
    short = pseudonymize.count_short_names(roster)
    if short > 0:
        raise ValueError(pseudonymize.SHORT_NAME_BLOCK_MESSAGE.format(n=short))

    class_students: dict[str, list[dict]] = {
        cls.get("반", ""): cls.get("대상학생", [])
        for cls in manifest.get("반별연결", [])
    }

    extracted_by_sid: dict[str, list[str]] = defaultdict(list)
    transcribed: dict[str, list[str]] = {}
    scan_required: list[dict] = []
    warnings_out: list[str] = []

    for idx, item in enumerate(manifest.get("자료배정", []), start=1):
        if "answer" not in (item.get("roles") or []):
            continue
        raw_cls = item.get("반", "")
        safe_cls = _safe_class_name(raw_cls, idx)
        kind = item.get("종류")
        rel_paths = list(item.get("경로") or [])
        students = class_students.get(raw_cls, roster.get("students", []))

        if kind == "table-sheet" and rel_paths:
            fpath = root / rel_paths[0]
            sheet = item.get("시트")
            exported = None if body_column else _read_transcript_sheet(fpath, sheet)
            if exported is not None:
                waiting = 0
                for row in exported:
                    if row["본문"].strip():
                        extracted_by_sid[row["학번"]].append(row["본문"])
                        transcribed.setdefault(row["학번"], []).extend(row["비고"])
                    elif "아직 안 옮김" in row["비고"]:
                        waiting += 1
                if waiting:
                    warnings_out.append(f"{safe_cls}: 아직 글로 옮기지 않은 답안 {waiting}명이 있습니다.")
                continue
            result = pseudonymize.parse_memo_xlsx(
                fpath, sheet=sheet, column=body_column,
                aliases=pseudonymize.ANSWER_HEADER_ALIASES,
            )
            if isinstance(result, dict) or result is None:
                warnings_out.append(
                    f"{safe_cls}: 엑셀 답안 본문 열을 자동 인식하지 못했습니다(--body-column으로 열을 지정해 주세요)."
                )
                continue
            pairs, _ = result
            title_by_sid: dict[str, str] = {}
            if title_column:
                t_res = pseudonymize.parse_memo_xlsx(fpath, sheet=sheet, column=title_column)
                if isinstance(t_res, tuple):
                    for sid, title in t_res[0]:
                        if str(title).strip():
                            title_by_sid[str(sid)] = str(title).strip()
            for sid, body in pairs:
                sid_norm = normalize_student_id(sid)
                if not sid_norm or not str(body or "").strip():
                    continue
                title = title_by_sid.get(str(sid), "")
                full = f"[제목] {title}\n\n{body}" if title else str(body)
                extracted_by_sid[sid_norm].append(full)

        elif kind == "individual-files":
            for s in item.get("학생", []):
                sid = normalize_student_id(s.get("학번"))
                rel = s.get("출처")
                if not sid or not rel:
                    continue
                fpath = root / rel
                if not fpath.is_file():
                    continue
                suffix = fpath.suffix.lower()
                if suffix in {".png", ".jpg", ".jpeg"}:
                    scan_required.append({
                        "source_id": item.get("source_id"), "반": safe_cls,
                        "유형": "image", "대상학생수": len(students),
                    })
                    break
                if suffix == ".pdf":
                    pdf_info = _inspect_pdf_file(fpath)
                    if pdf_info["판정"] == "pdf-scan":
                        scan_required.append({
                            "source_id": item.get("source_id"), "반": safe_cls,
                            "유형": "pdf-scan", "대상학생수": len(students),
                        })
                        break
                try:
                    text = _extract_text_from_file(fpath)
                    if text.strip():
                        extracted_by_sid[sid].append(text.strip())
                except extract_sources.UnsupportedFormatError:
                    warnings_out.append(f"{safe_cls}: 지원되지 않는 개별 파일 형식({suffix})이 있어 건너뛰었습니다.")

        elif kind == "document":
            for rel in rel_paths:
                fpath = root / rel
                if not fpath.is_file():
                    continue
                suffix = fpath.suffix.lower()
                if suffix == ".pdf":
                    pdf_info = _inspect_pdf_file(fpath, students)
                    if pdf_info["판정"] == "pdf-scan":
                        scan_required.append({
                            "source_id": item.get("source_id"), "반": safe_cls,
                            "유형": "pdf-scan", "페이지수": pdf_info["페이지수"],
                            "대상학생수": len(students),
                        })
                        continue
                    texts, _ = _pdf_page_texts(fpath)
                    last_sid = None
                    unmatched_pages = 0
                    for p_text in texts:
                        if not p_text.strip():
                            continue
                        sid = _match_student_in_text(p_text, students)
                        if sid:
                            last_sid = sid
                            extracted_by_sid[sid].append(p_text.strip())
                        elif last_sid:
                            extracted_by_sid[last_sid].append(p_text.strip())
                        else:
                            unmatched_pages += 1
                    if unmatched_pages:
                        warnings_out.append(f"{safe_cls}: 텍스트 PDF에서 학생 식별 불가 페이지 {unmatched_pages}쪽이 있었습니다.")
                elif suffix in {".png", ".jpg", ".jpeg"}:
                    scan_required.append({
                        "source_id": item.get("source_id"), "반": safe_cls,
                        "유형": "image", "대상학생수": len(students),
                    })
                else:
                    warnings_out.append(f"{safe_cls}: 통합 문서({suffix})의 학생별 자동 분리는 지원되지 않습니다.")

    map_path = work / "매핑.json"
    tok_path = work / "토큰본.json"
    issued_count = 0
    processed_count = 0
    name_warnings = 0

    if extracted_by_sid:
        existing_map = pseudonymize.load_mapping(map_path)
        submitted_ids = sorted(extracted_by_sid.keys())
        mapping = pseudonymize.issue_tokens(roster, submitted_ids, existing=existing_map)
        pseudonymize._write_json(mapping, map_path)
        issued_count = len(mapping.get("map", {}))

        class_by_sid = {normalize_student_id(s.get("학번")): s.get("반") or "" for s in roster.get("students", [])}
        out_items = []
        for sid, parts in extracted_by_sid.items():
            token = mapping.get("map", {}).get(sid)
            if not token:
                continue
            combined = "\n\n".join(parts)
            masked, warns = pseudonymize.pseudonymize_text(combined, roster, mapping, owner_id=sid)
            name_warnings += len(warns)
            entry = {"토큰": token, "반": class_by_sid.get(sid, ""), "본문": masked}
            if sid in transcribed:
                entry.update({"신뢰도": "자동전사", "판독주의": _reading_notes(masked, transcribed[sid])})
            out_items.append(entry)

        leak_count = sum(
            1
            for item in out_items
            for level, code, _ in pseudonymize.scan_leak(item["본문"], roster, scope="본문")
            if level == "FAIL" and code == "ID_LEAK"
        )
        if leak_count > 0:
            raise ValueError(f"가명화 중단: 학번 유출 {leak_count}건이 발견되어 저장하지 않았습니다.")

        if tok_path.is_file():
            existing_tok = pseudonymize._read_json(tok_path)
            merged = {it["토큰"]: it for it in existing_tok.get("items", [])}
            for it in out_items:
                merged[it["토큰"]] = it
            out_items = list(merged.values())
        # 반과 학생 순서를 명렬대로 맞춘다.
        order = {mapping["map"].get(normalize_student_id(s.get("학번"))): i
                 for i, s in enumerate(roster.get("students", []))}
        out_items.sort(key=lambda it: order.get(it["토큰"], len(order)))
        pseudonymize._write_json({"items": out_items}, tok_path)
        processed_count = len(out_items)

    return {
        "텍스트토큰화건수": processed_count,
        "총발급토큰수": issued_count,
        "본문이름치환경고": name_warnings,
        "학번유출": 0,
        "스캔마스킹필요": scan_required,
        "경고": warnings_out,
    }


def tokenize_score_from_manifest(
    activity_dir,
    column: str | None = None,
    element_columns: list[str] | None = None,
    grade_column: str | None = None,
    sum_columns: str | None = None,
) -> dict:
    """활동준비(로컬전용).json의 evaluation 자료에서 점수를 토큰화한다."""
    root, manifest = _load_manifest_or_raise(activity_dir)
    work = _work_dir(root)
    map_path = work / "매핑.json"
    if not map_path.is_file():
        raise ValueError("매핑.json이 없습니다. 먼저 답안 토큰화 또는 마스킹 매핑으로 토큰을 발급해 주세요.")
    mapping = pseudonymize._read_json(map_path)

    eval_targets: list[tuple[Path, str | None]] = []
    seen_targets: set[tuple[str, str | None]] = set()
    for item in manifest.get("자료배정", []):
        if "evaluation" not in (item.get("roles") or []):
            continue
        for rel in item.get("경로") or []:
            fpath = root / rel
            if fpath.suffix.lower() != ".xlsx":
                continue
            key = (str(fpath.resolve()), item.get("시트"))
            if key not in seen_targets:
                seen_targets.add(key)
                eval_targets.append((fpath, item.get("시트")))
    if not eval_targets:
        raise ValueError("준비실에 연결된 엑셀 채점표(evaluation)가 없습니다.")

    merged_items: dict[str, dict] = {}
    excluded_unmapped = 0
    no_score_total = 0

    element_specs = None
    if element_columns:
        element_specs, err = pseudonymize._parse_element_column_specs(element_columns)
        if err:
            raise ValueError(err)

    for fpath, sheet in eval_targets:
        if grade_column:
            res = pseudonymize.parse_grade_xlsx(fpath, grade_column, sheet=sheet)
            if isinstance(res, dict) or res is None:
                raise ValueError(f"등급 열('{grade_column}')을 읽지 못했습니다.")
            pairs, no_score, _, _, _ = res
            no_score_total += no_score
            for sid, grade in pairs:
                tok = mapping.get("map", {}).get(str(sid))
                if not tok:
                    excluded_unmapped += 1
                    continue
                merged_items.setdefault(tok, {"토큰": tok})["등급"] = grade
            continue

        if sum_columns:
            res = pseudonymize.parse_sum_columns_xlsx(fpath, sum_columns, sheet=sheet)
            if isinstance(res, dict) or res is None:
                raise ValueError(f"합산 열('{sum_columns}')을 읽지 못했습니다.")
            pairs, no_score, _, _, _ = res
            no_score_total += no_score
            for sid, val in pairs:
                tok = mapping.get("map", {}).get(str(sid))
                if not tok:
                    excluded_unmapped += 1
                    continue
                merged_items.setdefault(tok, {"토큰": tok})["점수"] = pseudonymize._to_json_number(val)
            continue

        if column or not element_specs:
            res = pseudonymize.parse_score_xlsx(fpath, column=column, sheet=sheet)
            if isinstance(res, dict) and res.get("ambiguous"):
                cands = ", ".join(f"{c['letter']}열({c['label']})" for c in res["candidates"])
                raise ValueError(f"점수 열 후보가 여럿입니다(--column 지정 필요): {cands}")
            if isinstance(res, dict) or res is None:
                raise ValueError("점수 열을 찾지 못했습니다. --column으로 열 문자나 헤더를 지정해 주세요.")
            pairs, no_score, _, _, _ = res
            no_score_total += no_score
            for sid, val in pairs:
                tok = mapping.get("map", {}).get(str(sid))
                if not tok:
                    excluded_unmapped += 1
                    continue
                merged_items.setdefault(tok, {"토큰": tok})["점수"] = pseudonymize._to_json_number(val)

        if element_specs:
            for elem_name, col_spec in element_specs:
                res = pseudonymize.parse_score_xlsx(fpath, column=col_spec, sheet=sheet)
                if isinstance(res, dict) or res is None:
                    raise ValueError(f"평가요소 열('{elem_name}={col_spec}')을 읽지 못했습니다.")
                pairs, _, _, _, _ = res
                for sid, val in pairs:
                    tok = mapping.get("map", {}).get(str(sid))
                    if not tok:
                        continue
                    entry = merged_items.setdefault(tok, {"토큰": tok})
                    entry.setdefault("요소점수", {})[elem_name] = pseudonymize._to_json_number(val)

    out_items = list(merged_items.values())
    out_path = work / "점수.json"
    pseudonymize._write_json({"items": out_items}, out_path)

    dist: dict = {}
    for it in out_items:
        key = it.get("점수", it.get("등급"))
        if key is not None:
            dist[str(key)] = dist.get(str(key), 0) + 1
    return {
        "수집인원": len(out_items),
        "분포": dist,
        "제외_매핑없음": excluded_unmapped,
        "제외_점수없음": no_score_total,
        "저장경로": str(out_path),
    }


def tokenize_memo_from_manifest(activity_dir, column: str | None = None) -> dict:
    """활동준비(로컬전용).json의 observation(없으면 evaluation) 자료에서 관찰 메모를 토큰화한다."""
    root, manifest = _load_manifest_or_raise(activity_dir)
    work = _work_dir(root)
    roster = pseudonymize._read_json(work / "명렬.json")
    mapping = pseudonymize._read_json(work / "매핑.json")
    short = pseudonymize.count_short_names(roster)
    if short > 0:
        raise ValueError(pseudonymize.SHORT_NAME_BLOCK_MESSAGE.format(n=short))

    obs_items = [it for it in manifest.get("자료배정", []) if "observation" in (it.get("roles") or [])]
    if not obs_items:
        obs_items = [it for it in manifest.get("자료배정", []) if "evaluation" in (it.get("roles") or [])]
    if not obs_items:
        raise ValueError("관찰 메모를 읽을 자료가 준비실에 연결되어 있지 않습니다.")

    merged: dict[str, list[str]] = defaultdict(list)
    unread = 0
    excluded = 0
    name_warnings = 0
    seen_targets: set[tuple[str, str | None]] = set()
    for item in obs_items:
        for rel in item.get("경로") or []:
            fpath = root / rel
            key = (str(fpath.resolve()), item.get("시트"))
            if key in seen_targets or not fpath.is_file():
                continue
            seen_targets.add(key)
            if fpath.suffix.lower() == ".xlsx":
                res = pseudonymize.parse_memo_xlsx(fpath, sheet=item.get("시트"), column=column)
                if not isinstance(res, tuple):
                    unread += 1
                    continue
                pairs = res[0]
            elif fpath.suffix.lower() in {".txt", ".md"}:
                pairs = pseudonymize.parse_memo_text(fpath)
            else:
                unread += 1
                continue
            for sid, memo in pairs:
                tok = mapping.get("map", {}).get(str(sid))
                if not tok:
                    excluded += 1
                    continue
                masked, warns = pseudonymize.pseudonymize_text(str(memo), roster, mapping, owner_id=str(sid))
                name_warnings += len(warns)
                if masked not in merged[tok]:
                    merged[tok].append(masked)

    # 한 학생의 메모가 여러 파일·시트·행에 있으면 모두 남긴다.
    out_items = [{"토큰": t, "메모": "\n".join(notes)} for t, notes in merged.items()]
    leak_count = sum(
        1
        for it in out_items
        for level, code, _ in pseudonymize.scan_leak(it["메모"], roster, scope="본문")
        if level == "FAIL" and code == "ID_LEAK"
    )
    if leak_count > 0:
        raise ValueError(f"관찰 메모 중단: 학번 유출 {leak_count}건이 발견되어 저장하지 않았습니다.")
    out_path = work / "관찰메모.json"
    pseudonymize._write_json({"items": out_items}, out_path)
    return {
        "수집건수": len(out_items),
        "메모수": sum(len(notes) for notes in merged.values()),
        "읽지못한자료": unread,
        "제외_매핑없음": excluded,
        "이름치환경고": name_warnings,
        "학번유출": 0,
        "저장경로": str(out_path),
    }


def _parse_box(spec: str) -> tuple[float, float, float, float]:
    parts = [float(x.strip()) for x in spec.split(",")]
    if len(parts) != 4:
        raise ValueError(f"박스 형식 오류('{spec}'): 'left,top,right,bottom' 4개 비율(0~1)을 입력하세요.")
    l, t, r, b = parts
    if not (0.0 <= l < r <= 1.0 and 0.0 <= t < b <= 1.0):
        raise ValueError(f"박스 범위 오류('{spec}'): 0 <= left < right <= 1, 0 <= top < bottom <= 1이어야 합니다.")
    return (l, t, r, b)


def _apply_multi_mask(src: Path, dst: Path, boxes: list[tuple[float, float, float, float]]) -> None:
    """여러 비율 좌표를 검은 사각형으로 덮어 소유자 전용 권한(0o600)으로 저장한다."""
    from PIL import Image, ImageDraw, ImageOps

    img = Image.open(src).convert("RGB")
    img = ImageOps.exif_transpose(img)
    draw = ImageDraw.Draw(img)
    for box in boxes:
        draw.rectangle(mask_images._abs_box(img.size, box), fill=(0, 0, 0))
    dst.parent.mkdir(parents=True, exist_ok=True)
    with mask_images._open_private_bytes(dst) as f:
        img.save(f, format=mask_images._pil_format(dst))


def _render_grid_image(src: Path, dst: Path) -> None:
    """0.0~1.0 비율 격자선을 그린 미리보기 이미지를 로컬 전용으로 만든다."""
    from PIL import Image, ImageDraw, ImageOps

    img = Image.open(src).convert("RGB")
    img = ImageOps.exif_transpose(img)
    w, h = img.size
    draw = ImageDraw.Draw(img)
    for i in range(1, 20):
        ratio = i * 0.05
        x = int(w * ratio)
        y = int(h * ratio)
        color = (220, 40, 40) if i % 2 == 0 else (220, 140, 140)
        draw.line([(x, 0), (x, h)], fill=color, width=2 if i % 2 == 0 else 1)
        draw.line([(0, y), (w, y)], fill=color, width=2 if i % 2 == 0 else 1)
        if i % 2 == 0:
            draw.text((x + 3, 4), f"{ratio:.1f}", fill=(200, 0, 0))
            draw.text((4, y + 3), f"{ratio:.1f}", fill=(200, 0, 0))
    dst.parent.mkdir(parents=True, exist_ok=True)
    with mask_images._open_private_bytes(dst) as f:
        img.save(f, format="PNG")


def _render_pdf_to_pngs(pdf_path: Path, out_dir: Path, dpi: int = 150, max_pages: int | None = None) -> list[Path]:
    import pymupdf

    out_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(pdf_path))
    rendered: list[Path] = []
    try:
        zoom = dpi / 72.0
        mat = pymupdf.Matrix(zoom, zoom)
        limit = len(doc) if max_pages is None else min(len(doc), max_pages)
        existing = [out_dir / f"page_{i + 1:04d}.png" for i in range(limit)]
        info = pdf_path.stat()
        stamp = f"{pdf_path.name}|{info.st_size}|{info.st_mtime_ns}|{dpi}"
        stamp_path = out_dir / ".render"
        if (all(p.is_file() for p in existing) and stamp_path.is_file()
                and stamp_path.read_text(encoding="utf-8") == stamp):
            return existing
        stamp_path.unlink(missing_ok=True)
        for idx in range(limit):
            pix = doc[idx].get_pixmap(matrix=mat, alpha=False)
            out_file = out_dir / f"page_{idx + 1:04d}.png"
            with mask_images._open_private_bytes(out_file) as f:
                f.write(pix.tobytes("png"))
            rendered.append(out_file)
        stamp_path.write_text(stamp, encoding="utf-8")
    finally:
        doc.close()
    return rendered


def _submitted_sids_from_score(root: Path, manifest: dict, score_column: str, min_score: float = 0.01) -> tuple[set[str], dict[str, dict[str, int]]]:
    """채점표 지정 열의 점수(>= min_score)로 반별 제출자 학번 집합과 비식별 점수 분포를 구한다."""
    submitted: set[str] = set()
    class_dists: dict[str, dict[str, int]] = {}
    for idx, item in enumerate(manifest.get("자료배정", []), start=1):
        if "evaluation" not in (item.get("roles") or []):
            continue
        safe_cls = _safe_class_name(item.get("반", ""), idx)
        for rel in item.get("경로") or []:
            fpath = root / rel
            if fpath.suffix.lower() != ".xlsx" or not fpath.is_file():
                continue
            res = pseudonymize.parse_score_xlsx(fpath, column=score_column, sheet=item.get("시트"))
            if not isinstance(res, tuple):
                raise ValueError(f"{safe_cls}: 채점표 점수 열('{score_column}')을 읽지 못했습니다.")
            pairs, no_score, _, _, _ = res
            dist = class_dists.setdefault(safe_cls, {})
            if no_score:
                dist["빈칸/미입력"] = dist.get("빈칸/미입력", 0) + no_score
            for sid, val in pairs:
                sid_norm = normalize_student_id(sid)
                num = pseudonymize._to_json_number(val)
                key = f"{num}점"
                dist[key] = dist.get(key, 0) + 1
                if sid_norm and float(val) >= min_score:
                    submitted.add(sid_norm)
    return submitted, class_dists


def mask_pages_from_manifest(
    activity_dir,
    class_filter: str | None = None,
    mask_boxes: list[str] | None = None,
    pages_per_student: int = 1,
    dpi: int = 150,
    preview_only: bool = False,
    unmapped: bool = False,
    missing_sids: list[str] | None = None,
    submitted_from_score_column: str | None = None,
    min_score: float = 0.01,
) -> dict:
    """스캔 PDF/이미지 답안을 로컬에서 렌더링·마스킹하고 교사 확인 HTML을 만든다."""
    root, manifest = _load_manifest_or_raise(activity_dir)
    work = _work_dir(root)
    out_dir = root / OUTPUT_DIR_NAME
    roster_path = work / "명렬.json"
    if not roster_path.is_file():
        sync_roster_from_manifest(root)
    roster = pseudonymize._read_json(roster_path)

    class_students: dict[str, list[dict]] = {
        cls.get("반", ""): cls.get("대상학생", [])
        for cls in manifest.get("반별연결", [])
    }

    scan_sources = []
    for idx, item in enumerate(manifest.get("자료배정", []), start=1):
        if "answer" not in (item.get("roles") or []):
            continue
        raw_cls = item.get("반", "")
        safe_cls = _safe_class_name(raw_cls, idx)
        if class_filter and safe_cls != class_filter and raw_cls != class_filter:
            continue
        rel_paths = list(item.get("경로") or [])
        pdf_paths = [root / r for r in rel_paths if Path(r).suffix.lower() == ".pdf" and (root / r).is_file()]
        img_paths = [root / r for r in rel_paths if Path(r).suffix.lower() in {".png", ".jpg", ".jpeg"} and (root / r).is_file()]
        if pdf_paths or img_paths:
            scan_sources.append((safe_cls, raw_cls, pdf_paths, img_paths))

    if not scan_sources:
        raise ValueError("준비실에 연결된 PDF/이미지 답안 자료가 없습니다.")

    if preview_only:
        preview_cards = []
        raw_root = work / "스캔원본"
        for safe_cls, _, pdf_paths, img_paths in scan_sources:
            first_png = None
            if pdf_paths:
                pages = _render_pdf_to_pngs(pdf_paths[0], raw_root / safe_cls / "_preview", dpi=dpi, max_pages=1)
                first_png = pages[0] if pages else None
            elif img_paths:
                first_png = img_paths[0]
            if not first_png:
                continue
            grid_png = raw_root / safe_cls / "_preview" / "grid_p1.png"
            _render_grid_image(first_png, grid_png)
            rel_img = grid_png.relative_to(out_dir).as_posix()
            preview_cards.append(
                f"<section class='card'><h2>{html_mod.escape(safe_cls)} — 1쪽 좌표 미리보기</h2>"
                f"<p>이미지 위를 드래그하면 가릴 영역 비율 좌표(left,top,right,bottom)가 아래에 표시됩니다.</p>"
                f"<div class='stage'><img src='{html_mod.escape(rel_img)}' data-cls='{html_mod.escape(safe_cls)}' draggable='false'>"
                f"<div class='rect'></div></div>"
                f"<div class='out'>선택 좌표: <code class='coord'>아직 선택 안 함</code></div></section>"
            )
        html_text = (
            "<!doctype html><html lang='ko'><head><meta charset='utf-8'>"
            "<title>마스킹 영역 확인(로컬 전용)</title>"
            "<style>body{font-family:sans-serif;max-width:960px;margin:24px auto;background:#f8f9fa;color:#222}"
            ".card{background:#fff;border:1px solid #ddd;border-radius:10px;padding:18px;margin-bottom:20px}"
            ".stage{position:relative;display:inline-block;user-select:none;cursor:crosshair}"
            ".stage img{max-width:100%;height:auto;display:block;border:1px solid #ccc}"
            ".rect{position:absolute;border:2px solid #d00;background:rgba(220,0,0,0.2);display:none;pointer-events:none}"
            ".out{margin-top:10px;font-size:15px} code{background:#eef;padding:3px 8px;border-radius:4px}</style></head><body>"
            "<h1>손글씨·스캔 PDF 인적사항 마스킹 영역 확인 (로컬 전용)</h1>"
            "<p>이 파일은 확인 뒤 <code>destroy</code>로 자동 파기됩니다. 드래그한 좌표를 알려 주시면 전체 페이지에 일괄 마스킹합니다.</p>"
            + "\n".join(preview_cards)
            + "<script>document.querySelectorAll('.stage').forEach(st=>{"
            "const img=st.querySelector('img'),box=st.querySelector('.rect'),out=st.parentElement.querySelector('.coord');"
            "let s=null;st.addEventListener('mousedown',e=>{const r=img.getBoundingClientRect();s={x:e.clientX-r.left,y:e.clientY-r.top,w:r.width,h:r.height};box.style.display='block';});"
            "window.addEventListener('mousemove',e=>{if(!s)return;const r=img.getBoundingClientRect();const x=Math.max(0,Math.min(r.width,e.clientX-r.left)),y=Math.max(0,Math.min(r.height,e.clientY-r.top));"
            "const l=Math.min(s.x,x),t=Math.min(s.y,y),w=Math.abs(x-s.x),h=Math.abs(y-s.y);"
            "box.style.left=l+'px';box.style.top=t+'px';box.style.width=w+'px';box.style.height=h+'px';"
            "out.textContent=[(l/r.width).toFixed(3),(t/r.height).toFixed(3),((l+w)/r.width).toFixed(3),((t+h)/r.height).toFixed(3)].join(',');});"
            "window.addEventListener('mouseup',()=>{s=null;});});</script></body></html>"
        )
        preview_html = out_dir / "확인_마스킹영역.html"
        _write_private_text(html_text, preview_html)
        return {"미리보기화면": str(preview_html), "대상반수": len(preview_cards)}

    if not mask_boxes:
        raise ValueError("마스킹 좌표를 지정해 주세요(--mask-box left,top,right,bottom 또는 먼저 --preview 실행).")
    parsed_boxes = [_parse_box(spec) for spec in mask_boxes]
    missing_set = {normalize_student_id(x) for x in (missing_sids or []) if normalize_student_id(x)}
    score_submitted_set: set[str] | None = None
    score_dists: dict[str, dict[str, int]] | None = None
    if submitted_from_score_column:
        score_submitted_set, score_dists = _submitted_sids_from_score(
            root, manifest, submitted_from_score_column, min_score=min_score
        )

    map_path = work / "매핑.json"
    existing_map = pseudonymize.load_mapping(map_path)
    masked_root = work / "마스킹사본"
    crop_root = work / "인적크롭"
    raw_root = work / "스캔원본"

    class_results = []
    verify_rows = []
    all_submitted_sids = []

    for safe_cls, raw_cls, pdf_paths, img_paths in scan_sources:
        raw_pages: list[Path] = []
        for p_idx, pdf_p in enumerate(pdf_paths, start=1):
            raw_pages.extend(_render_pdf_to_pngs(pdf_p, raw_root / safe_cls / f"pdf_{p_idx:02d}", dpi=dpi))
        raw_pages.extend(sorted(img_paths, key=lambda p: _natural_key(p.name)))

        students = [
            s for s in class_students.get(raw_cls, [])
            if normalize_student_id(s.get("학번")) not in missing_set
            and (score_submitted_set is None or normalize_student_id(s.get("학번")) in score_submitted_set)
        ]
        ok, count_msg = mask_images.check_count(len(raw_pages), pages_per_student, len(students))
        if not ok and not unmapped:
            class_results.append({
                "반": safe_cls, "상태": "개수불일치", "메시지": count_msg,
                "페이지수": len(raw_pages), "예상학생수": len(students),
            })
            continue

        if ok:
            cls_sids = [normalize_student_id(s.get("학번")) for s in students if normalize_student_id(s.get("학번"))]
            all_submitted_sids.extend(cls_sids)
            mapping = pseudonymize.issue_tokens(roster, sorted(set(all_submitted_sids)), existing=existing_map)
            existing_map = mapping
            pseudonymize._write_json(mapping, map_path)

            masked_files = []
            for s_idx, s in enumerate(students):
                sid = normalize_student_id(s.get("학번"))
                tok = mapping["map"][sid]
                for p_off in range(pages_per_student):
                    src_img = raw_pages[s_idx * pages_per_student + p_off]
                    dst_img = masked_root / safe_cls / f"{tok}_p{p_off + 1:02d}.png"
                    crop_img = crop_root / safe_cls / f"{tok}_p{p_off + 1:02d}_crop.png"
                    _apply_multi_mask(src_img, dst_img, parsed_boxes)
                    crop_img.parent.mkdir(parents=True, exist_ok=True)
                    mask_images.crop_region(src_img, crop_img, parsed_boxes[0])
                    masked_files.append(dst_img.name)
                    verify_rows.append(
                        f"<tr><td>{html_mod.escape(safe_cls)}</td><td>{html_mod.escape(tok)}</td>"
                        f"<td>{html_mod.escape(sid)} {html_mod.escape(str(s.get('이름') or ''))}</td>"
                        f"<td>p{p_off + 1}</td>"
                        f"<td><img class='crop' src='{html_mod.escape(crop_img.relative_to(out_dir).as_posix())}'></td>"
                        f"<td><img class='thumb' src='{html_mod.escape(dst_img.relative_to(out_dir).as_posix())}'></td></tr>"
                    )
            class_results.append({
                "반": safe_cls, "상태": "완료", "메시지": count_msg,
                "마스킹파일수": len(masked_files), "저장폴더": str(masked_root / safe_cls),
            })
        else:
            # unmapped 모드: 학생 매핑 없이 페이지 번호로만 마스킹(교사가 확인_마스킹.html에서 누락 학생 확인)
            for p_idx, src_img in enumerate(raw_pages, start=1):
                dst_img = masked_root / safe_cls / f"{safe_cls}_p{p_idx:03d}.png"
                crop_img = crop_root / safe_cls / f"{safe_cls}_p{p_idx:03d}_crop.png"
                _apply_multi_mask(src_img, dst_img, parsed_boxes)
                crop_img.parent.mkdir(parents=True, exist_ok=True)
                mask_images.crop_region(src_img, crop_img, parsed_boxes[0])
                verify_rows.append(
                    f"<tr><td>{html_mod.escape(safe_cls)}</td><td>미매핑(p{p_idx:03d})</td>"
                    f"<td>교사 확인 필요</td><td>p{p_idx}</td>"
                    f"<td><img class='crop' src='{html_mod.escape(crop_img.relative_to(out_dir).as_posix())}'></td>"
                    f"<td><img class='thumb' src='{html_mod.escape(dst_img.relative_to(out_dir).as_posix())}'></td></tr>"
                )
            class_results.append({
                "반": safe_cls, "상태": "미매핑완료", "메시지": count_msg,
                "마스킹파일수": len(raw_pages), "저장폴더": str(masked_root / safe_cls),
            })

    verify_html_path = out_dir / "확인_마스킹.html"
    if verify_rows:
        verify_html = (
            "<!doctype html><html lang='ko'><head><meta charset='utf-8'>"
            "<title>마스킹·토큰 대조 확인(로컬 전용)</title>"
            "<style>body{font-family:sans-serif;margin:20px;background:#f8f9fa} table{border-collapse:collapse;width:100%;background:#fff}"
            "th,td{border:1px solid #ddd;padding:8px;text-align:left;vertical-align:top}"
            "img.crop{max-width:260px;max-height:110px;border:1px solid #888}"
            "img.thumb{max-width:260px;max-height:220px;border:1px solid #888}</style></head><body>"
            "<h1>마스킹 결과 및 토큰↔학생 대조 확인 (로컬 전용)</h1>"
            "<p>① 인적사항 크롭의 학번·이름이 예상 학생과 일치하는지 ② 오른쪽 마스킹 사본에 이름·학번이 전혀 남지 않았는지 확인해 주세요. (파기 대상 파일)</p>"
            "<table><thead><tr><th>반</th><th>토큰</th><th>예상 학번·이름</th><th>쪽</th><th>가려진 인적사항 크롭</th><th>AI 전달용 마스킹 사본</th></tr></thead><tbody>"
            + "\n".join(verify_rows)
            + "</tbody></table></body></html>"
        )
        _write_private_text(verify_html, verify_html_path)
        # 마스킹 화면에서 만든 예전 쪽 목록이 남으면 없는 쪽을 빠졌다고 알리게 된다.
        (work / MASK_SUMMARY_NAME).unlink(missing_ok=True)

    return {
        "결과": class_results,
        "점수분포": score_dists,
        "대조화면": str(verify_html_path) if verify_rows else None,
    }


FORM_FILE_NAME = "답안지양식.json"
MASK_PLAN_NAME = "매핑_쪽배정.json"
MASK_SUMMARY_NAME = "마스킹요약(AI용).json"
NAME_PAD = 0.006  # 획이 칸 밖으로 조금 나와도 덮이게
DEFAULT_NAME_BOX = [0.0, 0.0, 1.0, 0.14]


def _normalize_form(raw) -> dict:
    """답안지 양식을 검사한다. 칸은 모두 0~1 비율 좌표다.

    {"첫쪽": {"답안": [[l,t,r,b], ...], "이름": [...]}, "다음쪽": 같은 모양 또는 None}
    답안 칸이 있으면 그 칸만 잘라 보내고, 없으면 쪽 전체에서 이름 칸을 가린다.
    """
    def side(value) -> dict:
        if not isinstance(value, dict):
            raise ValueError("답안지 양식을 읽지 못했습니다.")
        out = {key: [list(_parse_box(",".join(str(v) for v in box))) for box in value.get(key) or []]
               for key in ("답안", "이름")}
        if not out["답안"] and not out["이름"]:
            raise ValueError("답안 칸이나 이름·학번 칸을 하나 이상 그려 주세요.")
        return out

    if not isinstance(raw, dict):
        raise ValueError("답안지 양식을 읽지 못했습니다.")
    return {"첫쪽": side(raw.get("첫쪽")), "다음쪽": side(raw["다음쪽"]) if raw.get("다음쪽") else None}


def _form_side(form: dict, page_number: int) -> dict:
    return form["첫쪽"] if page_number <= 1 or not form.get("다음쪽") else form["다음쪽"]


def _open_page(src: Path, rotate: int = 0):
    from PIL import Image, ImageOps

    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    return img.rotate(-(int(rotate) % 360), expand=True) if int(rotate) % 360 else img


def _compose_page(src: Path, side: dict, rotate: int = 0):
    """이름 칸을 검게 덮은 뒤 답안 칸만 읽는 순서대로 위아래로 잇는다."""
    from PIL import Image, ImageDraw

    img = _open_page(src, rotate)
    draw = ImageDraw.Draw(img)
    for l, t, r, b in side["이름"]:
        padded = (max(0.0, l - NAME_PAD), max(0.0, t - NAME_PAD), min(1.0, r + NAME_PAD), min(1.0, b + NAME_PAD))
        draw.rectangle(mask_images._abs_box(img.size, padded), fill=(0, 0, 0))
    if not side["답안"]:
        return img
    parts = [img.crop(mask_images._abs_box(img.size, box)) for box in side["답안"]]
    if len(parts) == 1:
        return parts[0]
    gap = 32
    canvas = Image.new("RGB", (max(p.width for p in parts), sum(p.height for p in parts) + gap * (len(parts) - 1)),
                       (255, 255, 255))
    top = 0
    for part in parts:
        canvas.paste(part, (0, top))
        top += part.height + gap
    return canvas


def _identity_crop(src: Path, side: dict, rotate: int = 0):
    """교사가 누구 답안인지 대조할 이름 칸(로컬 전용). 이름 칸이 없으면 쪽 위쪽을 보여 준다."""
    img = _open_page(src, rotate)
    l, t, r, b = (side["이름"] or [DEFAULT_NAME_BOX])[0]
    pad = 0.015
    return img.crop(mask_images._abs_box(
        img.size, (max(0.0, l - pad), max(0.0, t - pad), min(1.0, r + pad), min(1.0, b + pad))))


def _png_bytes(img, width: int = 0) -> bytes:
    import io

    if width and img.width > width:
        img = img.resize((width, max(1, round(img.height * width / img.width))))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _save_private_png(img, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with mask_images._open_private_bytes(path) as f:
        img.save(f, format="PNG")


def _shared_forms_path() -> Path:
    """여러 활동이 함께 쓰는 양식 보관함. 칸 좌표와 교사가 붙인 이름만 담는다."""
    base = os.environ.get("SETEUK_HOME")
    return (Path(base) if base else Path.home() / ".seteuk-harness") / FORM_FILE_NAME


def _load_shared_forms() -> dict[str, dict]:
    try:
        stored = json.loads(_shared_forms_path().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    forms = {}
    for name, form in (stored.items() if isinstance(stored, dict) else []):
        try:
            forms[str(name)] = _normalize_form(form)
        except (ValueError, TypeError):
            continue
    return forms


def _save_shared_form(name, form) -> dict[str, dict]:
    name = str(name or "").strip()[:40]
    if not name:
        raise ValueError("양식 이름을 적어 주세요.")
    forms = _load_shared_forms()
    forms[name] = _normalize_form(form)
    path = _shared_forms_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_json(path, forms)
    return forms


def _build_mask_ui_html(token: str) -> str:
    template = Path(__file__).resolve().parent.parent / "tools" / "답안지마스킹.html"
    return template.read_text(encoding="utf-8").replace("__SETEUK_TOKEN__", token, 1)


class _MaskServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address, activity_dir: Path, token: str, class_pages: dict, form: dict | None, pages_per_student: int):
        super().__init__(server_address, _MaskHandler)
        self.activity_dir = activity_dir
        self.token = token
        self.class_pages = class_pages  # 반 -> {"pages": [Path], "hints": [학번 또는 None], "students": [{"sid","name"}]}
        self.form = form  # 이 활동에서 확정했거나 명령으로 받은 양식
        self.pages_per_student = pages_per_student
        self.commit_result: dict | None = None


class _MaskHandler(BaseHTTPRequestHandler):
    server: _MaskServer

    def log_message(self, format, *args):  # noqa: A003
        return

    def _authorized(self) -> bool:
        parsed = urlparse(self.path)
        query_token = parse_qs(parsed.query).get("token", [""])[0]
        header_token = self.headers.get("X-Seteuk-Token", "")
        return secrets.compare_digest(query_token or header_token, self.server.token)

    def _send_bytes(self, body: bytes, content_type: str, status=HTTPStatus.OK):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, value: dict, status=HTTPStatus.OK):
        self._send_bytes(json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def do_GET(self):  # noqa: N802
        # 글꼴은 학생 자료가 아니고, 스타일에서 부를 때는 token을 붙일 수 없다.
        if urlparse(self.path).path == FONT_PATH and FONT_FILE.is_file():
            self._send_bytes(FONT_FILE.read_bytes(), "font/woff2")
            return
        if not self._authorized():
            self._send_json({"ok": False, "message": "권한이 없습니다."}, HTTPStatus.FORBIDDEN)
            return
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)
        if path == "/":
            self._send_bytes(_build_mask_ui_html(self.server.token).encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/mask-init":
            self._send_json({
                "classes": [
                    {"class_label": cls, "page_count": len(info["pages"]),
                     "hints": info["hints"], "students": info["students"]}
                    for cls, info in self.server.class_pages.items()
                ],
                "form": self.server.form, "saved_forms": _load_shared_forms(),
                "pages_per_student": self.server.pages_per_student,
                "plan": _load_mask_plan(_work_dir(self.server.activity_dir), self.server.class_pages),
            })
            return
        if path in {"/api/page", "/api/crop", "/api/masked"}:
            try:
                info = self.server.class_pages[qs.get("cls", [""])[0]]
                idx = int(qs.get("idx", ["0"])[0])
                if idx < 0:
                    raise IndexError
                src = info["pages"][idx]
                rotate = int(qs.get("rot", ["0"])[0])
                width = int(qs.get("w", ["480"])[0])
                if path == "/api/page":
                    img = _open_page(src, rotate)
                else:
                    form = _normalize_form(json.loads(qs.get("form", ["null"])[0]))
                    side = _form_side(form, int(qs.get("no", ["1"])[0]))
                    img = (_identity_crop if path == "/api/crop" else _compose_page)(src, side, rotate)
            except (KeyError, IndexError):
                self._send_json({"ok": False, "message": "페이지를 찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)
                return
            except (ValueError, TypeError) as exc:
                self._send_json({"ok": False, "message": str(exc)}, HTTPStatus.BAD_REQUEST)
                return
            self._send_bytes(_png_bytes(img, width), "image/png")
            return
        self._send_json({"ok": False, "message": "찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):  # noqa: N802
        if not self._authorized():
            self._send_json({"ok": False, "message": "권한이 없습니다."}, HTTPStatus.FORBIDDEN)
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/cancel":
            self._send_json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if parsed.path not in {"/api/commit", "/api/form"}:
            self._send_json({"ok": False, "message": "찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if parsed.path == "/api/form":
                self._send_json({"ok": True, "saved_forms": _save_shared_form(payload.get("name"), payload.get("form"))})
                return
            result = _commit_mask_assignments(
                self.server.activity_dir, self.server.class_pages,
                _normalize_form(payload.get("form")), payload.get("assignments") or [])
            self.server.commit_result = result
            self._send_json({"ok": True, "summary": result})
            timer = threading.Timer(1.0, self.server.shutdown)
            timer.daemon = True
            timer.start()
        except Exception as exc:
            self._send_json({"ok": False, "message": str(exc)}, HTTPStatus.BAD_REQUEST)


def _check_page_assignments(class_pages: dict, assignments: list[dict]) -> list[dict]:
    """모든 쪽이 정확히 한 번, 그 반 학생이나 '제외'로 정해졌는지 확인하고 쪽 순서로 돌려준다."""
    seen: dict[tuple[str, int], dict] = {}
    for item in assignments:
        cls, idx = item.get("class_label"), int(item.get("page_index", -1))
        if cls not in class_pages or not 0 <= idx < len(class_pages[cls]["pages"]):
            raise ValueError("화면과 자료가 맞지 않습니다. 화면을 새로 고쳐 주세요.")
        if (cls, idx) in seen:
            raise ValueError(f"{cls} {idx + 1}쪽이 두 번 배정되었습니다.")
        if not item.get("exclude"):
            sid = normalize_student_id(item.get("student_id"))
            if sid not in {s["sid"] for s in class_pages[cls]["students"]}:
                raise ValueError(f"{cls} {idx + 1}쪽의 학생을 정하거나 제외로 표시해 주세요.")
        seen[(cls, idx)] = item
    for cls, info in class_pages.items():
        left = [i + 1 for i in range(len(info["pages"])) if (cls, i) not in seen]
        if left:
            raise ValueError(f"{cls} {left[0]}쪽의 학생을 정하거나 제외로 표시해 주세요.")
    return [seen[key] for cls in class_pages for key in sorted(k for k in seen if k[0] == cls)]


def _clear_old_copies(folder: Path) -> None:
    """앞선 확정에서 만든 사본만 지운다. 배정을 바꾼 뒤 옛 사본이 남의 토큰으로 남지 않게 한다."""
    if folder.is_dir():
        for path in folder.iterdir():
            if re.fullmatch(r"S-[0-9A-F]{4,}_p\d{2,}(?:_crop)?\.png", path.name):
                path.unlink()


def _pages_mark(pages: list[Path]) -> str:
    """쪽 그림의 내용으로 만든 표시. 스캔이 바뀌면 옛 배정을 쓰지 않으려는 것이다."""
    mark = hashlib.sha256()
    for page in pages:
        mark.update(hashlib.sha256(Path(page).read_bytes()).digest())
    return mark.hexdigest()


def _save_mask_plan(work: Path, class_pages: dict, assignments: list[dict]) -> None:
    """확정한 쪽별 학생을 남긴다. 학번이 있으므로 매핑 파일처럼 로컬 전용이며 함께 파기된다."""
    plan = {cls: {"표시": _pages_mark(info["pages"]), "쪽": []} for cls, info in class_pages.items()}
    for a in assignments:  # 쪽 순서로 정렬되어 있다
        out = bool(a.get("exclude"))
        plan[a["class_label"]]["쪽"].append({
            "sid": None if out else normalize_student_id(a.get("student_id")), "out": out, "rot": int(a.get("rotate") or 0)})
    pseudonymize._write_json(plan, work / MASK_PLAN_NAME)


def _load_mask_plan(work: Path, class_pages: dict) -> dict[str, list]:
    """앞서 확정한 배정. 스캔이 그대로이고 학생이 모두 명단에 있는 반만 돌려준다."""
    try:
        saved = json.loads((work / MASK_PLAN_NAME).read_text(encoding="utf-8-sig"))
        return {cls: saved[cls]["쪽"] for cls, info in class_pages.items()
                if cls in saved and len(saved[cls]["쪽"]) == len(info["pages"])
                and {p["sid"] for p in saved[cls]["쪽"] if not p["out"]} <= {s["sid"] for s in info["students"]}
                and saved[cls]["표시"] == _pages_mark(info["pages"])}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _commit_mask_assignments(root: Path, class_pages: dict, form: dict, assignments: list[dict]) -> dict:
    assignments = checked = _check_page_assignments(class_pages, assignments)
    excluded = sum(1 for a in assignments if a.get("exclude"))
    assignments = [a for a in assignments if not a.get("exclude")]
    work = _work_dir(root)
    out_dir = root / OUTPUT_DIR_NAME
    roster = pseudonymize._read_json(work / "명렬.json")
    map_path = work / "매핑.json"
    existing_map = pseudonymize.load_mapping(map_path)

    submitted_sids = sorted({
        normalize_student_id(a.get("student_id"))
        for a in assignments
        if normalize_student_id(a.get("student_id"))
    })
    if not submitted_sids:
        raise ValueError("배정된 학생이 없습니다.")

    mapping = pseudonymize.issue_tokens(roster, submitted_sids, existing=existing_map)
    pseudonymize._write_json(mapping, map_path)

    stu_name_by_sid = {
        normalize_student_id(s.get("학번")): str(s.get("이름") or "")
        for s in roster.get("students", [])
    }
    masked_root = work / "마스킹사본"
    crop_root = work / "인적크롭"

    per_student_page_num: dict[str, int] = defaultdict(int)
    class_counts: dict[str, dict] = {}
    safe_files: list[dict] = []
    verify_rows: list[str] = []

    for cls, info in class_pages.items():
        class_counts[cls] = {"대상학생수": len(info["students"]), "마스킹페이지수": 0, "제출학생수": 0}
        _clear_old_copies(masked_root / cls)
        _clear_old_copies(crop_root / cls)

    submitted_per_class: dict[str, set[str]] = defaultdict(set)
    for item in assignments:
        cls = item.get("class_label")
        idx = int(item.get("page_index", -1))
        sid = normalize_student_id(item.get("student_id"))
        info = class_pages.get(cls)
        if not info or idx < 0 or idx >= len(info["pages"]) or not sid:
            continue
        tok = mapping.get("map", {}).get(sid)
        if not tok:
            raise ValueError("명렬에 없는 학생이 포함되어 있습니다.")
        per_student_page_num[sid] += 1
        p_num = per_student_page_num[sid]
        src_img = info["pages"][idx]
        dst_img = masked_root / cls / f"{tok}_p{p_num:02d}.png"
        crop_img = crop_root / cls / f"{tok}_p{p_num:02d}_crop.png"
        side, rotate = _form_side(form, p_num), int(item.get("rotate") or 0)
        _save_private_png(_compose_page(src_img, side, rotate), dst_img)
        _save_private_png(_identity_crop(src_img, side, rotate), crop_img)

        submitted_per_class[cls].add(sid)
        class_counts[cls]["마스킹페이지수"] += 1
        safe_files.append({"반": cls, "토큰": tok, "쪽": p_num, "파일": dst_img.relative_to(work).as_posix()})
        verify_rows.append(
            f"<tr><td>{html_mod.escape(cls)}</td><td>{html_mod.escape(tok)}</td>"
            f"<td>{html_mod.escape(sid)} {html_mod.escape(stu_name_by_sid.get(sid, ''))}</td>"
            f"<td>p{p_num}</td>"
            f"<td><img class='crop' src='{html_mod.escape(crop_img.relative_to(out_dir).as_posix())}'></td>"
            f"<td><img class='thumb' src='{html_mod.escape(dst_img.relative_to(out_dir).as_posix())}'></td></tr>"
        )

    for cls, sids in submitted_per_class.items():
        class_counts[cls]["제출학생수"] = len(sids)
        class_counts[cls]["미제출학생수"] = max(class_counts[cls]["대상학생수"] - len(sids), 0)

    verify_html_path = out_dir / "확인_마스킹.html"
    verify_html = (
        "<!doctype html><html lang='ko'><head><meta charset='utf-8'>"
        "<title>마스킹·토큰 확정 대조표(로컬 전용)</title>"
        "<style>body{font-family:sans-serif;margin:20px;background:#f8f9fa} table{border-collapse:collapse;width:100%;background:#fff}"
        "th,td{border:1px solid #ddd;padding:8px;text-align:left;vertical-align:top}"
        "img.crop{max-width:260px;max-height:110px;border:1px solid #888}"
        "img.thumb{max-width:260px;max-height:220px;border:1px solid #888}</style></head><body>"
        "<h1>마스킹 확정 대조표 (로컬 전용 · 파기 대상)</h1>"
        "<table><thead><tr><th>반</th><th>토큰</th><th>확정 학생</th><th>쪽</th><th>인적사항 크롭</th><th>마스킹 사본</th></tr></thead><tbody>"
        + "\n".join(verify_rows)
        + "</tbody></table></body></html>"
    )
    _write_private_text(verify_html, verify_html_path)

    # 명단 확인.html도 제출 여부 포함으로 갱신
    confirm_html = pseudonymize._build_confirm_html(roster, mapping=mapping)
    _write_private_text(confirm_html, out_dir / "확인.html")

    summary = {
        "확정완료": True,
        "보내는범위": "답안 칸만" if form["첫쪽"]["답안"] else "이름·학번 칸만 가린 쪽 전체",
        "제외한쪽수": excluded,
        "반별현황": class_counts,
        "총제출학생수": len(submitted_sids),
        "총마스킹파일수": len(safe_files),
        "마스킹파일목록": safe_files,
    }
    _atomic_json(work / MASK_SUMMARY_NAME, summary)
    _atomic_json(work / FORM_FILE_NAME, form)
    _save_mask_plan(work, class_pages, checked)
    return summary


def serve_mask_ui(
    activity_dir,
    mask_boxes: list[str] | None = None,
    pages_per_student: int = 0,
    dpi: int = 200,
    open_browser: bool = True,
    port: int = 0,
) -> int:
    root, manifest = _load_manifest_or_raise(activity_dir)
    work = _work_dir(root)
    if not (work / "명렬.json").is_file():
        sync_roster_from_manifest(root)

    class_students: dict[str, list[dict]] = {
        cls.get("반", ""): cls.get("대상학생", [])
        for cls in manifest.get("반별연결", [])
    }
    raw_root = work / "스캔원본"
    class_pages: dict[str, dict] = {}
    for idx, item in enumerate(manifest.get("자료배정", []), start=1):
        if "answer" not in (item.get("roles") or []):
            continue
        raw_cls = item.get("반", "")
        safe_cls = _safe_class_name(raw_cls, idx)
        rel_paths = list(item.get("경로") or [])
        pdf_paths = [root / r for r in rel_paths if Path(r).suffix.lower() == ".pdf" and (root / r).is_file()]
        img_paths = [root / r for r in rel_paths if Path(r).suffix.lower() in {".png", ".jpg", ".jpeg"} and (root / r).is_file()]
        if not pdf_paths and not img_paths:
            continue
        pages: list[Path] = []
        owner = {str(root / s["출처"]): normalize_student_id(s.get("학번"))
                 for s in item.get("학생") or [] if s.get("출처")}
        hints: list[str | None] = []
        # 한 반의 답안이 여러 자료로 나뉠 수 있으므로 자료마다 다른 폴더에 그리고 쪽을 이어 붙인다.
        for p_idx, pdf_p in enumerate(sorted(pdf_paths, key=lambda p: _natural_key(p.name)), start=1):
            rendered = _render_pdf_to_pngs(pdf_p, raw_root / safe_cls / f"src_{idx:02d}_pdf_{p_idx:02d}", dpi=dpi)
            pages.extend(rendered)
            hints.extend([owner.get(str(pdf_p))] * len(rendered))
        pages.extend(sorted(img_paths, key=lambda p: _natural_key(p.name)))
        students = [
            {"sid": normalize_student_id(s.get("학번")), "name": str(s.get("이름") or "")}
            for s in class_students.get(raw_cls, [])
            if normalize_student_id(s.get("학번"))
        ]
        hints.extend(owner.get(str(p)) for p in pages[len(hints):])
        known = {s["sid"] for s in students}
        info = class_pages.setdefault(safe_cls, {"pages": [], "hints": [], "students": students})
        info["pages"].extend(pages)
        info["hints"].extend(h if h in known else None for h in hints)

    if not class_pages:
        print("스캔 PDF/이미지 답안 자료가 없습니다.")
        return 1

    token = "seteuk-" + secrets.token_urlsafe(24)  # 훅이 AI 접속을 알아보는 접두어
    form = None
    if mask_boxes:
        form = _normalize_form({"첫쪽": {"이름": [_parse_box(b) for b in mask_boxes]}})
    elif (work / FORM_FILE_NAME).is_file():
        try:
            form = _normalize_form(json.loads((work / FORM_FILE_NAME).read_text(encoding="utf-8-sig")))
        except (OSError, ValueError):
            form = None
    server = _MaskServer(("127.0.0.1", int(port)), root, token, class_pages, form, pages_per_student)
    url = f"http://127.0.0.1:{server.server_port}/?token={token}"
    print(f"개인정보 마스킹 화면을 열었습니다: {url}")
    print("화면에서 [확정 및 저장] 또는 [취소]를 누르면 이 실행은 자동으로 끝납니다.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.15)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

    if server.commit_result:
        print(json.dumps(server.commit_result, ensure_ascii=False, indent=2))
    return 0


def _score_bands(work: Path) -> list[tuple[float, str]]:
    """교사가 활동프로파일에 확정한 총점구간을 높은 순으로 읽는다. 없으면 빈 목록이다."""
    profile_path = work / "활동프로파일.json"
    if not profile_path.is_file():
        return []
    profile = pseudonymize._read_json(profile_path)
    structure = profile.get("평가구조") if isinstance(profile, dict) else None
    bands = structure.get("총점구간") if isinstance(structure, dict) else None
    if not bands:
        return []
    valid = isinstance(bands, dict) and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in bands.values())
    if not valid or len(set(bands.values())) != len(bands):
        raise ValueError(
            '활동프로파일의 평가구조.총점구간은 {"수준 이름": 그 수준의 최저 점수} 꼴이어야 하고, '
            "최저 점수는 서로 다른 숫자여야 합니다.")
    return sorted(((v, k) for k, v in bands.items()), reverse=True)


def _join_transcribed_pages(items: list[dict], expected: set[int]) -> dict:
    """한 학생의 쪽별 전사를 쪽 순서대로 잇는다. 빠진 쪽과 어긋난 중복은 숨기지 않는다."""
    pages: dict[int, dict] = {}
    unnumbered: list[dict] = []
    for item in items:
        number = item.get("쪽")
        if number is None:
            found = re.search(r"_p(\d+)", str(item.get("파일") or ""))
            number = found.group(1) if found else None
        if number is None:
            unnumbered.append(item)
            continue
        number = int(number)
        if number in pages and str(pages[number].get("본문") or "").strip() != str(item.get("본문") or "").strip():
            raise ValueError(f"{item['토큰']} {number}쪽의 전사가 두 개이고 내용이 다릅니다. 하나만 남기고 다시 실행하세요.")
        pages[number] = item
    if unnumbered and (pages or len(unnumbered) > 1):
        raise ValueError(f"{items[0]['토큰']}의 전사가 여러 개인데 쪽 번호가 없습니다. 각 항목에 '쪽'을 적어 주세요.")

    ordered = [pages[n] for n in sorted(pages)] or unnumbered
    missing = sorted(expected - set(pages)) if pages else []
    body, notes = "", []
    for item in ordered:
        text = str(item.get("본문") or "").strip()
        starts_new = text.startswith(("¶", "■"))
        text = re.sub(r"^¶\s*", "", text)
        if text:
            body += (("\n\n" if starts_new else "\n") if body else "") + text
        note = item.get("판독주의") or []
        notes += [note] if isinstance(note, str) else list(note)
    notes += [f"{n}쪽 전사 없음" for n in missing]
    if not pages and len(expected) > 1:
        notes.append(f"{len(expected)}쪽 답안인데 전사에 쪽 구분이 없음")
    trust = [str(item["신뢰도"]) for item in ordered if item.get("신뢰도")]
    return {"본문": body, "판독주의": notes, "빠진쪽": missing,
            "신뢰도": next((t for t in trust if t == "낮음"), trust[0] if trust else "자동전사")}


def merge_transcriptions_from_manifest(activity_dir, inputs: list[str]) -> dict:
    """전사된 토큰본 JSON들을 로컬에서 명렬·매핑과 대사해 잔여 실명·학번을 마스킹하고 점수·수준을 결합한다.

    수준은 교사가 준 등급이나 교사가 확정한 총점구간으로만 정하고, 없으면 비워 둔다.
    """
    root, manifest = _load_manifest_or_raise(activity_dir)
    work = _work_dir(root)
    roster = pseudonymize._read_json(work / "명렬.json")
    mapping = pseudonymize._read_json(work / "매핑.json")
    rev_map = {tok: sid for sid, tok in mapping.get("map", {}).items()}

    bands = _score_bands(work)
    scores_by_tok: dict[str, dict] = {}
    score_path = work / "점수.json"
    if score_path.is_file():
        sdata = pseudonymize._read_json(score_path)
        for it in sdata.get("items", []):
            if it.get("토큰"):
                scores_by_tok[it["토큰"]] = it

    expected_pages: dict[str, set[int]] = defaultdict(set)
    summary_path = work / MASK_SUMMARY_NAME
    if summary_path.is_file():
        for page in pseudonymize._read_json(summary_path).get("마스킹파일목록", []):
            expected_pages[page["토큰"]].add(int(page["쪽"]))

    raw_by_tok: dict[str, list[dict]] = defaultdict(list)
    for inp in inputs:
        for it in pseudonymize._read_json(inp).get("items", []):
            if it.get("토큰"):
                raw_by_tok[it["토큰"]].append(it)
    unknown_tokens = len(set(raw_by_tok) - set(rev_map))

    out_path = work / "토큰본.json"
    # 타자 답안처럼 이미 토큰화된 다른 학생은 그대로 둔다.
    previous = {it["토큰"]: it for it in pseudonymize._read_json(out_path).get("items", [])
                if it.get("토큰")} if out_path.is_file() else {}

    # 명렬 순서대로 정렬해 반·학생 순서를 100% 보존한다.
    out_items = []
    name_warnings = merged_count = missing_pages = 0
    for s in roster.get("students", []):
        sid = normalize_student_id(s.get("학번"))
        tok = mapping.get("map", {}).get(sid)
        if tok and tok not in raw_by_tok and tok in previous:
            out_items.append(previous.pop(tok))
            continue
        if not tok or tok not in raw_by_tok:
            continue
        merged_count += 1
        item = _join_transcribed_pages(raw_by_tok[tok], expected_pages.get(tok, set()))
        missing_pages += len(item["빠진쪽"])
        body = item["본문"]
        masked_body, warns = pseudonymize.pseudonymize_text(body, roster, mapping, owner_id=sid)
        name_warnings += len(warns)
        sc_info = scores_by_tok.get(tok, {})
        score_val = sc_info.get("점수")
        tier = sc_info.get("등급")
        if tier is None and isinstance(score_val, (int, float)):
            tier = next((name for low, name in bands if score_val >= low), None)
        entry = {
            "토큰": tok,
            "반": s.get("반") or "",
            "점수": score_val,
            "수준": tier,
            "신뢰도": item["신뢰도"],
            "판독주의": _reading_notes(masked_body, item["판독주의"]),
            "본문": masked_body,
        }
        for key in ("등급", "요소점수"):
            if key in sc_info:
                entry[key] = sc_info[key]
        out_items.append(entry)

    leak_count = sum(
        1
        for it in out_items
        for level, code, _ in pseudonymize.scan_leak(it["본문"], roster, scope="본문")
        if level == "FAIL" and code == "ID_LEAK"
    )
    if leak_count > 0:
        raise ValueError(f"전사 병합 중단: 학번 유출 {leak_count}건이 발견되어 저장하지 않았습니다.")

    pseudonymize._write_json({"items": out_items}, out_path)
    levels = Counter(str(it["수준"]) for it in out_items if it.get("수준") is not None)
    no_level = sum(1 for it in out_items if it.get("점수") is not None and it.get("수준") is None)
    result = {
        "병합인원": merged_count,
        "토큰본전체인원": len(out_items),
        "전사없는제출자": len(set(rev_map) - {it["토큰"] for it in out_items}),
        "빠진쪽": missing_pages,
        "모르는토큰": unknown_tokens,
        "판독확인필요인원": sum(1 for it in out_items if it.get("판독주의")),
        "수준분포": dict(levels),
        "점수는있고수준없음": no_level,
        "예상제출인원": len(rev_map),
        "본문이름치환경고": name_warnings,
        "학번유출": 0,
        "저장경로": str(out_path),
    }
    if no_level:
        result["안내"] = (
            "총점구간에 들지 않는 점수가 있습니다. 구간의 최저 점수를 교사에게 확인하세요." if bands else
            "총점구간이 없어 수준을 비워 두었습니다. 교사에게 구간을 확인해 활동프로파일의 "
            "평가구조.총점구간에 적고 다시 실행하세요.")
    return result


NAME_CHECK_FILES = (("토큰본.json", ("제목", "본문")), ("관찰메모.json", ("메모",)))


def _word_like_names(work: Path) -> list[dict]:
    """이름인지 낱말인지 알 수 없어 가리지 않은 말을 명렬 순서로 센다(실명 포함, 로컬 전용)."""
    roster_path = work / "명렬.json"
    if not roster_path.is_file():
        return []
    texts = []
    for filename, keys in NAME_CHECK_FILES:
        if (work / filename).is_file():
            items = pseudonymize._read_json(work / filename).get("items", [])
            texts += [str(item[key]) for item in items for key in keys if item.get(key)]
    found = []
    for given in pseudonymize.ambiguous_given_names(pseudonymize._read_json(roster_path)):
        pattern = pseudonymize.ambiguous_pattern(given)
        hits = [(text, m) for text in texts for m in pattern.finditer(text)]
        if hits:
            found.append({"낱말": given, "횟수": len(hits), "예": [
                " ".join(text[max(0, m.start() - 18):m.end() + 18].split()) for text, m in hits[:3]]})
    return found


def _name_check_html(found: list[dict]) -> str:
    from html import escape

    rows = "\n".join(
        f"      <tr><td>{i}</td><td>{escape(x['낱말'])}</td><td>{x['횟수']}</td>"
        f"<td>{'<br>'.join(escape(example) for example in x['예'])}</td></tr>"
        for i, x in enumerate(found, start=1))
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>이름 확인</title>
<style>
  body {{ margin: 2.5rem auto; max-width: 46rem; padding: 0 1.25rem; background: #fff; color: #1a1a1a;
         font: 1rem/1.6 "Wanted Sans Variable", "Wanted Sans", "Malgun Gothic", sans-serif;
         word-break: keep-all; overflow-wrap: break-word; }}
  h1 {{ font-size: 1.4rem; text-wrap: balance; }}
  p {{ text-wrap: pretty; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 1.25rem; }}
  th, td {{ padding: .6rem .5rem; border-bottom: 1px solid #e3e3e3; text-align: left; vertical-align: top; }}
  th {{ white-space: nowrap; }}
</style>
</head>
<body>
  <h1>이름 확인</h1>
  <p>학생 이름이면 해당 번호를 대화창에 입력</p>
  <table>
    <thead><tr><th>번호</th><th>낱말</th><th>횟수</th><th>쓰인 곳</th></tr></thead>
    <tbody>
{rows}
    </tbody>
  </table>
</body>
</html>
"""


def check_names(activity_dir, hide: str | None = None) -> dict:
    """흔한 낱말과 같은 이름을 교사가 화면에서 보고 번호로 가린다. 반환값에는 이름을 넣지 않는다."""
    root = Path(activity_dir).resolve()
    work, page = _work_dir(root), root / OUTPUT_DIR_NAME / "확인_이름.html"
    found = _word_like_names(work)
    if not found:
        page.unlink(missing_ok=True)
        return {"확인할이름": 0}
    if not hide:
        _write_private_text(_name_check_html(found), page)
        return {"확인할이름": len(found), "확인화면": str(page),
                "다음": "교사가 화면을 보고 이름인 번호를 알려 주면 --hide 번호(또는 all)로 가립니다."}

    if hide.strip().lower() == "all":
        chosen = set(range(1, len(found) + 1))
    else:
        parts = [x.strip() for x in hide.split(",") if x.strip()]
        if not parts or not all(x.isdigit() and 1 <= int(x) <= len(found) for x in parts):
            raise ValueError(f"--hide에는 1부터 {len(found)}까지의 번호나 all을 쓰세요.")
        chosen = {int(x) for x in parts}
    givens = [found[i - 1]["낱말"] for i in sorted(chosen)]
    names = {str(s.get("학번")): str(s.get("이름") or "")
             for s in pseudonymize._read_json(work / "명렬.json").get("students", [])}
    owners = {token: names.get(str(sid), "")[1:]
              for sid, token in (pseudonymize.load_mapping(work / "매핑.json") or {}).get("map", {}).items()}
    hidden = 0
    for filename, keys in NAME_CHECK_FILES:
        path = work / filename
        if not path.is_file():
            continue
        data = pseudonymize._read_json(path)
        for item in data.get("items", []):
            token = item.get("토큰")
            for given in givens:
                word = token if token and owners.get(token) == given else "급우"
                pattern = pseudonymize.ambiguous_pattern(given)
                for key in keys:
                    if item.get(key):
                        item[key], count = pattern.subn(lambda m: word + m.group(1), str(item[key]))
                        hidden += count
        pseudonymize._write_json(data, path)
    page.unlink(missing_ok=True)
    return {"가린이름": len(givens), "가린횟수": hidden}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="세특 활동 준비실 — 자료 분류·학생 연결·AI용 요약")
    sub = parser.add_subparsers(dest="command", required=True)

    command = sub.add_parser("scan", help="활동 폴더를 로컬에서 탐색하고 익명 집계만 출력한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")

    command = sub.add_parser("serve", help="로컬 활동 준비 화면을 연다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")
    command.add_argument("--no-open", action="store_true", help="브라우저를 자동으로 열지 않는다")
    command.add_argument("--port", type=int, default=0, help="로컬 포트(기본: 빈 포트 자동 선택)")
    command.add_argument("--force", action="store_true", help="준비 완료 상태여도 화면을 다시 연다")

    command = sub.add_parser("status", help="입력 변경 여부와 준비 상태만 익명으로 확인한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")

    command = sub.add_parser("inspect", help="준비실 선택 자료의 형식·열 헤더·PDF 페이지 수만 익명으로 확인한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")

    command = sub.add_parser("sync-roster", help="준비실 대상 학생으로 명렬.json·활동프로파일·확인.html을 생성한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")

    command = sub.add_parser("tokenize-answers", help="준비실에 연결된 텍스트/엑셀/텍스트PDF 답안을 로컬에서 일괄 가명화한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")
    command.add_argument("--body-column", help="엑셀 답안 본문 열(문자 또는 헤더 이름)")
    command.add_argument("--title-column", help="엑셀 답안 제목 열(문자 또는 헤더 이름)")

    command = sub.add_parser("tokenize-score", help="준비실에 연결된 채점표에서 점수를 로컬에서 토큰화한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")
    command.add_argument("--column", help="총점 열(문자 또는 헤더 이름)")
    command.add_argument("--element-column", action="append", help="평가요소 열('요소명=열' 반복 지정)")
    command.add_argument("--grade-column", help="등급 열(문자 또는 헤더 이름)")
    command.add_argument("--sum-columns", help="합산 범위(예: E:J)")

    command = sub.add_parser("tokenize-memo", help="준비실에 연결된 관찰 메모를 로컬에서 토큰화한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")
    command.add_argument("--column", help="메모 열(문자 또는 헤더 이름)")

    command = sub.add_parser("mask-pages", help="스캔 PDF/이미지 답안을 로컬에서 렌더링·마스킹하고 대조 화면을 만든다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")
    command.add_argument("--class-label", help="특정 반만 처리할 때 지정(예: 2-1)")
    command.add_argument("--mask-box", action="append", help="가릴 영역 비율 좌표 'left,top,right,bottom'(반복 가능)")
    command.add_argument("--pages-per-student", type=int, default=1, help="학생당 페이지 수(기본: 1)")
    command.add_argument("--dpi", type=int, default=150, help="PDF 렌더링 해상도(기본: 150)")
    command.add_argument("--preview", action="store_true", help="1쪽 격자·드래그 좌표 선택 HTML만 생성")
    command.add_argument("--unmapped", action="store_true", help="개수 불일치 시 미매핑 상태로 마스킹 사본과 대조 화면 생성")
    command.add_argument("--missing-sids", help="미제출 학생 학번 쉼표 목록(로컬 확인 뒤 지정)")
    command.add_argument("--submitted-from-score-column", help="채점표 점수 열(예: J)에서 점수 있는 학생만 제출자로 자동 선별")
    command.add_argument("--min-score", type=float, default=0.01, help="제출 판정 최소 점수(기본: 0.01, 즉 0점·빈칸 제외)")

    command = sub.add_parser("serve-mask", help="로컬 브라우저에서 스캔 답안의 미제출자·학생 연결·마스킹을 눈으로 확인하고 확정한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")
    command.add_argument("--mask-box", action="append", help="이름 칸 초기 비율 좌표 'left,top,right,bottom'(반복 가능)")
    command.add_argument("--pages-per-student", type=int, default=0, help="학생당 쪽 수(기본: 전체 쪽 수와 인원으로 어림)")
    command.add_argument("--dpi", type=int, default=200, help="PDF 렌더링 해상도(기본: 200)")
    command.add_argument("--no-open", action="store_true", help="브라우저를 자동으로 열지 않는다")
    command.add_argument("--port", type=int, default=0, help="로컬 포트(기본: 빈 포트 자동 선택)")

    command = sub.add_parser("merge-transcriptions", help="전사 토큰본들을 명렬·점수와 결합하고 본문 잔여 실명·학번을 재검사한다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")
    command.add_argument("--input", action="append", required=True, help="전사 JSON 파일 경로(반복 지정)")

    command = sub.add_parser("check-names", help="흔한 낱말과 같아 가리지 않은 이름을 교사 화면으로 보여 주고, 번호로 가린다")
    command.add_argument("--activity", required=True, help="교사가 지정한 활동 폴더")
    command.add_argument("--hide", help="교사가 이름이라고 알려 준 번호(예: 2,5) 또는 all")
    return parser


def _mark_activity(activity_dir) -> None:
    """개인정보 훅이 준비 완료 전에도 이 폴더를 세특 활동으로 알아보게 한다."""
    root = Path(activity_dir).resolve()
    if not root.is_dir():
        return  # 잘못된 경로 안내는 각 명령이 한다
    marker = _work_dir(root) / ACTIVITY_MARKER_NAME
    if not marker.exists():
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("{}\n", encoding="utf-8")


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    _mark_activity(args.activity)

    def show(result: dict) -> None:
        unsure = len(_word_like_names(_work_dir(Path(args.activity).resolve())))
        if unsure:
            result["이름확인필요"] = unsure  # check-names로 교사에게 묻는다
        print(json.dumps(result, ensure_ascii=False, indent=2))

    if args.command == "scan":
        try:
            result = scan_activity(args.activity)
        except ValueError as exc:
            print(str(exc))
            return 1
        warning_count = sum(bool(source.get("warnings")) for source in result["sources"])
        print(f"활동 준비 탐색: 파일 {result['file_count']}개, 자료 묶음 {result['source_count']}개, "
              f"확인 필요 묶음 {warning_count}개")
        unreadable = _unreadable_count(Path(args.activity).resolve())
        if unreadable:
            print(f"읽지 못하는 형식의 파일 {unreadable}개는 제외했습니다. 답안이나 채점표라면 xlsx, hwpx, pdf로 "
                  "다시 저장하도록 교사에게 알려 주세요.")
        return 0
    if args.command == "status":
        try:
            result = preparation_status(args.activity)
        except ValueError as exc:
            print(str(exc))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "inspect":
        try:
            result = inspect_prepared_activity(args.activity)
        except ValueError as exc:
            print(str(exc))
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "sync-roster":
        try:
            result = sync_roster_from_manifest(args.activity)
        except ValueError as exc:
            print(str(exc))
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "tokenize-answers":
        try:
            result = tokenize_answers_from_manifest(
                args.activity, body_column=args.body_column, title_column=args.title_column,
            )
        except ValueError as exc:
            print(str(exc))
            return 1
        show(result)
        return 0
    if args.command == "tokenize-score":
        try:
            result = tokenize_score_from_manifest(
                args.activity, column=args.column, element_columns=args.element_column,
                grade_column=args.grade_column, sum_columns=args.sum_columns,
            )
        except ValueError as exc:
            print(str(exc))
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "tokenize-memo":
        try:
            result = tokenize_memo_from_manifest(args.activity, column=args.column)
        except ValueError as exc:
            print(str(exc))
            return 1
        show(result)
        return 0
    if args.command == "mask-pages":
        try:
            missing = [x.strip() for x in (args.missing_sids or "").split(",") if x.strip()]
            result = mask_pages_from_manifest(
                args.activity,
                class_filter=args.class_label,
                mask_boxes=args.mask_box,
                pages_per_student=args.pages_per_student,
                dpi=args.dpi,
                preview_only=args.preview,
                unmapped=args.unmapped,
                missing_sids=missing,
                submitted_from_score_column=args.submitted_from_score_column,
                min_score=args.min_score,
            )
        except ValueError as exc:
            print(str(exc))
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "serve-mask":
        return serve_mask_ui(
            args.activity,
            mask_boxes=args.mask_box,
            pages_per_student=args.pages_per_student,
            dpi=args.dpi,
            open_browser=not args.no_open,
            port=args.port,
        )
    if args.command == "check-names":
        try:
            result = check_names(args.activity, hide=args.hide)
        except ValueError as exc:
            print(str(exc))
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "merge-transcriptions":
        try:
            result = merge_transcriptions_from_manifest(args.activity, args.input)
        except ValueError as exc:
            print(str(exc))
            return 1
        show(result)
        return 0
    return serve_preparation(args.activity, open_browser=not args.no_open,
                             port=args.port, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
