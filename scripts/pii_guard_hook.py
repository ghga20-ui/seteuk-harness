#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""온점 개인정보 보호 PreToolUse 가드 훅 (Claude Code / Codex / Antigravity 공용).

Claude Code·Codex와 Antigravity의 PreToolUse stdin JSON 형식을 자동 판별해
학생 실명·학번·매핑·검수본·미검증 검수diff 열람 및 위키 오염을 시스템 레벨에서
사전 차단(deny)한다.

파일 차단은 세특 폴더('세특 결과'가 있는 활동 폴더와 그 안쪽)에서만 적용한다.
다른 폴더의 파일은 이름이 같아도 막지 않는다.

SKILL.md에 적힌 훅은 --skill을 붙여 부른다. 이때는 스킬을 부른 대화에서만 실행되므로,
준비 명령이 활동 폴더에 표시를 남기기 전에도 그 대화의 작업 폴더를 활동 폴더로 본다.
"""
from __future__ import annotations

import fnmatch
import glob
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote

# ── 세특 폴더 안에서 항상 차단할 민감 파일명 패턴 (파기 뒤 남은 파일도 포함) ──
ALWAYS_BLOCKED_NAME_PATTERNS = (
    re.compile(r"^명렬.*\.json$", re.IGNORECASE),
    re.compile(r"^매핑.*\.json$", re.IGNORECASE),
    re.compile(r"^활동준비\(로컬전용\).*\.json$", re.IGNORECASE),
    re.compile(r"^실명초안.*\.json$", re.IGNORECASE),
    re.compile(r"^검수번들.*\.json$", re.IGNORECASE),
    re.compile(r"^검수본.*\.json$", re.IGNORECASE),
    re.compile(r"^검수(?!템플릿).*\.html$", re.IGNORECASE),
    re.compile(r"^확인.*\.html$", re.IGNORECASE),
    re.compile(r"세특[ _]?(?:초안|확정본).*\.xlsx$", re.IGNORECASE),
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

# 준비 이력이 없는 활동 폴더에서는 이름만으로 안전하다고 볼 수 있는 자료만 연다.
RAW_DATA_SUFFIXES = {
    ".xlsx", ".xls", ".xlsm", ".csv", ".tsv", ".hwp", ".hwpx", ".docx", ".pdf",
    ".png", ".jpg", ".jpeg", ".txt", ".html", ".htm", ".doc", ".rtf",
}
REFERENCE_NAME_RE = re.compile(r"안내|루브릭|평가기준|채점기준|평가계획|^requirements\.txt$")
PRIVATE_ROLES = {"population", "answer", "evaluation", "observation"}

ACTIVITY_MARKER = ".세특활동진행중.json"
LOCAL_MANIFEST = "활동준비(로컬전용).json"
ACTIVE_MARKERS = ("명렬.json", "매핑.json", LOCAL_MANIFEST, "세특작성상태.json", ACTIVITY_MARKER)

# ── 셸 명령 문자열에서 금지할 내부 민감 파일 이름 ──
SHELL_ALWAYS_SENSITIVE = re.compile(
    r"(?:명렬|매핑|페이지매핑|실명초안|검수번들|검수본|생성입력_)[^\s\"'/\\|;]*\.json"
    r"|활동준비\(로컬전용\)|검수본\(실명|실명초안|검수번들|생성입력_|제출자학번|인적크롭|스캔원본"
    r"|(?:검수(?!템플릿)|확인)[^\s\"'/\\|;]*\.html|세특\\?[ _]?(?:초안|확정본)[^\"'/|;\n]*\.xlsx",
    re.IGNORECASE,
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
    "pii_guard_hook.py",
)

INLINE_READER_RE = re.compile(
    r"(?:Get-Content|Select-String|Import-Csv|Import-Excel|\bcat\b|\btype\b|\bhead\b|\btail\b|\bmore\b|"
    r"\b(?:python3?|py)\b[^|;]*\s-c\b|\bopenpyxl\b|\bpandas\b|read_text\(|json\.load\(|"
    r"load_workbook\(|read_excel\(|read_csv\()",
    re.IGNORECASE,
)
INLINE_LISTING_RE = re.compile(r"\b(?:listdir|scandir|iterdir|walk|r?glob)\(")

# 공식 CLI를 '실행'하는 조각만 면제한다. 이름이 어딘가 들어 있다는 이유로는 면제하지 않는다.
OFFICIAL_CLI_RE = re.compile(
    r"^\s*(?:[A-Z_]+=\S+\s+)*[\"']?(?:[^\s\"']*[/\\])?(?:python3?|py)(?:\.exe)?[\"']?"
    r"(?:\s+(?:-3(?:\.\d+)?|-I|-u|-B|-X\s*\S+))*\s+"
    r"(?:\"[^\"]*?|'[^']*?|[^\s\"']*?)(?<![^\s\"'/\\])(?:"
    + "|".join(re.escape(name) for name in WHITELISTED_SCRIPTS)
    + r")[\"']?(?=\s|$)",
    re.IGNORECASE,
)
TEST_RUN_RE = re.compile(
    r"^\s*(?:(?:python3?|py)\s+(?:-\S+\s+)*?-m\s+pytest|pytest|node\s+--test)\b", re.IGNORECASE)
# 옮기고 지우고 교사 화면에 띄우는 명령은 내용을 AI에게 보여 주지 않는다.
NON_READING_COMMANDS = {
    "cp", "mv", "rm", "mkdir", "cd", "start", "explorer", "copy-item", "move-item",
    "remove-item", "test-path", "new-item", "set-location", "start-process",
    "invoke-item", "ii",
}
LISTING_COMMANDS = {"ls", "dir", "gci", "get-childitem", "find", "tree"}
COPY_COMMANDS = {"cp", "mv", "copy-item", "move-item"}
# 셸 안에서 다른 셸을 부르거나 괄호·대입 안에서 목록을 보는 형태.
NESTED_SHELL_RE = re.compile(
    r"^\s*(?:cmd(?:\.exe)?\s+/[ck]|(?:ba|z)?sh\s+-\w*c|(?:powershell|pwsh)(?:\.exe)?(?:\s+-\w+)*?\s+-c(?:ommand)?)\s+(.+)$",
    re.IGNORECASE | re.DOTALL)
NESTED_LISTING_RE = re.compile(r"[(=]\s*((?:ls|dir|gci|get-childitem|find|tree)\b[^)]*)", re.IGNORECASE)
SEARCH_COMMANDS = {"grep", "rg", "findstr", "select-string", "sls", "ag"}
# 로컬 검수·준비 서버 주소. 서버 토큰은 항상 이 접두어로 시작한다.
LOCAL_SERVER_TOKEN_RE = re.compile(r"seteuk-[A-Za-z0-9_-]{32}(?![A-Za-z0-9_-])")
LOCAL_SERVER_REASON = (
    "개인정보 보호 차단: 로컬 준비실·검수 화면에는 실명이 있어 AI가 접속할 수 없습니다. "
    "교사가 브라우저에서 직접 열어야 합니다."
)
WALK_LIMIT = 3000

# 스킬을 부른 대화의 작업 폴더. --skill로 실행됐을 때만 채운다.
SESSION_ROOT: Path | None = None
SESSION_EXEMPT_PARTS = {".claude", ".codex", ".agents", ".gemini", ".git", "seteuk-harness", ".seteuk-harness"}
CODE_ARG_KEYS = ("code", "script", "function", "expression")

# 도구마다 다른 이름을 한 동작으로 모은다(뒤쪽은 Antigravity IDE 계열의 이름).
READ_TOOLS = {"read_file", "read", "view_file", "view_image"}
WRITE_TOOLS = {"write_file", "write", "edit_file", "edit", "multiedit", "apply_patch",
               "write_to_file", "replace_file_content", "multi_replace_file_content"}
SHELL_TOOLS = {"run_command", "bash", "powershell", "pwsh", "shell", "shell_command", "exec_command"}
PATH_KEYS = ("Path", "file_path", "path", "AbsolutePath", "TargetFile")
CONTENT_KEYS = ("Content", "content", "Replacement", "new_string", "patch", "input",
                "CodeContent", "ReplacementContent")

# 위키 오염 패턴 (토큰 S-XXXX 또는 5자리 학번)
WIKI_TOKEN_RE = re.compile(r"\bS-[A-F0-9]{4}\b")
WIKI_STUDENT_ID_RE = re.compile(r"(?<![0-9\-])[1-3](?:0[1-9]|1[0-9])(?:0[1-9]|[1-3][0-9])(?![0-9\-])")

VERIFY_STAMP_NAME = ".review_diff_verified.json"


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _is_skill_source_path(path_str: str) -> bool:
    norm = _nfc(path_str).replace("\\", "/").lower()
    return "/seteuk-harness/tools/" in norm or "/seteuk-harness/scripts/" in norm


def _session_root(cwd: str) -> Path | None:
    """스킬을 부른 대화에서 활동 폴더로 볼 작업 폴더를 정한다.

    홈 폴더처럼 넓은 곳과 스킬 자체의 폴더는 활동 폴더가 아니다. 그런 곳에서 시작하면
    준비 명령이 남기는 표시로만 활동 폴더를 알아본다.
    """
    raw = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    if not raw:
        return None
    root = Path(os.path.abspath(_nfc(raw)))
    home = Path(os.path.abspath(Path.home()))
    if root == home or root in home.parents or root.parent == root:
        return None
    return None if SESSION_EXEMPT_PARTS & {part.lower() for part in root.parts} else root


def _in_session_root(path: Path) -> bool:
    if SESSION_ROOT is None:
        return False
    try:
        parts = Path(os.path.abspath(path)).relative_to(SESSION_ROOT).parts
    except (OSError, ValueError):
        return False
    return not SESSION_EXEMPT_PARTS & {part.lower() for part in parts}


def _activity_root(path: Path) -> Path | None:
    """이 경로를 보호할 활동 폴더. 준비 이력이 있는 폴더가 먼저고, 없으면 대화의 작업 폴더다."""
    return _active_root(path) or (SESSION_ROOT if _in_session_root(path) else None)


def _active_root(path: Path) -> Path | None:
    """이 경로가 속한 진행 중 세특 활동 폴더를 찾는다.

    온점이 실행 중일 때만 원본 열람을 차단하고, 파기(destroy) 뒤나
    다른 수업·문서 작업에는 영향을 주지 않는다.
    """
    try:
        cur = path if path.is_dir() or not path.suffix else path.parent
        for _ in range(4):
            work_dir = cur / "작업파일" if cur.name == "세특 결과" else cur / "세특 결과" / "작업파일"
            if work_dir.is_dir() and any((work_dir / m).exists() for m in ACTIVE_MARKERS):
                return cur.parent if cur.name == "세특 결과" else cur
            if cur.parent == cur:
                break
            cur = cur.parent
    except OSError:
        return None
    return None


def _has_seteuk_context(path: Path) -> bool:
    return _activity_root(path) is not None


def _in_seteuk_folder(path: Path) -> bool:
    """'세특 결과' 폴더의 안쪽이거나 그 폴더를 가진 활동 폴더의 경로인지 본다.

    진행 상태와 무관하다. 파기한 뒤에도 실명 검수본은 폴더에 남기 때문이다.
    """
    try:
        cur = Path(os.path.abspath(path))
        if any(_nfc(part) == "세특 결과" for part in cur.parts):
            return True
        for folder in [cur, *cur.parents][:5]:
            if (folder / "세특 결과").is_dir():
                return True
    except (OSError, ValueError):
        return True  # 위치를 알 수 없으면 막는 쪽으로 판단한다
    return False


def _refers_to_seteuk_folder(text: str, cwd: Path) -> bool:
    """민감 파일 이름이 든 명령·코드가 세특 폴더를 가리키는지 본다."""
    if "세특 결과" in re.sub(r"[\\`] ", " ", text):
        return True
    # 앞선 cd의 대상을 풀지 못했으면 어느 폴더인지 알 수 없다.
    if not cwd.is_dir() or _in_seteuk_folder(cwd):
        return True
    for word in {*_words(text), *re.split(r"[\s\"'()=,;<>]+", text)}:
        if not word or len(word) > 400 or "\n" in word:
            continue
        if re.search(r"[$%]", word) and SHELL_ALWAYS_SENSITIVE.search(word):
            return True  # 변수로 적힌 경로는 풀 수 없다
        if re.search(r"[/\\]", word) or word.startswith("~"):
            try:
                if _in_seteuk_folder(_shell_path(word, cwd)):
                    return True
            except (OSError, ValueError, RuntimeError):
                return True
    return False


def _in_output(path: Path, root: Path) -> bool:
    try:
        parts = Path(os.path.abspath(path)).relative_to(os.path.abspath(root)).parts
    except ValueError:
        return False
    return "세특 결과" in {_nfc(part) for part in parts}


def _raw_file_reason(path: Path) -> str | None:
    """진행 중 활동의 원본 자료인지 준비실의 역할 배정과 파일명으로 판단한다."""
    root = _activity_root(path)
    if root is None:
        return None
    name = _nfc(path.name)
    private = any(pat.search(name) for pat in ACTIVITY_RAW_PII_PATTERNS)
    if not private and not _in_output(path, root) and path.suffix.lower() in RAW_DATA_SUFFIXES:
        roles: set[str] = set()
        prepared = False
        try:
            manifest_path = root / "세특 결과" / "작업파일" / LOCAL_MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            rel = _nfc(path.relative_to(root).as_posix()).lower()
            for item in manifest.get("자료배정", []):
                paths = {_nfc(str(v)).replace("\\", "/").lower() for v in item.get("경로") or []}
                if rel in paths:
                    roles.update(item.get("roles") or [])
            prepared = True
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        # 준비가 끝났으면 교사가 정한 역할을 따른다. 역할이 없거나 나중에 넣은 파일과
        # 준비 전의 파일은 안내문류만 연다.
        private = (bool(roles & PRIVATE_ROLES) if prepared and roles
                   else not REFERENCE_NAME_RE.search(name))
    if not private:
        return None
    return (
        f"개인정보 보호 차단: 세특 활동 폴더 내 원본 실명 파일('{name}')은 AI가 직접 열 수 없습니다. "
        "prepare_activity.py / pseudonymize.py로 가명화·토큰화한 뒤 토큰본만 읽으세요. "
        + ("세특 작업이 끝난 폴더라면 교사 승인 후 destroy로 정리하면 풀립니다."
           if SESSION_ROOT is None else
           "세특 스킬을 부른 대화에서는 작업 폴더의 원본을 끝까지 막습니다. 다른 작업에 필요한 파일은 새 대화에서 여세요.")
    )


def _listing_reason(path: Path) -> str | None:
    root = _activity_root(path)
    if root is None or _in_output(path, root):
        return None
    return (
        "개인정보 보호 차단: 활동 폴더의 파일명에는 학번·이름이 있을 수 있어 목록을 볼 수 없습니다. "
        "'prepare_activity.py scan --activity <활동폴더>'를 사용하세요."
    )


def _search_dir_reason(base: Path, pattern: str = "") -> str | None:
    """폴더 검색이 민감 파일까지 읽게 되면 막는다."""
    if _is_skill_source_path(str(base) + "/"):
        return None
    seen = 0
    for folder, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__", ".venv"}]
        for name in files:
            seen += 1
            if seen > WALK_LIMIT:
                return None
            if pattern and "{" not in pattern and not fnmatch.fnmatch(_nfc(name), pattern.split("/")[-1]):
                continue
            reason = check_file_read(str(Path(folder) / name))
            if reason:
                return reason + " (검색 범위에 이 파일이 들어 있습니다. 읽을 파일을 직접 지정하세요.)"
    return None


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
    if not _in_seteuk_folder(p) and not _in_session_root(p):
        return None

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

    return _raw_file_reason(p)


def check_file_write(path_str: str, contents: list[str]) -> str | None:
    if not path_str:
        return None
    p = Path(_nfc(path_str))
    name = _nfc(p.name)
    norm = _nfc(path_str).replace("\\", "/").lower()

    # 세특 내부 실명 산출물은 CLI만 생성해야 한다
    if not _is_skill_source_path(path_str) and _in_seteuk_folder(p):
        for pat in ALWAYS_BLOCKED_NAME_PATTERNS:
            if pat.search(name):
                return (
                    f"개인정보 보호 차단: '{name}'은 로컬 CLI만 생성할 수 있는 민감 산출물입니다."
                )

    # 위키 오염 차단 (토큰 S-XXXX / 5자리 학번 금지)
    if re.search(r"/\.?seteuk-harness/wiki/", norm) and name != "규칙.json":
        joined = "\n".join(c for c in contents if isinstance(c, str))
        if WIKI_TOKEN_RE.search(joined):
            return "개인정보 보호 차단: 위키 파일에 학생 토큰(S-XXXX)을 기록할 수 없습니다."
        # 날짜(YYYY-MM-DD) 제거 후 5자리 학번 패턴 검사
        scrubbed = re.sub(r"\b20\d{2}-\d{2}(?:-\d{2})?\b", "", joined)
        if WIKI_STUDENT_ID_RE.search(scrubbed):
            return "개인정보 보호 차단: 위키 파일에 학번으로 의심되는 5자리 숫자가 포함되어 있습니다."
    return None


def _split_segments(cmd: str) -> list[tuple[str, bool]]:
    """따옴표 밖의 ; & | 줄바꿈에서 명령을 나눈다. (조각, 앞이 파이프인가)를 돌려준다."""
    cmd = re.sub(r"[\\`]\r?\n", " ", cmd)
    out: list[tuple[str, bool]] = []
    buf, quote, piped = "", "", False

    def flush(next_piped: bool) -> None:
        nonlocal buf, piped
        if buf.strip():
            out.append((buf.strip(), piped))
            piped = next_piped
        else:
            piped = False  # && 와 || 의 두 번째 글자
        buf = ""

    for i, ch in enumerate(cmd):
        if quote:
            buf += ch
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            buf += ch
        elif ch in ";|\n":
            flush(ch == "|")
        elif ch == "&" and cmd[max(i - 1, 0)] not in "<>" and cmd[i + 1:i + 2] != ">":
            flush(False)
        else:
            buf += ch
    flush(False)
    return out


def _words(segment: str) -> list[str]:
    return [a or b or c for a, b, c in re.findall(r"\"([^\"]*)\"|'([^']*)'|([^\s\"']+)", segment)]


def _shell_path(word: str, cwd: Path) -> Path:
    word = os.path.expanduser(word)
    if re.match(r"^/[A-Za-z](?:/|$)", word):  # Git Bash의 /c/... 표기
        word = word[1] + ":" + (word[2:] or "/")
    path = Path(word)
    return path if path.is_absolute() else cwd / path


def check_shell_command(cmd: str, cwd_str: str) -> str | None:
    if not cmd:
        return None
    cwd = Path(_nfc(cwd_str)) if cwd_str else Path.cwd()
    cmd = _nfc(cmd)
    named = "세특 결과" in re.sub(r"[\\`] ", " ", cmd)  # 변수에 담아 뒤 조각에서 쓰는 경우까지 본다
    for segment, piped in _split_segments(cmd):
        reason, cwd = _check_segment(segment, piped, cwd, named)
        if reason:
            return reason
    return None


def _copy_reason(words: list[str], cwd: Path) -> str | None:
    """원본을 활동 폴더 밖으로 옮기거나 복사하면 보호가 풀리므로 막는다."""
    named_dest = next((words[i + 1] for i, w in enumerate(words[:-1])
                       if w.lower() in {"-destination", "-t", "--target-directory"}), None)
    plain = [w for w in words[1:] if not w.startswith("-") and w != named_dest]
    dest = named_dest or (plain.pop() if len(plain) > 1 else None)
    if dest is None:
        return None
    try:
        if _activity_root(Path(os.path.abspath(_shell_path(dest, cwd)))) is not None:
            return None
        for word in plain:
            path = _shell_path(word, cwd)
            found = glob.glob(str(path), recursive=True)[:WALK_LIMIT] if re.search(r"[*?\[]", word) else [str(path)]
            for target in map(Path, found):
                if _search_dir_reason(target) if target.is_dir() else check_file_read(str(target)):
                    return ("개인정보 보호 차단: 학생 자료를 활동 폴더 밖으로 옮기거나 복사할 수 없습니다. "
                            "필요하면 교사가 직접 옮겨야 합니다.")
    except (OSError, ValueError, RuntimeError):
        return None
    return None


def _inline_reason(segment: str, cwd: Path) -> str | None:
    """인라인 코드의 따옴표 안에 적힌 자료 파일과 폴더 목록 함수를 검사한다."""
    for quote in "\"'":
        for text in re.findall(rf"{quote}([^{quote}\n]{{1,300}}?)\\?{quote}", segment):
            if Path(text).suffix.lower() not in RAW_DATA_SUFFIXES:
                continue
            try:
                path = _shell_path(text, cwd)
                targets = glob.glob(str(path), recursive=True)[:WALK_LIMIT] if "*" in text else [str(path)]
            except (OSError, ValueError, RuntimeError):
                continue
            for target in targets:
                reason = check_file_read(target)
                if reason:
                    return reason
    if INLINE_LISTING_RE.search(segment) and "세특 결과" not in segment:
        return _listing_reason(cwd)
    return None


def _check_segment(segment: str, piped: bool, cwd: Path, named: bool = False) -> tuple[str | None, Path]:
    """명령 조각 하나를 검사한다. (차단 사유, 다음 조각의 작업 폴더)를 돌려준다."""
    nested = "$(" in segment or "<(" in segment or re.search(r"`[^`]+`", segment)
    if not nested and (TEST_RUN_RE.search(segment) or OFFICIAL_CLI_RE.search(segment)):
        return None, cwd

    words = _words(segment)
    command = Path(words[0].lower()).stem if words else ""

    if LOCAL_SERVER_TOKEN_RE.search(segment) and command not in {"start", "start-process", "explorer"}:
        return LOCAL_SERVER_REASON, cwd

    inner = NESTED_SHELL_RE.match(segment)
    if inner:
        body = inner.group(1).strip()
        if body[:1] in "\"'" and body[-1:] == body[:1]:
            body = body[1:-1]
        reason = check_shell_command(body, str(cwd))
        if reason:
            return reason, cwd
    if command not in LISTING_COMMANDS:
        for listed in NESTED_LISTING_RE.findall(segment):
            reason, _ = _check_segment(listed, False, cwd, named)
            if reason:
                return reason, cwd

    match = SHELL_ALWAYS_SENSITIVE.search(segment)
    if match and (named or _refers_to_seteuk_folder(segment, cwd)):
        return (
            f"개인정보 보호 차단: 셸 명령에서 민감 파일('{match.group()}')을 직접 읽거나 조작할 수 없습니다. "
            "공식 로컬 CLI(pseudonymize.py / verify_seteuk.py / make_review_html.py 등)만 사용하세요."
        ), cwd

    if command in {"cd", "set-location", "pushd"} and len(words) > 1:
        return None, _shell_path(words[-1], cwd)

    # 인라인 코드 안의 원본 파일명은 경로로 풀 수 없으므로 이름으로 막는다.
    if INLINE_READER_RE.search(segment) and ("세특 결과" in segment or _has_seteuk_context(cwd)):
        for kw in SHELL_RAW_PII_KEYWORDS:
            if kw in segment:
                return (
                    f"개인정보 보호 차단: 세특 활동 중 원본 실명 파일('{kw}')을 임의 셸/파이썬 명령으로 "
                    "열 수 없습니다. pseudonymize.py(roster/issue/answers/score/memo)를 사용하세요."
                ), cwd
        reason = _inline_reason(segment, cwd)
        if reason:
            return reason, cwd

    if command in COPY_COMMANDS:
        reason = _copy_reason(words, cwd)
        if reason:
            return reason, cwd

    has_target = False
    for word in words[1:]:
        if len(word) > 400 or "\n" in word:
            continue
        try:
            path = _shell_path(word.lstrip("<>"), cwd)
            if any(ch in word for ch in "*?["):
                targets = [Path(v) for v in glob.glob(str(path), recursive=True)[:WALK_LIMIT]]
            else:
                targets = [path] if path.exists() else []
        except (OSError, ValueError, RuntimeError):
            continue
        for target in targets:
            has_target = True
            reason = None
            if command in LISTING_COMMANDS:
                reason = _listing_reason(target if target.is_dir() else target.parent)
            elif target.is_dir():
                if command in SEARCH_COMMANDS:
                    reason = _search_dir_reason(target)
            elif command not in NON_READING_COMMANDS:
                reason = check_file_read(str(target))
            if reason:
                return reason, cwd

    if not has_target and not piped:
        if command in LISTING_COMMANDS:
            return _listing_reason(cwd), cwd
        recursive = command in {"rg", "ag"} or (
            command == "grep" and any(re.match(r"^-\w*[rR]|^--recursive$", w) for w in words[1:])
        )
        if recursive and _has_seteuk_context(cwd):
            return _search_dir_reason(cwd), cwd
    return None, cwd


def _check_mcp_args(value, cwd: Path) -> str | None:
    """외부 도구 인자에 들어 있는 파일 경로와 로컬 서버 주소를 검사한다."""
    if isinstance(value, dict):
        for key in CODE_ARG_KEYS:
            code = _nfc(value[key]) if isinstance(value.get(key), str) else ""
            if SHELL_ALWAYS_SENSITIVE.search(code) and _refers_to_seteuk_folder(code, cwd):
                return "개인정보 보호 차단: 실행할 코드에 민감 파일 이름이 들어 있습니다. 공식 로컬 CLI만 사용하세요."
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            reason = _check_mcp_args(item, cwd)
            if reason:
                return reason
        return None
    if not isinstance(value, str):
        return None
    if LOCAL_SERVER_TOKEN_RE.search(value):
        return LOCAL_SERVER_REASON
    if value.lower().startswith("file:"):
        value = re.sub(r"^file:/*(?=[A-Za-z]:)", "", unquote(value), flags=re.IGNORECASE)
    if len(value) > 1000 or "\n" in value or not re.search(r"\.\w{2,5}$", value):
        return None
    return check_file_read(str(_shell_path(value, cwd)))


def _first(args: dict, *keys: str) -> str:
    return next((str(args[k]) for k in keys if args.get(k)), "")


def _check_patch(patch_text: str, cwd: Path) -> str | None:
    for m in re.finditer(r"^\*\*\*\s+(?:(?:Update|Add|Delete)\s+File|Move\s+to):\s+(.+)$", patch_text, re.MULTILINE):
        reason = check_file_write(str(_shell_path(m.group(1).strip(), cwd)), [patch_text])
        if reason:
            return reason
    return None


def evaluate(payload: dict) -> str | None:
    workspaces = payload.get("workspacePaths") or [""]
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
    # 훅 자신의 실행 폴더는 에이전트의 작업 폴더와 다를 수 있어 요청에 적힌 폴더로 경로를 푼다.
    cwd = Path(_nfc(str(payload.get("cwd") or workspaces[0] or os.getcwd())))
    if t in SHELL_TOOLS and _first(args, "Cwd", "cwd", "workdir"):
        cwd = _shell_path(_nfc(_first(args, "Cwd", "cwd", "workdir")), cwd)

    path = _first(args, *PATH_KEYS)
    full = str(_shell_path(_nfc(path), cwd)) if path else ""

    if t in READ_TOOLS:
        return check_file_read(full)

    if t in ("list_dir", "find_by_name"):
        return _listing_reason(_shell_path(_nfc(_first(args, "DirectoryPath", "SearchDirectory", *PATH_KEYS) or "."), cwd))

    if t in ("grep", "grep_search", "glob"):
        base = _shell_path(_nfc(_first(args, "Path", "SearchPath", "path") or "."), cwd)
        if t == "glob":
            fixed = re.split(r"[*?\[{]", _nfc(str(args.get("pattern") or "")))[0]
            folder = os.path.dirname(fixed)
            return _listing_reason(base / folder if folder else base)
        if base.is_dir():
            return _search_dir_reason(base, _nfc(str(args.get("glob") or "")))
        return check_file_read(str(base))

    if t == "call_mcp_tool":
        inner = args.get("Arguments")
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                return _fallback_reason(inner)
        return _check_mcp_args(inner, cwd)

    if t.startswith("mcp__") or t in ("webfetch", "generate_image"):
        return _check_mcp_args(args, cwd)

    if t in WRITE_TOOLS:
        if t == "apply_patch" and not path:
            # Codex는 패치 전문을 command에 담아 보낸다.
            return _check_patch(_first(args, "command", "patch", "input"), cwd)
        contents = [args[k] for k in CONTENT_KEYS if isinstance(args.get(k), str)]
        for ed in args.get("Edits") or args.get("edits") or args.get("ReplacementChunks") or []:
            if isinstance(ed, dict):
                contents += [ed[k] for k in CONTENT_KEYS if isinstance(ed.get(k), str)]
        return check_file_write(full, contents)

    if t in SHELL_TOOLS:
        cmd = args.get("CommandLine") or args.get("command") or args.get("cmd") or ""
        if isinstance(cmd, list):
            cmd = " ".join(str(part) for part in cmd)
        return check_shell_command(str(cmd), str(cwd))

    return None


def _fallback_reason(raw: str) -> str | None:
    """정밀 검사를 못 할 때는 민감 파일 이름이 보이는 요청만 막는다."""
    if SHELL_ALWAYS_SENSITIVE.search(_nfc(raw)):
        return "개인정보 보호 차단: 요청을 해석하지 못했고 민감 파일 이름이 들어 있어 막았습니다."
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
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    is_antigravity = "toolCall" in payload
    try:
        if "--skill" in sys.argv[1:]:
            global SESSION_ROOT
            SESSION_ROOT = _session_root(str(payload.get("cwd") or ""))
        reason = evaluate(payload) if payload else _fallback_reason(raw)
    except Exception:  # noqa: BLE001 — 가드의 오류가 조용한 허용이 되지 않게 한다
        reason = _fallback_reason(raw)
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

    # Antigravity에서 allow는 '자동 승인'이라 사용자의 권한 확인을 건너뛴다. 막을 일이 없으면 의견을 내지 않는다.
    if not is_antigravity:
        print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
