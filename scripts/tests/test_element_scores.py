# -*- coding: utf-8 -*-
import json
from pathlib import Path
import sys

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pseudonymize import main


def _files(tmp_path):
    roster = tmp_path / "roster.json"
    mapping = tmp_path / "mapping.json"
    roster.write_text(json.dumps({"students": [
        {"학번": "10101", "이름": "가상일"},
        {"학번": "10102", "이름": "가상이"},
    ]}, ensure_ascii=False), encoding="utf-8")
    mapping.write_text(json.dumps({"map": {
        "10101": "S-AA01", "10102": "S-AA02"
    }}, ensure_ascii=False), encoding="utf-8")
    book = tmp_path / "scores.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["학번", "총점", "해석", "근거 활용"])
    ws.append(["10101", 18, 5, 4])
    ws.append(["10102", 15, 3, 5])
    wb.save(book)
    return roster, mapping, book


def test_element_columns_collect_tokenized_component_scores(tmp_path, capsys):
    roster, mapping, book = _files(tmp_path)
    out = tmp_path / "element-scores.json"
    code = main([
        "score", str(book), "--roster", str(roster), "--mapping", str(mapping),
        "--out", str(out), "--column", "B",
        "--element-column", "해석=C", "--element-column", "근거 활용=D",
    ])
    assert code == 0
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["평가요소"] == [
        {"이름": "해석", "열": "C — 해석"},
        {"이름": "근거 활용", "열": "D — 근거 활용"},
    ]
    by_token = {item["토큰"]: item for item in saved["items"]}
    assert by_token["S-AA01"]["점수"] == 18
    assert by_token["S-AA01"]["요소점수"] == {"해석": 5, "근거 활용": 4}
    stdout = capsys.readouterr().out
    assert "요소별 점수 수집: 2명(평가요소 2개)" in stdout
    assert "10101" not in stdout and "가상일" not in stdout


def test_element_column_rejects_bad_or_duplicate_specs(tmp_path, capsys):
    roster, mapping, book = _files(tmp_path)
    out = tmp_path / "bad.json"
    code = main([
        "score", str(book), "--roster", str(roster), "--mapping", str(mapping),
        "--out", str(out), "--element-column", "해석",
    ])
    assert code == 1
    assert "평가요소=열" in capsys.readouterr().out
    assert not out.exists()

    code = main([
        "score", str(book), "--roster", str(roster), "--mapping", str(mapping),
        "--out", str(out), "--element-column", "해석=C", "--element-column", "해석=D",
    ])
    assert code == 1
    assert "중복" in capsys.readouterr().out
    assert not out.exists()
