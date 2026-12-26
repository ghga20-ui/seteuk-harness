# -*- coding: utf-8 -*-
"""전체 초안 작성 상태와 즉시 저장 CLI의 공개 동작을 검증한다."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "manage_run.py"


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _run(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


@pytest.fixture(autouse=True)
def _scores(tmp_path):
    """작성은 교사의 채점 결과가 있어야 시작된다. 시험마다 가상 점수를 둔다."""
    _write(tmp_path / "점수.json", {"items": [
        {"토큰": f"S-{index:04d}", "점수": 7} for index in range(1, 10)
    ]})


def test_prepare_writes_only_each_workers_assigned_token_records(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    out_dir = tmp_path
    state = tmp_path / "세특실행상태.json"

    _write(source, {"items": [
        {"토큰": "S-0001", "본문": "가상 근거 1"},
        {"토큰": "S-0002", "본문": "가상 근거 2"},
        {"토큰": "S-0003", "본문": "가상 근거 3"},
    ]})
    _write(plan, {
        "워커1": {"소재": ["가상 소재 A"], "학생": ["S-0001", "S-0002"]},
        "워커2": {"소재": ["가상 소재 B"], "학생": ["S-0003"]},
    })
    _write(contract, {"활동명": "가상 수행평가", "목표바이트": 700})

    result = _run(
        "prepare",
        "--activity", "가상 수행평가",
        "--source", source,
        "--plan", plan,
        "--contract", contract,
        "--out-dir", out_dir,
        "--state", state,
    )

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["groups"] == {"total": 2, "done": 0, "pending": 2, "failed": 0}
    saved_state = json.loads(state.read_text(encoding="utf-8"))
    packets = [Path(group["packet"]) for group in saved_state["groups"]]
    assert [path.name for path in packets] == ["세특학생묶음-01.json", "세특학생묶음-02.json"]
    packet_items = [
        json.loads(path.read_text(encoding="utf-8"))["items"]
        for path in packets
    ]
    assert [[item["토큰"] for item in items] for items in packet_items] == [
        ["S-0001", "S-0002"],
        ["S-0003"],
    ]
    assert all(len(items) < 3 for items in packet_items)


def test_status_returns_resume_summary_without_student_tokens(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    out_dir = tmp_path
    state = tmp_path / "세특실행상태.json"
    _write(source, {"items": [
        {"토큰": "S-0001", "본문": "가상 근거 1"},
        {"토큰": "S-0002", "본문": "가상 근거 2"},
    ]})
    _write(plan, {
        "묶음A": {"맥락키": "C-001", "학생": ["S-0001"]},
        "묶음B": {"맥락키": "C-002", "학생": ["S-0002"]},
    })
    _write(contract, {"활동명": "가상 활동"})
    prepared = _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", out_dir,
        "--state", state,
    )
    assert prepared.returncode == 0

    result = _run("status", "--state", state)

    assert result.returncode == 0, result.stderr
    assert "S-0001" not in result.stdout
    assert "S-0002" not in result.stdout
    summary = json.loads(result.stdout)
    assert summary["resume"] == {
        "available": True,
        "next_groups": ["묶음A", "묶음B"],
        "next_packets": ["세특학생묶음-01.json", "세특학생묶음-02.json"],
    }


def test_complete_verifies_artifact_and_resumes_only_remaining_group(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    out_dir = tmp_path
    state = tmp_path / "세특실행상태.json"
    artifact = tmp_path / "세특실행결과-01.json"
    _write(source, {"items": [
        {"토큰": "S-0001", "본문": "가상 근거 1"},
        {"토큰": "S-0002", "본문": "가상 근거 2"},
    ]})
    _write(plan, {
        "묶음A": {"맥락키": "C-001", "학생": ["S-0001"]},
        "묶음B": {"맥락키": "C-002", "학생": ["S-0002"]},
    })
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", out_dir,
        "--state", state,
    ).returncode == 0
    _write(artifact, {"students": [{"토큰": "S-0001", "세특": "가상 초안"}]})

    result = _run(
        "complete", "--state", state, "--group", "묶음A", "--artifact", artifact
    )

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["groups"] == {"total": 2, "done": 1, "pending": 1, "failed": 0}
    assert summary["resume"]["next_groups"] == ["묶음B"]
    saved = json.loads(state.read_text(encoding="utf-8"))
    first = saved["groups"][0]
    assert first["status"] == "DONE"
    assert first["artifact"]["path"] == str(artifact.resolve())
    assert len(first["artifact"]["sha256"]) == 64


def test_save_alias_records_batch_and_reports_student_progress(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특작성상태.json"
    artifact = tmp_path / "세특작성결과-01.json"
    _write(source, {"items": [
        {"토큰": "S-0001", "본문": "가상 근거 1"},
        {"토큰": "S-0002", "본문": "가상 근거 2"},
    ]})
    _write(plan, {
        "B-001": {"맥락키": "C-001", "학생": ["S-0001"]},
        "B-002": {"맥락키": "C-002", "학생": ["S-0002"]},
    })
    _write(contract, {"활동명": "가상 활동"})
    assert _run("prepare", "--activity", "가상 활동", "--source", source,
                "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
                "--state", state).returncode == 0
    _write(artifact, {"students": [{"토큰": "S-0001", "세특": "가상 초안"}]})

    result = _run("save", "--state", state, "--batch", "B-001", "--artifact", artifact)

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["students"] == {"total": 2, "completed": 1, "remaining": 1}
    assert summary["generation_policy"]["model_calls_per_batch"] == 1
    assert summary["generation_policy"]["generation_tools_allowed"] is False


def test_packet_embeds_single_call_no_tool_generation_policy(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특작성상태.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"B-001": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run("prepare", "--activity", "가상 활동", "--source", source,
                "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
                "--state", state).returncode == 0

    packet = json.loads((tmp_path / "세특학생묶음-01.json").read_text(encoding="utf-8"))

    assert packet["generation_policy"]["model_calls_per_batch"] == 1
    assert packet["generation_policy"]["generation_tools_allowed"] is False
    assert packet["generation_policy"]["save_immediately"] is True
    assert packet["generation_policy"]["max_generation_attempts"] == 2


def test_status_refuses_resume_when_original_source_changed(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0
    _write(source, {"items": [{"토큰": "S-0001", "본문": "변경된 가상 근거"}]})

    result = _run("status", "--state", state)

    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "INPUT_CHANGED:source"


def test_finish_closes_only_fully_completed_run(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    artifact = tmp_path / "세특실행결과-01.json"
    final_artifact = tmp_path / "토큰초안_전체.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0
    premature = _run("finish", "--state", state, "--artifact", final_artifact)
    assert premature.returncode == 2
    assert json.loads(premature.stdout)["code"] == "GROUPS_INCOMPLETE"

    _write(artifact, {"students": [{"토큰": "S-0001", "세특": "가상 초안"}]})
    _write(final_artifact, {"students": [{"토큰": "S-0001", "세특": "가상 초안"}]})
    assert _run(
        "complete", "--state", state, "--group", "묶음A", "--artifact", artifact
    ).returncode == 0

    result = _run("finish", "--state", state, "--artifact", final_artifact)

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["status"] == "COMPLETE"
    assert summary["resume"]["available"] is False

    _write(final_artifact, {"students": [{"토큰": "S-0001", "세특": "변경된 최종 초안"}]})
    changed = _run("status", "--state", state)
    assert changed.returncode == 2
    assert json.loads(changed.stdout)["code"] == "FINAL_ARTIFACT_CHANGED"


def test_discover_finds_nonrecursive_resumable_state(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태_가상.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0
    nested = tmp_path / "하위"
    nested.mkdir()
    (nested / "세특실행상태_무시.json").write_text("{}", encoding="utf-8")

    result = _run("discover", "--dir", tmp_path)

    assert result.returncode == 0, result.stderr
    assert "S-0001" not in result.stdout
    found = json.loads(result.stdout)
    assert found["count"] == 1
    assert found["runs"][0]["file"] == "세특실행상태_가상.json"
    assert found["runs"][0]["activity"] == "가상 활동"
    assert found["runs"][0]["resume"]["available"] is True


def test_fail_records_safe_code_and_keeps_group_resumable(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0

    result = _run(
        "fail", "--state", state, "--group", "묶음A", "--code", "WORKER_LIMIT"
    )

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["groups"]["failed"] == 1
    assert summary["resume"]["next_groups"] == ["묶음A"]
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["groups"][0]["error_code"] == "WORKER_LIMIT"
    assert saved["groups"][0]["attempts"] == 1


def test_prepare_rejects_unknown_unassigned_and_twice_assigned_tokens(tmp_path):
    source = tmp_path / "토큰본.json"
    contract = tmp_path / "생성계약.json"
    _write(source, {"items": [
        {"토큰": "S-0001", "본문": "가상 근거 1"},
        {"토큰": "S-0002", "본문": "가상 근거 2"},
    ]})
    _write(contract, {"활동명": "가상 활동"})
    cases = [
        ({"묶음A": {"맥락키": "C-001", "학생": ["S-9999"]}}, "PLAN_TOKEN_UNKNOWN"),
        ({"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}}, "PLAN_TOKEN_UNASSIGNED"),
        ({
            "묶음A": {"맥락키": "C-001", "학생": ["S-0001"]},
            "묶음B": {"맥락키": "C-002", "학생": ["S-0001", "S-0002"]},
        }, "PLAN_TOKEN_ASSIGNED_TWICE"),
    ]

    for index, (plan_value, expected_code) in enumerate(cases):
        case_dir = tmp_path / str(index)
        case_dir.mkdir()
        plan = case_dir / "배분.json"
        _write(plan, plan_value)
        result = _run(
            "prepare", "--activity", "가상 활동", "--source", source,
            "--plan", plan, "--contract", contract,
            "--out-dir", case_dir, "--state", case_dir / "상태.json",
        )
        assert result.returncode == 2
        assert json.loads(result.stdout)["code"] == expected_code


def test_complete_rejects_artifact_with_wrong_token_set(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    artifact = tmp_path / "세특실행결과-01.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0
    _write(artifact, {"students": [{"토큰": "S-9999", "세특": "가상 초안"}]})

    result = _run(
        "complete", "--state", state, "--group", "묶음A", "--artifact", artifact
    )

    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "ARTIFACT_TOKEN_MISMATCH"
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["groups"][0]["status"] == "PENDING"


def test_complete_rejects_packet_changed_after_prepare(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    artifact = tmp_path / "세특실행결과-01.json"
    _write(source, {"items": [
        {"토큰": "S-0001", "본문": "가상 근거 1"},
        {"토큰": "S-0002", "본문": "가상 근거 2"},
    ]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001", "S-0002"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0
    saved = json.loads(state.read_text(encoding="utf-8"))
    packet = Path(saved["groups"][0]["packet"])
    packet_value = json.loads(packet.read_text(encoding="utf-8"))
    packet_value["items"] = packet_value["items"][:1]
    _write(packet, packet_value)
    _write(artifact, {"students": [{"토큰": "S-0001", "세특": "가상 초안"}]})

    result = _run(
        "complete", "--state", state, "--group", "묶음A", "--artifact", artifact
    )

    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "PACKET_CHANGED"


def test_discover_marks_changed_input_state_as_stale(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0
    _write(contract, {"활동명": "변경된 가상 활동"})

    result = _run("discover", "--dir", tmp_path)

    assert result.returncode == 0
    found = json.loads(result.stdout)["runs"][0]
    assert found["status"] == "STALE"
    assert found["stale"] is True
    assert found["error_code"] == "INPUT_CHANGED:contract"


def test_prepare_requires_packets_in_same_activity_directory_as_state(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})

    result = _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path / "하위폴더",
        "--state", tmp_path / "세특실행상태.json",
    )

    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "OUTPUT_DIR_MUST_MATCH_STATE_DIR"


def test_prepare_allows_same_context_split_across_groups(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    _write(source, {"items": [
        {"토큰": "S-0001", "본문": "가상 근거 1"},
        {"토큰": "S-0002", "본문": "가상 근거 2"},
    ]})
    _write(plan, {
        "묶음A": {"맥락키": "C-001", "학생": ["S-0001"]},
        "묶음B": {"맥락키": "C-001", "학생": ["S-0002"]},
    })
    _write(contract, {"활동명": "가상 활동"})

    result = _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", tmp_path / "세특실행상태.json",
    )

    assert result.returncode == 0, result.stderr
    state = json.loads((tmp_path / "세특실행상태.json").read_text(encoding="utf-8"))
    assert [group["context_ids"] for group in state["groups"]] == [["C-001"], ["C-001"]]


def test_plan_splits_large_same_context_and_preserves_class_boundaries(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    _write(source, {"classes": [
        {"name": "1반", "students": [
            {"토큰": f"S-{index:04d}", "맥락키": "C-001", "본문": "가상 근거"}
            for index in range(1, 7)
        ]},
        {"name": "2반", "students": [
            {"토큰": "S-0007", "맥락키": "C-001", "본문": "가상 근거"}
        ]},
    ]})

    result = _run("plan", "--source", source, "--out", plan, "--max-students", 5)

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["students"] == 7
    assert summary["batches"] == 3
    saved = json.loads(plan.read_text(encoding="utf-8"))
    assert [value["class_id"] for value in saved.values()] == ["1반", "1반", "2반"]
    assert [value["context_id"] for value in saved.values()] == ["C-001", "C-001", "C-001"]


def test_merge_restores_original_class_and_student_order(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    artifact1 = tmp_path / "세특실행결과-01.json"
    artifact2 = tmp_path / "세특실행결과-02.json"
    merged = tmp_path / "토큰초안_전체.json"
    _write(source, {"classes": [
        {"name": "1반", "students": [{"토큰": "S-0001", "맥락키": "C-001"}]},
        {"name": "2반", "students": [{"토큰": "S-0002", "맥락키": "C-001"}]},
    ]})
    _write(plan, {
        "B-001": {"batch_id": "B-001", "context_id": "C-001", "class_id": "1반", "학생": ["S-0001"]},
        "B-002": {"batch_id": "B-002", "context_id": "C-001", "class_id": "2반", "학생": ["S-0002"]},
    })
    _write(contract, {"활동명": "가상 활동"})
    assert _run("prepare", "--activity", "가상 활동", "--source", source, "--plan", plan,
                "--contract", contract, "--out-dir", tmp_path, "--state", state).returncode == 0
    _write(artifact1, {"students": [{"토큰": "S-0001", "class_id": "1반", "세특": "초안 1"}]})
    _write(artifact2, {"students": [{"토큰": "S-0002", "class_id": "2반", "세특": "초안 2"}]})
    assert _run("complete", "--state", state, "--group", "B-001", "--artifact", artifact1).returncode == 0
    assert _run("complete", "--state", state, "--group", "B-002", "--artifact", artifact2).returncode == 0

    result = _run("merge", "--state", state, "--out", merged)

    assert result.returncode == 0, result.stderr
    value = json.loads(merged.read_text(encoding="utf-8"))
    assert [item["class_id"] for item in value["classes"]] == ["1반", "2반"]
    assert [item["students"][0]["토큰"] for item in value["classes"]] == ["S-0001", "S-0002"]


def test_quality_reports_similarity_as_nonblocking_signal(tmp_path):
    drafts = tmp_path / "토큰초안.json"
    _write(drafts, {"students": [
        {"토큰": "S-0001", "세특": "주장을 제시함. 근거를 탐구함."},
        {"토큰": "S-0002", "세특": "주장을 제시함. 근거를 탐구함."},
        {"토큰": "S-0003", "세특": "다른 과정을 설명함."},
    ]})

    result = _run("quality", "--drafts", drafts, "--min-repeat", 2)

    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["exact_duplicate_groups"] == 1
    assert summary["blocking"] is False
    assert any(item["ending"] == "제시함" for item in summary["repeated_endings"])


def test_status_detects_completed_artifact_changed_after_checkpoint(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    artifact = tmp_path / "세특실행결과-01.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0
    _write(artifact, {"students": [{"토큰": "S-0001", "세특": "가상 초안"}]})
    assert _run(
        "complete", "--state", state, "--group", "묶음A", "--artifact", artifact
    ).returncode == 0
    _write(artifact, {"students": [{"토큰": "S-0001", "세특": "변경된 초안"}]})

    result = _run("status", "--state", state)

    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "GROUP_ARTIFACT_CHANGED"


def test_complete_rejects_artifact_outside_managed_activity_path(tmp_path):
    source = tmp_path / "토큰본.json"
    plan = tmp_path / "배분.json"
    contract = tmp_path / "생성계약.json"
    state = tmp_path / "세특실행상태.json"
    outside = tmp_path / "하위"
    outside.mkdir()
    artifact = outside / "세특실행결과-01.json"
    _write(source, {"items": [{"토큰": "S-0001", "본문": "가상 근거"}]})
    _write(plan, {"묶음A": {"맥락키": "C-001", "학생": ["S-0001"]}})
    _write(contract, {"활동명": "가상 활동"})
    assert _run(
        "prepare", "--activity", "가상 활동", "--source", source,
        "--plan", plan, "--contract", contract, "--out-dir", tmp_path,
        "--state", state,
    ).returncode == 0
    _write(artifact, {"students": [{"토큰": "S-0001", "세특": "가상 초안"}]})

    result = _run(
        "complete", "--state", state, "--group", "묶음A", "--artifact", artifact
    )

    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "ARTIFACT_PATH_UNMANAGED"


def test_skill_documents_single_call_immediate_save_and_resume_contract():
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    execution = (ROOT / "references" / "execution-contract.md").read_text(encoding="utf-8")
    recipes = (ROOT / "references" / "cli-recipes.md").read_text(encoding="utf-8")

    assert "전체 초안 생성" in skill
    assert "한 묶음당 모델 호출은 기본 1회" in skill
    assert "모델 호출 1회" in execution
    assert "즉시 파일에 저장" in execution
    assert "총토큰 차이는 크지 않다" in execution
    assert "manage_run.py discover" in recipes
    assert "manage_run.py prepare" in recipes
    assert "manage_run.py plan" in recipes
    assert "manage_run.py merge" in recipes
    assert "manage_run.py quality" in recipes
    assert "manage_run.py save" in recipes
    assert "manage_run.py finish" in recipes
    assert "기본 동시 생성은 1개" in execution
    assert "원본의 반·학생 순서" in execution


def _prepared(tmp_path, items):
    source, plan, contract, state = (tmp_path / name for name in (
        "토큰본.json", "배분.json", "생성계약.json", "세특작성상태.json"))
    _write(source, {"items": items})
    _write(contract, {"활동명": "가상 활동"})
    assert _run("plan", "--source", source, "--out", plan).returncode == 0
    return state, _run("prepare", "--activity", "가상 활동", "--source", source, "--plan", plan,
                       "--contract", contract, "--out-dir", tmp_path, "--state", state)


def test_prepare_attaches_scores_levels_and_memos_to_each_packet(tmp_path):
    _write(tmp_path / "점수.json", {"items": [{"토큰": "S-0001", "점수": 9, "요소점수": {"근거": 4}}]})
    _write(tmp_path / "관찰메모.json", {"items": [{"토큰": "S-0002", "메모": "가상 관찰"}]})
    _write(tmp_path / "활동프로파일.json", {"평가구조": {"총점구간": {"상": 8, "중": 5}}})

    _, result = _prepared(tmp_path, [{"토큰": f"S-000{n}", "반": "1-1", "본문": "가상 근거"} for n in (1, 2, 3)])

    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["students_without_evaluation"] == 1
    packet = json.loads((tmp_path / "세특학생묶음-01.json").read_text(encoding="utf-8"))
    first, second, third = packet["items"]
    assert (first["점수"], first["수준"], first["요소점수"]) == (9, "상", {"근거": 4})
    assert second["메모"] == "가상 관찰"
    assert third["평가자료"] == "없음"
    assert "짝" in packet["output_format"]["students"][0]


def test_prepare_refuses_to_start_without_any_teacher_evaluation(tmp_path):
    (tmp_path / "점수.json").unlink()

    state, result = _prepared(tmp_path, [{"토큰": "S-0001", "본문": "가상 근거"}])

    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "EVALUATION_DATA_MISSING"
    assert not state.exists()


def test_status_goes_stale_when_scores_change_after_prepare(tmp_path):
    state, _ = _prepared(tmp_path, [{"토큰": "S-0001", "본문": "가상 근거"}])
    _write(tmp_path / "점수.json", {"items": [{"토큰": "S-0001", "점수": 1}]})

    assert json.loads(_run("status", "--state", state).stdout)["code"] == "INPUT_CHANGED:scores"


def test_merge_of_flat_source_returns_classes_the_verifier_can_read(tmp_path):
    state, _ = _prepared(tmp_path, [
        {"토큰": "S-0001", "반": "1-1", "본문": "가상 근거"},
        {"토큰": "S-0002", "반": "1-2", "본문": "가상 근거"},
    ])
    for index in (1, 2):
        artifact = tmp_path / f"세특작성결과-0{index}.json"
        _write(artifact, {"students": [{"토큰": f"S-000{index}", "세특": "가상 초안"}]})
        assert _run("save", "--state", state, "--batch", f"B-00{index}", "--artifact", artifact).returncode == 0

    merged = tmp_path / "토큰초안_전체.json"
    assert _run("merge", "--state", state, "--out", merged).returncode == 0

    classes = json.loads(merged.read_text(encoding="utf-8"))["classes"]
    assert [(c["name"], [s["토큰"] for s in c["students"]]) for c in classes] == [
        ("1-1", ["S-0001"]), ("1-2", ["S-0002"])]
