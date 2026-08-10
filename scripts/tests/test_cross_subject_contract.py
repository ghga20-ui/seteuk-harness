# -*- coding: utf-8 -*-
"""범교과 최소 계약 리허설 — 실제 어댑터 지원을 가장하지 않고 공통 구조만 검증한다."""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pseudonymize import build_review_bundle
from verify_seteuk import verify_token_drafts


CASES = [
    ("수학 탐구", "해결 전략 설명", "서면 산출물"),
    ("과학 실험", "결과 해석", "실험·실습 기록"),
    ("사회 토론", "근거를 활용한 주장", "발표·토론 전사"),
    ("정보 프로젝트", "구현과 테스트", "코드·프로젝트 기록"),
    ("예술 실기", "표현 과정 수정", "교사 직접 관찰메모"),
    ("체육 실기", "수행 과정 조절", "교사 직접 관찰메모"),
]


ROOT = Path(__file__).resolve().parents[2]


def _read_contract(relative_path):
    return (ROOT / relative_path).read_text(encoding="utf-8")


def test_writing_quality_contract_stays_single_activity_and_cross_subject():
    skill = _read_contract("SKILL.md")
    patterns = _read_contract("wiki/구조패턴.md")
    expressions = _read_contract("wiki/표현사전.md")
    rubric = _read_contract("wiki/루브릭.md")
    learning = _read_contract("references/review-and-learning-contract.md")

    assert "단일 수행 활동" in skill
    assert "개별 초점" in skill
    assert "확인 가능한 사고행동" in skill
    assert "범교과 사고행동" in expressions
    assert "서면·관찰·실험·실습·코드·프로젝트·발표·토론·실기" in patterns
    assert "GROWTH_UNSUPPORTED" in rubric
    assert "ACTIVITY_LISTING" in rubric
    assert "THINKING_OMITTED" in rubric
    assert "전이 검사" in rubric
    assert "작성 선택 규칙 후보" in learning


def _profile(activity, element):
    return {
        "활동명": activity,
        "문두": f"{activity}에서",
        "목표바이트": 20,
        "상한바이트": 500,
        "평가자료": "가상 평가 자료(계약 테스트)",
        "평가구조": {
            "평가요소": [{
                "이름": element,
                "수준": {"상": "충분히 확인", "중": "일부 확인", "하": "기초 확인"},
            }],
            "판정출처": "가상 루브릭",
        },
    }


def _student(activity, element, source, verdict="PASS"):
    review = {
        "pair_id": "P01",
        "verdict": verdict,
        "code": None if verdict == "PASS" else "SOURCE_MISMATCH",
        "reason": None if verdict == "PASS" else "출처의 확인 범위보다 서술이 강함",
    }
    return {
        "토큰": "S-AA01",
        "세특": f"{activity}에서 확인 가능한 수행 과정을 구체적으로 설명함.",
        "예외": False,
        "짝": [{
            "id": "P01", "유형": "평가", "출처": source,
            "세특": "확인 가능한 수행 과정", "원문": "수행 과정",
            "평가요소": {"이름": element, "수준": "상"},
            "판정출처": "가상 루브릭", "상태": "자동확인",
        }],
        "짝없음": [],
        "의미검수": [review],
    }


@pytest.mark.parametrize("activity,element,source", CASES)
def test_cross_subject_structured_pair_contract(activity, element, source):
    student = _student(activity, element, source)
    report = verify_token_drafts(
        {"classes": [{"name": "가상반", "students": [student]}]},
        _profile(activity, element),
    )
    codes = [code for _, code, _ in report["rows"][0]["issues"]]
    assert not any(code.startswith("SEMANTIC_REVIEW") for code in codes)
    assert not any(code.startswith("EVALUATION_") for code in codes)


def test_source_mismatch_review_reaches_priority_reason():
    activity, element, source = CASES[2]
    student = _student(activity, element, source, verdict="REVIEW")
    named = dict(student)
    named.pop("토큰")
    named.update({"학번": "10101", "이름": "가상학생"})
    bundle = build_review_bundle(
        {"classes": [{"name": "가상반", "students": [named]}]},
        {"map": {"10101": "S-AA01"}},
        profile=_profile(activity, element),
        rules={"금지어휘": [], "금지문자패턴": "$^"},
    )
    reasons = bundle["students"][0]["우선검수사유"]
    assert any(
        reason["code"] == "SOURCE_MISMATCH" and reason["pair_id"] == "P01"
        for reason in reasons
    )
