# -*- coding: utf-8 -*-
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pseudonymize import build_review_bundle
from verify_seteuk import verify_token_drafts


PROFILE = {
    "문두": "가상 활동에서", "목표바이트": 20, "상한바이트": 760,
    "평가구조": {
        "평가요소": [{"이름": "해석", "수준": {"상": "충분", "중": "보통", "하": "기초"}}],
        "판정출처": "루브릭",
    },
}


def student(**updates):
    value = {
        "토큰": "S-AB12", "세특": "가상 활동에서 작품을 해석함.", "예외": False,
        "짝": [{"id": "P1", "유형": "근거", "출처": "교사 관찰",
                "평가요소": {"이름": "해석", "수준": "상"},
                "판정출처": "루브릭", "상태": "확정"}],
        "짝없음": [],
        "의미검수": [{"pair_id": "P1", "verdict": "PASS",
                  "code": None, "reason": None}],
    }
    value.update(updates)
    return value


def report_for(value, profile=PROFILE):
    return verify_token_drafts(
        {"classes": [{"name": "1반", "students": [value]}]}, profile,
        require_semantic_review=True,
    )


def issue_codes(report):
    return [code for _, code, _ in report["rows"][0]["issues"]]


def test_legacy_pairs_do_not_activate_semantic_gate():
    legacy = student(짝=[{"n": 1, "세특": "해석함", "원문": "해석했다"}])
    legacy.pop("의미검수")
    assert not any(code.startswith("SEMANTIC_REVIEW") for code in issue_codes(report_for(legacy)))


def test_first_deterministic_pass_allows_structured_pairs_before_semantic_stage():
    value = student()
    value.pop("의미검수")
    report = verify_token_drafts(
        {"classes": [{"name": "1반", "students": [value]}]}, PROFILE
    )
    assert "SEMANTIC_REVIEW_MISSING" not in issue_codes(report)


def test_expensive_semantic_gate_can_skip_explicit_low_risk_student():
    value = student(의미검수대상=False)
    value.pop("의미검수")
    assert "SEMANTIC_REVIEW_MISSING" not in issue_codes(report_for(value))


def test_expensive_semantic_gate_still_requires_explicit_risk_student():
    value = student(의미검수대상=True)
    value.pop("의미검수")
    assert "SEMANTIC_REVIEW_MISSING" in issue_codes(report_for(value))


def test_new_contract_requires_exactly_one_result_per_pair():
    missing = student(의미검수=[])
    duplicate = student(의미검수=[
        {"pair_id": "P1", "verdict": "PASS", "code": "LEAP", "reason": "확인"},
        {"pair_id": "P1", "verdict": "REVIEW", "code": "LEAP", "reason": "재확인"},
    ])
    unknown = student(의미검수=[
        {"pair_id": "P2", "verdict": "PASS", "code": "LEAP", "reason": "확인"}
    ])
    assert "SEMANTIC_REVIEW_MISSING" in issue_codes(report_for(missing))
    assert "SEMANTIC_REVIEW_DUPLICATE" in issue_codes(report_for(duplicate))
    assert "SEMANTIC_REVIEW_UNKNOWN_PAIR" in issue_codes(report_for(unknown))


def test_bad_verdict_and_long_reason_fail_loud():
    bad = student(의미검수=[{
        "pair_id": "P1", "verdict": "OK", "code": "LEAP", "reason": "가" * 241
    }])
    assert issue_codes(report_for(bad)).count("SEMANTIC_REVIEW_INVALID") >= 2


def test_vague_teacher_review_code_is_rejected():
    vague = student(의미검수=[{
        "pair_id": "P1", "verdict": "REVIEW", "code": "TEACHER_REVIEW",
        "reason": "근거의 충분성 또는 예외 상태를 교사가 확인할 필요가 있음",
    }])
    assert "SEMANTIC_REVIEW_VAGUE" in issue_codes(report_for(vague))


def test_unknown_semantic_review_code_is_rejected():
    unknown = student(의미검수=[{
        "pair_id": "P1", "verdict": "REVIEW", "code": "CHECK_THIS",
        "reason": "구체적 원인 없음",
    }])
    assert "SEMANTIC_REVIEW_CODE_UNKNOWN" in issue_codes(report_for(unknown))


def test_structured_unpaired_requires_and_accepts_review_result():
    value = student(
        짝없음=[{"id": "N1", "세특": "근거 미확인 구절", "유형": "해석", "상태": "승인대기"}],
        의미검수=[
            {"pair_id": "P1", "verdict": "PASS", "code": None, "reason": None},
            {"pair_id": "N1", "verdict": "REVIEW", "code": "NO_EVIDENCE",
             "reason": "답안과 관찰메모에서 근거 미확인"},
        ],
    )
    assert not any(code.startswith("SEMANTIC_REVIEW") for code in issue_codes(report_for(value)))


def test_evaluation_element_and_source_are_checked():
    bad_pair = dict(student()["짝"][0])
    bad_pair["평가요소"] = {"이름": "해석", "수준": "최상"}
    bad_pair["판정출처"] = "학생 추정"
    codes = issue_codes(report_for(student(짝=[bad_pair])))
    assert "EVALUATION_ELEMENT" in codes
    assert "EVALUATION_SOURCE" in codes


def test_review_bundle_preserves_pairs_and_normalizes_unpaired_and_reasons():
    named = student()
    named.pop("토큰")
    named.update({"학번": "10101", "이름": "가상", "짝없음": [
        "근거 없음", {"code": "SOURCE_MISMATCH", "설명": "출처 불일치"}
    ]})
    named["의미검수"] = [{"pair_id": "P1", "verdict": "REVIEW",
                       "code": "LEAP", "reason": "추론 비약"}]
    bundle = build_review_bundle(
        {"classes": [{"name": "1반", "students": [named]}]},
        {"map": {"10101": "S-AB12"}}, profile=PROFILE,
        rules={"금지어휘": [], "금지문자패턴": "$^"},
    )
    saved = bundle["students"][0]
    assert saved["짝"][0]["id"] == "P1"
    assert saved["짝"][0]["유형"] == "근거"
    assert saved["짝없음"][0] == "근거 없음"
    assert saved["의미검수"][0]["code"] == "LEAP"
    structured = saved["우선검수사유"]
    assert any(reason["code"] == "NO_EVIDENCE" for reason in structured)
    assert any(reason["code"] == "SOURCE_MISMATCH" for reason in structured)
    assert any(reason["code"] == "LEAP" and reason["pair_id"] == "P1"
               for reason in structured)
    assert saved["우선검토"]
