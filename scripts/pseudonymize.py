#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""가명처리 파이프라인 — 명렬 인식, 토큰 발급·치환, 재결합, 유출 검사.

식별정보(실명·학번)는 이 로컬 모듈과 매핑표에만 존재한다. LLM에는 토큰만 노출된다.
매칭 키는 이름이 아니라 학번이다(동명이인 원천 차단).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
from pathlib import Path

# 4자리(중학교 일반)~6자리(일부 학교) 학번을 모두 받는다. 5자리 하드코딩은
# 다른 학번 체계 학교에서 점수·메모 수집을 통째로 실패시켰다(엣지 실측).
STUDENT_ID = re.compile(r"\b\d{4,6}\b")
# 이메일 — 로마자 실명이 담긴 채 명렬 치환을 통과하는 유일한 실측 경로.
EMAIL_PATTERN = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
# 패턴 경로(헤더 없음) 전용 — 추측이므로 오탐 방지가 우선이라 형식을 엄격히 본다.
# {2,4} -> {2,8}: 다문화 성명(예: 응우옌티탄흐엉, 7자)을 놓치지 않기 위해 넓혔다.
# 패턴 경로는 이미 확인필요=True가 붙으므로 사용자 확인으로 오탐을 보완한다.
KOREAN_NAME = re.compile(r"^[가-힣]{2,8}$")
MAX_HEADER_NAME_LEN = 20  # 헤더 경로(이름 열이 명시된 경우)의 과도한 길이 방지용 상한선


def _char_spaced_pattern(s: str) -> str:
    """문자(숫자) 사이에 임의의 공백을 허용하는 정규식 패턴 문자열을 만든다.

    예: '김하윤' -> '김\\s*하\\s*윤'. 학생이 '김 하윤'처럼 띄어 쓰거나 학번을
    '301 01'처럼 띄어 쓰는 표기 변형을 놓치지 않기 위한 공용 유틸이다(골든리포트
    §6 FIX A). 치환(pseudonymize_text)과 탐지(scan_leak)가 같은 패턴을 써야
    "치환은 하는데 검사는 못 잡는" 게이트 누수가 생기지 않는다.
    """
    return r"\s*".join(re.escape(ch) for ch in s)


def _id_pattern(sid: str) -> re.Pattern:
    """학번을 공백 내성 정규식으로 컴파일한다.

    숫자 경계((?<!\\d)/(?!\\d))는 공백 허용과 무관하게 그대로 유지한다 —
    '101010' 같은 무관한 숫자열 안의 부분 문자열을 오탐하지 않기 위해서다.
    """
    return re.compile(rf"(?<!\d){_char_spaced_pattern(sid)}(?!\d)")


# 성 제외 이름 뒤에 붙는 호칭·조사. 흔한 낱말이 아닌 이름은 앞뒤 경계 없이도 찾는다.
GIVEN_NAME_HONORIFIC_SUFFIXES = sorted(
    ["이는", "이가", "이를", "이랑", "이한테", "이와", "이도", "이의", "이네",
     "아", "야", "쌤", "샘", "선배", "누나", "형", "언니", "오빠"],
    key=len, reverse=True,
)


# 이름이면서 흔한 낱말이기도 한 말. 성을 빼고 부르면 "하늘을 우러러"의 하늘과
# 구별할 수 없으므로, 사람에게만 붙는 조사가 뒤따를 때만 가리고 나머지는
# 건수를 알려 교사가 정하게 한다(prepare_activity.py check-names).
WORD_NAMES = frozenset("""
가람 가연 가온 가을 가을이 겨울 경기 경주 경호 고운 고은 광주 기대 기상 기원 기준 기쁨 나라 나래 나무
나은 노을 다래 다솜 다운 다정 단비 대상 대한 도시 도움 동기 동의 동주 두리 마루 마음 무궁 문화 미래 미리
미소 미정 미지 민족 민주 민중 믿음 바다 바람 별 병원 보고 보라 보람 봄 봄이 빛나 사랑 상상 상호 상화 새롬
새벽 샛별 서로 서사 서술 서정 선정 선하 성격 성공 성과 성실 성원 성장 성현 세계 세대 세상 소리 소망 소설
소식 소원 소월 소유 소정 송이 수상 수영 수용 수정 수지 수호 순수 슬기 승리 시간 시대 시민 시온 시인 시작
시정 신뢰 아라 아람 아름 아리 여름 여운 연구 연수 연주 영광 영랑 영상 영웅 영원 영화 예술 예지 온유 우리
우수 우정 우주 원인 유리 유연 유정 유지 육사 윤리 윤슬 은하 은혜 의지 이미 이상 이수 이슬 이용 이유 이제
이하 이해 이후 인성 인자 인정 일상 자신 자연 자유 장미 장수 재능 재미 재원 재현 전진 정도 정리 정보 정상
정성 정수 정원 정의 정화 제안 조국 조화 종교 주민 주연 주의 주인 주장 주제 준비 준수 지구 지금 지도 지성
지수 지연 지용 지우 지원 지은 지음 지향 지형 지혜 진리 진솔 진실 진주 찬미 찬성 철학 초롱 초원 충성 태도
태양 통일 평안 평화 하나 하늘 하루 한결 한글 한나 한별 한빛 한솔 해도 해리 해서 행복 현명 현실 현재 현지
호연 화목 화해 효과 희망 희생
""".split())
# 띄어 쓰면 "한 나라", "이 시대"처럼 꾸미는 말로 읽히는 성.
DETERMINER_SURNAMES = frozenset("한이전")

_PARTICLES = "|".join(sorted(
    ["은", "는", "이", "가", "을", "를", "과", "와", "의", "도", "만", "에게", "에게서",
     "한테", "한테서", "께", "께서", "하고", "랑", "처럼", "보다", "부터", "까지", "마저",
     "조차", "님", "군", "양", "나", "라고", "라는", "라", "며", "네"],
    key=len, reverse=True))
# 흔한 낱말에는 붙지 않는 꼬리. "하늘이는", "하늘에게", "하늘이한테"처럼 사람일 때만 쓴다.
_PERSON_TAIL = (r"(?:이는|이가|이를|이도|이와|이의|이만|이?(?:에게|한테|께)(?:서|는|도|만)?)(?![가-힣])"
                r"|쌤|샘|선배|누나|언니|오빠|형(?![가-힣])")
_ANY_TAIL = rf"이?(?:{_PARTICLES}){{0,2}}(?![가-힣])"
_WORD_TAIL = _ANY_TAIL.replace("하고|", "")  # '이수하고'처럼 낱말에 붙은 '하고'는 조사가 아니다
_SUFFIX_TAIL = "|".join(re.escape(x) for x in GIVEN_NAME_HONORIFIC_SUFFIXES)


def _full_name_patterns(name: str) -> list[re.Pattern]:
    """전체 이름을 찾는 식. 그룹 1은 치환 뒤에도 남길 꼬리다.

    붙여 쓴 이름은 어디에 있든 찾는다. 다만 두 글자 이름이 흔한 낱말이면
    ('이슬'→'이슬비') 낱말 하나로 떨어져 있을 때만 찾는다. 띄어 쓴 이름은
    앞말과 이어진 글자를 이름으로 읽지 않게 앞 경계를 본다('조사한 결과'의
    '한 결'). 치환(pseudonymize_text)과 검사(scan_leak)가 함께 쓴다.
    """
    solid, spaced = re.escape(name), _char_spaced_pattern(name)
    if len(name) == 2:
        first = standalone_name_pattern(name) if name in WORD_NAMES else re.compile(rf"{solid}()")
        return [first, re.compile(rf"(?<![가-힣]){spaced}({_ANY_TAIL})")]
    patterns = [re.compile(rf"{solid}()")]
    if not (name[0] in DETERMINER_SURNAMES and name[1:] in WORD_NAMES):
        patterns.append(re.compile(rf"(?<![가-힣]){spaced}()"))
    return patterns


def standalone_name_pattern(name: str) -> re.Pattern:
    """낱말로 떨어져 있는 이름을 찾는 식(조사는 붙어도 된다)."""
    tail = _WORD_TAIL if name in WORD_NAMES else _ANY_TAIL
    return re.compile(rf"(?<![가-힣]){re.escape(name)}({tail})")


def _given_name_patterns(given: str) -> list[re.Pattern]:
    """성을 뺀 이름을 찾는 식. 그룹 1은 치환 뒤에도 남길 꼬리다."""
    solid = re.escape(given)
    if given in WORD_NAMES:
        return [re.compile(rf"(?<![가-힣]){solid}({_PERSON_TAIL})")]
    return [re.compile(rf"{_char_spaced_pattern(given)}({_SUFFIX_TAIL})"),
            re.compile(rf"(?<![가-힣]){solid}({_ANY_TAIL})")]


def _sub_patterns(text: str, patterns, replacement: str):
    """꼬리(그룹 1)를 남기고 치환한다. 반환은 (결과, 치환 건수)."""
    total = 0
    for pattern in patterns:
        text, count = pattern.subn(lambda m: replacement + m.group(1), text)
        total += count
    return text, total


def _found(text: str, patterns) -> bool:
    return any(p.search(text) for p in patterns)


def ambiguous_given_names(roster: dict) -> list[str]:
    """자동으로 가리지 못하는 이름(성을 빼면 흔한 낱말인 이름)을 명렬 순서로 돌려준다."""
    out: list[str] = []
    for student in roster.get("students", []):
        given = str(student.get("이름", ""))[1:]
        if len(given) >= 2 and given in WORD_NAMES and given not in out:
            out.append(given)
    return out


def ambiguous_pattern(given: str) -> re.Pattern:
    """이름인지 낱말인지 알 수 없는 자리를 찾는 식(꼬리는 그룹 1)."""
    return re.compile(rf"(?<![가-힣]){re.escape(given)}((?:아|야|이랑|{_WORD_TAIL})(?![가-힣]))")


def _cell_text(c) -> str:
    """셀 값을 문자열로 만든다. 정수인 실수는 소수점을 떼어 학번을 살린다.

    엑셀이 학번을 숫자 서식으로 저장하면(설문 응답 시트 등) 셀이 30101.0으로
    들어와 str()이 "30101.0"이 되고 isdigit()이 False가 되어 행 전체가 버려졌다.
    실측에서 건너뛴 947행 중 441행(46.6%)이 이 한 가지 원인이었다.
    3.5 같은 진짜 소수는 그대로 둔다 — 점수 열이 훼손되면 안 된다.
    """
    if c is None:
        return ""
    if isinstance(c, float) and c.is_integer():
        return str(int(c))
    return str(c).strip()


def _sheets_from_xlsx(path):
    """워크북의 시트를 (시트명, 행 목록) 쌍의 목록으로 반환한다. 시트를 이어붙이지 않는다.

    이전 구현(_rows_from_xlsx)은 전 시트를 한 리스트로 이어붙였다 — 그래서 반별로
    나뉜 채점표가 한 반으로 합쳐지고, 시트1의 헤더 열 인덱스로 시트2의 데이터를
    읽어(열 인덱스는 시트마다 다르다) 엉뚱한 값을 가져오는 사고가 났다(실측 341개
    중 19~29개 파일, 최악 사례는 라벨-데이터 불일치 87/117쌍=74.4%). 호출부가
    시트별로 처리한 뒤 합칠지·멈출지 스스로 판단해야 하므로 시트 경계를 보존해
    반환한다.
    """
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    sheets = []
    for ws in wb.worksheets:
        rows = [[_cell_text(c) for c in row] for row in ws.iter_rows(values_only=True)]
        sheets.append((ws.title, rows))
    wb.close()
    return sheets


def _rows_from_text(path):
    # utf-8-sig: 메모장·PowerShell 5.1 -Encoding utf8 기본값은 UTF-8 BOM을 붙인다.
    # BOM이 있으면 제거하고, 없으면 그대로 읽으므로 항상 안전하다.
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    lines = [l for l in text.splitlines() if l.strip()]
    # 탭이 있으면 엑셀 복사, 콤마가 있으면 CSV(구글폼 응답 내보내기 등)다.
    # 공백 split만 하면 콤마 CSV는 한 줄이 한 칸이 되어 명렬이 0명이 된다.
    if any("\t" in l for l in lines):
        return [l.split("\t") for l in lines]
    if any("," in l for l in lines):
        import csv as _csv
        return [row for row in _csv.reader(lines) if any(c.strip() for c in row)]
    return [line.split() for line in lines]


def _find_header_indices(rows):
    """헤더 행을 찾아 (id_idx, name_idx, surname_idx, 헤더행번호)를 반환.
    없으면 (None, None, None, -1).

    surname_idx는 "성" 또는 "성씨" 열이 이름 열과 함께 있을 때만 채워진다.
    성·이름이 분리된 명렬(흔한 형식)에서 이름 열만 보면 1자 이름으로 오인되어
    본문 치환에서 제외되고, 그 이름이 그대로 LLM에 노출되는 문제가 있었다 —
    성 열을 찾아 결합하면 이 문제가 근본적으로 사라진다.
    """
    for i, row in enumerate(rows):
        id_idx = next((j for j, c in enumerate(row) if c in ("학번", "번호")), None)
        name_idx = next((j for j, c in enumerate(row) if c == "이름"), None)
        surname_idx = next((j for j, c in enumerate(row) if c in ("성", "성씨")), None)
        if id_idx is not None and name_idx is not None:
            return (id_idx, name_idx, surname_idx, i)
    return (None, None, None, -1)


STATUS_WORDS = {
    "자퇴", "전출", "전입", "미등록", "휴학", "제적", "유예", "면제", "결시", "미응시",
}


def _is_status_word(name: str) -> bool:
    """이름 칸 값이 학생 상태 표기어인지 확인한다(공백 제거 후 완전 일치).

    실제 채점표에서 학번은 살아 있는데 이름 칸에 '자퇴' 같은 상태 문구가 적힌
    행이 있었다 — 이런 행은 학생이 아니므로 명렬에 포함하면 안 된다.
    """
    return re.sub(r"\s+", "", name or "") in STATUS_WORDS


def _pairs_from_rows_with_indices(rows, id_idx, name_idx, header_row_idx, surname_idx=None):
    """헤더 행의 열 인덱스를 사용해 (학번, 이름) 쌍을 추출.

    헤더가 "이름"이라고 명시적으로 지목한 열이므로 이름 형식(한글 2~4자 등)을
    검사하지 않는다 — 형식 검사는 헤더 없이 추측하는 패턴 경로에만 필요하다.
    이 검사 때문에 다문화 성명(응우옌티탄흐엉), 공백 포함 이름(박 서준), 영문
    이름(Nguyen), 1자 이름(봄) 등 실재하는 학생이 명렬에서 조용히 누락되는
    버그가 있었다. 이름은 비어 있지 않고 과도하게 길지 않으면 그대로 채택한다.
    학번은 헤더가 지목한 열이므로 숫자인지만 느슨히 확인한다.

    surname_idx가 주어지면(성 열이 이름 열과 함께 있으면) 그 행의 성 셀이
    비어 있지 않은 한 성 + 이름을 합쳐 전체 이름으로 사용한다. 한글 성명은
    성 1자 이상 + 이름 1자 이상이 결합되어야 완전하므로, 분리된 명렬에서
    이름 열만 보면 1자 이름으로 오인되어 본문에서 안전하게 가릴 수 없는
    상태가 된다 — 결합이 그 문제를 원천적으로 없앤다.

    학번·이름 중 하나만 비어 있는 데이터 행은 건너뛰고 건너뛴 행 수를 함께
    반환한다(둘 다 비어 있는 완전한 공백 행은 집계하지 않는다). 이름 칸이
    상태 표기어(자퇴 등)인 행도 학생이 아니므로 건너뜀에 포함한다 — 반환값에
    상태 표기로 건너뛴 건수를 별도로 함께 돌려준다(안내 문구 분기용).

    학번이 앞 행과 겹치는 행은 채택하지 않고 중복 건수로 따로 센다. '번호'
    열(출석번호)을 학번으로 쓰는 표는 반이 바뀔 때마다 번호가 되풀이되므로
    이 경로로 대량의 행이 사라진다 — 실측에서 738행짜리 표가 32명으로,
    805행이 38명으로 보고됐다. 세지 않으면 교사가 알아챌 방법이 없다.

    반환: (쌍 목록, 건너뜀, 상태표기건너뜀, 중복)
    """
    pairs, seen = [], set()
    skipped = 0
    status_skipped = 0
    duplicate = 0
    for i, row in enumerate(rows):
        if i == header_row_idx:  # 헤더 행 자체는 데이터에서 제외
            continue
        # 인덱스 범위 확인
        if id_idx >= len(row) or name_idx >= len(row):
            continue
        sid = row[id_idx]
        name = row[name_idx]
        if surname_idx is not None and surname_idx < len(row):
            surname = row[surname_idx]
            if surname:
                name = surname + name
        if not sid and not name:
            continue  # 완전히 빈 행은 건너뜀 집계 대상이 아니다
        sid_ok = bool(sid) and sid.isdigit()
        name_ok = bool(name) and len(name) <= MAX_HEADER_NAME_LEN
        if not (sid_ok and name_ok):
            skipped += 1
            continue
        if _is_status_word(name):
            skipped += 1
            status_skipped += 1
            continue
        if sid in seen:
            duplicate += 1  # 조용히 버리면 738행이 32명이 된다 — 반드시 센다
            continue
        seen.add(sid)
        pairs.append({"학번": sid, "이름": name})
    return pairs, skipped, status_skipped, duplicate


def _pairs_from_rows_pattern(rows):
    """행 목록에서 (학번, 이름) 쌍을 뽑는다(패턴 기반, 낮은 신뢰도). 긴 본문 셀은 이름 후보에서 제외."""
    pairs, seen = [], set()
    for row in rows:
        sid = next((c for c in row if STUDENT_ID.fullmatch(c or "")), None)
        if not sid or sid in seen:
            continue
        name = next((c for c in row if c and KOREAN_NAME.fullmatch(c)), None)
        if name:
            seen.add(sid)
            pairs.append({"학번": sid, "이름": name})
    return pairs


def _looks_like_legacy_xls(path) -> bool:
    """구형 .xls(OLE2 복합 문서)인지 매직바이트로 판정한다.

    openpyxl은 .xls를 읽지 못하는데, 확장자만 보고 텍스트 경로로 보내면
    바이너리가 깨진 문자열로 읽혀 예외도 없이 0명이 된다. 실측 코퍼스의
    17.3%(59파일)가 여기 해당했고 전부 "0명"이라는 같은 얼굴로 나왔다.
    """
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    except OSError:
        return False


def _confirm_reasons(students, skipped, duplicate, id_label) -> list[str]:
    """헤더 경로 결과에 확인이 필요한 사유를 모은다(없으면 빈 목록).

    종전에는 헤더가 있으면 확인필요를 False로 박아 두었는데, 실측에서 나온
    조용한 오답 52건이 전부 이 경로에서 나왔다 — 정의상 한 건도 잡을 수
    없는 플래그였다. 사유를 계산해 붙이고, 깨끗한 표에는 붙이지 않는다.

    건너뜀은 사유에 넣지 않는다. 빈 행은 정상 명렬에도 흔해서 사유로 삼으면
    거의 모든 표에 딱지가 붙고, 늘 켜진 경고는 꺼진 경고만큼 쓸모없어진다.
    건너뜀은 별도 경고로 이미 건수와 함께 안내된다.
    """
    reasons = []
    if duplicate > 0:
        reasons.append(
            f"학번 중복으로 {duplicate}개 행을 채택하지 않았습니다. "
            "출석번호를 학번으로 쓰는 표라면 여러 반이 한 반으로 합쳐졌을 수 있습니다."
        )
    if students and re.sub(r"\s+", "", id_label or "") == "번호":
        reasons.append(
            "'번호' 열을 학번으로 사용했습니다. 출석번호라면 학번이 아니므로 "
            "학번 열이 따로 있는지 확인해 주세요."
        )
    return reasons


def _detect_from_rows(rows) -> dict:
    """단일 행 집합(시트 하나 또는 텍스트 파일 전체)에서 명렬을 추출한다.

    detect_roster의 옛 단일-표 로직을 시트별로 재사용할 수 있게 뽑아낸 것이다.
    반환 키: students, header_found(헤더 경로 사용 여부), 건너뜀, 상태표기건너뜀,
    중복, 성이름결합, id_label.
    """
    id_idx, name_idx, surname_idx, header_row_idx = _find_header_indices(rows)
    if id_idx is not None and name_idx is not None:
        students, skipped, status_skipped, duplicate = _pairs_from_rows_with_indices(
            rows, id_idx, name_idx, header_row_idx, surname_idx
        )
        id_label = ""
        if 0 <= header_row_idx < len(rows) and id_idx < len(rows[header_row_idx]):
            id_label = rows[header_row_idx][id_idx]
        return {
            "students": students, "header_found": True,
            "건너뜀": skipped, "상태표기건너뜀": status_skipped, "중복": duplicate,
            "성이름결합": surname_idx is not None, "id_label": id_label,
        }
    students = _pairs_from_rows_pattern(rows)
    return {
        "students": students, "header_found": False,
        "건너뜀": 0, "상태표기건너뜀": 0, "중복": 0,
        "성이름결합": False, "id_label": "",
    }


_SHEET_REPEAT_OVERLAP_RATIO = 0.8  # 교집합/작은쪽 크기 >= 이 값이면 "같은 명렬 반복"


def _merge_sheet_rosters(named_results: list) -> dict:
    """시트별 명렬 추출 결과를 학번 집합 비교로 병합할지·하나만 쓸지 판단한다.

    named_results: [(시트명, _detect_from_rows 반환값), ...] — 학생이 1명 이상
    잡힌(=데이터) 시트만 담겨 있어야 한다.

    실측(다중 데이터시트 17개)에서 9개는 시트 간 학번 교집합이 0이었다(선택과목을
    반별로 나눈 표) — 이 경우 시트 하나만 고르면 14~137명을 잃으므로 합집합이
    정답이다. 반대로 교집합이 큰 경우는 같은 명렬이 반복 등재된 것이므로 가장 큰
    시트만 쓴다. 그 사이는 확인을 요구하며 합집합을 쓴다.

    반환 키: students, extra_reasons(list[str]), sheet_names(합쳤으면 시트명 목록,
    아니면 None), 건너뜀, 상태표기건너뜀, 중복, header_found, 성이름결합, id_label.
    """
    if len(named_results) == 1:
        name, r = named_results[0]
        return {
            "students": r["students"], "extra_reasons": [], "sheet_names": None,
            "건너뜀": r["건너뜀"], "상태표기건너뜀": r["상태표기건너뜀"], "중복": r["중복"],
            "header_found": r["header_found"], "성이름결합": r["성이름결합"],
            "id_label": r["id_label"],
        }

    def ids_of(r):
        return {str(s.get("학번", "")) for s in r["students"]}

    ordered = sorted(named_results, key=lambda nr: len(nr[1]["students"]), reverse=True)
    primary_name, primary = ordered[0]
    primary_ids = ids_of(primary)

    all_disjoint = True
    all_repeat = True
    total_overlap = 0
    for _, r in ordered[1:]:
        ids = ids_of(r)
        inter = primary_ids & ids
        total_overlap += len(inter)
        if inter:
            all_disjoint = False
        smaller = min(len(primary_ids), len(ids)) or 1
        if len(inter) / smaller < _SHEET_REPEAT_OVERLAP_RATIO:
            all_repeat = False

    def _union(order):
        merged, seen = [], set()
        skipped = status_skipped = duplicate = 0
        for _, r in order:
            skipped += r["건너뜀"]
            status_skipped += r["상태표기건너뜀"]
            duplicate += r["중복"]
            for s in r["students"]:
                sid = str(s.get("학번", ""))
                if sid in seen:
                    continue
                seen.add(sid)
                merged.append(s)
        return merged, skipped, status_skipped, duplicate

    sheet_names = [name for name, _ in named_results]
    성이름결합 = any(r["성이름결합"] for _, r in named_results)

    if all_disjoint:
        merged, skipped, status_skipped, duplicate = _union([(primary_name, primary)] + ordered[1:])
        return {
            "students": merged, "extra_reasons": [], "sheet_names": sheet_names,
            "건너뜀": skipped, "상태표기건너뜀": status_skipped, "중복": duplicate,
            "header_found": primary["header_found"], "성이름결합": 성이름결합,
            "id_label": primary["id_label"],
        }

    if all_repeat:
        reason = [
            f"{len(named_results)}개 시트에 같은 명렬이 반복돼 가장 큰 시트만 사용했습니다."
        ]
        return {
            "students": primary["students"], "extra_reasons": reason, "sheet_names": None,
            "건너뜀": primary["건너뜀"], "상태표기건너뜀": primary["상태표기건너뜀"],
            "중복": primary["중복"], "header_found": primary["header_found"],
            "성이름결합": primary["성이름결합"], "id_label": primary["id_label"],
        }

    # 부분 겹침 — 합집합을 쓰되 확인을 요구한다.
    merged, skipped, status_skipped, duplicate = _union([(primary_name, primary)] + ordered[1:])
    reason = [f"시트 간 학번이 {total_overlap}건 겹쳐 합집합으로 처리했습니다. 확인해 주세요."]
    return {
        "students": merged, "extra_reasons": reason, "sheet_names": sheet_names,
        "건너뜀": skipped, "상태표기건너뜀": status_skipped, "중복": duplicate,
        "header_found": primary["header_found"], "성이름결합": 성이름결합,
        "id_label": primary["id_label"],
    }


def detect_roster(path) -> dict:
    """명단 파일에서 학번·이름 쌍을 감지한다. LLM을 거치지 않는 로컬 판정.

    엑셀은 시트를 이어붙이지 않고 시트별로 추출한 뒤 학번 집합을 비교해 합칠지
    (교집합 0), 하나만 쓸지(교집합 커서 반복 등재로 판단), 확인을 요구하며 합칠지
    (부분 겹침)를 결정한다(_merge_sheet_rosters). 데이터가 잡힌 시트가 1개면
    회귀 없이 기존과 동일하게 동작한다.
    """
    path = Path(path)
    읽기오류 = ""
    sheets: list = []
    if _looks_like_legacy_xls(path):
        # 텍스트 경로로 보내면 OLE2 바이너리가 깨진 문자열로 읽혀 예외 없이 0명이 된다.
        읽기오류 = "구형 .xls 형식은 읽을 수 없습니다. 엑셀에서 .xlsx로 다시 저장해 주세요."
    else:
        try:
            if path.suffix.lower() == ".xlsx":
                sheets = _sheets_from_xlsx(path)
            else:
                sheets = [("", _rows_from_text(path))]
        except Exception as exc:
            # 사유를 버리면 손상 파일·형식 미지원·학생 없음이 전부 "0명"으로 똑같이 보인다.
            sheets = []
            읽기오류 = f"{type(exc).__name__}: {exc}"

    return _roster_from_sheets(sheets, str(path), 읽기오류)


def _roster_from_sheets(sheets, 출처: str, 읽기오류: str = "") -> dict:
    """(시트명, 행 목록) 쌍의 목록에서 명렬 결과를 조립한다.

    detect_roster(파일)와 클립보드 경로가 같은 판정 로직을 공유하기 위한
    공용 몸통이다 — 입력원만 다르고 헤더/패턴 판정·시트 병합·확인사유는
    한 곳에서만 유지한다.
    """
    per_sheet = [(name, _detect_from_rows(rows)) for name, rows in sheets]
    data_sheets = [(name, r) for name, r in per_sheet if r["students"]]

    if data_sheets:
        merged = _merge_sheet_rosters(data_sheets)
        students = merged["students"]
        skipped = merged["건너뜀"]
        status_skipped = merged["상태표기건너뜀"]
        duplicate = merged["중복"]
        성이름결합 = merged["성이름결합"]
        시트합침 = merged["sheet_names"]
        if merged["header_found"]:
            방식 = "표헤더"
            확인사유 = list(merged["extra_reasons"]) + _confirm_reasons(
                students, skipped, duplicate, merged["id_label"]
            )
        else:
            방식 = "패턴"
            확인사유 = ["표 헤더를 찾지 못해 패턴으로 추정했습니다."] + list(merged["extra_reasons"])
    else:
        students = []
        시트합침 = None
        성이름결합 = False
        skipped = sum(r["건너뜀"] for _, r in per_sheet)
        status_skipped = sum(r["상태표기건너뜀"] for _, r in per_sheet)
        duplicate = sum(r["중복"] for _, r in per_sheet)
        방식 = "실패"
        header_found_any = any(r["header_found"] for _, r in per_sheet)
        if header_found_any:
            id_label = next((r["id_label"] for _, r in per_sheet if r["header_found"]), "")
            확인사유 = _confirm_reasons(students, skipped, duplicate, id_label)
        else:
            확인사유 = ["표 헤더를 찾지 못해 패턴으로 추정했습니다."]

    result = {
        "students": students, "출처": 출처, "방식": 방식,
        "확인필요": bool(확인사유), "확인사유": 확인사유,
        "건너뜀": skipped, "상태표기건너뜀": status_skipped, "중복": duplicate,
    }
    if 읽기오류:
        result["읽기오류"] = 읽기오류
    if 성이름결합:
        result["성이름결합"] = True
    if 시트합침:
        result["시트합침"] = 시트합침
    return result


def issue_tokens(roster: dict, submitted_ids, existing: dict | None = None) -> dict:
    """제출자에게만 무작위 토큰을 발급한다. 순번이 아닌 난수여야 역추적이 어렵다."""
    mapping = {"활동": (existing or {}).get("활동"), "map": dict((existing or {}).get("map", {}))}
    submitted = {str(s) for s in submitted_ids}
    used = set(mapping["map"].values())
    for student in roster.get("students", []):
        sid = str(student.get("학번", ""))
        if sid not in submitted or sid in mapping["map"]:
            continue
        while True:
            token = "S-" + secrets.token_hex(2).upper()
            if token not in used:
                break
        used.add(token)
        mapping["map"][sid] = token
    return mapping


SHORT_NAME_WARNING = "1자 이름은 일반명사 충돌 위험으로 본문 치환에서 제외함"

# CLI 계층 fail-closed 정책용. pseudonymize_text 자체는(품질 보호를 위해) 1자
# 이름을 치환하지 않는 현재 동작을 유지하지만, 그 결과 실명이 본문에 그대로
# 남아 LLM에 전송되는 것은 별개의 심각한 개인정보 문제다. 따라서 CLI(mask,
# memo)는 파이프라인 진입 전에 명렬을 검사해, 성 결합 후에도 1자 이름이
# 남아 있으면 저장 자체를 차단한다(경고-후-진행이 아니라 중단).
DETECTION_LIMIT_WARNING = (
    "⚠ 탐지 한계: 한자·영문 표기, 별명, 3자 이상 띄어쓰기, 명렬에 없는 사람"
    "(교사·가족·친구)의 이름은 탐지하지 못합니다. 이 도구는 위험을 줄일 뿐 "
    "0으로 만들지 않습니다."
)
# 골든리포트 §6 — "경고 0건"을 "안전하다"로 오인하지 않도록, mask 실행마다
# 경고 건수와 무관하게 이 문구를 항상 stdout에 출력한다(_cmd_mask 참고).

SHORT_NAME_BLOCK_MESSAGE = (
    "중단: 1자 이름 {n}건이 명렬에 있습니다. 1자 이름은 본문에서 안전하게 가릴 수 "
    "없어(일반명사 충돌) 그대로 전송될 위험이 있습니다. 명렬의 이름 열을 성이 포함된 "
    "전체 이름으로 고쳐 주세요(성·이름이 분리된 명렬이면 합쳐 주세요)."
)


def count_short_names(roster: dict) -> int:
    """명렬에서 2자 미만(1자) 이름이 몇 건인지 센다.

    한글 성명은 성 1자 이상 + 이름 1자 이상이 결합되어야 완전하므로, 1자
    이름은 성·이름이 분리된 명렬이 아직 결합되지 않았거나 데이터 오류임을
    뜻한다 — 어느 경우든 그 이름은 일반명사와 충돌해 본문에서 안전하게 가릴
    수 없으므로 CLI 계층에서 이 값을 fail-closed 판단에 사용한다.
    """
    return sum(1 for s in roster.get("students", []) if len(s.get("이름", "")) < 2)


def pseudonymize_text(text: str, roster: dict, mapping: dict, owner_id=None):
    """학번과 명렬 이름을 토큰으로 치환한다. 본문 이름 치환은 경고로 보고한다.

    동명이인 오귀속 방지: 명렬 이름을 다른 학생의 토큰으로 치환하지 않는다.
    - owner_id가 주어지면(그 본문의 주인 학번), 그 학번의 이름만 그 학번의
      "자기 토큰"으로 치환한다. 그 외 명렬 이름(동명이인 포함)은 절대 남의
      토큰이 아니라 중립어 "급우"로 치환한다.
    - owner_id가 없으면(기존 호출부 호환) 명렬 이름은 전부 "급우"로 치환한다
      — 남의 토큰이 본문에 박히는 경로를 완전히 없앤다.

    1자 이름은 일반명사와 충돌할 위험이 압도적이므로(실제 명렬의 전체 이름은
    2자 이상) 본문 치환 대상에서 제외하고, 제외 사실만 경고에 남긴다(이름 값
    자체는 경고 문자열에 남기지 않는다 — SHORT_NAME_WARNING은 고정 문구다).

    공백 내성(골든리포트 §6 FIX A): '김 하윤'처럼 글자 사이에 공백을 넣어 쓴
    이름, '301 01'처럼 숫자 사이에 공백을 넣어 쓴 학번도 놓치지 않는다. 학번은
    숫자 경계를 유지해 '101010' 같은 무관한 숫자열은 그대로 보존한다.

    성 제외 이름: 명렬 이름이 3자 이상이면 성을 뺀 나머지('하윤')도 가린다.
    뒤에 조사가 붙거나 홀로 쓰인 낱말일 때만 가리고, 꼬리(조사)는 남긴다.
    흔한 낱말과 같은 이름(WORD_NAMES, '하늘')은 사람에게만 붙는 조사가 있을
    때만 가리며, 나머지는 ambiguous_pattern으로 세어 교사가 정한다. 전체 이름을
    먼저, 성 제외 이름을 다음에 치환해야 '김'+토큰 잔재가 남지 않는다.
    """
    warnings: list[str] = []
    out = text
    owner_id = str(owner_id) if owner_id is not None else None

    for sid, token in mapping.get("map", {}).items():
        # 학번은 고유 식별자라 동명이인 같은 오귀속 위험이 없다 — 항상 자기 토큰으로.
        # 앞뒤가 숫자가 아닐 때만 치환 (경계 보호, 공백 내성)
        out = _id_pattern(sid).sub(token, out)

    students = roster.get("students", [])
    if owner_id is not None:
        # 주인 학생의 명렬 항목을 먼저 처리해, 동명이인이 있어도 주인 이름이
        # 남의 급우 치환에 먼저 소비되지 않고 반드시 자기 토큰을 받도록 한다.
        students = sorted(students, key=lambda s: str(s.get("학번", "")) != owner_id)

    for student in students:
        name = student.get("이름", "")
        sid = str(student.get("학번", ""))
        if not name:
            continue
        if len(name) < 2:
            # 1자 이름('봄' 등 일반명사와 충돌)은 치환하지 않는다 — 작품명 등
            # 무관한 단어를 파괴하는 것이 실명 노출보다 더 심각한 품질 훼손이다.
            if name in out:
                warnings.append(SHORT_NAME_WARNING)
            continue

        given = name[1:] if len(name) >= 3 else None

        if owner_id is not None and sid == owner_id:
            token = mapping.get("map", {}).get(sid)
            if not token:
                continue
            # 전체 이름은 맨몸으로도 치환한다 — 오탐 위험이 없다(경계 없이 무조건
            # 치환. 과소탐 방지 — 개인정보 누락이 최악. 한글은 조사로 어절 경계가
            # 흐려지므로 경계 검사를 하면 안 됨). 반드시 이 치환이 먼저 끝나야
            # 성 제외 이름 치환에서 '김'+토큰 잔재가 남지 않는다.
            out, count = _sub_patterns(out, _full_name_patterns(name), token)
            if count > 0:
                warnings.append(f"본문에서 이름 '{name}'을 토큰으로 치환함(학번 {sid}, {count}회)")
            if given:
                out, count2 = _sub_patterns(out, _given_name_patterns(given), token)
                if count2 > 0:
                    warnings.append(f"본문에서 성 제외 이름 '{given}'을 토큰으로 치환함(학번 {sid}, {count2}회)")
            continue

        # 자신이 아닌 명렬 이름(동명이인 포함) — 남의 토큰이 아니라 중립어로 치환
        out, count = _sub_patterns(out, _full_name_patterns(name), "급우")
        if count > 0:
            if mapping.get("map", {}).get(sid) is not None:
                warnings.append(f"본문에서 급우 이름 '{name}'을 급우로 치환함(학번 {sid}, {count}회)")
            else:
                # 토큰이 없는 명렬 이름 = 미제출자. 제출자 본문에 미제출 급우 이름이
                # 나오면 실명이 그대로 전송되므로 중립 대체어로 치환한다.
                warnings.append(f"본문에서 미제출자 이름 '{name}'을 급우로 치환함")
        if given:
            out, count2 = _sub_patterns(out, _given_name_patterns(given), "급우")
            if count2 > 0:
                if mapping.get("map", {}).get(sid) is not None:
                    warnings.append(f"본문에서 급우 이름(성 제외) '{given}'을 급우로 치환함(학번 {sid}, {count2}회)")
                else:
                    warnings.append(f"본문에서 미제출자 급우 이름(성 제외) '{given}'을 급우로 치환함")

    # 이메일 주소 — 구글폼 응답 등에 로마자 실명이 담긴 채(gasang.kim@…) 따라와
    # 명렬 기반 치환을 그대로 통과해 LLM에 새는 경로가 실측됐다. 통째로 가린다.
    out, mail_count = EMAIL_PATTERN.subn("[메일]", out)
    if mail_count > 0:
        warnings.append(f"본문에서 이메일 주소 {mail_count}건을 가림")
    return out, warnings


def reidentify(text: str, mapping: dict) -> str:
    """토큰을 학번으로 되돌린다(로컬 재결합).

    LLM이 토큰 코어를 소문자로 출력할 수 있으므로 대소문자를 무시하고 치환한다.
    """
    out = text
    for sid, token in mapping.get("map", {}).items():
        # 토큰도 앞뒤가 숫자가 아닐 때만 치환 (경계 보호)
        out = re.sub(rf"(?<!\d){re.escape(token)}(?!\d)", sid, out, flags=re.IGNORECASE)
    return out


TOKEN_PATTERN = re.compile(r"(?<![0-9A-Za-z])S-[0-9A-Fa-f]{4}(?![0-9A-Fa-f])")


def scan_leak(text: str, roster: dict, scope: str = "구조"):
    """LLM 전송 전후 텍스트에서 식별정보를 찾는다.

    학번은 어디서 발견되든 FAIL(오탐이 없는 강한 신호). 공백을 넣어 쓴 학번
    ('301 01')도 같은 공백 내성 패턴으로 잡는다(FIX A) — 치환은 하는데 검사는
    못 잡으면 게이트가 새는 셈이라 pseudonymize_text와 같은 관용도를 쓴다.
    이름은 구조 필드에서만 FAIL이고 본문에서는 WARN이다 — 일반명사와 겹치는
    이름('봄' 등)은 원리적으로 100% 탐지가 불가능하므로 게이트로 삼지 않는다.
    성 제외 이름은 pseudonymize_text와 같은 식으로 찾는다(치환 조건과 검사
    조건이 다르면 게이트가 새거나 무의미한 경고가 쌓인다). 오탐 위험이 남아
    스코프와 무관하게 WARN이다.
    """
    issues: list[tuple[str, str, str]] = []
    for sid in {str(s.get("학번", "")) for s in roster.get("students", [])}:
        # 학번은 숫자 경계로 검사한다 — pseudonymize_text가 일부러 보존하는
        # "101010번" 같은 무관한 숫자열 안의 부분 문자열을 오탐하면 교착이 생긴다.
        if sid and _id_pattern(sid).search(text):
            issues.append(("FAIL", "ID_LEAK", f"학번 {sid} 노출"))
    level = "FAIL" if scope == "구조" else "WARN"
    for name in {s.get("이름", "") for s in roster.get("students", [])}:
        if not name:
            continue
        if _found(text, _full_name_patterns(name)):
            issues.append((level, "NAME_LEAK", f"이름 '{name}' 노출({scope})"))
        if len(name) >= 3:
            given = name[1:]
            if _found(text, _given_name_patterns(given)):
                issues.append(("WARN", "NAME_LEAK", f"성 제외 이름 '{given}' 노출({scope})"))
    # 이메일 — 로마자 실명이 든 채 명렬 치환을 통과하는 실측 경로. 치환이 먼저
    # 막지만, 검사 없이 치환만 있으면 게이트가 새는 셈이라 여기서도 잡는다.
    if EMAIL_PATTERN.search(text):
        issues.append(("FAIL", "EMAIL_LEAK", f"이메일 주소 노출({scope})"))
    return issues


def scan_token_residue(text: str) -> list[str]:
    """최종 산출물에 남은 토큰을 찾는다(재결합 누락 감지)."""
    return TOKEN_PATTERN.findall(text)


def scan_id_in_narrative(text: str, roster: dict) -> list[str]:
    """최종 서술문에 학번이 그대로 남아 있는지 찾는다.

    재결합은 토큰을 학번으로 되돌리므로, 본문 이름 자리에 있던 토큰이
    학번 숫자로 복원되어 문장에 남을 수 있다. 토큰 잔존 검사로는 잡히지
    않으므로(S-XXXX가 이미 사라진 상태) 별도로 검사한다.
    """
    found: list[str] = []
    for student in roster.get("students", []):
        sid = str(student.get("학번", ""))
        if sid and re.search(rf"(?<!\d){re.escape(sid)}(?!\d)", text):
            found.append(sid)
    return found


MEMO_HEADER_ALIASES = {"관찰메모", "메모", "특기사항"}
ANSWER_HEADER_ALIASES = {"본문", "답안", "답안내용", "작성내용", "응답"}


def _normalize_header(cell) -> str:
    """헤더 셀 비교용 정규화 — 공백을 무시한다('관찰 메모' == '관찰메모')."""
    return re.sub(r"\s+", "", cell or "")


def _find_memo_header_indices(rows, aliases=MEMO_HEADER_ALIASES):
    """헤더 행에서 (학번열, 메모열, 헤더행번호)를 찾는다. 없으면 (None, None, -1).

    aliases로 다른 열 이름 집합(예: 답안 본문 열)을 지정해 재사용할 수 있다.
    """
    for i, row in enumerate(rows):
        id_idx = next((j for j, c in enumerate(row) if c in ("학번", "번호")), None)
        memo_idx = next(
            (j for j, c in enumerate(row) if _normalize_header(c) in aliases), None
        )
        if id_idx is not None and memo_idx is not None:
            return (id_idx, memo_idx, i)
    return (None, None, -1)


def _pick_data_sheet(sheets, has_data, sheet=None):
    """시트 목록에서 처리할 시트를 고른다.

    학번을 키로 학생별 값을 읽는 작업(점수·등급·메모)은 열 인덱스가 시트마다
    다르므로 시트를 넘나들며 인덱스를 재사용하면 엉뚱한 열의 값을 가져온다.
    그래서 시트별로는 항상 독립적으로 처리한다. 다만 데이터가 있는 시트가
    여럿이면(반별로 나뉜 채점표 등) roster와 같은 논리로 자동 병합을 시도할
    여지를 호출부에 남기기 위해 "multi" 결과에는 시트명이 아니라 (시트명, rows)
    쌍을 그대로 담아 반환한다 — 호출부가 학번 교집합·라벨 일치를 검사해 병합
    여부를 최종 판단한다(_merge_keyed_sheets).

    sheets: [(시트명, rows), ...]
    has_data(rows) -> bool: 이 시트가 처리 대상 데이터를 담고 있는지 판정.
    sheet: 교사가 --sheet로 지정한 시트명(있으면 존재 여부만 확인하고 그 시트를 쓴다).

    반환: (종류, payload)
    - ("ok", rows): 처리할 시트 하나가 정해짐(단일 데이터시트 또는 --sheet 지정)
    - ("invalid_sheet", [시트명, ...]): --sheet로 지정한 이름이 없음
    - ("multi", [(시트명, rows), ...]): --sheet 없이 데이터가 있는 시트가 2개 이상
    - ("none", None): 데이터가 있는 시트가 하나도 없음
    """
    if sheet is not None:
        match = next((rows for name, rows in sheets if name == sheet), None)
        if match is None:
            return ("invalid_sheet", [name for name, _ in sheets])
        return ("ok", match)

    data_sheets = [(name, rows) for name, rows in sheets if has_data(rows)]
    if not data_sheets:
        return ("none", None)
    if len(data_sheets) == 1:
        return ("ok", data_sheets[0][1])
    return ("multi", data_sheets)


def _sheet_student_ids(rows, id_idx, header_row_idx) -> set:
    """시트에서 학번 형식(다섯 자리 숫자)에 맞는 값만 학번 집합으로 모은다."""
    ids = set()
    for i, row in enumerate(rows):
        if i == header_row_idx or id_idx >= len(row):
            continue
        sid = row[id_idx]
        if sid and STUDENT_ID.fullmatch(sid):
            ids.add(sid)
    return ids


def _merge_keyed_sheets(resolved, pairs_fn):
    """학번 키로 값을 추출하는 시트 여러 개를 병합할지 판단한다(roster의
    _merge_sheet_rosters와 같은 취지 — 점수·등급·메모는 학번이 유일 키이므로
    시트 간 학번이 겹치지 않으면 합집합이 안전하다).

    점수 열 다중 후보(_resolve_score_column의 "ambiguous")를 막던 진짜 이유는
    "시트1의 열 인덱스로 시트2를 읽는 것"이었고, 그건 시트별 독립 해석으로 이미
    해결됐다. 합치는 것 자체는 위험하지 않으므로, 학번이 겹치지 않고 각 시트가
    가리키는 열의 의미(라벨)가 같으면 자동으로 합친다. 학번이 겹치면(같은
    학생에 값이 둘이라 어느 쪽이 맞는지 알 수 없음) 또는 라벨이 다르면(열 문자만
    같고 의미가 다른 경우가 가장 위험하다) 합치지 않고 확인을 요구한다.

    resolved: [(시트명, rows, resolution), ...] — resolution은 최소
    id_idx, header_row_idx, letter, label 키를 가져야 한다.
    pairs_fn(rows, resolution) -> (pairs, no_count)

    반환:
    - ("id_overlap", [시트명, ...])
    - ("label_mismatch", [{"sheet","letter","label"}, ...])
    - ("ok", 병합된 pairs, no_count 합, letter, label, [시트명, ...])
    """
    ids_by_sheet = [
        (name, _sheet_student_ids(rows, r["id_idx"], r["header_row_idx"]))
        for name, rows, r in resolved
    ]
    for i in range(len(ids_by_sheet)):
        for j in range(i + 1, len(ids_by_sheet)):
            if ids_by_sheet[i][1] & ids_by_sheet[j][1]:
                return ("id_overlap", [name for name, _, _ in resolved])

    labels = {r["label"] for _, _, r in resolved}
    if len(labels) > 1:
        entries = [{"sheet": name, "letter": r["letter"], "label": r["label"]} for name, _, r in resolved]
        return ("label_mismatch", entries)

    merged_pairs = []
    total_no = 0
    for name, rows, r in resolved:
        pairs, no_count = pairs_fn(rows, r)
        merged_pairs.extend(pairs)
        total_no += no_count
    letter = resolved[0][2]["letter"]
    label = resolved[0][2]["label"]
    sheet_names = [name for name, _, _ in resolved]
    return ("ok", merged_pairs, total_no, letter, label, sheet_names)


def _resolve_memo_column(rows, aliases=MEMO_HEADER_ALIASES, column=None) -> dict:
    """메모(또는 답안 본문) 열을 해석한다. 반환은 최소 status 키를 포함하며,
    status가 "ok"이면 id_idx, header_row_idx, memo_idx, letter, label도 채워진다.

    column을 지정하면 엑셀 열 문자(예: T) 또는 헤더 이름(공백 무시)으로 직접
    대상 열을 찾는다. label은 실제 헤더 셀 원문이다.
    """
    if column is not None and str(column).strip():
        col_spec = str(column).strip()
        id_idx, label_row_idx = _find_label_row(rows)
        if id_idx is None or label_row_idx < 0:
            return {"status": "not_found"}
        header_row = rows[label_row_idx]
        memo_idx = None
        if re.fullmatch(r"[A-Za-z]{1,3}", col_spec):
            cand = _col_index_from_letter(col_spec)
            if 0 <= cand < max((len(r) for r in rows), default=0):
                memo_idx = cand
        if memo_idx is None:
            norm_target = _normalize_header(col_spec)
            for idx, cell in enumerate(header_row):
                if _normalize_header(cell) == norm_target:
                    memo_idx = idx
                    break
        if memo_idx is None:
            return {"status": "not_found"}
        raw = header_row[memo_idx].strip() if memo_idx < len(header_row) and header_row[memo_idx] else ""
        label = raw or _col_letter(memo_idx)
        return {
            "status": "ok", "id_idx": id_idx, "header_row_idx": label_row_idx,
            "memo_idx": memo_idx, "letter": _col_letter(memo_idx), "label": label,
        }

    id_idx, memo_idx, header_row_idx = _find_memo_header_indices(rows, aliases)
    if id_idx is None or memo_idx is None:
        return {"status": "not_found"}
    row = rows[header_row_idx] if header_row_idx < len(rows) else []
    raw = row[memo_idx].strip() if memo_idx < len(row) and row[memo_idx] else ""
    label = raw or _col_letter(memo_idx)
    return {
        "status": "ok", "id_idx": id_idx, "header_row_idx": header_row_idx,
        "memo_idx": memo_idx, "letter": _col_letter(memo_idx), "label": label,
    }


def _memo_has_data(rows, aliases=MEMO_HEADER_ALIASES, column=None) -> bool:
    return _resolve_memo_column(rows, aliases, column=column)["status"] == "ok"


def _memo_pairs_from_resolution(rows, resolution):
    id_idx = resolution["id_idx"]
    memo_idx = resolution["memo_idx"]
    header_row_idx = resolution["header_row_idx"]
    pairs = []
    for i, row in enumerate(rows):
        if i == header_row_idx:
            continue
        if id_idx >= len(row) or memo_idx >= len(row):
            continue
        sid = row[id_idx]
        memo = row[memo_idx]
        if not sid or not STUDENT_ID.fullmatch(sid):
            continue
        if not memo:
            continue
        pairs.append((sid, memo))
    return pairs, 0


def _parse_memo_from_rows(rows, aliases=MEMO_HEADER_ALIASES, column=None):
    resolution = _resolve_memo_column(rows, aliases, column=column)
    if resolution["status"] != "ok":
        return None
    pairs, _ = _memo_pairs_from_resolution(rows, resolution)
    return pairs, None


def parse_memo_xlsx(path, sheet=None, aliases=MEMO_HEADER_ALIASES, column=None):
    """관찰 메모(또는 답안 본문) xlsx에서 (학번, 텍스트) 쌍을 추출한다. 시트별로
    독립 처리한다 — 열 인덱스는 시트마다 다르므로 시트를 넘나들며 재사용하지 않는다.

    --sheet 없이 데이터가 있는 시트가 2개 이상이면 명렬(roster)과 같은 논리로
    판단한다: 학번 교집합이 없고 열 라벨이 같으면 자동 병합하고, 학번이 겹치거나
    라벨이 다르면 exit 1로 멈춘다(호출부가 안내).

    aliases로 찾을 열 이름 집합을 바꿀 수 있다(기본: 관찰 메모 열 이름들).
    column을 지정하면 엑셀 열 문자(예: T) 또는 헤더 이름으로 직접 열을 찾는다.

    반환:
    - None: 대상 열 헤더(aliases 중 하나, 공백 무시)를 찾지 못함(호출부가 exit 1 + 안내로 처리)
    - {"invalid_sheet": True, "sheets": [...]}: --sheet로 지정한 시트가 없음
    - {"sheet_ambiguous": True, "sheets": [...]}: 학번이 겹쳐 자동 병합할 수
      없음(어느 시트 값이 맞는지 알 수 없음)
    - {"label_mismatch": True, "sheets": [{"sheet","letter","label"}, ...]}:
      시트마다 대상 열의 헤더 텍스트가 달라 같은 의미인지 확인이 필요함
    - (pairs, 병합시트목록 또는 None): 정상 — pairs는 (학번, 텍스트) 리스트
    """
    sheets = _sheets_from_xlsx(path)
    kind, payload = _pick_data_sheet(sheets, lambda rows: _memo_has_data(rows, aliases, column=column), sheet=sheet)
    if kind == "invalid_sheet":
        return {"invalid_sheet": True, "sheets": payload}
    if kind == "none":
        return None
    if kind == "ok":
        return _parse_memo_from_rows(payload, aliases, column=column)

    resolved = [(name, rows, _resolve_memo_column(rows, aliases, column=column)) for name, rows in payload]
    merge_kind = _merge_keyed_sheets(resolved, _memo_pairs_from_resolution)
    if merge_kind[0] == "id_overlap":
        return {"sheet_ambiguous": True, "sheets": merge_kind[1]}
    if merge_kind[0] == "label_mismatch":
        return {"label_mismatch": True, "sheets": merge_kind[1]}
    _, merged_pairs, _total_no, _letter, _label, sheet_names = merge_kind
    return merged_pairs, sheet_names


_MEMO_LINE = re.compile(r"^(\d+)\s*[:]?\s*(.*)$")


def parse_memo_text(path):
    """`학번: 메모` 또는 `학번 메모` 형식의 텍스트에서 (학번, 메모) 쌍을 추출한다."""
    # utf-8-sig: BOM 붙은 파일(메모장·PowerShell 기본 저장)도 조용히 실패하지 않게 한다.
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    pairs = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = _MEMO_LINE.match(line)
        if not m:
            continue
        sid, memo = m.group(1), m.group(2).strip()
        if not memo:
            continue
        pairs.append((sid, memo))
    return pairs


SCORE_HEADER_ALIASES = {"점수", "총점", "합계", "평가점수"}

# '총점'은 그 자체로 전체 합계를 뜻하므로 상위 병합 라벨(예: "소설 비평하기")을
# 붙이지 않는다. 반대로 '점수'/'합계'/'평가점수'는 여러 하위 영역(소설 비평하기,
# 시 비평하기 등)에 반복해서 나타날 수 있는 일반 라벨이라, 왼쪽에서 가장 가까운
# 상위 구간 라벨과 결합해야만("소설 비평하기 > 점수") 서로 구별된다.
GROUP_TERMINAL_ALIASES = {"총점"}

_COLUMN_LETTER_RE = re.compile(r"[A-Za-z]{1,3}")


def _looks_like_column_letter(s: str) -> bool:
    """'--column'에 엑셀 열 문자(J, R, AA 등)가 주어졌는지 판별한다."""
    return bool(_COLUMN_LETTER_RE.fullmatch((s or "").strip()))


def _col_letter(idx: int) -> str:
    """0-based 열 인덱스를 엑셀 열 문자로 변환한다(0->A, 25->Z, 26->AA)."""
    idx += 1
    letters = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _col_index_from_letter(letter: str) -> int:
    """엑셀 열 문자를 0-based 인덱스로 변환한다(A->0, Z->25, AA->26)."""
    letter = letter.strip().upper()
    idx = 0
    for ch in letter:
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def _find_label_row(rows):
    """학번/번호 열이 있는 행을 라벨 행(실제 열 헤더가 나열되는 행)으로 판정한다.

    제목 행(전체 병합)이나 하위 문항 행(문항1, 문항2 등)과 구분하기 위한
    기준이다 — 학번 열이 있는 행이 곧 "이 표의 열 이름이 나열된 행"이다.
    없으면 (None, -1).
    """
    for i, row in enumerate(rows):
        id_idx = next((j for j, c in enumerate(row) if c in ("학번", "번호")), None)
        if id_idx is not None:
            return (id_idx, i)
    return (None, -1)


def _find_score_candidates(rows):
    """라벨 행에서 점수 열 후보를 전부 찾는다(다중 헤더의 병합 라벨 결합 포함).

    라벨 행을 왼쪽에서 오른쪽으로 훑으며 "현재 구간 라벨"을 갱신한다(학번·이름
    열과 점수 별칭 자체는 구간 라벨 후보에서 제외). 점수 별칭 열을 만나면 그
    시점의 구간 라벨을 붙여 후보로 기록한다 — 병합 셀은 read_only 모드에서
    왼쪽 상단 셀에만 값이 있고 나머지는 빈 문자열로 읽히므로, 빈 셀을 만나도
    구간 라벨을 그대로 유지하면 자연히 병합 범위 전체에 적용된다.

    반환: [(col_idx, label), ...]. col_idx는 0-based.
    """
    id_idx, header_row_idx = _find_label_row(rows)
    if id_idx is None:
        return []
    row = rows[header_row_idx]
    candidates = []
    current_group = None
    for j, cell in enumerate(row):
        if j == id_idx:
            continue
        normalized = _normalize_header(cell)
        if not normalized or normalized == "이름":
            continue
        if normalized in SCORE_HEADER_ALIASES:
            label = cell.strip()
            if normalized not in GROUP_TERMINAL_ALIASES and current_group:
                label = f"{current_group} > {label}"
            candidates.append((j, label))
        else:
            current_group = cell.strip()
    return candidates


def _resolve_score_column(rows, column=None):
    """점수 열을 결정한다(다중 후보 시 자동 선택 금지 — fail-closed).

    반환은 항상 "status" 키를 포함한 dict다:
    - {"status": "no_id"}: 학번/번호 열 자체를 못 찾음
    - {"status": "not_found"}: 점수 열 후보가 0개(또는 --column 지정 열을 못 찾음)
    - {"status": "ambiguous", "candidates": [{"letter","label","col_idx"}, ...]}:
      --column 없이 점수 열 후보가 2개 이상이라 자동 선택을 거부해야 하는 경우
    - {"status": "ok", "id_idx", "score_idx", "header_row_idx", "letter", "label"}
    """
    id_idx, header_row_idx = _find_label_row(rows)
    if id_idx is None:
        return {"status": "no_id"}

    candidates = _find_score_candidates(rows)
    candidate_map = dict(candidates)

    if column:
        column = column.strip()
        if _looks_like_column_letter(column):
            col_idx = _col_index_from_letter(column)
            label = candidate_map.get(col_idx)
            if label is None:
                # 점수 별칭이 아닌 열을 열 문자로 직접 지정한 경우 — 원래 헤더
                # 텍스트가 있으면 그것을, 없으면 열 문자 자체를 라벨로 쓴다.
                row = rows[header_row_idx] if header_row_idx < len(rows) else []
                raw = row[col_idx].strip() if col_idx < len(row) and row[col_idx] else ""
                label = raw or _col_letter(col_idx)
            return {
                "status": "ok", "id_idx": id_idx, "score_idx": col_idx,
                "header_row_idx": header_row_idx,
                "letter": _col_letter(col_idx), "label": label,
            }
        target = _normalize_header(column)
        row = rows[header_row_idx] if header_row_idx < len(rows) else []
        col_idx = next((j for j, c in enumerate(row) if _normalize_header(c) == target), None)
        if col_idx is None:
            return {"status": "not_found"}
        label = candidate_map.get(col_idx, column)
        return {
            "status": "ok", "id_idx": id_idx, "score_idx": col_idx,
            "header_row_idx": header_row_idx,
            "letter": _col_letter(col_idx), "label": label,
        }

    if not candidates:
        return {"status": "not_found"}
    if len(candidates) > 1:
        return {
            "status": "ambiguous",
            "candidates": [
                {"letter": _col_letter(idx), "label": label, "col_idx": idx}
                for idx, label in candidates
            ],
        }
    col_idx, label = candidates[0]
    return {
        "status": "ok", "id_idx": id_idx, "score_idx": col_idx,
        "header_row_idx": header_row_idx,
        "letter": _col_letter(col_idx), "label": label,
    }


def _resolve_named_column(rows, column):
    """'--grade-column'처럼 점수 별칭과 무관하게 열 문자 또는 헤더 이름을 직접
    지정하는 경우에 쓴다. 반환: (id_idx, header_row_idx, col_idx) — 못 찾으면
    col_idx가 None이다.
    """
    id_idx, header_row_idx = _find_label_row(rows)
    if id_idx is None:
        return None, -1, None
    column = (column or "").strip()
    if _looks_like_column_letter(column):
        return id_idx, header_row_idx, _col_index_from_letter(column)
    target = _normalize_header(column)
    row = rows[header_row_idx] if header_row_idx < len(rows) else []
    col_idx = next((j for j, c in enumerate(row) if _normalize_header(c) == target), None)
    return id_idx, header_row_idx, col_idx


def _parse_column_range(spec: str):
    """'E:J' 형식의 열 범위를 (시작 col_idx, 끝 col_idx) 0-based 포함 구간으로
    변환한다. 형식이 올바르지 않으면 None."""
    m = re.fullmatch(r"\s*([A-Za-z]{1,3})\s*:\s*([A-Za-z]{1,3})\s*", spec or "")
    if not m:
        return None
    start = _col_index_from_letter(m.group(1))
    end = _col_index_from_letter(m.group(2))
    if start > end:
        start, end = end, start
    return start, end


def _parse_number(cell):
    """숫자 문자열을 float로 변환한다. 비었거나 숫자가 아니면 None."""
    if not cell:
        return None
    try:
        return float(cell)
    except ValueError:
        return None


def _score_has_data(rows, column) -> bool:
    resolution = _resolve_score_column(rows, column=column)
    return resolution["status"] not in ("no_id", "not_found")


def _score_pairs_from_resolution(rows, resolution):
    id_idx = resolution["id_idx"]
    score_idx = resolution["score_idx"]
    header_row_idx = resolution["header_row_idx"]

    pairs = []
    no_score = 0
    for i, row in enumerate(rows):
        if i == header_row_idx:
            continue
        if id_idx >= len(row) or score_idx >= len(row):
            continue
        sid = row[id_idx]
        if not sid or not STUDENT_ID.fullmatch(sid):
            continue
        score = _parse_number(row[score_idx])
        if score is None:
            no_score += 1
            continue
        pairs.append((sid, score))
    return pairs, no_score


def _parse_score_from_rows(rows, column):
    resolution = _resolve_score_column(rows, column=column)

    if resolution["status"] in ("no_id", "not_found"):
        return None
    if resolution["status"] == "ambiguous":
        return {"ambiguous": True, "candidates": resolution["candidates"]}

    pairs, no_score = _score_pairs_from_resolution(rows, resolution)
    return pairs, no_score, resolution["letter"], resolution["label"], None


def parse_score_xlsx(path, column=None, sheet=None):
    """채점표 xlsx에서 점수 열을 찾아 (학번, 점수) 쌍을 추출한다. 시트별로
    독립 처리한다 — 열 인덱스는 시트마다 다르므로 시트를 넘나들며 인덱스를
    재사용하지 않는다(재사용하면 시트1의 헤더 인덱스로 시트2의 엉뚱한 열 값을
    점수로 읽는 사고가 난다).

    다중 헤더(제목 행 + 병합 구간 행 + 하위 문항 행)에서 점수 열 후보가 여럿
    이면(예: 소설 비평하기 점수, 시 비평하기 점수, 총점) 조용히 하나를 고르지
    않는다 — 반 전체의 톤 등급이 엉뚱한 열에서 파생되는 사고를 막기 위해서다.

    --sheet 없이 점수 데이터가 있는 시트가 2개 이상이면 명렬(roster)과 같은
    논리로 판단한다 — 진짜 위험은 "시트를 합치는 것"이 아니라 "시트1의 열
    인덱스로 시트2를 읽는 것"이었고 그건 시트별 독립 해석으로 이미 해결됐다.
    그래서 시트 간 학번 교집합이 없고 해석된 점수 열의 라벨이 같으면(예:
    "시 비평하기 > 점수") 자동으로 합쳐 진행한다. 학번이 겹치면(같은 학생에
    값이 둘이라 어느 쪽이 맞는지 알 수 없음) 또는 라벨이 다르면(열 문자만
    같고 의미가 다른 경우가 가장 위험함) 합치지 않고 멈춘다.

    반환:
    - None: 학번 열이 없거나, 점수 열 후보가 하나도 없거나, --column으로 지정한
      열을 찾지 못한 경우(호출부가 exit 1 + 안내로 처리)
    - {"invalid_sheet": True, "sheets": [...]}: --sheet로 지정한 시트가 없음
    - {"sheet_ambiguous": True, "sheets": [...]}: 시트 간 학번이 겹쳐 자동 병합
      불가 — --sheet로 지정해야 함
    - {"label_mismatch": True, "sheets": [{"sheet","letter","label"}, ...]}:
      시트마다 해석된 점수 열의 의미(라벨)가 달라 확인이 필요함
    - {"ambiguous": True, "candidates": [...]}: --column 없이 (한 시트 안에서)
      점수 열 후보가 2개 이상이라 자동 선택을 거부해야 하는 경우
    - (pairs, no_score, letter, label, merged_sheets): 정상 — pairs는 (학번,
      점수) 리스트, no_score는 학번은 있으나 점수가 비었거나 숫자가 아니어서
      건너뛴 행 수, letter/label은 실제로 사용한 열의 표시용 정보, merged_sheets
      는 자동 병합된 시트명 목록(단일 시트면 None)이다.
    """
    sheets = _sheets_from_xlsx(path)
    kind, payload = _pick_data_sheet(sheets, lambda rows: _score_has_data(rows, column), sheet=sheet)
    if kind == "invalid_sheet":
        return {"invalid_sheet": True, "sheets": payload}
    if kind == "none":
        return None
    if kind == "ok":
        return _parse_score_from_rows(payload, column)

    resolved = []
    for name, rows in payload:
        resolution = _resolve_score_column(rows, column=column)
        if resolution["status"] == "ambiguous":
            return {"ambiguous": True, "candidates": resolution["candidates"]}
        resolved.append((name, rows, resolution))

    merge_kind = _merge_keyed_sheets(resolved, _score_pairs_from_resolution)
    if merge_kind[0] == "id_overlap":
        return {"sheet_ambiguous": True, "sheets": merge_kind[1]}
    if merge_kind[0] == "label_mismatch":
        return {"label_mismatch": True, "sheets": merge_kind[1]}
    _, merged_pairs, total_no, letter, label, sheet_names = merge_kind
    return merged_pairs, total_no, letter, label, sheet_names


def _resolve_grade_column(rows, column) -> dict:
    id_idx, header_row_idx, col_idx = _resolve_named_column(rows, column)
    if id_idx is None or col_idx is None:
        return {"status": "not_found"}
    row = rows[header_row_idx] if header_row_idx < len(rows) else []
    raw = row[col_idx].strip() if col_idx < len(row) and row[col_idx] else ""
    label = raw or _col_letter(col_idx)
    return {
        "status": "ok", "id_idx": id_idx, "header_row_idx": header_row_idx,
        "col_idx": col_idx, "letter": _col_letter(col_idx), "label": label,
    }


def _grade_has_data(rows, column) -> bool:
    return _resolve_grade_column(rows, column)["status"] == "ok"


def _grade_pairs_from_resolution(rows, resolution):
    id_idx = resolution["id_idx"]
    col_idx = resolution["col_idx"]
    header_row_idx = resolution["header_row_idx"]

    pairs = []
    no_grade = 0
    for i, row in enumerate(rows):
        if i == header_row_idx:
            continue
        if id_idx >= len(row):
            continue
        sid = row[id_idx]
        if not sid or not STUDENT_ID.fullmatch(sid):
            continue
        grade = row[col_idx].strip() if col_idx < len(row) and row[col_idx] else ""
        if not grade:
            no_grade += 1
            continue
        pairs.append((sid, grade))
    return pairs, no_grade


def _parse_grade_from_rows(rows, column):
    resolution = _resolve_grade_column(rows, column)
    if resolution["status"] != "ok":
        return None
    pairs, no_grade = _grade_pairs_from_resolution(rows, resolution)
    return pairs, no_grade, None


def parse_grade_xlsx(path, column, sheet=None):
    """채점표 xlsx에서 등급 열의 값을 점수 대신 그대로 가져온다((학번, 등급) 쌍).
    시트별로 독립 처리한다(열 인덱스를 시트 간에 재사용하지 않는다).

    점수 열이 아예 없는 채점표(A/B/C, 상/중/하 등 등급만 있는 경우)를 위한
    경로다. column은 열 문자 또는 헤더 이름 중 하나다. --sheet 없이 데이터가
    있는 시트가 여럿이면 parse_score_xlsx와 같은 논리로 학번 교집합·라벨
    일치를 검사해 자동 병합하거나 멈춘다.

    반환: None(못 찾음) | {"invalid_sheet"...} | {"sheet_ambiguous"...}
    (학번 겹침) | {"label_mismatch"...}(시트마다 등급 열 헤더가 다름) |
    (pairs, no_grade_count, merged_sheets) — merged_sheets는 자동 병합된
    시트명 목록(단일 시트면 None).
    """
    sheets = _sheets_from_xlsx(path)
    kind, payload = _pick_data_sheet(sheets, lambda rows: _grade_has_data(rows, column), sheet=sheet)
    if kind == "invalid_sheet":
        return {"invalid_sheet": True, "sheets": payload}
    if kind == "none":
        return None
    if kind == "ok":
        return _parse_grade_from_rows(payload, column)

    resolved = [(name, rows, _resolve_grade_column(rows, column)) for name, rows in payload]
    merge_kind = _merge_keyed_sheets(resolved, _grade_pairs_from_resolution)
    if merge_kind[0] == "id_overlap":
        return {"sheet_ambiguous": True, "sheets": merge_kind[1]}
    if merge_kind[0] == "label_mismatch":
        return {"label_mismatch": True, "sheets": merge_kind[1]}
    _, merged_pairs, total_no, _letter, _label, sheet_names = merge_kind
    return merged_pairs, total_no, sheet_names


def _resolve_sum_column(rows, bounds) -> dict:
    id_idx, header_row_idx = _find_label_row(rows)
    if id_idx is None:
        return {"status": "not_found"}
    start, end = bounds
    row = rows[header_row_idx] if header_row_idx < len(rows) else []
    headers = []
    for c in range(start, min(end, len(row) - 1) + 1):
        cell = row[c].strip() if c < len(row) and row[c] else ""
        if cell:
            headers.append(cell)
    letter = f"{_col_letter(start)}~{_col_letter(end)}"
    label = " · ".join(headers) if headers else letter
    return {
        "status": "ok", "id_idx": id_idx, "header_row_idx": header_row_idx,
        "start": start, "end": end, "letter": letter, "label": label,
    }


def _sum_has_data(rows, bounds) -> bool:
    return _resolve_sum_column(rows, bounds)["status"] == "ok"


def _sum_pairs_from_resolution(rows, resolution):
    id_idx = resolution["id_idx"]
    header_row_idx = resolution["header_row_idx"]
    start, end = resolution["start"], resolution["end"]

    pairs = []
    no_score = 0
    for i, row in enumerate(rows):
        if i == header_row_idx:
            continue
        if id_idx >= len(row):
            continue
        sid = row[id_idx]
        if not sid or not STUDENT_ID.fullmatch(sid):
            continue
        total = 0.0
        any_value = False
        for c in range(start, min(end, len(row) - 1) + 1):
            v = _parse_number(row[c])
            if v is not None:
                total += v
                any_value = True
        if not any_value:
            no_score += 1
            continue
        pairs.append((sid, total))
    return pairs, no_score


def _parse_sum_from_rows(rows, bounds):
    resolution = _resolve_sum_column(rows, bounds)
    if resolution["status"] != "ok":
        return None
    pairs, no_score = _sum_pairs_from_resolution(rows, resolution)
    return pairs, no_score, None


def parse_sum_columns_xlsx(path, column_range, sheet=None):
    """채점표 xlsx에서 지정 범위(예: 'E:J') 열의 숫자를 합산해 점수로 쓴다.
    시트별로 독립 처리한다(열 인덱스를 시트 간에 재사용하지 않는다).

    점수 열이 따로 없고 문항별 점수만 있는 채점표를 위한 경로다. 범위 내
    비었거나 숫자가 아닌 셀은 0으로 취급하지 않고 그냥 건너뛰며(부분 합산),
    범위 전체가 비었으면 그 행은 no_score로 집계한다. --sheet 없이 데이터가
    있는 시트가 여럿이면 parse_score_xlsx와 같은 논리로 자동 병합하거나
    멈춘다 — 라벨은 그 범위 안의 헤더 텍스트를 이어붙인 값이라, 같은 범위라도
    시트마다 다른 문항을 가리키면(열이 밀린 경우) 라벨이 달라져 멈춘다.

    반환: None(학번 열을 못 찾거나 범위 형식이 잘못됨) | {"invalid_sheet"...} |
    {"sheet_ambiguous"...}(학번 겹침) | {"label_mismatch"...}(시트마다 범위
    안의 헤더가 다름) | (pairs, no_score_count, merged_sheets).
    """
    bounds = _parse_column_range(column_range)
    if bounds is None:
        return None
    sheets = _sheets_from_xlsx(path)
    kind, payload = _pick_data_sheet(sheets, lambda rows: _sum_has_data(rows, bounds), sheet=sheet)
    if kind == "invalid_sheet":
        return {"invalid_sheet": True, "sheets": payload}
    if kind == "none":
        return None
    if kind == "ok":
        return _parse_sum_from_rows(payload, bounds)

    resolved = [(name, rows, _resolve_sum_column(rows, bounds)) for name, rows in payload]
    merge_kind = _merge_keyed_sheets(resolved, _sum_pairs_from_resolution)
    if merge_kind[0] == "id_overlap":
        return {"sheet_ambiguous": True, "sheets": merge_kind[1]}
    if merge_kind[0] == "label_mismatch":
        return {"label_mismatch": True, "sheets": merge_kind[1]}
    _, merged_pairs, total_no, _letter, _label, sheet_names = merge_kind
    return merged_pairs, total_no, sheet_names


def parse_score_paste(obj) -> dict:
    """붙여넣기 입력(점수원본.json 스키마)에서 점수/등급 쌍을 추출한다.

    교사가 채점표에서 학번·점수(또는 학번·등급) 두 열을 직접 골라 담으므로, 이
    경로에는 애초에 "점수 열 후보가 여럿이라 모호함"이라는 상태 자체가
    존재하지 않는다 — 실측에서 채점표 37개 중 20개(54.1%)가 점수 열 후보를
    정확히 하나만 내놓았는데 그 하나가 틀린 활동의 열이었고, 후보가 1개면
    _resolve_score_column의 ambiguous 분기가 아예 발동하지 않아 질문 트리거가
    원리적으로 생기지 않았다. 파일을 파싱하는 한 이 오염은 원천적으로 잡을
    수 없으므로, 교사가 이미 골라 놓은 값을 그대로 신뢰하는 것이 유일한 해법이다.

    스키마: {"항목": [{"학번": "30101", "점수": 15}, {"학번": "30102", "등급": "중"}]}.
    한 항목에는 "점수"(숫자) 또는 "등급"(문자열) 중 하나만 있어야 한다.

    반환은 항상 "status" 키를 포함한 dict다:
    - {"status": "error", "message": str}: 항목이 비어 있거나, 항목의 형식이
      올바르지 않거나(학번 누락, 점수/등급 동시 존재 또는 둘 다 부재, 타입 오류),
      파일 안에 점수 항목과 등급 항목이 섞여 있는 경우(톤 파생 규칙이 서로
      달라 하나로 통일해야 한다)
    - {"status": "ok", "mode": "score"|"grade", "pairs": [(학번, 값), ...]}
    """
    items = obj.get("항목") if isinstance(obj, dict) else None
    if not isinstance(items, list) or not items:
        return {"status": "error", "message": "붙여넣기 입력의 '항목'이 비어 있습니다."}

    score_pairs: list = []
    grade_pairs: list = []
    invalid = 0
    for it in items:
        if not isinstance(it, dict):
            invalid += 1
            continue
        sid = it.get("학번")
        has_score = "점수" in it
        has_grade = "등급" in it
        if not sid or (has_score and has_grade) or not (has_score or has_grade):
            invalid += 1
            continue
        if has_score:
            v = it["점수"]
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                invalid += 1
                continue
            score_pairs.append((str(sid), v))
        else:
            v = it["등급"]
            if not isinstance(v, str) or not v.strip():
                invalid += 1
                continue
            grade_pairs.append((str(sid), v))

    if invalid > 0:
        return {
            "status": "error",
            "message": (
                f"형식이 올바르지 않은 항목 {invalid}건이 있습니다 "
                "(학번 누락, 점수·등급 동시 존재/부재, 또는 타입 오류)."
            ),
        }
    if score_pairs and grade_pairs:
        return {
            "status": "error",
            "message": (
                f"점수 항목 {len(score_pairs)}건과 등급 항목 {len(grade_pairs)}건이 섞여 "
                "있습니다. 한 가지로 통일해 주세요(점수와 등급은 톤 파생 규칙이 다릅니다)."
            ),
        }
    if score_pairs:
        return {"status": "ok", "mode": "score", "pairs": score_pairs}
    return {"status": "ok", "mode": "grade", "pairs": grade_pairs}


def _xlsx_is_empty(path) -> bool:
    """워크북에 실제 내용(비공백 셀)이 하나도 없는지 확인한다. 시트 중 하나라도
    내용이 있으면 비어있지 않은 것으로 판정한다."""
    sheets = _sheets_from_xlsx(path)
    return not any(any(c.strip() for c in row) for _, rows in sheets for row in rows)


MAPPING_GLOB = "매핑*.json"

# 가명처리 파이프라인이 로컬에 남기는 모든 중간 산출물. 명렬(전체 학급 실명
# 원장)도 매핑표와 마찬가지로 무기한 평문으로 남으면 안 되므로 파기·잔존
# 감지 대상에 포함한다. 확인*.html(confirm-html 산출)·검수*.html(검수 화면
# 산출)은 실명을 담은 보기용 파일이라 같은 그물에 넣는다 — 스킬 폴더의
# 템플릿(tools/*.html)은 활동 폴더 밖이므로 이 글롭에 걸리지 않는다.
# 활동준비(로컬전용)는 실제 경로와 학생 연결을 담으므로 같은 파기 그물에 둔다.
SENSITIVE_GLOBS = ("매핑*.json", "명렬*.json", "관찰메모*.json", "참고메모*.json", "점수*.json",
                   "토큰본*.json", "제출자*.json", "제출자*.txt", "검수번들*.json", "검수본*.json",
                   "배분*.json", "생성계약*.json", "세특실행*.json", "세특작성*.json",
                   "세특학생묶음*.json", "토큰초안*.json", "토큰확정*.json",
                   "의미검수*.json", "실명초안*.json", "검수diff(AI용)*.json", ".review_diff_verified.json",
                   "활동준비(로컬전용)*.json", ".세특활동진행중.json", "생성입력*.json", "책정보*.json",
                   "페이지매핑*.json", "마스킹안내*.json", "전사*.json", "마스킹요약*.json",
                   "확인*.html", "검수*.html")

# 활동 폴더를 지정해도 결과·작업 폴더에 남은 민감 파일까지 찾는다.
SENSITIVE_SUBDIRS = ((), ("세특 결과",), ("세특 결과", "작업파일"), ("작업파일",))
SENSITIVE_WORK_DIRS = ("마스킹사본", "인적크롭", "스캔원본")


def save_mapping(mapping: dict, path) -> None:
    """매핑표를 로컬에 저장한다. 이 파일은 가명처리의 '추가 정보'이므로 로컬 전용이다.

    깨지면 복구 불가(토큰↔실명 대응이 사라진다)이므로 원자적으로 쓴다.
    """
    _write_json(mapping, path)


def load_mapping(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def destroy_mapping(path) -> bool:
    """지정 경로의 매핑표를 파기한다. 파기 = 파일 부존재 확인 수준."""
    path = Path(path)
    if path.exists():
        path.unlink()
        return True
    return False


def detect_stale_artifacts(dir_path) -> list:
    """이전 실행이 비정상 종료돼 남은 가명처리 중간 산출물(매핑표·명렬·관찰메모·
    점수·토큰본)을 찾는다(실행 전 점검용). 이름·학번 등 내용은 반환하지 않고
    파일 경로만 반환한다.
    """
    found: set[Path] = set()
    for parts in SENSITIVE_SUBDIRS:
        base = Path(dir_path).joinpath(*parts)
        for pattern in SENSITIVE_GLOBS:
            found.update(base.glob(pattern))
            found.update(base.glob(pattern + ".tmp"))  # 저장하다 멈춘 흔적에도 같은 내용이 있다
        for dname in SENSITIVE_WORK_DIRS:
            sub = base / dname
            if sub.is_dir():
                found.update(p for p in sub.rglob("*") if p.is_file())
    return sorted(found)


# 이전 이름 유지(하위 호환) — 매핑표만이 아니라 명렬·관찰메모·점수·토큰본 등
# 모든 민감 산출물을 함께 찾는다.
detect_stale_mapping = detect_stale_artifacts


def destroy_artifacts(dir_path) -> list[str]:
    """지정 디렉터리의 민감 산출물(매핑표·명렬·관찰메모·점수·토큰본)을 모두
    파기한다. 파기한 파일명 목록을 반환한다(이름·학번 등 내용은 출력하지 않는다).
    """
    destroyed: list[str] = []
    for path in detect_stale_artifacts(dir_path):
        path.unlink()
        destroyed.append(path.name)
    for parts in SENSITIVE_SUBDIRS:
        base = Path(dir_path).joinpath(*parts)
        for dname in SENSITIVE_WORK_DIRS:
            sub = base / dname
            if sub.is_dir():
                for child in sorted(sub.rglob("*"), reverse=True):
                    if child.is_dir():
                        try:
                            child.rmdir()
                        except OSError:
                            pass
                try:
                    sub.rmdir()
                except OSError:
                    pass
    return destroyed


# ---------------------------------------------------------------------------
# 잠금 파일 감지 — 엑셀은 파일을 여는 동안 같은 폴더에 "~$파일명" 잠금 파일을
# 만든다. 잠금이 보이면 교사가 아직 저장하지 않은 옛 저장본을 읽을 위험이
# 있으므로 경고 한 줄을 내되, 차단하지는 않는다(읽기 자체는 가능하다).
# ---------------------------------------------------------------------------

LOCK_WARNING = "이 파일이 엑셀에 열려 있습니다. 저장하셨는지 확인해 주세요."


def _warn_if_excel_lock(path) -> None:
    path = Path(path)
    try:
        if path.with_name("~$" + path.name).exists():
            print(LOCK_WARNING)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 구조 지문 — "어느 파일·버전이 진본인가"는 CLI fail-closed가 작동하지 않는
# 유일한 계층이다(백업본 오선택·작년 파일·미저장 엑셀). 확정한 파일명과 구조
# (시트명 목록·헤더행 해시·인원수)를 활동프로파일에 기록해 두고, 다음 실행에서
# 대조해 불일치면 멈춘다. 지문에는 실명·학번이 절대 들어가지 않는다 — 헤더
# 행(열 이름)만 해시하고, 나머지는 집계값이다.
# ---------------------------------------------------------------------------

def _structure_fingerprint(path, roster: dict) -> dict:
    """명단 파일의 구조 지문을 만든다: 시트명 목록·헤더행 해시·인원수."""
    import hashlib

    path = Path(path)
    시트명: list[str] = []
    header_lines: list[str] = []
    if path.suffix.lower() == ".xlsx":
        sheet_list = _sheets_from_xlsx(path)
    else:
        sheet_list = [("", _rows_from_text(path))]
    for name, rows in sheet_list:
        시트명.append(name)
        _, _, _, header_row_idx = _find_header_indices(rows)
        if 0 <= header_row_idx < len(rows):
            header_lines.append("\t".join(rows[header_row_idx]))
    digest = hashlib.sha256("\n".join(header_lines).encode("utf-8")).hexdigest()[:16]
    return {
        "시트명": 시트명,
        "헤더행해시": digest,
        "인원수": len(roster.get("students", [])),
    }


def _fingerprint_diffs(profile: dict, file_name: str, fingerprint: dict) -> list[str]:
    """기록된 지문과 이번 실행을 대조해 사람이 읽을 차이 목록을 만든다.

    빈 목록이면 일치. 파일명·학생 이름이 아닌 시트명은 출력해도 되고,
    인원수는 집계값이라 안전하다.
    """
    recorded = profile.get("구조지문")
    if not isinstance(recorded, dict):
        return []
    diffs: list[str] = []
    old_file = profile.get("명단파일")
    if old_file and old_file != file_name:
        diffs.append(f"명단 파일이 지난번과 다릅니다: {old_file} → {file_name}.")
    old_n = recorded.get("인원수")
    new_n = fingerprint["인원수"]
    if old_n is not None and old_n != new_n:
        diffs.append(f"인원수가 {old_n}명→{new_n}명으로 달라졌습니다.")
    old_sheets = recorded.get("시트명")
    if old_sheets is not None and list(old_sheets) != fingerprint["시트명"]:
        diffs.append(
            "시트 구성이 달라졌습니다: "
            f"{', '.join(old_sheets) or '(없음)'} → {', '.join(fingerprint['시트명']) or '(없음)'}."
        )
    if recorded.get("헤더행해시") and recorded["헤더행해시"] != fingerprint["헤더행해시"]:
        diffs.append("표의 머리글(열 구성)이 지난번과 다릅니다.")
    return diffs


# ---------------------------------------------------------------------------
# 클립보드 리더 — 비상구 전용. 종이 사진·스캔처럼 파일로 만들 수 없는 원본에서만
# 쓴다(기본 경로는 언제나 파일이다). tkinter는 쓰지 않는다 — 탐색기에서 파일을
# 복사한 클립보드(CF_HDROP)를 파일 경로 문자열로 돌려줘 "1행 인식"이라는 조용한
# 실패를 만든다. ctypes CF_UNICODETEXT는 그때 정직하게 NO_TEXT로 실패한다.
# 읽은 직후 클립보드를 비운다 — 실명 표가 클립보드에 남아 Win+V 히스토리나
# 대화창 Ctrl+V로 흘러가는 시간을 줄이기 위해서다.
# ---------------------------------------------------------------------------

def _read_clipboard_windows():
    import ctypes
    import time

    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    # 64비트 Windows에서 반환형을 지정하지 않으면 핸들·포인터가 32비트로
    # 잘려(기본 restype=c_int) GlobalLock이 엉뚱한 주소를 받는다 — 실측에서
    # access violation으로 재현됐다. 반드시 c_void_p로 선언한다.
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

    opened = False
    for _ in range(10):
        if user32.OpenClipboard(None):
            opened = True
            break
        # 엑셀이 다중 선택을 클립보드에 쓰는 직후에는 점유 경합이 실제로
        # 일어난다(실측 재시도 1회 발생) — 재시도 없이 만들면 간헐적으로
        # "비었다"는 거짓 응답이 나온다.
        time.sleep(0.05)
    if not opened:
        return ("BUSY", None)
    try:
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ("NO_TEXT", None)
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ("NO_TEXT", None)
        ptr = kernel32.GlobalLock(ctypes.c_void_p(handle))
        if not ptr:
            return ("NO_TEXT", None)
        try:
            text = ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(ctypes.c_void_p(handle))
        # 읽은 직후, 같은 OpenClipboard 안에서 비운다.
        user32.EmptyClipboard()
        return ("OK", text)
    finally:
        user32.CloseClipboard()


def _read_clipboard_macos():
    import subprocess as sp

    try:
        proc = sp.run(["pbpaste"], capture_output=True, timeout=10)
    except (OSError, sp.TimeoutExpired):
        return ("UNSUPPORTED", None)
    text = proc.stdout.decode("utf-8", errors="replace")
    if not text.strip():
        return ("NO_TEXT", None)
    try:
        sp.run(["pbcopy"], input=b"", timeout=10)  # 읽은 직후 비운다
    except (OSError, sp.TimeoutExpired):
        pass
    return ("OK", text)


def _read_clipboard_text():
    """(상태, 본문)을 돌려준다. 상태: OK | NO_TEXT | BUSY | UNSUPPORTED.

    OK일 때는 이미 클립보드를 비운 뒤다.
    """
    if sys.platform == "win32":
        return _read_clipboard_windows()
    if sys.platform == "darwin":
        return _read_clipboard_macos()
    return ("UNSUPPORTED", None)


_COMMA_NUMBER = re.compile(r"\d{1,3}(,\d{3})+")


def _normalize_clipboard_cell(cell: str) -> str:
    """엑셀이 표시 문자열 그대로 보내는 결함을 걷어낸다.

    - 셀 안 줄바꿈(Alt+Enter)은 큰따옴표 + 생 개행으로 온다 — 개행을 제거해
      한 학생이 한 행으로 남게 한다.
    - 숫자 서식(#,##0)이 섞이면 학번이 '30,101'로 온다 — 쉼표 구분 숫자면
      쉼표를 걷어낸다(이름 등 일반 텍스트는 건드리지 않는다).
    """
    cell = re.sub(r"[\r\n]+", "", cell or "").strip()
    if _COMMA_NUMBER.fullmatch(cell):
        return cell.replace(",", "")
    return cell


def _rows_from_clipboard_text(text: str) -> list:
    """클립보드 본문(셀=탭, 행=CRLF)을 행 목록으로 만든다.

    생 split("\\n") 금지 — 셀 안 줄바꿈이 인용된 입력에서 한 학생이 두 행이
    된다. csv.reader가 큰따옴표 규칙까지 정확히 처리한다.
    """
    import csv
    import io

    rows = []
    for record in csv.reader(io.StringIO(text), delimiter="\t"):
        cells = [_normalize_clipboard_cell(c) for c in record]
        if any(cells):
            rows.append(cells)
    return rows


def _clipboard_streak_path(out_path) -> Path:
    """연속 빈 클립보드 횟수를 기억하는 표시 파일 경로(산출 폴더 옆, 내용 없음)."""
    return Path(out_path).resolve().parent / ".클립보드빈횟수"


def _report_clipboard_failure(status: str, out_path, what: str) -> None:
    """빈/점유 클립보드를 사람이 읽을 문장으로 알린다. 2회 연속 비면 재시도
    루프 대신 학교 보안 프로그램 가능성을 안내한다(입력방식-결론 §4)."""
    if status == "BUSY":
        print("다른 프로그램이 클립보드를 쓰고 있어 읽지 못했습니다. 잠시 후 다시 복사해 주세요.")
        return
    if status == "UNSUPPORTED":
        print("이 환경에서는 클립보드를 읽을 수 없습니다. 파일로 저장해서 다시 시도해 주세요.")
        return
    marker = _clipboard_streak_path(out_path)
    print(f"클립보드에 표가 보이지 않습니다. 엑셀에서 {what} 열을 긁어 Ctrl+C 하신 뒤 다시 말씀해 주세요.")
    if marker.exists():
        print(
            "두 번 연속 비어 있습니다 — 학교 보안 프로그램일 수 있습니다. "
            "이 경우 클립보드 대신 파일 저장 경로를 사용해 주세요."
        )
    else:
        try:
            marker.write_text("", encoding="utf-8")
        except OSError:
            pass


def _clear_clipboard_streak(out_path) -> None:
    marker = _clipboard_streak_path(out_path)
    try:
        if marker.exists():
            marker.unlink()
    except OSError:
        pass


def _score_pairs_from_clipboard_rows(rows):
    """클립보드 표에서 (학번, 점수) 쌍을 뽑는다.

    학번 열은 다섯 자리 숫자가 가장 많이 나오는 열로 정한다. 점수 열은 남은
    숫자 열이 정확히 하나일 때만 자동 채택한다 — 엑셀은 Ctrl 비인접 선택을
    외접 사각형으로 펴서 고르지 않은 열까지 딸려 보내므로(실측), 숫자 열이
    여럿이면 조용히 하나를 고르지 않고 멈춰야 한다.

    반환: ("ok", pairs, no_score) | ("no_id",) | ("no_score_col",)
          | ("ambiguous", 숫자열개수)
    """
    if not rows:
        return ("no_id",)
    width = max(len(r) for r in rows)

    def cell(row, j):
        return row[j] if j < len(row) else ""

    id_counts = [sum(1 for r in rows if STUDENT_ID.fullmatch(cell(r, j))) for j in range(width)]
    best = max(id_counts) if id_counts else 0
    if best == 0:
        return ("no_id",)
    id_col = id_counts.index(best)

    data_rows = [r for r in rows if STUDENT_ID.fullmatch(cell(r, id_col))]
    numeric_cols = []
    for j in range(width):
        if j == id_col:
            continue
        if any(_parse_number(cell(r, j)) is not None for r in data_rows):
            numeric_cols.append(j)
    if not numeric_cols:
        return ("no_score_col",)
    if len(numeric_cols) > 1:
        return ("ambiguous", len(numeric_cols))

    score_col = numeric_cols[0]
    pairs = []
    no_score = 0
    seen = set()
    for r in data_rows:
        sid = cell(r, id_col)
        if sid in seen:
            continue
        seen.add(sid)
        score = _parse_number(cell(r, score_col))
        if score is None:
            no_score += 1
            continue
        pairs.append((sid, score))
    return ("ok", pairs, no_score)


# ---------------------------------------------------------------------------
# CLI — 명렬(실명·학번)이 LLM 컨텍스트로 들어가지 않도록, 에이전트는 이 CLI를
# subprocess로 실행하고 stdout의 요약(인원수·건수)만 읽는다.
# stdout/stderr에는 이름·학번을 절대 출력하지 않는다 — 이 계약이 기능의 전부다.
# ---------------------------------------------------------------------------

def _read_json(path):
    # utf-8-sig: 교사가 명렬.json/활동프로파일.json 등을 메모장에서 열어 다시
    # 저장하면 BOM이 붙는다 — 붙어 있으면 제거하고, 없으면 그대로 읽는다.
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def _open_private(path):
    """민감 파일을 소유자 전용 권한(0o600)으로 만들어 여는 텍스트 쓰기 헬퍼.

    일반 open(..., "w")은 POSIX(macOS/Linux)에서 umask 기본값 기준 0644가 되어
    같은 컴퓨터의 다른 계정이 명렬·매핑표를 읽을 수 있다. os.open에 0o600을
    직접 주면 파일이 생기는 순간부터 소유자만 읽고 쓴다. Windows에서는 mode
    비트가 무시되지만 사용자 프로필 폴더의 ACL이 이미 계정별로 보호하므로
    그대로 두면 된다. O_CREAT의 mode는 신규 생성에만 적용되므로 — 구버전이
    0644로 만든 확인.html을 다시 쓰거나, 크래시가 남긴 0644짜리 .tmp 잔재를
    _write_json이 재사용하는 경우 — 기존 파일·잔존 tmp의 낡은 권한을 열린
    fd에 대한 fchmod로 0o600으로 좁힌다(Windows엔 fchmod가 없어 건너뛴다).
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    return os.fdopen(fd, "w", encoding="utf-8")


def _write_json(obj, path) -> None:
    """임시 파일에 쓰고 원자적으로 교체한다.

    절단 쓰기(open "w")는 쓰는 도중 죽으면 파일을 반쯤 남긴다. 매핑표가 그렇게
    깨지면 토큰을 실명으로 되돌릴 방법이 사라져 그 활동의 산출물이 통째로
    쓸모없어진다 — 되돌릴 수 없는 손실이라 원자적 저장이 맞다.

    임시 파일은 _open_private로 0o600으로 만든다 — os.replace는 임시 파일의
    권한을 그대로 넘기므로 최종 파일도 0o600이 된다(예전에 0644로 만들어진
    파일도 다시 쓰는 순간 좁혀진다).
    """
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with _open_private(tmp) as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    _replace(tmp, path)


def _replace(tmp: Path, path: Path) -> None:
    """윈도우는 다른 곳에서 읽는 중인 파일을 바꾸지 못하므로 잠깐 기다려 다시 한다.

    끝내 못 바꾸면 임시 파일을 남기지 않는다(학생 자료가 들어 있다).
    """
    import time
    for wait in (0.02, 0.05, 0.1, 0.2, 0.4, 0):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not wait:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(wait)


def _apply_roster_profile(input_path, profile_path, roster) -> int:
    """활동프로파일에 명단 파일·구조 지문을 기록하고, 기록이 있으면 대조한다.

    불일치면 exit 1 — 명렬.json을 새로 쓰기 전에 호출해야 낡은 지문과 다른
    명단이 조용히 하류로 흐르지 않는다(fail-closed). 프로파일의 다른 키
    (활동명·목표바이트 등)는 그대로 보존한다.
    """
    profile_path = Path(profile_path)
    profile: dict = {}
    if profile_path.exists():
        try:
            loaded = _read_json(profile_path)
        except (OSError, ValueError):
            print("활동프로파일을 읽지 못해 구조 지문을 대조할 수 없습니다. 파일이 온전한지 확인해 주세요.")
            return 1
        if isinstance(loaded, dict):
            profile = loaded

    file_name = Path(input_path).name
    fingerprint = _structure_fingerprint(input_path, roster)
    diffs = _fingerprint_diffs(profile, file_name, fingerprint)
    if diffs:
        print("중단: 지난번에 확정한 명단 파일과 다릅니다.")
        for diff in diffs:
            print(f"  - {diff}")
        print(
            "일부러 바꾸신 것이면(전입·전출, 파일 교체 등) 활동프로파일의 '구조지문'을 "
            "지운 뒤 다시 실행해 주세요."
        )
        return 1

    first_time = "구조지문" not in profile
    profile["명단파일"] = file_name
    profile["구조지문"] = fingerprint
    _write_json(profile, profile_path)
    if first_time:
        print("활동프로파일에 명단 파일과 구조 지문을 기록했습니다. 다음부터는 자동으로 대조합니다.")
    else:
        print("지난번과 같은 명단 파일·구조입니다(구조 지문 일치).")
    return 0


def _cmd_roster(args) -> int:
    clipboard = getattr(args, "clipboard", False)
    if clipboard and args.input:
        print("--clipboard와 파일 경로는 함께 쓸 수 없습니다. 하나만 지정해 주세요.")
        return 1
    if clipboard and args.profile:
        print("--clipboard는 --profile과 함께 쓸 수 없습니다(클립보드 입력에는 대조할 파일 지문이 없습니다).")
        return 1
    if not clipboard and not args.input:
        print("명단 파일 경로를 지정하거나 --clipboard 로 클립보드 입력(비상구)을 사용해 주세요.")
        return 1

    if clipboard:
        status, text = _read_clipboard_text()
        if status != "OK" or not (text or "").strip():
            _report_clipboard_failure("NO_TEXT" if status == "OK" else status, args.out, "학번·이름 두")
            return 1
        _clear_clipboard_streak(args.out)
        roster = _roster_from_sheets([("", _rows_from_clipboard_text(text))], "클립보드")
    else:
        _warn_if_excel_lock(args.input)
        roster = detect_roster(args.input)

    n = len(roster.get("students", []))
    if n == 0:
        읽기오류 = roster.get("읽기오류")
        if 읽기오류:
            # 0명의 원인을 밝히지 않으면 손상·미지원·빈 표가 구별되지 않는다.
            print(f"명렬 인식: 0명. 파일을 읽지 못했습니다 — {읽기오류}")
        else:
            print("명렬 인식: 0명. 학번·이름 두 열이 있는 표(엑셀) 또는 '학번 이름' 형식의 "
                  "텍스트로 다시 붙여넣어 주세요.")
        return 1

    if args.profile:
        rc = _apply_roster_profile(args.input, args.profile, roster)
        if rc != 0:
            return rc

    _write_json(roster, args.out)
    print(f"명렬 인식: {n}명 (방식: {roster.get('방식', '?')}). 이름은 출력하지 않습니다.")
    시트합침 = roster.get("시트합침")
    if 시트합침:
        print(f"{len(시트합침)}개 시트를 합쳐 {n}명 인식했습니다.")
    if roster.get("성이름결합"):
        print("성 열과 이름 열을 합쳐 전체 이름으로 사용합니다.")
    duplicate = roster.get("중복", 0)
    if duplicate > 0:
        print(f"경고: 학번 중복으로 {duplicate}개 행을 채택하지 않았습니다. "
              f"원본의 학생 수가 {n}명이 맞는지 확인해 주세요.")
    for reason in roster.get("확인사유", []):
        print(f"확인필요: {reason}")
    skipped = roster.get("건너뜀", 0)
    if skipped > 0:
        msg = f"경고: {skipped}개 행을 건너뛰었습니다(학번 또는 이름이 비어 있음). 명단을 확인해 주세요."
        if roster.get("상태표기건너뜀", 0) > 0:
            msg += " (상태 표기 행 포함)"
        print(msg)
    short = count_short_names(roster)
    if short > 0:
        print(
            f"경고: 1자 이름 {short}건이 명렬에 있습니다. 본문에서 안전하게 가릴 수 없어"
            "(일반명사 충돌) mask/memo 단계에서 저장이 차단됩니다. 명렬의 이름 열을 성이 "
            "포함된 전체 이름으로 고쳐 주세요(성·이름이 분리된 명렬이면 합쳐 주세요)."
        )
    return 0


def _load_submitted_ids(args, roster: dict) -> list[str]:
    if getattr(args, "submitted_all", False):
        return [str(s.get("학번", "")) for s in roster.get("students", []) if s.get("학번")]
    if getattr(args, "submitted_from_answers", None):
        ans_path = Path(args.submitted_from_answers)
        result = parse_memo_xlsx(ans_path, sheet=getattr(args, "sheet", None), aliases=ANSWER_HEADER_ALIASES)
        if result is None or isinstance(result, dict):
            raise ValueError("답안 xlsx에서 제출자 학번을 추출하지 못했습니다(학번·본문 열과 시트를 확인하세요).")
        pairs, _ = result
        return [str(sid).strip() for sid, body in pairs if str(sid).strip() and str(body).strip()]
    if args.submitted:
        return [s.strip() for s in args.submitted.split(",") if s.strip()]
    with open(args.submitted_from, encoding="utf-8-sig") as f:
        return [line.strip() for line in f if line.strip()]


def _cmd_issue(args) -> int:
    roster = _read_json(args.roster)
    submitted_ids = _load_submitted_ids(args, roster)
    existing = None
    if Path(args.out).exists():
        existing = _read_json(args.out)
    mapping = issue_tokens(roster, submitted_ids, existing=existing)
    _write_json(mapping, args.out)
    total = len(roster.get("students", []))
    issued = len(mapping.get("map", {}))
    not_issued = max(total - issued, 0)
    print(f"토큰 발급: 제출자 {issued}명, 미발급(미제출) {not_issued}명.")
    return 0


def _cmd_mask(args) -> int:
    data = _read_json(args.input)
    roster = _read_json(args.roster)
    mapping = _read_json(args.mapping)

    short = count_short_names(roster)
    if short > 0:
        # 이 시점 이후로는 어떤 처리도 진행하지 않는다 — 결정론적 검사이므로
        # 데이터를 열어보지 않고도(값은 출력하지 않고) 바로 판단할 수 있다.
        print(SHORT_NAME_BLOCK_MESSAGE.format(n=short))
        return 1

    items = data.get("items", [])
    missing = sum(
        1 for item in items
        if mapping.get("map", {}).get(str(item.get("학번", ""))) is None
    )
    if missing > 0:
        # 학번 값 자체는 출력하지 않는다(계약 유지) — 건수만으로 원인을 짚어준다.
        # 명렬 인식 단계에서 이름 형식 오탐으로 학생이 누락됐을 가능성을 안내한다.
        print(
            f"가명화 중단: 매핑(토큰)이 없는 학번 {missing}건. "
            "명렬 인식에서 누락되었을 수 있습니다 — roster 출력의 인원수를 확인하세요."
        )
        return 1

    out_items = []
    total_warnings = 0
    for item in items:
        sid = str(item.get("학번", ""))
        token = mapping["map"][sid]
        text, warnings = pseudonymize_text(item.get("본문", ""), roster, mapping, owner_id=sid)
        total_warnings += len(warnings)
        out_items.append({"토큰": token, "본문": text})

    leak_count = 0
    for item in out_items:
        issues = scan_leak(item["본문"], roster, scope="본문")
        leak_count += sum(1 for level, code, _ in issues if level == "FAIL" and code == "ID_LEAK")

    if leak_count > 0:
        print(f"가명화 중단: 학번 유출 {leak_count}건이 발견되어 저장하지 않았습니다.")
        return 1

    _write_json({"items": out_items}, args.out)
    print(f"가명화: {len(out_items)}건 처리, 본문 이름 치환 경고 {total_warnings}건, 학번 유출 0건.")
    # 경고가 0건이어도 "탐지 한계 = 0건 = 안전"으로 오인되면 안 되므로 매번 출력한다.
    print(DETECTION_LIMIT_WARNING)
    return 0


def _sheet_error_message(result):
    """parse_memo_xlsx/parse_score_xlsx 등의 시트 선택 오류 반환값을 안내 문구로
    바꾼다. 시트 관련 오류가 아니면 None(호출부가 기존 처리를 계속하게 한다).

    데이터가 있는 시트가 여럿이어도 학번이 겹치지 않고 라벨이 같으면 호출부가
    이미 자동으로 합쳐 정상 반환했을 것이므로, 여기 도달하는 두 경우는 진짜
    확인이 필요한 경우뿐이다: 학번이 겹쳐 병합이 안전하지 않거나(sheet_ambiguous),
    시트마다 같은 열이 다른 의미를 가리키거나(label_mismatch)."""
    if not isinstance(result, dict):
        return None
    if result.get("invalid_sheet"):
        lines = ["지정한 시트를 찾을 수 없습니다. 유효한 시트명:"]
        lines.extend(f"  {name}" for name in result["sheets"])
        return "\n".join(lines)
    if result.get("sheet_ambiguous"):
        names = result["sheets"]
        lines = [
            f"시트 간 학번이 겹쳐 {len(names)}개 시트를 자동으로 합칠 수 없습니다. "
            "--sheet 로 지정해 주세요."
        ]
        lines.extend(f"  {name}" for name in names)
        lines.append(f"예: --sheet {names[0]}")
        return "\n".join(lines)
    if result.get("label_mismatch"):
        entries = result["sheets"]
        letters = {e["letter"] for e in entries}
        if len(letters) == 1:
            headline = f"시트마다 {next(iter(letters))}열의 의미가 다릅니다. --sheet 로 지정해 주세요."
        else:
            headline = "시트마다 열의 의미가 다릅니다. --sheet 로 지정해 주세요."
        lines = [headline]
        lines.extend(f"  {e['sheet']}  {e['letter']}열 — {e['label']}" for e in entries)
        return "\n".join(lines)
    return None


def _cmd_memo(args) -> int:
    """교사 관찰 메모(파일)를 토큰화한다.

    대화창에 실명·학번을 입력하는 채널을 원천 차단하기 위한 명령이다 — 메모는
    반드시 파일(채점표의 메모 열 또는 별도 텍스트)로 받고, 여기서 토큰화한 뒤에만
    에이전트에게 결과 파일을 넘긴다.
    """
    roster = _read_json(args.roster)
    mapping = _read_json(args.mapping)

    short = count_short_names(roster)
    if short > 0:
        print(SHORT_NAME_BLOCK_MESSAGE.format(n=short))
        return 1

    input_path = Path(args.input)
    suffix = input_path.suffix.lower()
    merged_sheets = None
    if suffix == ".xlsx":
        if _xlsx_is_empty(input_path):
            print("메모 파일이 비어 있습니다.")
            return 1
        result = parse_memo_xlsx(input_path, sheet=args.sheet, column=getattr(args, "column", None))
        sheet_error = _sheet_error_message(result)
        if sheet_error is not None:
            print(sheet_error)
            return 1
        if result is None:
            if getattr(args, "column", None):
                print(f"지정한 메모 열('{args.column}')을 찾지 못했습니다.")
            else:
                print("메모 열 헤더를 '관찰 메모'로 지정해 주세요")
            return 1
        pairs, merged_sheets = result
    elif suffix in (".txt", ".md"):
        # utf-8-sig로 먼저 읽어 BOM 유무와 무관하게 "완전히 비었는지"를 정확히 판정한다.
        raw = input_path.read_text(encoding="utf-8-sig", errors="replace")
        if not raw.strip():
            print("메모 파일이 비어 있습니다.")
            return 1
        pairs = parse_memo_text(input_path)
    else:
        print("지원하지 않는 입력 형식입니다. xlsx 또는 txt/md 파일을 사용해 주세요.")
        return 1

    if not pairs:
        print(
            "메모를 한 건도 읽지 못했습니다. 텍스트 파일은 '학번: 메모' 형식인지, "
            "엑셀은 메모 열 헤더가 '관찰 메모'인지 확인해 주세요."
        )
        return 1

    out_items = []
    excluded = 0
    total_warnings = 0
    for sid, memo in pairs:
        token = mapping.get("map", {}).get(str(sid))
        if token is None:
            excluded += 1
            continue
        text, warnings = pseudonymize_text(memo, roster, mapping, owner_id=str(sid))
        total_warnings += len(warnings)
        out_items.append({"토큰": token, "메모": text})

    leak_count = 0
    for item in out_items:
        issues = scan_leak(item["메모"], roster, scope="본문")
        leak_count += sum(1 for level, code, _ in issues if level == "FAIL" and code == "ID_LEAK")

    if leak_count > 0:
        print(f"관찰 메모 중단: 학번 유출 {leak_count}건이 발견되어 저장하지 않았습니다.")
        return 1

    _write_json({"items": out_items}, args.out)

    merge_note = f" ({len(merged_sheets)}개 시트 합침)" if merged_sheets else ""

    if not out_items:
        # 후보는 있었으나 전부 매핑에 없는 학번(=미제출자)이라 제외된 경우.
        # 형식 오류로 인한 0건과 구분되도록 경고를 명확히 한다.
        print(f"수집 0건{merge_note} — 읽은 메모 {excluded}건이 모두 매핑에 없는 학번입니다(미제출자 확인 필요).")
        return 0

    print(
        f"관찰 메모: {len(out_items)}건 수집{merge_note}({excluded}건은 매핑 없음으로 제외). "
        f"본문 이름 치환 경고 {total_warnings}건, 학번 유출 0건."
    )
    return 0


def _cmd_answers(args) -> int:
    """학번·본문 열이 이미 있는 답안 xlsx(예: OCR 결과 종합본)를 바로 토큰화한다.

    개별 파일이 아니라 반 전체가 한 표(학번/이름/본문 열)로 정리된 답안을
    별도 원본 JSON 중간 산출물 없이 곧장 토큰본으로 만들기 위한 명령이다.
    mask와 달리 원본 xlsx를 입력으로 받아 에이전트가 raw 답안 파일을 직접
    열 필요를 없앤다 — 여기서 토큰화한 결과만 넘긴다.
    """
    roster = _read_json(args.roster)
    mapping = _read_json(args.mapping)

    short = count_short_names(roster)
    if short > 0:
        print(SHORT_NAME_BLOCK_MESSAGE.format(n=short))
        return 1

    input_path = Path(args.input)
    if _looks_like_legacy_xls(input_path):
        print(f"구형 .xls 파일입니다. 엑셀에서 '{input_path.name}'을 xlsx로 다시 저장해 주세요.")
        return 1
    if input_path.suffix.lower() != ".xlsx":
        print("지원하지 않는 입력 형식입니다. xlsx 파일을 사용해 주세요.")
        return 1
    if _xlsx_is_empty(input_path):
        print("답안 파일이 비어 있습니다.")
        return 1

    result = parse_memo_xlsx(input_path, sheet=args.sheet, aliases=ANSWER_HEADER_ALIASES)
    sheet_error = _sheet_error_message(result)
    if sheet_error is not None:
        print(sheet_error)
        return 1
    if result is None:
        print(f"답안 본문 열 헤더를 {sorted(ANSWER_HEADER_ALIASES)} 중 하나로 지정해 주세요")
        return 1
    pairs, merged_sheets = result

    title_by_sid: dict[str, str] = {}
    title_col = getattr(args, "title_column", None)
    if title_col:
        t_res = parse_memo_xlsx(input_path, sheet=args.sheet, column=title_col)
        if isinstance(t_res, tuple):
            for sid, title in t_res[0]:
                if str(title).strip():
                    title_by_sid[str(sid)] = str(title).strip()

    if not pairs:
        print(
            "답안을 한 건도 읽지 못했습니다. 답안 본문 열 헤더가 "
            f"{sorted(ANSWER_HEADER_ALIASES)} 중 하나인지 확인해 주세요."
        )
        return 1

    out_items = []
    excluded = 0
    total_warnings = 0
    class_by_sid = {str(s.get("학번")): str(s.get("반") or "").strip() for s in roster.get("students", [])}
    for sid, body in pairs:
        token = mapping.get("map", {}).get(str(sid))
        if token is None:
            excluded += 1
            continue
        title = title_by_sid.get(str(sid), "")
        full_body = f"[제목] {title}\n\n{body}" if title else body
        text, warnings = pseudonymize_text(full_body, roster, mapping, owner_id=str(sid))
        total_warnings += len(warnings)
        out_items.append({"토큰": token, "본문": text,
                          **({"반": class_by_sid[str(sid)]} if class_by_sid.get(str(sid)) else {})})

    leak_count = 0
    for item in out_items:
        issues = scan_leak(item["본문"], roster, scope="본문")
        leak_count += sum(1 for level, code, _ in issues if level == "FAIL" and code == "ID_LEAK")

    if leak_count > 0:
        print(f"답안 처리 중단: 학번 유출 {leak_count}건이 발견되어 저장하지 않았습니다.")
        return 1

    existing = None
    out_path = Path(args.out)
    if out_path.exists():
        existing = _read_json(out_path)
    if existing and existing.get("items"):
        merged = {item["토큰"]: item for item in existing["items"]}
        for item in out_items:
            merged[item["토큰"]] = item
        out_items = list(merged.values())

    _write_json({"items": out_items}, args.out)

    merge_note = f" ({len(merged_sheets)}개 시트 합침)" if merged_sheets else ""

    if not out_items:
        print(f"수집 0건{merge_note} — 읽은 답안 {excluded}건이 모두 매핑에 없는 학번입니다(미제출자 확인 필요).")
        return 0

    print(
        f"답안 토큰화: {len(out_items)}건 처리{merge_note}({excluded}건은 매핑 없음으로 제외). "
        f"본문 이름 치환 경고 {total_warnings}건, 학번 유출 0건."
    )
    print(DETECTION_LIMIT_WARNING)
    return 0


def _to_json_number(v: float):
    """정수값이면 int로, 아니면 float 그대로 저장한다(15.0 -> 15, 15.5 -> 15.5)."""
    return int(v) if float(v).is_integer() else v


def _format_score_label(v) -> str:
    """분포 출력용 점수 표기(정수는 소수점 없이)."""
    return str(int(v)) if float(v).is_integer() else str(v)


def _parse_element_column_specs(specs) -> tuple[list[tuple[str, str]], str | None]:
    """`평가요소=열` 반복 인자를 검증해 (이름, 열) 목록으로 바꾼다."""
    parsed: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in specs or []:
        if not isinstance(raw, str) or "=" not in raw:
            return [], "--element-column은 '평가요소=열' 형식이어야 합니다(예: 해석=C)."
        name, column = (part.strip() for part in raw.split("=", 1))
        if not name or not column:
            return [], "--element-column의 평가요소 이름과 열은 비울 수 없습니다."
        if name in seen:
            return [], f"--element-column 평가요소 이름이 중복되었습니다: {name}"
        seen.add(name)
        parsed.append((name, column))
    return parsed, None


def _resolve_explicit_score_pairs(input_path, column, sheet=None):
    """명시한 한 점수 열을 읽고 공통 오류 문구와 함께 반환한다."""
    result = parse_score_xlsx(input_path, column=column, sheet=sheet)
    sheet_error = _sheet_error_message(result)
    if sheet_error is not None:
        return None, sheet_error
    if result is None:
        return None, f"'{column}' 점수 열을 찾을 수 없습니다. 열 문자나 헤더 이름을 확인해 주세요."
    if isinstance(result, dict) and result.get("ambiguous"):
        return None, f"'{column}' 지정으로 점수 열을 하나로 확정하지 못했습니다. 열 문자를 사용해 주세요."
    pairs, no_score, letter, label, merged_sheets = result
    display = f"{letter} — {label}"
    if merged_sheets:
        display += f", {len(merged_sheets)}개 시트 합침"
    return {str(sid): score for sid, score in pairs}, (display, no_score)


def _cmd_score_elements(args, mapping, input_path) -> int:
    """문항·평가요소별 점수 열을 토큰별 `요소점수`로 수집한다."""
    specs, error = _parse_element_column_specs(args.element_column)
    if error:
        print(error)
        return 1

    element_scores: dict[str, dict[str, float]] = {}
    labels: list[dict] = []
    for name, column in specs:
        pairs, meta = _resolve_explicit_score_pairs(input_path, column, sheet=args.sheet)
        if pairs is None:
            print(meta)
            return 1
        display, no_score = meta
        labels.append({"이름": name, "열": display})
        for sid, score in pairs.items():
            element_scores.setdefault(sid, {})[name] = score

    totals = None
    total_label = None
    if args.column:
        totals, meta = _resolve_explicit_score_pairs(input_path, args.column, sheet=args.sheet)
        if totals is None:
            print(meta)
            return 1
        total_label, _ = meta

    out_items = []
    excluded_unmapped = 0
    for sid in sorted(element_scores):
        token = mapping.get("map", {}).get(sid)
        if token is None:
            excluded_unmapped += 1
            continue
        item = {
            "토큰": token,
            "요소점수": {
                name: _to_json_number(value)
                for name, value in element_scores[sid].items()
            },
        }
        if totals is not None and sid in totals:
            item["점수"] = _to_json_number(totals[sid])
        out_items.append(item)

    payload = {"items": out_items, "평가요소": labels}
    if total_label:
        payload["총점열"] = total_label
    _write_json(payload, args.out)
    print(
        f"요소별 점수 수집: {len(out_items)}명(평가요소 {len(labels)}개). "
        f"제외: 매핑 없음 {excluded_unmapped}건."
    )
    return 0


def _cmd_score(args) -> int:
    """채점표(파일)의 점수를 토큰화한다.

    채점표를 에이전트가 직접 열지 않도록 하기 위한 명령이다 — 학번·이름이 함께
    있는 채점표 원본 대신, 이 CLI가 산출한 토큰↔점수(점수.json)만 에이전트에게
    넘긴다. 톤 등급은 이 산출물의 점수를 교사와 정한 구간표에 적용해 파생한다.

    --column/--grade-column/--sum-columns는 상호 배타다. 다중 헤더 채점표(예:
    문항별 소제목이 병합된 표)에서 점수 열 후보가 여럿이면(예: 소설 비평하기
    점수, 시 비평하기 점수, 총점) 조용히 하나를 고르지 않고 exit 1로 멈춘 뒤
    선택지를 제시한다 — 오선택은 반 전체의 톤 등급을 조용히 틀리게 만든다.

    --paste는 이 fail-closed 로직 자체를 우회하는 별도 입력 경로다
    (점수원본.json). 실측에서 채점표 37개 중 20개(54.1%)가 점수
    열 후보를 정확히 하나만 내놓았는데 그 하나가 틀린 열이었다 — 후보가 1개면
    모호성이 감지되지 않아 질문 트리거가 원리적으로 생기지 않으므로, 교사가
    화면에서 학번·점수 두 열을 직접 골라 붙여넣은 값을 그대로 신뢰하는 것이
    유일한 해법이다. --paste가 주어지면 xlsx를 열지 않고, 위치 인자(input)도
    필요 없다. --column/--grade-column/--sum-columns/--sheet와는 함께 쓸 수 없다
    (열 해석·시트 병합은 애초에 xlsx 경로에서만 의미가 있는 개념이기 때문이다).
    """
    clipboard = getattr(args, "clipboard", False)
    if clipboard:
        if any([args.input, args.paste, args.column, args.grade_column, args.sum_columns,
                args.element_column, args.sheet]):
            print(
                "--clipboard는 파일 경로나 --paste/--column/--grade-column/--sum-columns/"
                "--sheet와 함께 쓸 수 없습니다."
            )
            return 1
        mapping = _read_json(args.mapping)
        return _cmd_score_clipboard(args, mapping)

    if args.paste:
        if any([args.column, args.grade_column, args.sum_columns, args.element_column, args.sheet]):
            print(
                "--paste는 --column/--grade-column/--sum-columns/--sheet와 함께 쓸 수 없습니다."
            )
            return 1
        mapping = _read_json(args.mapping)
        return _cmd_score_paste(args, mapping)

    given = [args.column, args.grade_column, args.sum_columns]
    if sum(1 for v in given if v) > 1:
        print("--column, --grade-column, --sum-columns 중 하나만 지정해 주세요.")
        return 1
    if args.element_column and (args.grade_column or args.sum_columns):
        print("--element-column은 --grade-column/--sum-columns와 함께 쓸 수 없습니다.")
        return 1

    if not args.input:
        print("채점표 파일 경로를 지정하거나 --paste 로 붙여넣기 입력을 사용해 주세요.")
        return 1

    mapping = _read_json(args.mapping)

    input_path = Path(args.input)
    if input_path.suffix.lower() != ".xlsx":
        print("지원하지 않는 입력 형식입니다. xlsx 파일을 사용해 주세요.")
        return 1

    _warn_if_excel_lock(input_path)

    if _xlsx_is_empty(input_path):
        print("채점표 파일이 비어 있습니다.")
        return 1

    if args.element_column:
        return _cmd_score_elements(args, mapping, input_path)
    if args.grade_column:
        return _cmd_score_grade(args, mapping, input_path)
    if args.sum_columns:
        return _cmd_score_sum(args, mapping, input_path)

    result = parse_score_xlsx(input_path, column=args.column, sheet=args.sheet)
    sheet_error = _sheet_error_message(result)
    if sheet_error is not None:
        print(sheet_error)
        return 1
    if result is None:
        print("점수 열 헤더를 '점수'로 지정하거나 --column 으로 알려 주세요.")
        return 1
    if isinstance(result, dict) and result.get("ambiguous"):
        candidates = result["candidates"]
        lines = [f"점수 열 후보가 {len(candidates)}개입니다. --column 으로 지정해 주세요."]
        for c in candidates:
            lines.append(f"  {c['letter']}열  — {c['label']}")
        lines.append("예: --column R")
        print("\n".join(lines))
        return 1

    pairs, no_score, letter, label, merged_sheets = result
    column_ref = f"{letter} — {label}"
    if merged_sheets:
        column_ref += f", {len(merged_sheets)}개 시트 합침"

    if not pairs and no_score == 0:
        print("점수를 한 건도 읽지 못했습니다. 학번 열과 점수 열이 있는지 확인해 주세요.")
        return 1

    out_items = []
    excluded_unmapped = 0
    for sid, score in pairs:
        token = mapping.get("map", {}).get(str(sid))
        if token is None:
            excluded_unmapped += 1
            continue
        out_items.append({"토큰": token, "점수": _to_json_number(score)})

    _write_json({"items": out_items}, args.out)

    if not out_items:
        print(
            f"점수 수집: 0명(열: {column_ref}). "
            f"제외: 매핑 없음 {excluded_unmapped}건, 점수 없음 {no_score}건."
        )
        return 0

    dist: dict = {}
    for item in out_items:
        dist[item["점수"]] = dist.get(item["점수"], 0) + 1
    dist_str = ", ".join(
        f"{_format_score_label(score)}점 {count}명"
        for score, count in sorted(dist.items(), key=lambda kv: -kv[0])
    )

    print(
        f"점수 수집: {len(out_items)}명(열: {column_ref}). 분포 — {dist_str}. "
        f"제외: 매핑 없음 {excluded_unmapped}건, 점수 없음 {no_score}건."
    )
    return 0


def _cmd_score_clipboard(args, mapping) -> int:
    """--clipboard: 비상구 전용 — 교사가 엑셀에서 긁어 복사한 학번·점수 표를
    클립보드에서 한 번 읽고 바로 비운다. 파일로 만들 수 없는 원본에서만 쓴다.
    """
    status, text = _read_clipboard_text()
    if status != "OK" or not (text or "").strip():
        _report_clipboard_failure("NO_TEXT" if status == "OK" else status, args.out, "학번·점수 두")
        return 1
    _clear_clipboard_streak(args.out)

    rows = _rows_from_clipboard_text(text)
    result = _score_pairs_from_clipboard_rows(rows)
    if result[0] == "no_id":
        print("클립보드 표에서 학번 열을 찾지 못했습니다. 학번 열과 점수 열을 함께 긁어 다시 복사해 주세요.")
        return 1
    if result[0] == "no_score_col":
        print("클립보드 표에서 점수로 보이는 숫자 열을 찾지 못했습니다. 학번·점수 두 열을 긁어 다시 복사해 주세요.")
        return 1
    if result[0] == "ambiguous":
        print(
            f"클립보드 표에 숫자 열이 {result[1]}개 있어 어느 열이 점수인지 정할 수 없습니다. "
            "학번 열과 점수 열, 두 열만 긁어 다시 복사해 주세요."
        )
        return 1

    _, pairs, no_score = result
    out_items = []
    excluded_unmapped = 0
    for sid, score in pairs:
        token = mapping.get("map", {}).get(str(sid))
        if token is None:
            excluded_unmapped += 1
            continue
        out_items.append({"토큰": token, "점수": _to_json_number(score)})

    _write_json({"items": out_items}, args.out)

    if not out_items:
        print(
            f"점수 수집: 0명(클립보드). "
            f"제외: 매핑 없음 {excluded_unmapped}건, 점수 없음 {no_score}건."
        )
        return 0

    dist: dict = {}
    for item in out_items:
        dist[item["점수"]] = dist.get(item["점수"], 0) + 1
    dist_str = ", ".join(
        f"{_format_score_label(score)}점 {count}명"
        for score, count in sorted(dist.items(), key=lambda kv: -kv[0])
    )

    print(
        f"점수 수집: {len(out_items)}명(클립보드). 분포 — {dist_str}. "
        f"제외: 매핑 없음 {excluded_unmapped}건, 점수 없음 {no_score}건."
    )
    return 0


def _cmd_score_paste(args, mapping) -> int:
    """--paste: 붙여넣기로 만든 점수원본.json에서 점수/등급을 그대로 받는다.

    xlsx를 열지 않으므로 열 해석·시트 병합 개념이 없다 — 교사가 이미 화면에서
    학번·점수(또는 등급) 열을 직접 골랐으므로 그 값을 그대로 신뢰한다.
    """
    try:
        obj = _read_json(args.paste)
    except (OSError, ValueError) as exc:
        print(f"붙여넣기 입력 파일을 읽을 수 없습니다: {args.paste} ({type(exc).__name__}).")
        return 1

    result = parse_score_paste(obj)
    if result["status"] == "error":
        print(f"점수 붙여넣기 거부: {result['message']}")
        return 1

    mode = result["mode"]
    pairs = result["pairs"]
    out_items = []
    excluded_unmapped = 0
    for sid, value in pairs:
        token = mapping.get("map", {}).get(str(sid))
        if token is None:
            excluded_unmapped += 1
            continue
        if mode == "score":
            out_items.append({"토큰": token, "점수": _to_json_number(value)})
        else:
            out_items.append({"토큰": token, "등급": value})

    _write_json({"items": out_items}, args.out)

    label = "점수" if mode == "score" else "등급"

    if not out_items:
        print(f"{label} 수집: 0명(붙여넣기). 제외: 매핑 없음 {excluded_unmapped}건.")
        return 0

    dist: dict = {}
    for item in out_items:
        key = item.get("점수", item.get("등급"))
        dist[key] = dist.get(key, 0) + 1

    if mode == "score":
        dist_str = ", ".join(
            f"{_format_score_label(score)}점 {count}명"
            for score, count in sorted(dist.items(), key=lambda kv: -kv[0])
        )
    else:
        dist_str = ", ".join(f"{g} {c}명" for g, c in sorted(dist.items(), key=lambda kv: -kv[1]))

    print(
        f"{label} 수집: {len(out_items)}명(붙여넣기). 분포 — {dist_str}. "
        f"제외: 매핑 없음 {excluded_unmapped}건."
    )
    return 0


def _cmd_score_grade(args, mapping, input_path) -> int:
    """--grade-column: 점수 열이 없는 채점표에서 등급 문자열을 그대로 담는다."""
    result = parse_grade_xlsx(input_path, args.grade_column, sheet=args.sheet)
    sheet_error = _sheet_error_message(result)
    if sheet_error is not None:
        print(sheet_error)
        return 1
    if result is None:
        print(f"'{args.grade_column}' 열을 찾을 수 없습니다. 열 문자나 헤더 이름을 확인해 주세요.")
        return 1
    pairs, no_grade, merged_sheets = result
    grade_column_ref = args.grade_column
    if merged_sheets:
        grade_column_ref += f", {len(merged_sheets)}개 시트 합침"

    if not pairs and no_grade == 0:
        print("등급을 한 건도 읽지 못했습니다. 학번 열과 등급 열이 있는지 확인해 주세요.")
        return 1

    out_items = []
    excluded_unmapped = 0
    for sid, grade in pairs:
        token = mapping.get("map", {}).get(str(sid))
        if token is None:
            excluded_unmapped += 1
            continue
        out_items.append({"토큰": token, "등급": grade})

    _write_json({"items": out_items}, args.out)

    if not out_items:
        print(
            f"등급 수집: 0명(열: {grade_column_ref}). "
            f"제외: 매핑 없음 {excluded_unmapped}건, 등급 없음 {no_grade}건."
        )
        return 0

    dist: dict = {}
    for item in out_items:
        dist[item["등급"]] = dist.get(item["등급"], 0) + 1
    dist_str = ", ".join(f"{g} {c}명" for g, c in sorted(dist.items(), key=lambda kv: -kv[1]))

    print(
        f"등급 수집: {len(out_items)}명(열: {grade_column_ref}). 분포 — {dist_str}. "
        f"제외: 매핑 없음 {excluded_unmapped}건, 등급 없음 {no_grade}건."
    )
    return 0


def _cmd_score_sum(args, mapping, input_path) -> int:
    """--sum-columns: 점수 열이 없는 채점표에서 지정 범위 열을 합산해 점수로 쓴다."""
    result = parse_sum_columns_xlsx(input_path, args.sum_columns, sheet=args.sheet)
    sheet_error = _sheet_error_message(result)
    if sheet_error is not None:
        print(sheet_error)
        return 1
    if result is None:
        print("합산할 열 범위를 확인해 주세요(예: --sum-columns E:J).")
        return 1
    pairs, no_score, merged_sheets = result

    if not pairs and no_score == 0:
        print("점수를 한 건도 읽지 못했습니다. 학번 열과 합산 범위를 확인해 주세요.")
        return 1

    out_items = []
    excluded_unmapped = 0
    for sid, score in pairs:
        token = mapping.get("map", {}).get(str(sid))
        if token is None:
            excluded_unmapped += 1
            continue
        out_items.append({"토큰": token, "점수": _to_json_number(score)})

    _write_json({"items": out_items}, args.out)

    range_display = args.sum_columns.strip().upper().replace(" ", "").replace(":", "~") + "열"
    if merged_sheets:
        range_display += f", {len(merged_sheets)}개 시트 합침"

    if not out_items:
        print(
            f"합산: {range_display}. 점수 수집: 0명. "
            f"제외: 매핑 없음 {excluded_unmapped}건, 점수 없음 {no_score}건."
        )
        return 0

    dist: dict = {}
    for item in out_items:
        dist[item["점수"]] = dist.get(item["점수"], 0) + 1
    dist_str = ", ".join(
        f"{_format_score_label(score)}점 {count}명"
        for score, count in sorted(dist.items(), key=lambda kv: -kv[0])
    )

    print(
        f"합산: {range_display}. 점수 수집: {len(out_items)}명. 분포 — {dist_str}. "
        f"제외: 매핑 없음 {excluded_unmapped}건, 점수 없음 {no_score}건."
    )
    return 0


def _cmd_detect(args) -> int:
    """채점표 후보 탐지 — 폴더의 엑셀 파일을 수정시각순(최신 먼저)으로 나열한다.

    파일명·수정시각·시트 수만 출력한다. 셀 내용(이름·학번)은 절대 열지도
    출력하지도 않는다. 후보가 몇 개든 선택은 사람이 대화에서 한다 — 이 명령은
    고르지 않는다(파일 오선택은 fail-closed가 작동하지 않는 유일한 계층이라
    자동 선택이 곧 사고다).
    """
    from datetime import datetime

    base = Path(args.dir)
    if not base.is_dir():
        print("폴더를 찾을 수 없습니다. --dir 경로를 확인해 주세요.")
        return 1

    candidates = []
    for p in base.iterdir():
        if not p.is_file():
            continue
        if p.name.startswith("~$"):  # 엑셀 잠금 파일은 채점표가 아니다
            continue
        if p.suffix.lower() in (".xlsx", ".xls"):
            candidates.append(p)
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    if not candidates:
        print("이 폴더에 채점표로 보이는 엑셀 파일이 보이지 않습니다. "
              "채점표를 폴더에 넣고 다시 말씀해 주세요.")
        return 1

    def describe(p: Path) -> str:
        mtime = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        if p.suffix.lower() == ".xls" or _looks_like_legacy_xls(p):
            note = "구형 .xls — 쓰려면 엑셀에서 .xlsx로 다시 저장해 주세요"
        else:
            try:
                from openpyxl import load_workbook

                wb = load_workbook(p, read_only=True)
                note = f"시트 {len(wb.sheetnames)}개"
                wb.close()
            except Exception:
                note = "시트 수 확인 불가"
        return f"{p.name} (수정: {mtime}, {note})"

    if len(candidates) == 1:
        print(f"채점표 후보가 1개 있습니다: {describe(candidates[0])}")
        return 0

    print(f"채점표 후보가 {len(candidates)}개 있습니다. 어느 파일인지 알려 주세요.")
    for i, p in enumerate(candidates, start=1):
        print(f"  {i}. {describe(p)}")
    return 0


CONFIRM_HTML_NOTICE = (
    "명단을 확인하세요. 수정할 내용은 대화창에 "
    "'3번째 학생 이름 수정'처럼 순번으로 입력하고, 실제 이름은 입력하지 마세요. "
    "확인이 끝나면 이 파일은 삭제해도 됩니다."
)


def _build_confirm_html(roster: dict, mapping: dict | None = None) -> str:
    """읽기 전용 명단 확인 HTML을 만든다(순번·학번·이름, 매핑이 있으면 제출 여부).

    가린 확인("김○○")만으로는 끝내 실명을 눈으로 대조하는 순간이 없다 — 그
    역설을 이 화면 하나가 해소한다. JS 없음, 밝은 배경 단순 표. 실명을 담으므로
    로컬 전용이고 SENSITIVE_GLOBS(확인*.html)로 파기된다.
    """
    import html as html_mod

    token_map = mapping.get("map", {}) if mapping else None
    header_cells = "<th>순번</th><th>학번</th><th>이름</th>"
    if token_map is not None:
        header_cells += "<th>제출 여부</th>"

    students = roster.get("students", [])
    body_rows = []
    for i, s in enumerate(students, start=1):
        sid = str(s.get("학번", ""))
        cells = [
            f"<td>{i}</td>",
            f"<td>{html_mod.escape(sid)}</td>",
            f"<td>{html_mod.escape(str(s.get('이름', '')))}</td>",
        ]
        if token_map is not None:
            cells.append(f"<td>{'제출' if sid in token_map else '미제출'}</td>")
        body_rows.append("      <tr>" + "".join(cells) + "</tr>")

    # 명단 확인의 첫 판정은 '수가 맞나'다 — 합계를 세는 일은 화면이 맡는다.
    n = len(students)
    if token_map is not None:
        submitted = sum(
            1 for s in students if str(s.get("학번", "")) in token_map
        )
        total_line = f"모두 {n}명 — 제출 {submitted}명, 미제출 {n - submitted}명입니다."
    else:
        total_line = f"모두 {n}명 — 반 명렬의 인원과 일치하는지 확인하세요."

    rows_html = "\n".join(body_rows)
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>명단 확인</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ background: #ffffff; color: #1a1a1a; font-family: "Malgun Gothic", sans-serif;
         margin: 2rem auto; max-width: 40rem; padding: 0 1rem; }}
  p.안내 {{ background: #eef1f4; border: 1px solid #c8cfd6; padding: 0.8rem 1rem; }}
  p.합계 {{ font-weight: 700; margin-top: 1rem; }}
  table {{ border-collapse: collapse; width: 100%; margin-top: 1rem; }}
  th, td {{ border: 0; border-bottom: 1px solid #e2e5e9; padding: 0.5rem 0.6rem; text-align: left; }}
  th {{ font-weight: 700; border-bottom-color: #848d96; background: transparent; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #171c22; color: #e8ecf0; }}
    p.안내 {{ background: #10151a; border-color: #333c45; }}
    th, td {{ border-bottom-color: #333c45; }}
    th {{ border-bottom-color: #6e7883; }}
  }}
</style>
</head>
<body>
  <h1>명단 확인</h1>
  <p class="안내">{CONFIRM_HTML_NOTICE}</p>
  <p class="합계">{total_line}</p>
  <table>
    <thead><tr>{header_cells}</tr></thead>
    <tbody>
{rows_html}
    </tbody>
  </table>
</body>
</html>
"""


def _cmd_confirm_html(args) -> int:
    import fnmatch

    out = Path(args.out)
    if not fnmatch.fnmatch(out.name, "확인*.html"):
        # 실명 파일이 파기 그물 밖에 남는 것 자체가 사고다 — 이름을 강제한다.
        print("확인 화면 파일명은 '확인'으로 시작하는 .html이어야 합니다(예: 확인.html). "
              "그래야 destroy가 이 실명 파일을 함께 지웁니다.")
        return 1

    roster = _read_json(args.roster)
    students = roster.get("students", [])
    if not students:
        print("명렬에 학생이 없습니다. roster부터 다시 실행해 주세요.")
        return 1

    mapping = _read_json(args.mapping) if args.mapping else None
    # 실명 화면이므로 생성 순간부터 소유자 전용 권한으로 쓴다(_open_private).
    with _open_private(out) as f:
        f.write(_build_confirm_html(roster, mapping))
    print(f"확인 화면을 만들었습니다: {len(students)}명. 브라우저로 열어 훑어보기만 하면 됩니다. 저장: {args.out}")
    print("주의: 이 파일은 실명을 담은 보기용 화면입니다 — 확인이 끝나면 destroy로 파기하세요.")
    return 0


def _cmd_destroy(args) -> int:
    """가명처리 중간 산출물을 파기한다.

    되돌릴 수 없는 동작이므로 기본은 목록만 보여주고, 실제 삭제는 --yes를
    요구한다. 파일명은 출력하되 내용(실명·학번)은 열지도 출력하지도 않는다.
    """
    found = detect_stale_artifacts(args.dir)
    if not found:
        print("파기할 중간 산출물이 없습니다.")
        return 0

    names = ", ".join(p.name for p in found)
    if not args.yes:
        print(f"파기 대상 {len(found)}건: {names}")
        print("실제로 지우려면 --yes 를 붙여 다시 실행해 주세요(되돌릴 수 없습니다).")
        return 0

    destroyed = destroy_artifacts(args.dir)
    remaining = detect_stale_artifacts(args.dir)
    print(f"파기 완료: {len(destroyed)}건 — {', '.join(destroyed)}")
    if remaining:
        print(f"경고: {len(remaining)}건이 남아 있습니다 — {', '.join(p.name for p in remaining)}")
        return 1
    return 0


def _has_identifier(text: str, roster: dict) -> bool:
    """확정본에 남으면 안 되는 이름·학번·토큰·이메일이 있는지 본다."""
    from verify_seteuk import name_issues

    names = [str(s.get("이름") or "") for s in roster.get("students", [])]
    return bool(scan_token_residue(text) or scan_id_in_narrative(text, roster)
                or EMAIL_PATTERN.search(text)
                or any(level == "FAIL" for level, _code, _message in name_issues(text, names)))


def _cmd_export_final(args) -> int:
    """교사 검수본을 초안과 같은 양식의 확정본 엑셀로 저장한다.

    검수본은 실명 산출물이라 에이전트가 열 수 없다 — 이 명령이 로컬에서 읽고
    화면에는 인원과 건수만 낸다.
    """
    from verify_seteuk import check_text, write_xlsx_file, xlsx_path

    try:
        reviewed = _read_json(args.input)
        roster = _read_json(args.roster)
        profile = _read_json(args.profile)
    except (OSError, ValueError):
        print("검수본, 명렬, 활동프로파일 중 하나를 읽지 못했습니다. 경로를 확인해 주세요.")
        return 1
    classes = reviewed.get("classes") if isinstance(reviewed, dict) else None
    students = [s for cls in classes or [] for s in cls.get("students", [])]
    if not students:
        print("검수본에 학생이 없습니다. 검수 화면에서 저장한 검수본인지 확인해 주세요.")
        return 1
    names = {str(s.get("학번")): s.get("이름") for s in roster.get("students", [])}
    ids = [str(s.get("학번")) for s in students]
    wrong = sum(1 for s in students if names.get(str(s.get("학번"))) != s.get("이름"))
    if wrong or len(set(ids)) != len(ids):
        print(f"저장 차단: 명렬과 다른 학생 {wrong}명, 학번 중복 {len(ids) - len(set(ids))}건. "
              "이 활동의 검수본과 명렬이 맞는지 확인해 주세요.")
        return 1
    pending = sum(1 for s in students if s.get("재작성요청"))
    if pending:
        print(f"저장 차단: 처리하지 않은 재작성 요청이 {pending}건 있습니다. "
              "검수를 마치거나 요청을 취소한 뒤 다시 실행하세요.")
        return 1
    leaked = sum(1 for s in students if _has_identifier(str(s.get("세특") or ""), roster))
    if leaked:
        print(f"저장 차단: 세특에 이름·학번·토큰이 남은 학생이 {leaked}명 있습니다. "
              "검수 화면에서 지운 뒤 다시 저장하세요.")
        return 1
    if any("검수완료" not in s for s in students):
        unfinished = "검수를 마쳤는지 알 수 없는 검수본입니다."
    else:
        unread = sum(1 for s in students if not s["검수완료"])
        waiting = sum(int(s.get("미확인") or 0) for s in students)
        unfinished = (f"검수를 마치지 않은 학생 {unread}명, 교사가 정하지 않은 문장 {waiting}건이 있습니다."
                      if unread or waiting else "")
    if unfinished and not args.teacher_confirmed:
        print(f"저장 차단: {unfinished} 검수 화면에서 마친 뒤 다시 실행하세요. "
              "교사가 이대로 확정한다고 말했으면 --teacher-confirmed를 붙입니다.")
        return 1
    out = xlsx_path(args.out, profile, "확정본")
    if os.path.exists(out):
        print("같은 이름의 확정본이 이미 있습니다. 직접 고친 내용이 있을 수 있어 덮어쓰지 않았습니다. "
              "기존 파일의 이름을 바꾸거나 --out에 다른 .xlsx 경로를 지정하세요.")
        return 1
    write_xlsx_file(reviewed, {}, out)
    blank = sum(1 for s in students if not str(s.get("세특") or "").strip())
    print(f"확정본 저장: {len(classes)}개 반 {len(students)}명, 세특이 빈 학생 {blank}명")
    if unfinished:
        print(f"교사 확인으로 저장함: {unfinished}")
    codes = [code for s in students for level, code, _ in
             check_text(str(s.get("세특") or ""), profile, exempt=True)[1] if level == "FAIL"]
    if codes:
        print(f"확인할 점: 분량 상한 초과 {codes.count('BYTE_OVER')}명, "
              f"금지 어휘·문자 {len(codes) - codes.count('BYTE_OVER')}건")
    print(f"저장 위치: {out}")
    return 0


def _evidence_failures(draft: dict, work: Path) -> tuple[dict[str, int], bool]:
    """초안의 근거 표시를 매핑과 같은 폴더의 토큰본·관찰메모와 대조한다.

    반환은 (코드별 FAIL 건수, 토큰본이 있어 원문까지 대조했는지)다. 검증 명령을
    건너뛰거나 --sources를 빠뜨려도 근거 없는 문장이 실명 초안이 되지 않게 한다.
    """
    from verify_seteuk import _texts_by_token, validate_pair_coverage, validate_pair_spans

    answers, memos = work / "토큰본.json", work / "관찰메모.json"
    sources = _texts_by_token(answers, ("제목", "본문")) if answers.is_file() else None
    memo_texts = _texts_by_token(memos, ("메모",)) if memos.is_file() else None
    counts: dict[str, int] = {}
    for cls in draft.get("classes", []):
        for student in cls.get("students", []):
            token = str(student.get("토큰", ""))
            issues = validate_pair_coverage(student) + validate_pair_spans(
                student,
                answer=None if sources is None else sources.get(token, ""),
                memo=None if memo_texts is None else memo_texts.get(token, ""))
            for level, code, _message in issues:
                if level == "FAIL":
                    counts[code] = counts.get(code, 0) + 1
    return counts, sources is not None


def _group_by_roster(classes: list[dict], roster: dict) -> tuple[list[dict], int]:
    """명렬의 반과 순서로 다시 묶는다. 반환은 (반 목록, 반이 바로잡힌 인원)이다."""
    listed = {str(x.get("학번", "")): (i, str(x.get("반") or "").strip())
              for i, x in enumerate(roster.get("students", []))}
    drafted = [(c.get("name", ""), x) for c in classes for x in c["students"]]
    if any(not listed.get(x["학번"], (0, ""))[1] for _name, x in drafted):
        return classes, 0  # 반 정보가 없는 명렬 — 초안의 반을 그대로 쓴다
    drafted.sort(key=lambda pair: listed[pair[1]["학번"]][0])
    groups: dict[str, list] = {}
    moved = 0
    for name, student in drafted:
        group = listed[student["학번"]][1]
        moved += group != name
        groups.setdefault(group, []).append(student)
    return [{"name": name, "students": members} for name, members in groups.items()], moved


def _cmd_finalize(args) -> int:
    draft = _read_json(args.input)
    roster = _read_json(args.roster)
    mapping = _read_json(args.mapping)

    if not any(cls.get("students") for cls in draft.get("classes", [])):
        print("재결합 실패: 초안에 학생이 없습니다. manage_run.py merge로 만든 토큰 초안인지 확인하세요.")
        return 1
    failures, compared = _evidence_failures(draft, Path(args.mapping).parent)
    if failures:
        listed = ", ".join(f"{code} {count}건" for code, count in sorted(failures.items()))
        print(f"재결합 중단: 근거 표시에 문제가 있습니다({listed}). "
              "verify_seteuk.py로 토큰 초안을 검증해 고친 뒤 다시 실행하세요.")
        return 1
    if not compared:
        print("근거 구절의 원문 대조는 하지 못했습니다(매핑과 같은 폴더에 토큰본.json 없음).")

    token_to_sid = {t: s for s, t in mapping.get("map", {}).items()}
    sid_to_name = {str(s.get("학번", "")): s.get("이름", "") for s in roster.get("students", [])}

    new_classes = []
    restored = 0
    for cls in draft.get("classes", []):
        new_students = []
        for student in cls.get("students", []):
            token = student.get("토큰")
            sid = token_to_sid.get(token)
            if sid is None:
                print("재결합 실패: 매핑에 없는 토큰이 있어 1:1 복원을 완료할 수 없습니다.")
                return 1
            new_student = {"학번": sid, "이름": sid_to_name.get(sid, "")}
            for key, value in student.items():
                if key == "토큰":
                    continue
                if isinstance(value, str):
                    value = reidentify(value, mapping)
                new_student[key] = value
            new_students.append(new_student)
            restored += 1
        new_classes.append({"name": cls.get("name", ""), "students": new_students})

    new_classes, moved = _group_by_roster(new_classes, roster)
    _write_json({"classes": new_classes}, args.out)
    print(f"재결합: {restored}명 복원 완료.")
    if moved:
        print(f"반 이름은 명렬을 따랐습니다(초안과 달랐던 학생 {moved}명).")
    return 0


# ---------------------------------------------------------------------------
# review-bundle — 회고(SKILL.md §9-2)가 요구하는 "초안과 검수용을 학번 키로
# 매칭해 diff를 만든다"는 지금까지 CLI가 없어 에이전트가 실명 두 파일을 직접
# 열어야 했다. 검수 자체를 브라우저로 옮기고 에이전트에게는 토큰 기준 diff만
# 주기 위한 첫 조각이 이 번들이다 — 산출 파일은 실명을 담지만(로컬 전용),
# 이 CLI의 stdout에는 이름·학번이 절대 등장하지 않는다.
# ---------------------------------------------------------------------------

_BIGO_REVIEW_KEYWORDS = ("검토 필요", "추정", "교정", "확인")
_VAGUE_SEMANTIC_REVIEW_CODES = {"TEACHER_REVIEW"}


def _normalize_review_contract(student: dict) -> tuple[list, list, list[dict]]:
    """신규 객체는 보존하되 구형 짝없음 문자열의 출력 형태도 유지한다."""
    raw_pairs = student.get("짝", [])
    pairs = [dict(item) if isinstance(item, dict) else item
             for item in raw_pairs] if isinstance(raw_pairs, list) else []

    raw_unpaired = student.get("짝없음", [])
    unpaired: list = []
    if isinstance(raw_unpaired, list):
        for item in raw_unpaired:
            if isinstance(item, str):
                unpaired.append(item)
            elif isinstance(item, dict):
                normalized = dict(item)
                normalized.setdefault(
                    "설명",
                    str(item.get("reason", item.get("내용", item.get("세특", "")))),
                )
                unpaired.append(normalized)

    raw_semantic = student.get("의미검수", [])
    semantic = [dict(item) for item in raw_semantic
                if isinstance(item, dict)] if isinstance(raw_semantic, list) else []
    return pairs, unpaired, semantic


def _legacy_priority_reasons(structured: list[dict]) -> list[str]:
    """구조화 사유에서 기존 문자열 배열을 결정론적으로 파생한다."""
    reasons = []
    for reason in structured:
        text = reason["설명"]
        if reason.get("pair_id"):
            text = f"[{reason['pair_id']}] {text}"
        reasons.append(text)
    return reasons


SIMILAR_RATIO = 0.82  # manage_run.py quality의 기본 기준과 같다


def _count_similar(texts: list[str]) -> list[int]:
    """글마다 문장 구성과 표현이 매우 비슷한 다른 글이 몇 편인지 센다."""
    from difflib import SequenceMatcher
    counts = [0] * len(texts)
    for i, left in enumerate(texts):
        match = SequenceMatcher(None, "", left, autojunk=False)
        for j in range(i + 1, len(texts)):
            if not left or not texts[j]:
                continue
            match.set_seq1(texts[j])
            if (match.real_quick_ratio() >= SIMILAR_RATIO and match.quick_ratio() >= SIMILAR_RATIO
                    and match.ratio() >= SIMILAR_RATIO):
                counts[i] += 1
                counts[j] += 1
    return counts


def build_review_bundle(drafts: dict, mapping: dict, sources: dict | None = None,
                         profile: dict | None = None, rules: dict | None = None,
                         scan_pages: dict[str, list[str]] | None = None) -> dict:
    """실명 초안에 토큰을 붙여 브라우저 검수용 번들을 만든다.

    드라프트의 각 학생에 매핑표의 토큰을 붙인다(브라우저가 나중에 토큰 기준
    diff를 만들 수 있게). 매핑에 토큰이 없는 학번(미제출자 등)도 제외하지
    않고 토큰을 None으로 두며, 조용히 검수 대상에서 빠지지 않도록 우선검토
    사유를 붙인다.

    sources가 주어지면(토큰본.json) 토큰으로 원문을 찾아 함께 싣는다. 원문
    속 토큰은 reidentify로 학번으로 되돌린다 — 이 산출 파일 자체가 로컬 전용
    이므로 학번이 보여도 안전하고, 검수자가 문맥을 읽기에도 그 편이 낫다.

    profile은 활동명·목표바이트·상한바이트를 담는다(없으면 700/760 기본값).
    rules는 wiki/규칙.json에서 읽은 금지어휘·금지문자패턴이다(없으면
    verify_seteuk.load_rules()로 직접 읽는다) — 브라우저가 같은 규칙으로
    금지어·금지문자를 표시할 수 있게 그대로 싣는다.

    우선검토(판단이 필요해 검수 순서를 앞당길 사유)에는 최소한 다음을 담는다:
    예외 답안 확인, 비고에 '검토 필요'/'추정'/'교정'/'확인' 포함, 바이트가 상한을
    넘거나 목표의 60% 이하, 매핑에 토큰이 없음. 해당 없으면 빈 목록.
    """
    profile = profile or {}
    target = int(profile.get("목표바이트", 700))
    from verify_seteuk import byte_limit, unpaired_sentences
    limit = byte_limit(profile)
    activity = profile.get("활동명") or mapping.get("활동") or ""

    if rules is None:
        from verify_seteuk import load_rules
        rules = load_rules()

    금지어 = list(rules.get("금지어휘", []))
    if rules.get("이는_경계검사", True) and "이는" not in 금지어:
        금지어 = 금지어 + ["이는"]
    # 정규식 패턴을 문자 목록처럼 실으면 소비자가 부분일치로 검사하다 아무것도
    # 잡지 못한다(패턴 문자열 자체가 본문에 나올 일이 없다). 패턴은 패턴으로 싣고,
    # 소비자가 정규식으로 쓰게 한다.
    금지문자패턴 = rules.get("금지문자패턴", "")

    token_map = mapping.get("map", {})
    source_by_token = {}
    reading_by_token = {}
    if sources is not None:
        for item in sources.get("items", []):
            tok = item.get("토큰")
            if tok:
                source_by_token[tok] = item.get("본문", "")
                reading_by_token[tok] = item

    students_out = []
    for cls in drafts.get("classes", []):
        반 = cls.get("name", "")
        for s in cls.get("students", []):
            sid = str(s.get("학번", ""))
            token = token_map.get(sid)
            entry = {
                "토큰": token,
                "학번": sid,
                "이름": s.get("이름", ""),
                "반": 반,
                "평가수준": s.get("평가수준", s.get("톤등급", "")),
                "톤등급": s.get("평가수준", s.get("톤등급", "")),  # 구형 UI 호환
                "핵심소재": s.get("핵심소재", ""),
                "세특": s.get("세특", ""),
                "비고": s.get("비고", ""),
                "예외": bool(s.get("예외", False)),
            }

            structured_reasons: list[dict] = []

            def add_reason(code: str, description: str, pair_id=None) -> None:
                reason = {"code": code, "설명": description}
                if pair_id:
                    reason["pair_id"] = pair_id
                if reason not in structured_reasons:
                    structured_reasons.append(reason)

            if entry["예외"]:
                add_reason("EXEMPT", "예외 답안 확인")
            비고 = entry["비고"] or ""
            for kw in _BIGO_REVIEW_KEYWORDS:
                if kw in 비고:
                    code = "TONE_ADJUSTED" if "톤" in 비고 else "REWRITE_LIMIT"
                    add_reason(code, f"비고에 '{kw}' 포함")

            세특 = entry["세특"] or ""
            nbytes = len(세특.encode("utf-8"))
            if nbytes > limit:
                add_reason("BYTE_OVER", "분량 상한 초과")
            elif nbytes <= target * 0.6:
                add_reason("BYTE_UNDER", "분량 목표 대비 크게 미달")

            if token is None:
                add_reason("NO_EVIDENCE", "매핑에 토큰 없음")

            if sources is not None:
                본문 = source_by_token.get(token, "") if token else ""
                if 본문:
                    entry["원문"] = reidentify(본문, mapping)
                reading = reading_by_token.get(token, {})
                notes = [str(n) for n in reading.get("판독주의") or []]
                if notes:
                    entry["판독주의"] = notes
                if notes or reading.get("신뢰도") == "낮음":
                    add_reason("LOW_CONFIDENCE", "전사 확인: " + (", ".join(notes) or "신뢰도 낮음"))
            if token and (scan_pages or {}).get(token):
                entry["원본쪽"] = list(scan_pages[token])

            # 근거 짝 — 생성 루프가 초안에 실어 둔 짝 데이터를 화면까지 흘려보낸다.
            # 이걸 싣지 않으면 검수 화면의 짝 표시(이 도구의 핵심 장치)가 실전에서
            # 항상 0명이 된다(엣지 실측 — 리허설의 짝은 수동 주입이었다).
            pairs, unpaired, semantic = _normalize_review_contract(s)
            for item in pairs + unpaired:
                # 승인은 교사만 한다. 초안에 적혀 온 승인 표시는 믿지 않는다.
                if isinstance(item, dict) and item.get("상태") == "교사승인":
                    item["상태"] = "승인대기"
            if not entry["예외"]:
                # 근거 표시가 없는 문장은 조용히 지나가지 않게 교사가 정할 항목으로 올린다.
                unpaired += [{"id": f"AUTO-{i}", "세특": sentence, "상태": "승인대기",
                              "설명": "근거 표시가 없는 문장"}
                             for i, sentence in enumerate(unpaired_sentences(s), start=1)]
            if "짝" in s:
                entry["짝"] = pairs
            if unpaired or "짝없음" in s:
                entry["짝없음"] = unpaired
                for item in unpaired:
                    if isinstance(item, str):
                        add_reason("NO_EVIDENCE", item)
                    else:
                        add_reason(str(item.get("code") or "NO_EVIDENCE"),
                                   str(item.get("설명") or "근거와 짝지어지지 않은 내용"),
                                   item.get("pair_id") or item.get("id"))
            if "의미검수" in s:
                entry["의미검수"] = semantic
                for result in semantic:
                    if result.get("verdict") == "REVIEW":
                        code = str(result.get("code") or "REWRITE_LIMIT")
                        # 구형 포괄 판정은 감사 이력에는 남기되 우선 검수
                        # 딱지로 승격하지 않는다. 예외은 학생 단위 EXEMPT 하나로 표시한다.
                        if code in _VAGUE_SEMANTIC_REVIEW_CODES:
                            continue
                        add_reason(code, str(result.get("reason") or "의미 검수 필요"),
                                   result.get("pair_id"))

            entry["우선검수사유"] = structured_reasons
            students_out.append(entry)

    opening = str(profile.get("문두") or "")  # 모두 같은 문두는 빼고 견준다
    similar = _count_similar([str(e["세특"] or "").removeprefix(opening).strip() for e in students_out])
    for entry, count in zip(students_out, similar):
        if count:
            entry["우선검수사유"].append({
                "code": "SIMILAR", "설명": f"문장 구성과 표현이 매우 비슷한 글이 {count}편 더 있습니다."})
        entry["우선검토"] = _legacy_priority_reasons(entry["우선검수사유"])

    return {
        "활동명": activity,
        "목표바이트": target,
        "상한바이트": limit,
        "금지어": 금지어,
        "금지문자패턴": 금지문자패턴,
        "students": students_out,
    }


def _scan_pages_beside(sources_path) -> dict[str, list[str]]:
    """토큰본 옆의 마스킹 요약에서 학생별 마스킹 사본 위치를 쪽 순서로 읽는다(없으면 빈 값)."""
    if not sources_path:
        return {}
    work = Path(sources_path).parent
    try:
        listed = _read_json(work / "마스킹요약(AI용).json").get("마스킹파일목록", [])
        pages: dict[str, list[str]] = {}
        for page in sorted(listed, key=lambda x: int(x["쪽"])):
            if (work / page["파일"]).is_file():
                pages.setdefault(page["토큰"], []).append(page["파일"])
        return pages
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _cmd_review_bundle(args) -> int:
    try:
        drafts = _read_json(args.drafts)
    except (OSError, ValueError):
        print("검수번들 생성 실패: 초안 파일을 읽지 못했습니다.")
        return 1

    total = sum(len(cls.get("students", [])) for cls in drafts.get("classes", []))
    if total == 0:
        print("검수번들 생성 실패: 초안에 학생이 없습니다.")
        return 1

    mapping = _read_json(args.mapping)
    sources = _read_json(args.sources) if args.sources else None
    profile = _read_json(args.profile) if args.profile else None

    bundle = build_review_bundle(drafts, mapping, sources=sources, profile=profile,
                                 scan_pages=_scan_pages_beside(args.sources))
    _write_json(bundle, args.out)

    n = len(bundle["students"])
    priority = sum(1 for s in bundle["students"] if s.get("우선검토"))
    with_source = sum(1 for s in bundle["students"] if s.get("원문"))
    print(f"검수번들: {n}명(우선 검토 {priority}명, 원문 포함 {with_source}명). 저장: {args.out}")
    print("주의: 이 파일은 실명을 담은 민감 산출물입니다 — 로컬 전용, 검수 후 destroy로 파기하세요.")
    return 0


def _walk_review_diff(value, path="$"):
    """AI용 diff의 모든 키와 문자열을 (경로, 값, 키 여부)로 순회한다."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield f"{path}.{key}", str(key), True
            yield from _walk_review_diff(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_review_diff(item, f"{path}[{index}]")
    elif isinstance(value, str):
        yield path, value, False


def check_review_diff_privacy(diff: dict, roster: dict) -> dict:
    """교사 수정문·메모까지 포함해 AI용 diff의 재가명화 안전성을 검사한다.

    본문 스코프의 이름 WARN도 외부 전송 단계에서는 차단한다. 탐지된 실제 값은
    반환하지 않고 코드별 건수만 돌려 stdout에서 개인정보가 재노출되지 않게 한다.
    """
    forbidden_keys = {"이름", "학번", "성명", "학생명"}
    counts: dict[str, int] = {}
    for _path, text, is_key in _walk_review_diff(diff):
        if is_key and text in forbidden_keys:
            counts["PII_FIELD"] = counts.get("PII_FIELD", 0) + 1
        if not is_key:
            for _level, code, _detail in scan_leak(text, roster, scope="본문"):
                counts[code] = counts.get(code, 0) + 1
    return {"ok": not counts, "counts": counts}


def _cmd_check_review_diff(args) -> int:
    diff = _read_json(args.input)
    roster = _read_json(args.roster)
    if not isinstance(diff, dict):
        print("검수 diff 검사 중단: JSON 최상위는 객체여야 합니다.")
        return 1
    result = check_review_diff_privacy(diff, roster)
    if not result["ok"]:
        summary = ", ".join(
            f"{code} {count}건" for code, count in sorted(result["counts"].items())
        )
        print(f"검수 diff 전송 차단: 개인정보 의심 {sum(result['counts'].values())}건({summary}).")
        print("검수 화면에서 수정문·메모의 실명·학번·이메일을 제거한 뒤 다시 저장하세요.")
        return 1
    import hashlib
    from datetime import datetime, timezone

    diff_path = Path(args.input).resolve()
    sha = hashlib.sha256(diff_path.read_bytes()).hexdigest()
    work_dir = diff_path.parent / "작업파일"
    stamp_dir = work_dir if work_dir.is_dir() else diff_path.parent
    stamp_path = stamp_dir / ".review_diff_verified.json"
    stamp_path.write_text(
        json.dumps(
            {
                "file": diff_path.name,
                "sha256": sha,
                "verified_at": datetime.now(timezone.utc).isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print("검수 diff 개인정보 검사: 구조 필드·수정문·메모 노출 0건. AI용 diff만 회수할 수 있습니다.")
    print(DETECTION_LIMIT_WARNING)
    return 0


def main(argv=None) -> int:
    import argparse
    import sys

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="가명처리 CLI — 명렬(실명·학번)을 로컬에서만 다루고, "
                    "에이전트는 stdout 요약(인원수·건수)만 읽는다."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_roster = sub.add_parser("roster", help="명렬 감지")
    p_roster.add_argument(
        "input", nargs="?",
        help="명단 원본 파일(xlsx 또는 텍스트). --clipboard 사용 시에는 생략한다",
    )
    p_roster.add_argument("--out", required=True, help="명렬.json 저장 경로")
    p_roster.add_argument(
        "--profile",
        help="활동프로파일.json 경로. 성공 시 명단 파일명과 구조 지문(시트명 목록·"
             "헤더행 해시·인원수)을 기록하고, 기록이 이미 있으면 대조해 불일치 시 "
             "exit 1로 멈춘다(백업본 오선택·명단 변경 감지). 다른 키는 보존한다",
    )
    p_roster.add_argument(
        "--clipboard", action="store_true",
        help="비상구 전용 — 종이 사진·스캔처럼 파일로 만들 수 없는 원본일 때만 쓴다. "
             "엑셀에서 학번·이름 두 열을 긁어 복사한 표를 클립보드에서 한 번 읽고 "
             "바로 비운다. 파일이 있으면 언제나 파일 경로가 우선이다",
    )
    p_roster.set_defaults(func=_cmd_roster)

    p_detect = sub.add_parser("detect", help="채점표 후보 탐지(파일명·수정시각·시트 수만 출력)")
    p_detect.add_argument("--dir", default=".", help="검사할 폴더(기본: 현재 폴더)")
    p_detect.set_defaults(func=_cmd_detect)

    p_issue = sub.add_parser("issue", help="제출자 토큰 발급")
    p_issue.add_argument("--roster", required=True, help="명렬.json 경로")
    group = p_issue.add_mutually_exclusive_group(required=True)
    group.add_argument("--submitted", help="쉼표로 구분한 제출자 학번 목록")
    group.add_argument("--submitted-from", help="제출자 학번이 한 줄에 하나씩 있는 텍스트 파일")
    group.add_argument(
        "--submitted-from-answers",
        help="답안 원본 xlsx에서 본문이 채워진 제출자 학번을 직접 추출한다(중간 텍스트 파일 불필요)",
    )
    group.add_argument("--submitted-all", action="store_true",
                        help="명단 전원을 제출자로 처리한다(교사가 전원 제출·평가완료를 확인한 경우 전용)")
    p_issue.add_argument("--sheet", help="--submitted-from-answers 사용 시 처리할 시트명(선택)")
    p_issue.add_argument("--out", required=True, help="매핑.json 저장 경로(기존 파일이 있으면 재사용·추가 발급)")
    p_issue.set_defaults(func=_cmd_issue)

    p_mask = sub.add_parser("mask", help="본문·학번 가명화")
    p_mask.add_argument("input", help='입력 JSON({"items":[{"학번","본문"}]})')
    p_mask.add_argument("--roster", required=True, help="명렬.json 경로")
    p_mask.add_argument("--mapping", required=True, help="매핑.json 경로")
    p_mask.add_argument("--out", required=True, help="토큰본.json 저장 경로")
    p_mask.set_defaults(func=_cmd_mask)

    p_memo = sub.add_parser("memo", help="교사 관찰 메모 토큰화(파일 입력 전용)")
    p_memo.add_argument("input", help="관찰 메모 원본 파일(xlsx 또는 txt/md)")
    p_memo.add_argument("--roster", required=True, help="명렬.json 경로")
    p_memo.add_argument("--mapping", required=True, help="매핑.json 경로")
    p_memo.add_argument("--out", required=True, help="관찰메모.json 저장 경로")
    p_memo.add_argument(
        "--column",
        help="메모 열(엑셀 열 문자 T 등 또는 헤더 이름, 기본: 관찰 메모/메모 등 자동 탐지)",
    )
    p_memo.add_argument(
        "--sheet",
        help="처리할 시트명을 지정한다(xlsx 입력 전용). 지정하지 않으면 메모 데이터가 있는 "
             "시트가 1개일 때 자동 진행하고, 2개 이상이면 학번이 겹치지 않고 헤더가 같을 때 "
             "자동으로 합쳐 진행한다. 학번이 겹치거나 헤더가 다르면 exit 1로 멈춘 뒤 안내한다",
    )
    p_memo.set_defaults(func=_cmd_memo)

    p_answers = sub.add_parser(
        "answers", help="학번·본문 열이 있는 답안 xlsx를 곧장 토큰화(파일 입력 전용)"
    )
    p_answers.add_argument("input", help="답안 원본 xlsx(학번·본문 열 포함, 예: OCR 결과 종합본)")
    p_answers.add_argument("--roster", required=True, help="명렬.json 경로")
    p_answers.add_argument("--mapping", required=True, help="매핑.json 경로")
    p_answers.add_argument("--out", required=True, help="토큰본.json 저장 경로(기존 파일이 있으면 토큰 단위로 병합)")
    p_answers.add_argument(
        "--title-column",
        help="제목 열(엑셀 열 문자 D 또는 '제목' 등). 지정하면 '[제목] ...' 형태로 본문 앞에 합쳐 함께 가명화한다",
    )
    p_answers.add_argument(
        "--sheet",
        help="처리할 시트명을 지정한다. 지정하지 않으면 답안 데이터가 있는 시트가 1개일 때 "
             "자동 진행하고, 2개 이상이면 학번이 겹치지 않고 헤더가 같을 때 자동으로 합쳐 "
             "진행한다. 학번이 겹치거나 헤더가 다르면 exit 1로 멈춘 뒤 안내한다",
    )
    p_answers.set_defaults(func=_cmd_answers)

    p_score = sub.add_parser("score", help="채점표 점수 토큰화(파일 입력 전용)")
    p_score.add_argument(
        "input", nargs="?",
        help="채점표 원본 파일(xlsx). --paste 사용 시에는 생략한다",
    )
    p_score.add_argument("--roster", required=True, help="명렬.json 경로")
    p_score.add_argument("--mapping", required=True, help="매핑.json 경로")
    p_score.add_argument("--out", required=True, help="점수.json 저장 경로")
    p_score.add_argument(
        "--paste",
        help="붙여넣기로 만든 점수원본.json 경로. 지정하면 "
             "xlsx를 열지 않으며 위치 인자(input)도 필요 없다. 교사가 화면에서 학번·점수 "
             "(또는 학번·등급) 두 열을 직접 골라 붙여넣은 값을 그대로 신뢰한다 — 점수 열 "
             "후보가 하나뿐이라 모호성이 감지되지 않는 오염(실측 54.1%%)을 원천 차단한다. "
             "--column/--grade-column/--sum-columns/--sheet와 함께 쓸 수 없다",
    )
    p_score.add_argument(
        "--column",
        help="점수 열(엑셀 열 문자 J/R/AA 또는 헤더 이름, 기본: 점수/총점/합계/평가점수 자동 탐지, "
             "공백 무시). 후보가 여럿이면 이 옵션 없이는 exit 1로 멈추고 선택지를 안내한다",
    )
    p_score.add_argument(
        "--grade-column",
        help="점수 열이 없는 채점표용 — 지정 열(문자 또는 헤더 이름)의 값을 등급 문자열 그대로 담는다",
    )
    p_score.add_argument(
        "--sum-columns",
        help="점수 열이 없는 채점표용 — 지정 범위(예: E:J)의 숫자를 합산해 점수로 쓴다",
    )
    p_score.add_argument(
        "--element-column", action="append",
        help="평가요소별 점수 열. '평가요소=열' 형식으로 반복 지정한다(예: --element-column 해석=C). "
             "--column 총점과 함께 쓸 수 있지만 --grade-column/--sum-columns와는 함께 쓸 수 없다",
    )
    p_score.add_argument(
        "--sheet",
        help="처리할 시트명을 지정한다. 지정하지 않으면 점수(또는 등급·합산) 데이터가 있는 "
             "시트가 1개일 때 자동 진행하고, 2개 이상이면 학번이 겹치지 않고 열의 의미(라벨)가 "
             "같을 때 자동으로 합쳐 진행한다(예: 반별로 나뉜 채점표). 학번이 겹치거나 시트마다 "
             "열의 의미가 다르면 exit 1로 멈춘 뒤 안내한다",
    )
    p_score.add_argument(
        "--clipboard", action="store_true",
        help="비상구 전용 — 파일로 만들 수 없는 원본일 때만 쓴다. 엑셀에서 학번·점수 두 "
             "열을 긁어 복사한 표를 클립보드에서 한 번 읽고 바로 비운다. 숫자 열이 여럿 "
             "이면 조용히 고르지 않고 멈춘다. 다른 입력 옵션과 함께 쓸 수 없다",
    )
    p_score.set_defaults(func=_cmd_score)

    p_confirm = sub.add_parser(
        "confirm-html",
        help="읽기 전용 명단 확인 HTML 생성(실명 포함 — 로컬 전용, destroy 파기 대상)",
    )
    p_confirm.add_argument("--roster", required=True, help="명렬.json 경로")
    p_confirm.add_argument(
        "--mapping",
        help="매핑.json 경로(선택). 있으면 학생별 제출 여부 열을 함께 표시한다",
    )
    p_confirm.add_argument(
        "--out", required=True,
        help="저장 경로. 파일명은 '확인'으로 시작하는 .html이어야 한다(예: 확인.html) — "
             "파기(destroy) 그물에 걸리게 하기 위해서다",
    )
    p_confirm.set_defaults(func=_cmd_confirm_html)

    p_finalize = sub.add_parser("finalize", help="토큰 → 실명 재결합")
    p_finalize.add_argument("input", help='토큰 초안 JSON({"classes":[{"name","students":[{"토큰",...}]}]})')
    p_finalize.add_argument("--roster", required=True, help="명렬.json 경로")
    p_finalize.add_argument("--mapping", required=True, help="매핑.json 경로")
    p_finalize.add_argument("--out", required=True, help="실명초안.json 저장 경로")
    p_finalize.set_defaults(func=_cmd_finalize)

    p_final = sub.add_parser("export-final", help="교사 검수본을 확정본 엑셀로 저장(실명 산출물)")
    p_final.add_argument("input", help="검수본(실명·보관용).json 경로(로컬에서만 읽는다)")
    p_final.add_argument("--roster", required=True, help="명렬.json 경로(학번·이름 대조용)")
    p_final.add_argument("--profile", required=True, help="활동프로파일.json 경로(파일 이름에 쓸 활동명)")
    p_final.add_argument("--out", required=True,
                         help="저장할 폴더. 파일 이름은 '<활동명> 세특 확정본.xlsx'가 된다"
                              "(.xlsx 경로를 주면 그 이름을 쓴다)")
    p_final.add_argument("--teacher-confirmed", action="store_true",
                         help="검수를 마치지 않은 학생이나 정하지 않은 문장이 있어도 저장한다. "
                              "교사가 대화에서 이대로 확정한다고 말했을 때만 쓴다")
    p_final.set_defaults(func=_cmd_export_final)

    p_review = sub.add_parser("review-bundle", help="브라우저 검수용 번들 생성(실명 산출물)")
    p_review.add_argument("--drafts", required=True,
                          help='실명 초안 JSON({"classes":[{"name","students":[{"학번","이름",...}]}]})')
    p_review.add_argument("--mapping", required=True, help="매핑.json 경로(토큰을 붙이는 데 필요)")
    p_review.add_argument("--sources",
                          help='토큰본.json 경로(선택, {"items":[{"토큰","본문"}]}). 있으면 학생별 '
                               "원문을 함께 싣는다(원문 속 토큰은 학번으로 되돌려 싣는다)")
    p_review.add_argument("--profile",
                          help="활동프로파일.json 경로(선택). 없으면 기본값(700/760)을 쓴다")
    p_review.add_argument("--out", required=True, help="검수번들.json 저장 경로(실명 포함 — 로컬 전용)")
    p_review.set_defaults(func=_cmd_review_bundle)

    p_diff = sub.add_parser(
        "check-review-diff",
        help="AI용 검수 diff의 수정문·메모까지 명렬과 대조해 개인정보 재노출을 차단",
    )
    p_diff.add_argument("input", help="검수diff(AI용).json 경로")
    p_diff.add_argument("--roster", required=True, help="명렬.json 경로(로컬 대조 전용)")
    p_diff.set_defaults(func=_cmd_check_review_diff)

    p_destroy = sub.add_parser("destroy", help="가명처리 중간 산출물 파기")
    p_destroy.add_argument("--dir", default=".", help="검사할 폴더(기본: 현재 폴더)")
    p_destroy.add_argument("--yes", action="store_true",
                           help="실제로 삭제한다(없으면 목록만 보여준다)")
    p_destroy.set_defaults(func=_cmd_destroy)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
