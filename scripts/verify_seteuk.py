#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""seteuk-harness 결정론 채점기 + 저장 게이트.

기계 규칙은 wiki/규칙.json(단일 정본)에서 읽는다. 파일이 없으면 내장 기본값을 쓴다.
규칙정본.md(사람용)를 개정할 때는 규칙.json도 함께 갱신한다.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

# wiki/규칙.json이 없거나 손상됐을 때의 내장 기본값
DEFAULT_RULES = {
    "금지어휘": ["단순히", "또한", "이를 통해", "바탕으로", "무엇보다", "단순한", "넘어"],
    "이는_경계검사": True,
    "금지문자패턴": "[·\\-<>\"“”‘’*※①-⑳#&@]",
    "목표바이트": 700,
    "상한바이트": 760,
}
RULES_PATH = Path(__file__).resolve().parent.parent / "wiki" / "규칙.json"
INEUN = re.compile(r"(?:^|[ ,.'])이는(?=[ ,.]|$)")

# 정상 토큰 형식 — pseudonymize.py issue_tokens()가 "S-" + secrets.token_hex(2)
# .upper()로 발급하는 S-XXXX(16진 4자리)와 같은 모양이다. pseudonymize.py의
# TOKEN_PATTERN은 본문 잔존 스캔용 search 패턴이라 앞뒤 룩어라운드가 붙어
# 있어, "값 전체가 토큰인가"를 묻는 fullmatch에는 그대로 쓸 수 없다.
TOKEN_FORMAT = re.compile(r"S-[0-9A-Fa-f]{4}\Z")
PAIR_ID_FORMAT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}\Z")
REVIEW_CODE_FORMAT = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")
SEMANTIC_REASON_MAX = 240
SEMANTIC_REVIEW_CODES = {
    "NO_EVIDENCE", "SOURCE_MISMATCH", "ATTRIBUTION_ERROR",
    "EVALUATION_OVERREACH", "GROWTH_UNSUPPORTED", "ATTITUDE_UNSUPPORTED",
    "LOW_CONFIDENCE", "SPEAKER_UNCLEAR", "PAIR_STALE", "LEAP",
    "INDIVIDUALITY_WEAK", "GENERIC_PRAISE", "ACTIVITY_LISTING",
}
NO_EVALUATION = {"", "없음", "미정", "미확인", "-", "None", "null"}
VAGUE_SEMANTIC_REVIEW_CODES = {"TEACHER_REVIEW"}

# 원문 표현 차용 검사(소화 원칙) — 작은따옴표 인용(작품명·학생의 핵심 개념어)은 면제
BORROW_QUOTED = re.compile(r"'[^'\n]{1,40}'")
BORROW_WINDOW = 8       # 조사만 바꾼 명사구 차용까지 잡히는 창 크기(실측으로 정함)
BORROW_COV = 0.20       # 커버리지 경고 임계 — 2026-07-31 실측 분포(평균 8%)의 상위 꼬리
BORROW_RUN = 20         # 최장 연속 차용 경고 임계(자)


def borrow_stats(seteuk: str, source: str) -> tuple[float, int]:
    """세특이 학생 원문의 표현을 그대로 옮긴 정도를 잰다.

    근거 규칙("원문에 없는 내용 금지")은 내용 차원의 규칙인데, 생성기가 이를
    표현 차원까지 과잉 적용하면 학생 문구에 붙은 어색한 세특이 나온다.
    공백을 뗀 두 문자열에서 8자 창이 원문에 그대로 존재하는 비율(커버리지)과
    최장 연속 차용 길이를 돌려준다. 작은따옴표 안(의도적 인용)은 재기 전에
    제거한다. 축자 인용(12자+)은 실측상 드물었고(평균 2%), 문제는 8자 수준
    구절 차용이었다(평균 8%, 최대 31%).
    """
    a = "".join(BORROW_QUOTED.sub("", seteuk).split())
    b = "".join(source.split())
    w = BORROW_WINDOW
    if len(a) < w or not b:
        return 0.0, 0
    covered = [False] * len(a)
    for i in range(len(a) - w + 1):
        if a[i:i + w] in b:
            for j in range(i, i + w):
                covered[j] = True
    longest = cur = 0
    for hit in covered:
        cur = cur + 1 if hit else 0
        longest = max(longest, cur)
    return sum(covered) / len(a), longest


def load_rules(path=RULES_PATH) -> dict:
    """규칙 파일을 읽어 기본값 위에 덮는다. 실패하면 기본값을 반환한다."""
    rules = dict(DEFAULT_RULES)
    try:
        # utf-8-sig: 규칙 파일을 메모장 등에서 편집하면 BOM이 붙을 수 있다.
        with open(path, encoding="utf-8-sig") as f:
            rules.update(json.load(f))
    except (OSError, ValueError):
        pass
    return rules


RULES = load_rules()


def byte_limit(profile: dict) -> int:
    """활동의 상한 바이트. 준비실이 쓰던 이름(최대바이트)도 같은 뜻으로 읽는다.

    두 이름이 어긋나 준비실에서 정한 상한이 무시되고 기본값 760이 적용된 적이 있다.
    """
    for key in ("상한바이트", "최대바이트"):
        if profile.get(key) not in (None, ""):
            return int(profile[key])
    return int(DEFAULT_RULES["상한바이트"])


def check_text(text: str, profile: dict, exempt: bool = False, rules: dict | None = None):
    """단일 세특 본문을 검사한다. 반환: (utf8 바이트수, [(레벨, 코드, 메시지)])."""
    if rules is None:
        rules = RULES
    # 활동프로파일이 같은 이름의 규칙 키를 갖고 있으면 그 활동에 한해 우선한다.
    # 규칙 파일은 전역 하나뿐이라, 수학처럼 부등호가 필요한 과목이 국어 규칙까지
    # 바꿔야 하는 문제가 있었다 — 과목·활동별 차이는 프로파일에 싣는다.
    for key in ("금지어휘", "금지문자패턴", "이는_경계검사"):
        if key in profile:
            rules = {**rules, key: profile[key]}
    issues: list[tuple[str, str, str]] = []
    nbytes = len(text.encode("utf-8"))

    # 문두는 교사가 인터뷰에서 확정한 값이므로 그 구간은 금지 검사에서 면제한다.
    # 활동명에 가운뎃점('시·소설 비교')이 있으면 문두 강제와 금지문자 검사가
    # 서로 물려 어느 쪽으로 써도 FAIL이 되는 교착이 있었다 — 검사는 본문에만 건다.
    prefix = profile.get("문두", "")
    scanned = text[len(prefix):] if (prefix and text.startswith(prefix)) else text

    for word in rules.get("금지어휘", []):
        if word in scanned:
            issues.append(("FAIL", "BANNED_WORD", f"금지 어휘 '{word}' 포함"))
    if rules.get("이는_경계검사", True) and INEUN.search(scanned):
        issues.append(("FAIL", "BANNED_WORD", "금지 어휘 '이는' 포함"))

    match = re.search(rules.get("금지문자패턴", DEFAULT_RULES["금지문자패턴"]), scanned)
    if match:
        issues.append(("FAIL", "BANNED_CHAR", f"금지 특수문자 '{match.group()}' 포함"))

    # 바이트 한도 및 문두 검사
    limit = byte_limit(profile)
    target = int(profile.get("목표바이트", 700))
    if nbytes > limit:
        issues.append(("FAIL", "BYTE_OVER", f"{nbytes}바이트로 상한 {limit} 초과"))
    elif not exempt and nbytes < target - 80:
        issues.append(("WARN", "BYTE_UNDER", f"{nbytes}바이트로 목표 {target}에 크게 미달"))

    if not exempt:
        if prefix and not text.startswith(prefix):
            issues.append(("FAIL", "OPENING", f"문두가 '{prefix}'로 시작하지 않음"))

    return nbytes, issues


def find_name_intrusions(text: str, names: list[str]) -> list[str]:
    """본문에 등장한 학생 이름 목록을 반환한다(본인 포함 — 이름 기재 자체가 금지).

    두 글자 이름은 낱말로 떨어져 있을 때만 센다('이수'가 '이수하다'에 걸리지 않게).
    """
    from pseudonymize import standalone_name_pattern
    return [name for name in names if name and (
        standalone_name_pattern(name).search(text) if len(name) == 2 else name in text)]


def name_issues(text: str, names: list[str]) -> list[tuple[str, str, str]]:
    """이름 혼입 판정. 흔한 낱말과 같은 두 글자 이름('이슬')은 막지 않고 알린다."""
    from pseudonymize import WORD_NAMES
    return [("WARN", "NAME_MAYBE", "학생 이름과 같은 낱말이 본문에 있음 — 이름인지 확인하세요")
            if len(name) == 2 and name in WORD_NAMES else
            ("FAIL", "NAME", "학생 이름이 본문에 혼입됨")
            for name in find_name_intrusions(text, names)]


def _structured_pairs(student: dict) -> list[dict]:
    """id 키가 있는 신규 짝만 반환한다. id 없는 구계약 짝은 그대로 둔다."""
    pairs = student.get("짝", [])
    if not isinstance(pairs, list):
        return []
    return [pair for pair in pairs if isinstance(pair, dict) and "id" in pair]


def _span_text(value) -> str:
    """띄어쓰기·줄바꿈·따옴표 모양의 차이를 지운 대조용 문자열."""
    text = unicodedata.normalize("NFC", str(value or ""))
    text = re.sub("[‘’`´]", "'", re.sub("[“”]", '"', text))
    return "".join(text.split())


PAIR_MIN_CHARS = 4  # 공백을 뺀 길이. 이보다 짧은 구절은 어디에나 있어 근거가 되지 못한다
MEMO_SOURCE = re.compile(r"관찰|메모|비고")
EVALUATION_SOURCE = re.compile(r"채점|점수|평가|루브릭|등급")


def validate_pair_spans(student: dict, answer: str | None = None,
                        memo: str | None = None) -> list[tuple[str, str, str]]:
    """짝의 두 구절이 세특과 출처에 실제로 있는지 확인한다.

    의미가 맞는지는 의미검수와 교사의 몫이다. 여기서는 존재하지 않는 근거를
    지어낸 짝만 막는다. answer·memo가 None이면 그 자료를 받지 못한 것이라
    확인하지 못했다고 알린다(WARN). 메시지에는 구절을 되뱉지 않는다.
    """
    pairs = student.get("짝", [])
    if not isinstance(pairs, list):
        return []
    draft = _span_text(student.get("세특", ""))
    issues: list[tuple[str, str, str]] = []
    unchecked = 0
    for index, pair in enumerate(pairs, start=1):
        if not isinstance(pair, dict):
            issues.append(("FAIL", "PAIR_INVALID", f"{index}번째 짝이 객체가 아닙니다"))
            continue
        claim, evidence = _span_text(pair.get("세특")), _span_text(pair.get("원문"))
        if not claim or not evidence:
            issues.append(("FAIL", "PAIR_EMPTY", f"{index}번째 짝에 세특 또는 원문 구절이 없습니다"))
            continue
        if len(claim) < PAIR_MIN_CHARS or (
                len(evidence) < PAIR_MIN_CHARS and len(_span_text(answer)) >= PAIR_MIN_CHARS):
            issues.append(("FAIL", "PAIR_TOO_SHORT",
                           f"{index}번째 짝의 구절이 {PAIR_MIN_CHARS}자보다 짧아 근거가 되지 못합니다"))
        if claim not in draft:
            issues.append(("FAIL", "PAIR_NOT_IN_DRAFT",
                           f"{index}번째 짝의 세특 구절이 본문에 없습니다"))
        origin = str(pair.get("출처") or "")
        if MEMO_SOURCE.search(origin):
            haystack = memo
        elif EVALUATION_SOURCE.search(origin):
            haystack = None
        else:
            haystack = answer
        if haystack is None:
            unchecked += 1
        elif evidence not in _span_text(haystack):
            issues.append(("FAIL", "PAIR_NOT_IN_SOURCE",
                           f"{index}번째 짝의 원문 구절이 표시된 출처에 없습니다 — "
                           "출처 문장을 그대로 옮기거나 짝없음으로 돌리세요"))
    if unchecked:
        issues.append(("WARN", "PAIR_SOURCE_UNCHECKED",
                       f"짝 {unchecked}건은 출처 자료가 없어 원문 구절을 확인하지 못했습니다"))
    return issues


def split_sentences(text: str) -> list[str]:
    """세특을 문장으로 나눈다. 마침표 뒤에 띄어쓰기나 줄바꿈이 있을 때만 끊는다."""
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", str(text or "")) if part.strip()]


def unpaired_sentences(student: dict) -> list[str]:
    """짝에도 짝없음에도 걸리지 않은 문장을 돌려준다.

    짝 하나가 한 문장 전체의 근거를 뜻하지는 않는다. 여기서는 근거 표시가
    아예 없는 문장만 찾고, 표시가 문장을 충분히 받치는지는 의미검수가 본다.
    """
    text = student.get("세특", "")
    draft = _span_text(text)
    spans: list[tuple[int, int]] = []
    for key in ("짝", "짝없음"):
        entries = student.get(key, [])
        for item in entries if isinstance(entries, list) else []:
            if isinstance(item, dict):
                claims = [item.get("세특")] if item.get("세특") else [item.get("내용")]
            else:
                claims = [item]
            for claim in map(_span_text, claims):
                start = draft.find(claim) if len(claim) >= PAIR_MIN_CHARS else -1
                while start >= 0:
                    spans.append((start, start + len(claim)))
                    start = draft.find(claim, start + 1)
    missing, position = [], 0
    for sentence in split_sentences(text):
        end = position + len(_span_text(sentence))
        if not any(min(end, b) - max(position, a) >= PAIR_MIN_CHARS for a, b in spans):
            missing.append(sentence)
        position = end
    return missing


def validate_pair_coverage(student: dict) -> list[tuple[str, str, str]]:
    """근거 표시가 없는 문장을 막는다. 예외 학생(미제출 등)은 알리기만 한다."""
    count = len(unpaired_sentences(student))
    if not count:
        return []
    level = "WARN" if student.get("예외") else "FAIL"
    return [(level, "UNPAIRED_SENTENCE",
             f"근거 표시가 없는 문장 {count}개 — 짝을 붙이거나, 근거가 없으면 "
             "짝없음에 그 구절을 적어 교사가 정하게 하세요")]


def _structured_review_targets(student: dict) -> list[dict]:
    """의미검수가 추적해야 할 짝과 구조화 짝없음 레코드를 함께 반환한다."""
    targets = list(_structured_pairs(student))
    unpaired = student.get("짝없음", [])
    if isinstance(unpaired, list):
        targets.extend(
            item for item in unpaired
            if isinstance(item, dict) and "id" in item
        )
    return targets


def validate_semantic_review(student: dict, require_complete: bool = False) -> list[tuple[str, str, str]]:
    """신규 짝/의미검수의 전칭·유일성 계약을 검증한다.

    id 없는 {n,세특,원문} 짝만 있고 의미검수 키도 없는 구계약은 검사하지
    않는다. 신규 계약에서는 각 구조화 id에 정확히 하나의 결과가 있어야 한다.
    """
    # 신규 산출물은 위험 대상만 비용이 큰 의미 검수를 필수로 한다.
    # 표시가 없는 구형 산출물은 전체 검수를 요구해 하위 호환한다.
    if student.get("의미검수대상") is False:
        require_complete = False
    pairs = student.get("짝", [])
    structured = _structured_review_targets(student)
    review_present = "의미검수" in student
    if not review_present and not require_complete:
        return []
    if not structured and not review_present:
        return []

    issues: list[tuple[str, str, str]] = []
    if not isinstance(pairs, list):
        issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID", "짝은 배열이어야 합니다"))

    pair_ids: list[str] = []
    for pair in structured:
        pair_id = pair.get("id")
        if not isinstance(pair_id, str) or not PAIR_ID_FORMAT.fullmatch(pair_id):
            issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID",
                           "구조화 짝 id는 1~80자의 안전한 식별자여야 합니다"))
            continue
        pair_ids.append(pair_id)
    if len(pair_ids) != len(set(pair_ids)):
        issues.append(("FAIL", "SEMANTIC_REVIEW_DUPLICATE",
                       "구조화 짝 id가 중복되었습니다"))

    reviews = student.get("의미검수", [])
    if not isinstance(reviews, list):
        return issues + [("FAIL", "SEMANTIC_REVIEW_INVALID", "의미검수는 배열이어야 합니다")]

    counts: dict[str, int] = {}
    valid_pair_ids = set(pair_ids)
    for result in reviews:
        if not isinstance(result, dict):
            issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID",
                           "의미검수 결과는 객체여야 합니다"))
            continue
        pair_id = result.get("pair_id")
        if not isinstance(pair_id, str) or not PAIR_ID_FORMAT.fullmatch(pair_id):
            issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID",
                           "의미검수 pair_id 형식이 잘못되었습니다"))
            continue
        counts[pair_id] = counts.get(pair_id, 0) + 1
        if pair_id not in valid_pair_ids:
            issues.append(("FAIL", "SEMANTIC_REVIEW_UNKNOWN_PAIR",
                           "존재하지 않는 짝 id를 의미검수가 참조합니다"))
        verdict = result.get("verdict")
        if verdict not in ("PASS", "REVIEW"):
            issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID",
                           "의미검수 verdict는 PASS 또는 REVIEW여야 합니다"))
        code = result.get("code")
        reason = result.get("reason")
        if code is not None and (
                not isinstance(code, str) or not REVIEW_CODE_FORMAT.fullmatch(code)):
            issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID",
                           "의미검수 code는 null 또는 안전한 대문자 코드여야 합니다"))
        elif verdict == "REVIEW" and code is None:
            issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID",
                           "REVIEW의 code는 안전한 대문자 코드여야 합니다"))
        elif verdict == "REVIEW" and code in VAGUE_SEMANTIC_REVIEW_CODES:
            issues.append(("FAIL", "SEMANTIC_REVIEW_VAGUE",
                           "포괄적인 교사 확인이 아니라 근거·출처·귀속·평가 강도 중 구체적 사유가 필요합니다"))
        elif verdict == "REVIEW" and code not in SEMANTIC_REVIEW_CODES:
            issues.append(("FAIL", "SEMANTIC_REVIEW_CODE_UNKNOWN",
                           "의미 검수 REVIEW는 승인된 구체적 사유 코드를 사용해야 합니다"))
        if reason is not None and (
                not isinstance(reason, str) or len(reason) > SEMANTIC_REASON_MAX):
            issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID",
                           f"의미검수 reason은 null 또는 {SEMANTIC_REASON_MAX}자 이하여야 합니다"))
        elif verdict == "REVIEW" and (reason is None or not reason.strip()):
            issues.append(("FAIL", "SEMANTIC_REVIEW_INVALID",
                           f"REVIEW의 reason은 1~{SEMANTIC_REASON_MAX}자여야 합니다"))

    for pair_id in valid_pair_ids:
        count = counts.get(pair_id, 0)
        if count == 0:
            issues.append(("FAIL", "SEMANTIC_REVIEW_MISSING",
                           "구조화 짝 id의 의미검수 결과가 누락되었습니다"))
        elif count > 1:
            issues.append(("FAIL", "SEMANTIC_REVIEW_DUPLICATE",
                           "한 짝 id에 의미검수 결과가 중복되었습니다"))
    return issues


def _evaluation_schema(profile: dict) -> tuple[dict[str, set[str]], set[str], list[str]]:
    """평가구조를 결정론적 lookup과 오류 목록으로 바꾼다."""
    structure = profile.get("평가구조")
    if not isinstance(structure, dict):
        return {}, set(), ["평가구조는 객체여야 합니다"]
    raw_elements = structure.get("평가요소")
    raw_sources = structure.get("판정출처")
    if not isinstance(raw_elements, list) or not raw_elements:
        return {}, set(), ["평가구조.평가요소는 비어 있지 않은 배열이어야 합니다"]
    if isinstance(raw_sources, str):
        raw_sources = [raw_sources]
    if not isinstance(raw_sources, list) or not raw_sources:
        return {}, set(), ["평가구조.판정출처는 비어 있지 않은 문자열 또는 배열이어야 합니다"]

    elements: dict[str, set[str]] = {}
    errors: list[str] = []
    for item in raw_elements:
        if not isinstance(item, dict) or not isinstance(item.get("이름"), str):
            errors.append("평가요소는 이름과 수준을 가진 객체여야 합니다")
            continue
        raw_levels = item.get("수준")
        levels = list(raw_levels) if isinstance(raw_levels, dict) else raw_levels
        if not isinstance(levels, list) or not levels or not all(
                isinstance(level, str) and level.strip() for level in levels):
            errors.append("평가요소 수준은 비어 있지 않은 문자열 배열 또는 수준 설명 객체여야 합니다")
            continue
        name = item["이름"].strip()
        if not name or name in elements:
            errors.append("평가요소 이름은 비어 있지 않고 중복되지 않아야 합니다")
            continue
        elements[name] = {level.strip() for level in levels}
    if not all(isinstance(source, str) and source.strip() for source in raw_sources):
        errors.append("판정출처는 비어 있지 않은 문자열 배열이어야 합니다")
    sources = {source.strip() for source in raw_sources if isinstance(source, str) and source.strip()}
    return elements, sources, errors


def validate_evaluation_contract(student: dict, profile: dict) -> list[tuple[str, str, str]]:
    """평가구조가 있을 때 신규 짝의 평가요소 이름/수준과 판정출처를 검증한다."""
    if "평가구조" not in profile:
        return []
    structure = profile.get("평가구조", {})
    status = structure.get("상태", "")
    if "총점" in status or "등급만" in status:
        return []
    elements, sources, errors = _evaluation_schema(profile)
    issues = [("FAIL", "EVALUATION_STRUCTURE", error) for error in errors]
    if errors:
        return issues
    for pair in _structured_pairs(student):
        evaluation = pair.get("평가요소")
        if evaluation is not None:
            if isinstance(evaluation, str):
                name, level = evaluation, None
            elif isinstance(evaluation, dict):
                name, level = evaluation.get("이름"), evaluation.get("수준")
            else:
                name, level = None, None
            if name not in elements or (level is not None and level not in elements.get(name, set())):
                issues.append(("FAIL", "EVALUATION_ELEMENT",
                               "구조화 짝의 평가요소 이름 또는 수준이 프로파일과 다릅니다"))
        source = pair.get("판정출처")
        if source is not None:
            if isinstance(source, dict):
                source = source.get("판정출처")
            if source not in sources:
                issues.append(("FAIL", "EVALUATION_SOURCE",
                               "구조화 짝의 판정출처가 프로파일과 다릅니다"))
    return issues


def load_submitted_ids(path) -> set[str]:
    """제출 원본에서 학번 집합을 뽑는다. 명렬과 무관한 별도 경로 데이터를 전제로 한다.

    핵심 설계: 명렬이 틀렸을 가능성을 명렬로 검증할 수는 없다. 이 함수가 읽는
    파일은 반드시 명렬에서 파생되지 않은 데이터여야 한다(제출 폴더의 파일 목록,
    또는 mask 단계가 만든 매핑.json — 그 키는 "실제로 제출한 학번"이며 명렬의
    이름 열과는 독립적으로 결정된다).

    지원 형식(모두 학번만 사용하고 이름은 참조하지 않는다):
    - 학번 문자열/숫자 리스트: ["10101", "10102"]
    - {"학번목록": [...]}
    - {"map": {"10101": "S-AB12", ...}} (매핑.json과 동일한 모양 — 키가 학번)
    - {"students": [{"학번": "10101"}, ...]}
    - {"classes": [{"students": [{"학번": "10101"}, ...]}]} (초안·명렬과 동일한 모양)
    """
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)

    ids: set[str] = set()

    def add(value) -> None:
        if value is not None and str(value).strip():
            ids.add(str(value).strip())

    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                add(item.get("학번"))
            else:
                add(item)
    elif isinstance(data, dict):
        # 여러 모양이 한 파일에 같이 있으면 합집합을 만들지 않고 가장 구체적인
        # 것 하나만 쓴다. 명렬(students)과 제출자(학번목록)가 함께 든 파일에서
        # 합집합을 만들면 명렬 전원이 제출자가 되어 미제출자 귀속 게이트가
        # 조용히 죽는다 — 게이트가 살아 있는 것처럼 보이면서 아무것도 막지 않는다.
        if data.get("학번목록"):
            for v in data["학번목록"]:
                add(v)
        elif data.get("map"):
            for sid in data["map"]:
                add(sid)
        elif data.get("students"):
            for s in data["students"]:
                add(s.get("학번"))
        elif data.get("classes"):
            for cls in data["classes"]:
                for s in cls.get("students", []):
                    add(s.get("학번"))
    return ids


def verify_drafts(drafts: dict, profile: dict, roster: dict | None = None,
                   submitted: set[str] | None = None,
                   require_semantic_review: bool = False,
                   require_pairs: bool = False) -> dict:
    """전체 초안을 검사해 보고서를 만든다. 이름 혼입은 반 전체 명단으로 검사한다.

    roster({"students":[{"학번","이름"}]})를 주면 명렬 대조를 수행한다:
    초안에만 있는 학번·이름 불일치는 FAIL(ROSTER), 명렬에만 있는 학생은
    보고서의 "미제출" 목록으로 반환한다(잘못된 학생 귀속과 조용한 누락 방지).

    **명렬 대조(ROSTER)는 형식 일치만 증명한다.** 초안의 이름은 finalize
    단계에서 바로 이 명렬로부터 붙여진 것이므로, 여기서 다시 명렬과 비교하면
    명렬을 명렬로 검증하는 순환이 된다 — 명렬 자체가 잘못됐을 때(예: 이름 열이
    한 칸씩 밀린 경우) 전원의 이름이 서로 어긋나 있어도 이 대조는 100% 통과한다.
    실제 오귀속을 잡으려면 명렬에서 파생되지 않은 외부 정보가 필요하다:
    교사가 선언하는 인원수(verify_seteuk.py의 --expected-count 게이트)와
    제출 원본 대조(submitted 인자)가 그 역할을 한다.

    submitted(학번 집합)를 주면 명렬과 독립된 제출자 목록과 대조한다:
    초안에는 있는데 제출자 목록에 없는 학번은 FAIL(NOT_SUBMITTED — 제출하지
    않은 학생에게 세특이 생성된 것으로 의심), 제출자인데 초안에 없는 학번은
    WARN(SUBMITTED_NOT_DRAFTED)으로 건수만 보고한다.

    **issue 메시지 문자열에 학번을 보간하지 않는다.** 이 함수의 반환값은 로컬
    파이썬끼리만 오가지만, main()이 메시지를 stdout에 그대로 찍는 순간
    에이전트(LLM)에게 전송된다 — 학생 식별은 row의 학번(데이터)으로 하고,
    메시지는 코드(DUP_ID 등)와 일반 서술만 담는다.
    """
    roster_map = None
    경고: list[tuple[str, str, str]] = []
    if roster is not None:
        roster_map = {str(s.get("학번", "")): s.get("이름", "") for s in roster.get("students", [])}
    else:
        경고.append(("WARN", "NO_ROSTER", "명렬 미제공 — 학번 잔존 검사와 미제출자 감지가 생략됨"))

    if submitted is None:
        경고.append(("WARN", "NO_SUBMITTED_CHECK",
                     "제출 원본 대조를 건너뛰었습니다(--submitted 미지정) — "
                     "명렬과 독립된 경로로 제출 여부를 확인하지 않았으므로, "
                     "제출하지 않은 학생에게 세특이 생성돼도 이 검사로는 잡지 못합니다."))

    rows = []
    fail = warn = 0
    seen_ids = set()
    for cls in drafts.get("classes", []):
        names = [s.get("이름", "") for s in cls.get("students", [])]
        for student in cls.get("students", []):
            sid = str(student.get("학번", ""))
            sname = student.get("이름", "")
            text = student.get("세특", "")
            exempt = bool(student.get("예외", False))
            nbytes, issues = check_text(text, profile, exempt=exempt)
            issues += validate_semantic_review(
                student, require_complete=require_semantic_review
            )
            issues += validate_evaluation_contract(student, profile)
            if require_pairs:
                issues += validate_pair_coverage(student)
            if sid and sid in seen_ids:
                # 같은 학번이 두 반에 있으면 오귀속이 확정적으로 일어난다 —
                # 명렬 오인(출석번호를 학번으로) 또는 반 중복 편성 흔적이므로 막는다.
                issues.append(("FAIL", "DUP_ID",
                               "같은 학번이 초안에 두 번 이상 등장 — 오귀속 의심, 명렬을 확인하세요"))
            seen_ids.add(sid)
            issues += name_issues(text, names)

            # 토큰 잔존 검사
            from pseudonymize import scan_token_residue
            for token in scan_token_residue(text):
                issues.append(("FAIL", "TOKEN_RESIDUE", f"토큰 '{token}'이 세특 본문에 남아 있음"))

            # 명렬이 제공되면 본문에 학번이 남아 있는지 검사
            if roster is not None:
                from pseudonymize import scan_id_in_narrative
                for _found_sid in scan_id_in_narrative(text, roster):
                    issues.append(("FAIL", "ID_IN_BODY",
                                   "세특 본문에 학번이 그대로 노출됨 — 식별자 없는 표현으로 재서술하세요"))

            if roster_map is not None:
                if sid not in roster_map:
                    issues.append(("FAIL", "ROSTER", "학번이 명렬에 없음 — 오전사 또는 오매핑 의심"))
                elif roster_map[sid] != sname:
                    issues.append(("FAIL", "ROSTER",
                                   "이름이 명렬과 불일치 — 학생 귀속 확인 필요"
                                   "(명렬 파일에서 직접 대조하세요)"))
                # else: 형식 일치만 확인된 것 — 이 이름은 애초에 같은 명렬에서
                # 왔으므로(finalize), 일치한다는 사실이 귀속 정확성을 증명하지
                # 않는다. 명렬 자체가 밀렸다면 여기서도 항상 일치로 보인다.

            if submitted is not None and sid not in submitted:
                # 미제출자에게도 활동 참여 사실만 담은 예외 세특을 쓰는 것이 규칙이므로
                # 예외 표시가 있으면 정상이다. 문제는 제출 기록이 없는데 정상 세특이
                # 있는 경우다 — 근거 없는 서술이 만들어졌다는 뜻이다.
                if exempt:
                    issues.append(("WARN", "NOT_SUBMITTED_EXEMPT",
                                   "미제출 — 예외 세특으로 처리됨"))
                else:
                    issues.append(("FAIL", "NOT_SUBMITTED",
                                    "제출 기록이 없는데 정상 세특이 있음 — "
                                    "근거 없는 서술 의심"))

            fail += sum(1 for lv, _, _ in issues if lv == "FAIL")
            warn += sum(1 for lv, _, _ in issues if lv == "WARN")
            rows.append(
                {"반": cls.get("name", ""), "학번": sid,
                 "이름": sname, "바이트": nbytes, "issues": issues}
            )

    missing = []
    if roster_map is not None:
        missing = [{"학번": sid, "이름": name} for sid, name in roster_map.items() if sid not in seen_ids]

    if submitted is not None:
        orphan_count = sum(1 for sid in submitted if sid not in seen_ids)
        if orphan_count:
            경고.append(("WARN", "SUBMITTED_NOT_DRAFTED",
                         f"제출자 중 초안에 없는 인원 {orphan_count}명 — 누락 후보(명렬과 무관한 대조)"))

    warn += len(경고)
    return {"rows": rows, "fail": fail, "warn": warn, "미제출": missing, "경고": 경고}


def detect_stage(drafts: dict) -> str:
    """초안 학생들의 키 모양으로 파이프라인 단계를 판별한다.

    - 전원 "토큰" 키 → "token"(§6 — finalize 이전, 실명·학번이 아직 없다)
    - 전원 "학번" 키 → "named"(§7 — finalize가 실명을 재결합한 뒤)
    - 혼재는 "mixed": 두 종류 학생이 공존, 한 학생이 두 키를 다 보유, 둘 다
      없음 — 어느 쪽이든 단계가 확정되지 않으므로 검사를 시작하면 안 된다
      (토큰 검사로 실명 초안을 통과시키거나, 실명 검사가 토큰 학생을 빈
      학번으로 오인해 전원 ROSTER FAIL을 내는 사고가 실제로 있었다).
    """
    kinds: set[str] = set()
    for cls in drafts.get("classes", []):
        for student in cls.get("students", []):
            has_token = "토큰" in student
            has_sid = "학번" in student
            if has_token == has_sid:  # 둘 다 보유 또는 둘 다 없음
                return "mixed"
            kinds.add("token" if has_token else "named")
    if len(kinds) != 1:
        return "mixed"
    return kinds.pop()


def verify_token_drafts(drafts: dict, profile: dict,
                        sources: dict[str, str] | None = None,
                        require_semantic_review: bool = False,
                        memos: dict[str, str] | None = None) -> dict:
    """토큰 초안(§6)을 검사한다. 식별자가 토큰뿐이라 stdout에 그대로 찍어도 안전하다.

    단, "토큰뿐"은 값이 정말 토큰(S-XXXX)일 때만 참이다. detect_stage는 키의
    존재만 보고 값은 보지 않으므로, 빈 값이나 학번 형태 값("30101")이 여기까지
    온다 — 그 값을 행별 출력에 찍으면 이 검증기 자체가 유출 경로가 된다.
    그래서 본 검사 전에 전 학생의 토큰 값을 선검증하고, 형식 위반 학생은 값
    대신 위치(반 이름 + 반 내 순번)로만 식별한다(row["표시"]). 위반 값은 차단
    메시지에도 되뱉지 않고 rows에도 싣지 않는다.

    수행: 선검증(TOKEN_INVALID — 토큰 값 형식, PRIVACY_FIELD — 실명 키 혼입),
    check_text 전체(바이트·문두·금지어 등), 토큰 잔존(자기 토큰 포함 —
    본문에 남은 토큰은 finalize에서 학번으로 복원되어 그대로 노출된다),
    중복 토큰(DUP_TOKEN — 같은 토큰이 두 학생에게 붙었으면 오귀속 확정.
    형식이 유효한 토큰끼리만 본다 — 빈 값끼리의 "중복"은 TOKEN_INVALID의 몫).
    건너뜀: 이름 혼입·명렬 대조·미제출 감지 — 초안에 이름·학번이 없어 검사
    자체가 성립하지 않는다. finalize 후 실명 단계(§7)에서 수행한다.
    """
    # ── 선검증: 본 검사 전에 전 학생의 토큰 "값"과 실명 키를 훑는다 ──
    pre: dict[tuple[int, int], list[tuple[str, str, str]]] = {}
    invalid: set[tuple[int, int]] = set()
    for ci, cls in enumerate(drafts.get("classes", [])):
        for si, student in enumerate(cls.get("students", [])):
            issues: list[tuple[str, str, str]] = []
            if not TOKEN_FORMAT.fullmatch(str(student.get("토큰", ""))):
                invalid.add((ci, si))
                issues.append(("FAIL", "TOKEN_INVALID",
                               "토큰 형식 위반(빈 값 또는 S-XXXX 아님) — "
                               "가명화 산출물에서 초안을 다시 만드세요"))
            # "학번" 동시 보유는 CLI에서는 STAGE_MIXED가 먼저 잡지만, 이 함수를
            # 직접 부르는 경로를 위해 여기서도 막는다. 어느 쪽이든 값은 안 찍는다.
            if "이름" in student or "학번" in student:
                issues.append(("FAIL", "PRIVACY_FIELD",
                               "토큰 단계 초안에 실명 키(이름/학번)가 들어 있음 — "
                               "해당 키를 제거하세요"))
            if issues:
                pre[(ci, si)] = issues

    # ── 본 검사 ──
    rows = []
    fail = warn = 0
    seen_tokens: set[str] = set()
    for ci, cls in enumerate(drafts.get("classes", [])):
        for si, student in enumerate(cls.get("students", [])):
            token = str(student.get("토큰", ""))
            text = student.get("세특", "")
            exempt = bool(student.get("예외", False))
            nbytes, issues = check_text(text, profile, exempt=exempt)
            issues = pre.get((ci, si), []) + issues
            issues += validate_semantic_review(
                student, require_complete=require_semantic_review
            )
            issues += validate_evaluation_contract(student, profile)
            if (ci, si) not in invalid:
                issues += validate_pair_spans(
                    student,
                    answer=None if sources is None else sources.get(token, ""),
                    memo=None if memos is None else memos.get(token, ""),
                )
                issues += validate_pair_coverage(student)
            # DUP_TOKEN은 형식이 유효한 토큰끼리만 본다 — 오염 값을 집합에 넣는
            # 것 자체가 비교·출력 경로를 만들고, 그 중복은 TOKEN_INVALID가 잡는다.
            if (ci, si) not in invalid:
                if token in seen_tokens:
                    issues.append(("FAIL", "DUP_TOKEN",
                                   "같은 토큰이 초안에 두 번 이상 등장 — 오귀속 의심, 매핑·초안을 확인하세요"))
                seen_tokens.add(token)

            # 토큰 잔존 검사 — 자기 토큰도 잡는다. 세특 본문에는 어떤 식별자도
            # 남으면 안 되고, 남은 토큰은 재결합 때 학번 숫자가 되어 노출된다.
            from pseudonymize import scan_token_residue
            for residue in scan_token_residue(text):
                issues.append(("FAIL", "TOKEN_RESIDUE", f"토큰 '{residue}'이 세특 본문에 남아 있음"))

            # 원문 표현 차용(소화 원칙) — 원문이 주어진 학생만, WARN으로만.
            # FAIL이 아닌 이유: 짧은 답안은 어쩔 수 없이 겹치고, 재서술이
            # 나은지의 최종 판단은 교사 몫이다(평가자 주권).
            if sources and not exempt and (ci, si) not in invalid:
                src = sources.get(token, "")
                if src:
                    cov, run = borrow_stats(text, src)
                    if cov >= BORROW_COV or run >= BORROW_RUN:
                        issues.append(("WARN", "BORROWED",
                                       f"원문 표현 차용 {cov:.0%}·최장 {run}자 — 학생 문구를 "
                                       "교사 언어로 재서술 검토(작은따옴표 인용 제외 기준)"))

            fail += sum(1 for lv, _, _ in issues if lv == "FAIL")
            warn += sum(1 for lv, _, _ in issues if lv == "WARN")
            # 표시: 행별 출력용 식별자. 선검증 위반 학생은 위치로만 부르고,
            # 형식 위반 토큰 값은 rows에도 싣지 않는다(하류 어디서도 못 찍게).
            display = token if (ci, si) not in pre else f"{si + 1}번째 학생"
            rows.append({"반": cls.get("name", ""), "토큰": token if (ci, si) not in invalid else "",
                         "표시": display, "바이트": nbytes, "issues": issues})
    return {"rows": rows, "fail": fail, "warn": warn}


def save_xlsx(drafts: dict, report: dict, out_path) -> None:
    """반별 시트로 저장한다. 초안과 확정본이 같은 양식을 쓴다.

    초안은 호출 전 FAIL 0을 보장할 것. 안내(표지) 시트는 두지 않는다 — 검수 전
    NEIS 입력 금지 안내는 저장 직후 화면 출력과 대화에서 알린다.

    out_path는 경로 문자열 또는 바이너리 쓰기 파일 객체(openpyxl이 둘 다
    지원한다) — main()은 0o600으로 미리 연 파일 객체를 넘겨 권한을 통제한다.

    바이트수 열은 정적 값이 아니라 엑셀 수식으로 넣는다 — 교사가 검수 중
    세특을 고치면 바이트가 실시간으로 재계산되어 분량 조절이 수월하다.
    수식 (LENB-LEN)*2+LEN 은 한글 3바이트 환산으로 UTF-8 기준과 일치한다.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    wb.remove(wb.active)
    for cls in drafts.get("classes", []):
        ws = wb.create_sheet(cls.get("name", "시트"))
        ws.append(["학번", "이름", "세특", "바이트수", "비고"])
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="D9E1F2")
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for row_idx, s in enumerate(cls.get("students", []), start=2):
            ws.append([s.get("학번", ""), s.get("이름", ""), s.get("세특", ""),
                       f"=(LENB(C{row_idx})-LEN(C{row_idx}))*2+LEN(C{row_idx})",
                       s.get("비고", "")])
        for col, width in zip("ABCDE", [8, 8, 90, 8, 30]):
            ws.column_dimensions[col].width = width
        for row in ws.iter_rows(min_row=2):
            row[2].alignment = Alignment(wrap_text=True, vertical="top")
            row[4].alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(out_path)


def xlsx_path(target: str, profile: dict, kind: str) -> str:
    """저장 위치를 정한다. 폴더를 주면 '<활동명> 세특 <초안|확정본>.xlsx'로 이름을 붙인다.

    .xlsx로 끝나는 경로를 주면 그 이름을 그대로 쓴다. 활동명에서 파일 이름에
    쓸 수 없는 문자는 빈칸으로 바꾼다('시/소설' 같은 활동명이 폴더로 읽히지 않게).
    """
    if target.lower().endswith(".xlsx"):
        return target
    activity = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(profile.get("활동명") or ""))
    activity = " ".join(activity.split())[:80].strip(" .")
    return str(Path(target) / f"{activity} 세특 {kind}.xlsx".strip())


def write_xlsx_file(drafts: dict, report: dict, path: str) -> None:
    """엑셀을 소유자 전용 권한으로 원자적으로 저장한다.

    xlsx에는 반 전체의 실명·세특이 들어 있어 명렬·매핑표와 같은 등급의 민감
    산출물이다 — pseudonymize._open_private처럼 생성 순간부터 0o600을 준다
    (Windows는 mode를 무시하고 프로필 폴더의 ACL이 맡는다). 크래시가 남긴
    헐거운 권한의 .tmp 잔재도 fchmod로 좁힌다(Windows엔 fchmod가 없어 건너뛴다).
    """
    import os

    tmp_path = path + ".tmp"
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            save_xlsx(drafts, report, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _texts_by_token(path, keys: tuple[str, ...]) -> dict[str, str]:
    """토큰별 텍스트를 모은다. 같은 토큰이 여러 번 나오면 모두 이어 붙인다."""
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    parts: dict[str, list[str]] = {}
    for item in data.get("items", []):
        texts = [str(item[key]) for key in keys if item.get(key)]
        parts.setdefault(str(item.get("토큰", "")), []).extend(texts)
    return {token: "\n\n".join(texts) for token, texts in parts.items()}


def main(argv=None) -> int:
    import argparse
    import json
    import sys

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="세특 결정론 채점기 + 저장 게이트")
    parser.add_argument("drafts", help="초안 JSON 경로")
    parser.add_argument("--profile", required=True, help="활동프로파일 JSON 경로")
    parser.add_argument("--roster", help="명렬 JSON 경로(선택) — 학번·이름 대조와 미제출자 보고")
    parser.add_argument("--submitted",
                         help="제출 원본(토큰본 또는 제출자 학번 목록) JSON 경로(선택) — "
                              "명렬과 독립된 경로로 제출 여부를 대조한다")
    parser.add_argument("--mapping",
                         help='매핑 JSON 경로(선택, {"map": {"학번": "S-XXXX"}} — pseudonymize.py '
                              "issue의 산출물). 실명 단계 행별 출력의 식별자를 토큰으로 번역해 "
                              "stdout에 학번이 나가지 않게 한다. 없으면 코드별 집계만 출력한다")
    parser.add_argument("--expected-count", type=int, dest="expected_count",
                         help="교사가 선언하는 이번 활동의 대상 인원(명렬·초안에서 세지 말 것). "
                              "--save 시 이 값 또는 활동프로파일의 '인원'이 반드시 있어야 한다")
    parser.add_argument("--sources",
                        help='토큰본 JSON 경로(선택, 토큰 단계 전용) — {"items":[{"토큰","본문"}]}. '
                             "주면 원문 표현 차용(BORROWED) 검사를 수행한다")
    parser.add_argument("--memos",
                        help="관찰메모 JSON 경로(선택, 토큰 단계 전용). 출처가 관찰 메모인 짝의 "
                             "원문 구절이 실제 메모에 있는지 대조한다")
    parser.add_argument(
        "--require-semantic-review", action="store_true",
        help="토큰 단계의 짝 단위 의미검수 후 사용한다. 신규 산출물은 의미검수대상으로 표시된 "
             "학생의 구조화 짝·짝없음 ID마다 정확히 하나의 PASS/REVIEW 결과를 요구한다",
    )
    parser.add_argument("--save", help="검증 통과 시 저장할 폴더. 파일 이름은 '<활동명> 세특 초안.xlsx'가 된다"
                             "(.xlsx 경로를 주면 그 이름을 쓴다)")
    args = parser.parse_args(argv)

    # utf-8-sig: 교사가 초안·프로파일·명렬 JSON을 메모장에서 편집하면 BOM이 붙을 수 있다.
    with open(args.drafts, encoding="utf-8-sig") as f:
        drafts = json.load(f)
    with open(args.profile, encoding="utf-8-sig") as f:
        profile = json.load(f)
    total_students = sum(len(cls.get("students", [])) for cls in drafts.get("classes", []))
    if total_students == 0:
        print("오류: 초안에 학생이 없습니다. 초안 JSON의 classes/students 구조를 확인하세요.")
        return 1

    # 단계 판별 — 혼재면 어떤 검사도 시작하지 않는다(잘못된 단계의 검사가
    # 부분 통과를 남기면 그 stdout이 곧 오판의 근거가 된다).
    stage = detect_stage(drafts)
    if stage == "mixed":
        print("FAIL [STAGE_MIXED] 토큰 학생과 실명 학생이 섞여 있습니다"
              "(또는 두 키를 다 가진/둘 다 없는 학생이 있습니다). "
              "§6 토큰 단계면 전원 '토큰' 키, §7 실명 단계면 전원 '학번' 키여야 합니다. "
              "다른 검사는 진행하지 않았습니다.")
        return 1

    if stage == "token" and (args.roster or args.submitted or args.save):
        # 토큰 초안에는 학번이 없어 명렬 대조가 성립하지 않고(전원 ROSTER FAIL이
        # 되는 사고), 저장은 실명 재결합 전이라 애초에 산출물이 될 수 없다.
        print("실행 거부: 명렬 대조와 저장은 실명 재결합(finalize) 후의 실명 단계 전용입니다. "
              "토큰 단계에서는 --roster/--submitted/--save 없이 다시 실행하세요.")
        return 1

    if args.save and not args.roster:
        print("저장 거부: --roster 명렬.json 이 필요합니다. 명렬 없이는 학번 잔존·오귀속·미제출자 검사를 할 수 없어 저장하지 않습니다.")
        return 1

    evaluated = str(profile.get("평가자료") or "").strip() not in NO_EVALUATION
    if "평가구조" not in profile and not evaluated:
        print("차단: 교사의 평가 자료(채점표, 루브릭 점수, 관찰 기록 등)가 확인되지 않았습니다.")
        print("이 도구는 평가를 대신하지 않습니다. 채점을 먼저 완료하고 활동프로파일의 평가자료 항목에 출처를 기록하세요.")
        return 1

    if stage == "token":
        sources = None
        if args.sources:
            sources = _texts_by_token(args.sources, ("제목", "본문"))
        else:
            print("원문 차용·짝 원문 대조 생략(--sources 토큰본.json 미지정)")
        memos = _texts_by_token(args.memos, ("메모",)) if args.memos else None
        report = verify_token_drafts(
            drafts, profile, sources=sources,
            require_semantic_review=args.require_semantic_review,
            memos=memos,
        )
        for row in report["rows"]:
            # 표시는 유효 토큰이거나 "N번째 학생"(선검증 위반)뿐이다 — 형식
            # 위반 토큰 값은 rows에 없으므로 이 줄로는 절대 나갈 수 없다.
            for level, code, msg in row["issues"]:
                print(f"{level} {row['반']} {row['표시']} [{code}] {msg}")
        print("이름 혼입·명렬 대조·미제출 감지는 실명 단계에서 수행됩니다")
        print(f"결과: FAIL {report['fail']}건, WARN {report['warn']}건")
        if report["fail"] > 0:
            print("FAIL을 모두 해소한 뒤 다시 실행하세요.")
            return 1
        return 0

    roster = None
    if args.roster:
        with open(args.roster, encoding="utf-8-sig") as f:
            roster = json.load(f)
    submitted = None
    if args.submitted:
        submitted = load_submitted_ids(args.submitted)
    token_map = None
    mapping_invalid = mapping_dup = 0
    if args.mapping:
        with open(args.mapping, encoding="utf-8-sig") as f:
            raw_map = json.load(f).get("map") or {}
        # 매핑의 "값"도 신뢰하지 않는다 — 손상된 매핑의 값이 학번이면 아래
        # 행별 출력이 그대로 유출 경로가 된다. 형식 위반 값은 token_map에
        # 싣지 않고(되뱉지도 않고) 개수만 세어 FAIL로 집계한다. 같은 토큰
        # 값이 두 학번에 걸린 중복도 재결합 오귀속 확정이므로 같이 센다.
        token_map = {}
        token_seen: dict[str, int] = {}
        for sid, tok in raw_map.items():
            tok = str(tok)
            if not TOKEN_FORMAT.fullmatch(tok):
                mapping_invalid += 1
                continue
            token_seen[tok] = token_seen.get(tok, 0) + 1
            token_map[str(sid)] = tok
        mapping_dup = sum(n - 1 for n in token_seen.values() if n > 1)

    if roster is not None:
        # 이 문구는 ROSTER 대조가 오귀속을 증명하지 못한다는 사실을 매 실행마다
        # 드러낸다(적대적 감사 대응) — 초안의 이름이 바로 이 명렬에서 왔으므로,
        # 명렬과 이름이 일치한다는 결과는 "형식이 맞다"는 것 이상을 의미하지 않는다.
        print("명렬 대조: 형식 일치만 확인했습니다(이름 출처가 명렬이므로 오귀속은 증명되지 않습니다).")

    if args.sources:
        # 실명 단계 초안은 학번 키라 토큰본과 바로 짝지을 수 없다. 차용 검사는
        # §6 토큰 단계의 몫이고, 여기서 조용히 못 본 척하면 사용자는 검사가
        # 됐다고 믿는다 — 안 했다고 말한다.
        print("원문 차용 검사는 토큰 단계 전용입니다 — --sources를 무시합니다(§6에서 수행하세요)")
    # 저장할 때는 의미검수 결과의 완결성도 함께 본다. 토큰 단계의
    # --require-semantic-review를 빠뜨려도 검수 없는 초안이 저장되지 않는다.
    report = verify_drafts(
        drafts, profile, roster=roster, submitted=submitted,
        require_semantic_review=args.require_semantic_review or bool(args.save),
        require_pairs=bool(args.save),
    )

    # 매핑 값 검증 결과는 행별 출력보다 먼저 알린다 — 번역된 행을 읽기 전에
    # 번역 자체를 못 믿는다는 사실이 stdout에 있어야 한다. FAIL 총계에 넣어
    # 저장 게이트에도 걸리게 한다(위반 값 자체는 어디에도 찍지 않는다).
    if mapping_invalid:
        print(f"FAIL [MAPPING_INVALID] 매핑에 형식 위반 토큰 {mapping_invalid}건 — "
              "매핑 파일 손상 의심, issue로 다시 발급하세요")
        report["fail"] += mapping_invalid
    if mapping_dup:
        print(f"FAIL [MAPPING_DUP] 같은 토큰 값이 여러 학번에 걸림 {mapping_dup}건 — "
              "매핑 파일 손상 의심, issue로 다시 발급하세요")
        report["fail"] += mapping_dup

    # 실명 단계 stdout 비식별화 — 이 스크립트의 stdout은 에이전트(LLM)가 읽는
    # 유일한 창구라, 학번이 어떤 형태로도 나가면 개인정보 계약 위반이다.
    # 매핑이 있으면 행별 식별자를 학번→토큰으로 번역해 찍고, 없으면(파기 후
    # 재검증 등) 거부하는 대신 코드별 집계만 찍는다. 반 이름은 허용.
    if token_map is not None:
        unmapped_rows = 0
        for row in report["rows"]:
            token = token_map.get(str(row["학번"]))
            # 최종 방어선: token_map 구성이 바뀌어도 형식 위반 값은 못 나간다.
            if token is None or not TOKEN_FORMAT.fullmatch(token):
                unmapped_rows += 1
                continue
            for level, code, msg in row["issues"]:
                print(f"{level} {row['반']} {token} [{code}] {msg}")
        if unmapped_rows:
            # 행을 숨긴 채 통과시키면 감춰진 FAIL이 조용히 저장까지 가므로,
            # 번역 불가 자체를 FAIL로 계산해 저장 게이트에 걸리게 한다.
            print(f"매핑에 없는 학번 {unmapped_rows}건 — 매핑·명렬을 확인하세요")
            report["fail"] += unmapped_rows
    else:
        counts: dict[tuple[str, str], int] = {}
        for row in report["rows"]:
            for level, code, _ in row["issues"]:
                counts[(level, code)] = counts.get((level, code), 0) + 1
        if counts:
            order = sorted(counts, key=lambda k: (k[0] != "FAIL", k[1]))
            print(", ".join(f"{level} {code} {counts[(level, code)]}건" for level, code in order))
            print("학생별 상세를 보려면 --mapping 매핑.json을 지정하세요")
    for level, code, msg in report.get("경고", []):
        print(f"{level} [{code}] {msg}")
    unmapped_missing = 0
    for s in report.get("미제출", []):
        token = (token_map or {}).get(str(s["학번"]))
        # 행별 출력과 같은 최종 방어선 — 형식이 유효한 토큰만 찍는다.
        if token and TOKEN_FORMAT.fullmatch(token):
            print(f"미제출 {token} — 원본 없음, 별도 확인 필요")
        else:
            # 미제출자는 토큰이 발급되지 않는 것이 정상이라(issue는 제출자 전용)
            # 매핑 유무와 무관하게 건수로만 알린다 — 명단은 로컬에서 대조한다.
            unmapped_missing += 1
    if unmapped_missing:
        print(f"미제출 {unmapped_missing}명 — 원본 없음, 별도 확인 필요(명단은 명렬과 초안을 로컬에서 대조하세요)")
    print(f"결과: FAIL {report['fail']}건, WARN {report['warn']}건, 미제출 {len(report.get('미제출', []))}명")

    if report["fail"] > 0:
        print("저장 차단: FAIL을 모두 해소한 뒤 다시 실행하세요.")
        return 1
    if args.save:
        # ① 교사 선언 인원수 대조 — 명렬·초안 어느 쪽에서도 파생되지 않은 유일한
        # 외부 정보다. 명렬이 통째로 잘못돼도(행 밀림 등) 이 값은 영향받지 않으므로
        # 저장될 행 수와 어긋나면 오귀속·누락을 구조적으로 의심할 수 있다.
        declared_count = None
        count_source = None
        if args.expected_count is not None:
            declared_count = args.expected_count
            count_source = "cli"
        else:
            raw = profile.get("인원")
            if raw not in (None, ""):
                try:
                    declared_count = int(raw)
                    count_source = "profile"
                except (TypeError, ValueError):
                    declared_count = None

        if declared_count is None:
            print("저장하려면 이 활동의 대상 인원을 알려주세요: --expected-count 48")
            print("명렬이나 초안에서 세지 말고, 교사가 아는 실제 인원을 넣어 주세요.")
            print("(예: 학급 정원에서 전출·자퇴를 뺀 수)")
            return 1

        if count_source == "profile":
            print(f"프로파일에 기록된 인원 {declared_count}명을 재사용합니다. "
                  "다른 값이면 --expected-count로 다시 지정하세요.")
        else:
            print(f"선언된 대상 인원: {declared_count}명")

        # 내지 않은 학생의 세특을 쓰지 않기로 했으면 그만큼 비는 것이 정상이다.
        # 제출자 목록과 명렬을 모두 받았을 때만 미제출을 가려낼 수 있다.
        not_submitted = sum(1 for s in report["미제출"] if str(s["학번"]) not in submitted) \
            if submitted is not None else 0
        if declared_count == total_students + not_submitted and not_submitted:
            print(f"세특을 쓰지 않은 미제출 {not_submitted}명을 더해 인원이 맞습니다.")
        elif declared_count != total_students:
            diff = declared_count - total_students
            if diff > 0:
                detail = f"{diff}명이 비었습니다."
            else:
                detail = f"{-diff}명이 초과했습니다."
            print(f"인원 불일치: 선언 {declared_count}명, 저장 대상 {total_students}명. "
                  f"{detail} 명렬 인식 단계를 다시 확인해 주세요.")
            return 1

        if count_source == "cli":
            # 다음 회차에 --expected-count 없이도 재사용할 수 있도록 프로파일에 기록한다.
            try:
                updated_profile = dict(profile)
                updated_profile["인원"] = declared_count
                with open(args.profile, "w", encoding="utf-8") as f:
                    json.dump(updated_profile, f, ensure_ascii=False, indent=2)
            except OSError:
                pass

        save_path = xlsx_path(args.save, profile, "초안")
        write_xlsx_file(drafts, report, save_path)
        print(f"저장 완료: {save_path}")
        print("AI 초안입니다. 교사가 검수·승인하기 전에는 NEIS에 입력하지 마세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
