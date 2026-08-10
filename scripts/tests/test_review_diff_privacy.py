# -*- coding: utf-8 -*-
"""검수 diff가 교사 수정문·메모를 통해 개인정보를 재노출하지 않는지 검사한다."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pseudonymize as P


ROSTER = {"students": [{"학번": "20301", "이름": "가상가"}]}


def test_clean_review_diff_passes():
    diff = {"변경": [{"토큰": "S-0001", "전": "기존 문장", "후": "고친 문장",
                      "검수메모": "평가 강도를 낮춤"}]}
    assert P.check_review_diff_privacy(diff, ROSTER) == {"ok": True, "counts": {}}


def test_name_inside_teacher_edit_is_blocked():
    result = P.check_review_diff_privacy(
        {"변경": [{"토큰": "S-0001", "후": "가상가 학생이 수행함"}]}, ROSTER
    )
    assert result["ok"] is False
    assert result["counts"]["NAME_LEAK"] >= 1


def test_id_email_and_pii_field_are_blocked_without_returning_values():
    result = P.check_review_diff_privacy(
        {"변경": [{"학번": "20301", "검수메모": "teacher@example.org"}]}, ROSTER
    )
    assert result["ok"] is False
    assert result["counts"]["PII_FIELD"] == 1
    assert result["counts"]["ID_LEAK"] >= 1
    assert result["counts"]["EMAIL_LEAK"] >= 1
    assert "20301" not in json.dumps(result, ensure_ascii=False)
