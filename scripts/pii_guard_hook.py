#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""세특 하네스 개인정보 보호 PreToolUse 가드 훅 (Claude Code / Antigravity 공용).

Claude Code와 Antigravity 양쪽의 PreToolUse stdin JSON 형식을 자동 판별해
학생 실명·학번·매핑·검수본·미검증 검수diff 열람 및 위키 오염을 시스템 레벨에서
사전 차단(deny)한다.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

# ── 항상 차단할 세특 내부 민감 파일명 패턴 (어느 폴더에서든 에이전트 열람 금지) ──
ALWAYS_BLOCKED_NAME_PATTERNS = (
    re.compile(r"^명렬.*\.json$", re.IGNORECASE),
    re.compile(r"^매핑.*\.json$", re.IGNORECASE),
    re.compile(r"^활동준비\(로컬전용\).*\.json$", re.IGNORECASE),
    re.compile(r"^실명초안.*\.json$", re.IGNORECASE),
    re.compile(r"^검수번들.*\.json$", re.IGNORECASE),
    re.compile(r"^검수본.*\.json$", re.IGNORECASE),
    re.compile(r"^검수(?!템플릿).*\.html$", re.IGNORECASE),
    re.compile(r"^확인.*\.html$", re.IGNORECASE),
    re.compile(r"^세특초안.*\.xlsx$", re.IGNORECASE),
    re.compile(r"^생성입력_.*\.json$", re.IGNORECASE),
    re.compile(r"^제출자학번.*\.txt$", re.IGNORECASE),
    re.compile(r"^페이지매핑.*\.json$", re.IGNORECASE),
)

ALWAYS_BLOCKED_DIR_MARKERS = (
    "/인적크롭/",
    "/스캔원본/",
)

# ── 세특 활동 폴더('세특 결과' 존재) 안에서 추가 차단할 원본 실명 파일명 패턴 ──
ACTIVITY_RAW_PII_PATTERNS = (
    re.compile(r"채점표.*\.(xlsx|xls|csv)$", re.IGNORECASE),
    re.compile(r"명렬표.*\.(xlsx|xls|csv)$", re.IGNORECASE),
    re.compile(r"학생명단.*\.(xlsx|xls|csv)$", re.IGNORECASE),
    re.compile(r"_전체_OCR\.xlsx$", re.IGNORECASE),
    re.compile(r"(?:^|[_\-\s])[1-3](?:0[1-9]|1[0-9])[0-3][0-9]_[가-힣]{2,4}"),
)

# ── 셸 명령에서 금지할 내부 민감 파일 키워드 ──
SHELL_ALWAYS_SENSITIVE = (
    "명렬.json",
    "매핑.json",
    "활동준비(로컬전용)",
    "실명초안",
    "검수번들",
    "검수본",
    "검수.html",
    "확인.html",
    "세특초안.xlsx",
    "생성입력_",
    "제출자학번",
    "인적크롭",
    "스캔원본",
    "페이지매핑",
)

SHELL_RAW_PII_KEYWORDS = (
    "채점표",
    "명렬표",
    "학생명단",
    "_전체_OCR.xlsx",
)

WHITELISTED_SCRIPTS = (
    "pseudonymize.py",
    "prepare_activity.py",
    "verify_seteuk.py",
    "manage_run.py",
    "make_review_html.py",
    "serve_review.py",
    "mask_images.py",
    "extract_sources.py",
    "pii_guard_hook.py",
)

INLINE_READER_RE = re.compile(
    r"(?:Get-Content|Select-String|Import-Csv|Import-Excel|\bcat\b|\btype\b|\bhead\b|\btail\b|\bmore\b|"
    r"\bpython(?:3)?\s+-c\b|\bpy\s+-c\b|\bopenpyxl\b|\bpandas\b|read_text\(|json\.load\()",
    re.IGNORECASE,
)

# 위키 오염 패턴 (토큰 S-XXXX 또는 5자리 학번)
WIKI_TOKEN_RE = re.compile(r"\bS-[A-F0-9]{4}\b")
WIKI_STUDENT_ID_RE = re.compile(r"(?<![0-9\-])[1-3](?:0[1-9]|1[0-9])(?:0[1-9]|[1-3][0-9])(?![0-9\-])")

VERIFY_STAMP_NAME = ".review_diff_verified.json"


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _is_skill_source_path(path_str: str) -> bool:
    norm = _nfc(path_str).replace("\\", "/").lower()
    return "/seteuk-harness/tools/" in norm or "/seteuk-harness/scripts/" in norm


def _has_seteuk_context(path: Path) -> bool:
    """해당 폴더나 상위 2단계 안에 활성 세특 작업파일(명렬·매핑·활동준비 등)이 있는지 확인한다.

    세특 하네스가 실행 중일 때만 원본 채점표·명렬표 열람을 차단하고,
    파기(destroy) 뒤나 다른 수업·문서 작업에는 영향을 주지 않는다.
    """
    active_markers = (
        "명렬.json",
        "매핑.json",
        "활동준비(로컬전용).json",
        "세특작성상태.json",
    )
    try:
        cur = path.parent if path.suffix else path
        for _ in range(3):
            work_dir = cur / "작업파일" if cur.name == "세특 결과" else cur / "세특 결과" / "작업파일"
            if work_dir.is_dir() and any((work_dir / m).exists() for m in active_markers):
                return True
            if cur.parent == cur:
                break
            cur = cur.parent
    except OSError:
        return False
    return False


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_review_diff_gate(path: Path) -> str | None:
    """검수diff(AI용).json은 check-review-diff 통과 스탬프가 일치해야만 읽을 수 있다."""
    if not path.is_file():
        return None
    candidates = [
        path.parent / "작업파일" / VERIFY_STAMP_NAME,
        path.parent / VERIFY_STAMP_NAME,
    ]
    try:
        current_hash = _file_sha256(path)
    except OSError:
        return None
    for stamp_path in candidates:
        if not stamp_path.is_file():
            continue
        try:
            stamp = json.loads(stamp_path.read_text(encoding="utf-8"))
            if stamp.get("sha256") == current_hash:
                return None
        except (OSError, json.JSONDecodeError):
            continue
    return (
        "개인정보 보호 차단: '검수diff(AI용).json'은 열기 전에 반드시 "
        "'python scripts/pseudonymize.py check-review-diff' 개인정보 검사를 통과해야 합니다."
    )


def check_file_read(path_str: str) -> str | None:
    if not path_str:
        return None
    if _is_skill_source_path(path_str):
        return None
    p = Path(_nfc(path_str))
    name = _nfc(p.name)
    norm_full = _nfc(path_str).replace("\\", "/")

    for marker in ALWAYS_BLOCKED_DIR_MARKERS:
        if marker in norm_full:
            return (
                f"개인정보 보호 차단: 미마스킹 원본·인적 크롭 경로('{marker.strip('/')}')는 "
                "로컬 전용이므로 AI가 직접 열 수 없습니다. 마스킹 완료된 사본만 사용하세요."
            )

    if name == "검수diff(AI용).json":
        return _check_review_diff_gate(p)

    for pat in ALWAYS_BLOCKED_NAME_PATTERNS:
        if pat.search(name):
            return (
                f"개인정보 보호 차단: '{name}'은 실명·학번을 포함한 로컬 전용 민감 파일이므로 "
                "AI가 직접 열 수 없습니다. 로컬 CLI(pseudonymize.py / prepare_activity.py)의 익명 요약만 사용하세요."
            )

    if _has_seteuk_context(p):
        for pat in ACTIVITY_RAW_PII_PATTERNS:
            if pat.search(name):
                return (
                    f"개인정보 보호 차단: 세특 활동 폴더 내 원본 실명 파일('{name}')은 AI가 직접 열 수 없습니다. "
                    "pseudonymize.py CLI로 가명화·토큰화한 뒤 토큰본만 읽으세요."
                )
    return None


def check_file_write(path_str: str, contents: list[str]) -> str | None:
    if not path_str:
        return None
    p = Path(_nfc(path_str))
    name = _nfc(p.name)
    norm = _nfc(path_str).replace("\\", "/").lower()

    # 세특 내부 실명 산출물은 CLI만 생성해야 한다
    if not _is_skill_source_path(path_str):
        for pat in ALWAYS_BLOCKED_NAME_PATTERNS:
            if pat.search(name):
                return (
                    f"개인정보 보호 차단: '{name}'은 로컬 CLI만 생성할 수 있는 민감 산출물입니다."
                )

    # 위키 오염 차단 (토큰 S-XXXX / 5자리 학번 금지)
    if "/seteuk-harness/wiki/" in norm and name != "규칙.json":
        joined = "\n".join(c for c in contents if isinstance(c, str))
        if WIKI_TOKEN_RE.search(joined):
            return "개인정보 보호 차단: 위키 파일에 학생 토큰(S-XXXX)을 기록할 수 없습니다."
        # 날짜(YYYY-MM-DD) 제거 후 5자리 학번 패턴 검사
        scrubbed = re.sub(r"\b20\d{2}-\d{2}(?:-\d{2})?\b", "", joined)
        if WIKI_STUDENT_ID_RE.search(scrubbed):
            return "개인정보 보호 차단: 위키 파일에 학번으로 의심되는 5자리 숫자가 포함되어 있습니다."
    return None


def check_shell_command(cmd: str, cwd_str: str) -> str | None:
    if not cmd:
        return None
    cmd_nfc = _nfc(cmd)

    # 테스트 실행(pytest / node --test)은 허용
    if re.search(r"\b(pytest|node\s+--test)\b", cmd_nfc, re.IGNORECASE) and "seteuk-harness" in cmd_nfc:
        return None

    has_whitelist = any(script in cmd_nfc for script in WHITELISTED_SCRIPTS)
    has_inline_reader = bool(INLINE_READER_RE.search(cmd_nfc))

    # 화이트리스트 공식 CLI 단독 실행(인라인 판독기 없음)은 허용
    if has_whitelist and not has_inline_reader:
        return None

    # 항상 민감한 세특 내부 파일 참조 차단
    for kw in SHELL_ALWAYS_SENSITIVE:
        if kw in cmd_nfc:
            return (
                f"개인정보 보호 차단: 셸 명령에서 민감 파일('{kw}')을 직접 읽거나 조작할 수 없습니다. "
                "공식 로컬 CLI(pseudonymize.py / verify_seteuk.py / make_review_html.py 등)만 사용하세요."
            )

    # 세특 활동 폴더 컨텍스트에서 채점표·명렬표·OCR 원본을 인라인 리더로 읽는 우회 차단
    in_seteuk = ("세특 결과" in cmd_nfc) or (bool(cwd_str) and _has_seteuk_context(Path(_nfc(cwd_str))))
    if in_seteuk and has_inline_reader:
        for kw in SHELL_RAW_PII_KEYWORDS:
            if kw in cmd_nfc:
                return (
                    f"개인정보 보호 차단: 세특 활동 중 원본 실명 파일('{kw}')을 임의 셸/파이썬 명령으로 "
                    "열 수 없습니다. pseudonymize.py(roster/issue/answers/score/memo)를 사용하세요."
                )
    return None


def evaluate(payload: dict) -> str | None:
    cwd = str(payload.get("cwd") or "")
    if "toolCall" in payload:
        tc = payload.get("toolCall") or {}
        tool_name = str(tc.get("name") or "")
        args = tc.get("args") or {}
    else:
        tool_name = str(payload.get("tool_name") or "")
        args = payload.get("tool_input") or {}

    if not isinstance(args, dict):
        return None

    t = tool_name.lower()
    if t in ("read_file", "read", "view_file", "grep", "grep_search"):
        path = args.get("Path") or args.get("file_path") or args.get("path") or ""
        return check_file_read(str(path))

    if t in ("write_file", "write", "edit_file", "edit", "multiedit", "apply_patch"):
        path = args.get("Path") or args.get("file_path") or args.get("path") or ""
        contents: list[str] = []
        for k in ("Content", "content", "Replacement", "new_string", "patch", "input"):
            if isinstance(args.get(k), str):
                contents.append(args[k])
        for ed in args.get("Edits") or args.get("edits") or []:
            if isinstance(ed, dict):
                for k in ("Replacement", "new_string"):
                    if isinstance(ed.get(k), str):
                        contents.append(ed[k])
        if t == "apply_patch" and not path and contents:
            patch_text = contents[0]
            for m in re.finditer(r"^\*\*\*\s+(?:Update|Add|Delete)\s+File:\s+(.+)$", patch_text, re.MULTILINE):
                reason = check_file_write(m.group(1).strip(), [patch_text])
                if reason:
                    return reason
            return None
        return check_file_write(str(path), contents)

    if t in ("run_command", "bash", "shell", "shell_command", "exec_command"):
        cmd = args.get("CommandLine") or args.get("command") or args.get("cmd") or ""
        return check_shell_command(str(cmd), cwd)

    return None


def main() -> int:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raw = sys.stdin.read()
    if not raw.strip():
        print("{}")
        return 0
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        print("{}")
        return 0

    is_antigravity = "toolCall" in payload
    reason = evaluate(payload)
    if reason:
        if is_antigravity:
            out = {"decision": "deny", "reason": reason}
        else:
            out = {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        print(json.dumps(out, ensure_ascii=False))
        return 0

    if is_antigravity:
        print(json.dumps({"decision": "allow"}))
    else:
        print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
