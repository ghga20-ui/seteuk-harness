#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""토큰 효율적인 활동 실행 조각과 재개 상태를 관리한다.

이 CLI는 토큰화가 끝난 자료만 다룬다. 실명 명렬·매핑·채점표 원본은
입력으로 받지 않는다. stdout에는 학생 토큰이나 근거 본문을 출력하지 않는다.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from datetime import datetime, timezone


SCHEMA_VERSION = 2
TOKEN_KEYS = ("토큰", "token")
MEMBER_KEYS = ("학생", "tokens", "토큰")
CONTEXT_KEYS = ("context_id", "맥락키", "context_key", "소재")
CLASS_KEYS = ("class_id", "반", "class")
TEXT_KEYS = ("본문", "text", "원문", "답안", "세특")
ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")
GENERATION_POLICY = {
    "students_per_request": "3-5",
    "model_calls_per_batch": 1,
    "generation_tools_allowed": False,
    "self_review_loop_allowed": False,
    "save_immediately": True,
    "default_concurrency": 1,
    "max_concurrency": 2,
    "max_generation_attempts": 2,
    "max_rewrite_per_student": 1,
}

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


class RunStateError(ValueError):
    """실행 상태나 입력 계약이 잘못됐을 때 사용한다."""


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise RunStateError(f"INPUT_READ_FAILED:{path.name}") from exc
    except json.JSONDecodeError as exc:
        raise RunStateError(f"INPUT_JSON_INVALID:{path.name}") from exc


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False, newline="\n"
    ) as handle:
        handle.write(text)
        temporary = Path(handle.name)
    os.replace(temporary, path)


def records_from(data) -> list[dict]:
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict) and isinstance(data.get("items"), list):
        records = data["items"]
    elif isinstance(data, dict) and isinstance(data.get("students"), list):
        records = data["students"]
    elif isinstance(data, dict) and isinstance(data.get("classes"), list):
        records = []
        for classroom in data["classes"]:
            if isinstance(classroom, dict) and isinstance(classroom.get("students"), list):
                records.extend(classroom["students"])
    else:
        raise RunStateError("SOURCE_RECORDS_NOT_FOUND")
    if not all(isinstance(record, dict) for record in records):
        raise RunStateError("SOURCE_RECORD_INVALID")
    return records


def records_with_origin(data) -> tuple[list[dict], dict]:
    """원본 순서와 반 경계를 보존한 레코드를 만든다."""
    if isinstance(data, dict) and isinstance(data.get("classes"), list):
        records = []
        classes = []
        for index, classroom in enumerate(data["classes"], start=1):
            if not isinstance(classroom, dict) or not isinstance(classroom.get("students"), list):
                raise RunStateError("SOURCE_RECORD_INVALID")
            class_id = next(
                (str(classroom[key]) for key in ("class_id", "id", "name", "반")
                 if classroom.get(key) not in (None, "")),
                f"CLASS-{index:02d}",
            )
            tokens = []
            for item in classroom["students"]:
                if not isinstance(item, dict):
                    raise RunStateError("SOURCE_RECORD_INVALID")
                copied = dict(item)
                copied.setdefault("class_id", class_id)
                records.append(copied)
                tokens.append(record_token(copied))
            classes.append({
                "class_id": class_id,
                "name": str(classroom.get("name", class_id)),
                "tokens": tokens,
            })
        return records, {"shape": "classes", "classes": classes, "class_required": True}

    records = [dict(record) for record in records_from(data)]
    shape = "list" if isinstance(data, list) else (
        "students" if isinstance(data, dict) and isinstance(data.get("students"), list) else "items"
    )
    explicit = any(any(record.get(key) not in (None, "") for key in CLASS_KEYS) for record in records)
    return records, {"shape": shape, "classes": [], "class_required": explicit}


def record_class(record: dict) -> str:
    for key in CLASS_KEYS:
        value = record.get(key)
        if value not in (None, ""):
            return str(value)
    return "UNSPECIFIED"


def record_context(record: dict) -> str:
    for key in ("context_id", "맥락키", "context_key"):
        value = record.get(key)
        if value not in (None, ""):
            return str(value)
    raw = next((str(record[key]) for key in ("소재", "핵심소재", "과제") if record.get(key)), "GENERAL")
    return "C-" + hashlib.sha256(raw.strip().encode("utf-8")).hexdigest()[:10].upper()


def record_text_size(record: dict) -> int:
    return sum(len(str(record.get(key, ""))) for key in TEXT_KEYS)


def record_token(record: dict) -> str:
    for key in TOKEN_KEYS:
        value = record.get(key)
        if isinstance(value, str) and value:
            return value
    raise RunStateError("SOURCE_TOKEN_MISSING")


def plan_members(value) -> list[str]:
    members = value if isinstance(value, list) else None
    if isinstance(value, dict):
        for key in MEMBER_KEYS:
            if key in value:
                members = value[key]
                break
    if not isinstance(members, list) or not all(
        isinstance(member, str) and member for member in members
    ):
        raise RunStateError("PLAN_MEMBERS_INVALID")
    return members


def plan_contexts(value) -> list[str]:
    if not isinstance(value, dict):
        raise RunStateError("PLAN_CONTEXT_MISSING")
    contexts = None
    for key in CONTEXT_KEYS:
        if key in value:
            contexts = value[key]
            break
    if isinstance(contexts, str):
        contexts = [contexts]
    if not isinstance(contexts, list) or not contexts or not all(
        isinstance(context, str) and context for context in contexts
    ):
        raise RunStateError("PLAN_CONTEXT_MISSING")
    if len(contexts) != len(set(contexts)):
        raise RunStateError("PLAN_CONTEXT_DUPLICATE")
    return contexts


def make_plan(args) -> dict:
    """반·맥락을 유지하면서 인원과 문자량으로 실행 묶음을 나눈다."""
    source_path = Path(args.source).resolve()
    out_path = Path(args.out).resolve()
    if out_path.exists():
        raise RunStateError("PLAN_ALREADY_EXISTS")
    records, _ = records_with_origin(load_json(source_path))
    if args.max_students < 1 or args.max_chars < 1:
        raise RunStateError("PLAN_LIMIT_INVALID")

    seen = set()
    buckets = defaultdict(list)
    for record in records:
        token = record_token(record)
        if token in seen:
            raise RunStateError("SOURCE_TOKEN_DUPLICATE")
        seen.add(token)
        buckets[(record_class(record), record_context(record))].append(record)

    batches = []
    for (class_id, context_id), items in buckets.items():
        current, current_chars = [], 0
        for record in items:
            size = record_text_size(record)
            if current and (len(current) >= args.max_students or current_chars + size > args.max_chars):
                batches.append((class_id, context_id, current, current_chars))
                current, current_chars = [], 0
            current.append(record_token(record))
            current_chars += size
        if current:
            batches.append((class_id, context_id, current, current_chars))

    plan = {}
    for index, (class_id, context_id, tokens, chars) in enumerate(batches, start=1):
        batch_id = f"B-{index:03d}"
        plan[batch_id] = {
            "batch_id": batch_id,
            "context_id": context_id,
            "class_id": class_id,
            "학생": tokens,
            "char_count": chars,
        }
    atomic_write_json(out_path, plan)
    return {
        "ok": True,
        "students": len(records),
        "batches": len(plan),
        "max_students": max((len(value["학생"]) for value in plan.values()), default=0),
        "same_context_split_allowed": True,
        "file": out_path.name,
    }


def summarize(state: dict) -> dict:
    groups = state["groups"]
    counts = {
        "total": len(groups),
        "done": sum(group["status"] == "DONE" for group in groups),
        "pending": sum(group["status"] == "PENDING" for group in groups),
        "failed": sum(group["status"] == "FAILED" for group in groups),
    }
    pending = [group for group in groups if group["status"] in {"PENDING", "FAILED"}]
    total_students = sum(group.get("expected_count", 0) for group in groups)
    completed_students = sum(
        group.get("expected_count", 0) for group in groups if group["status"] == "DONE"
    )
    return {
        "activity": state["activity"],
        "phase": state["phase"],
        "status": state["status"],
        "students": {
            "total": total_students,
            "completed": completed_students,
            "remaining": total_students - completed_students,
        },
        "groups": counts,
        "resume": {
            "available": state["status"] == "IN_PROGRESS" and bool(pending),
            "next_groups": [group["id"] for group in pending],
            "next_packets": [Path(group["packet"]).name for group in pending],
        },
        "generation_policy": state.get("generation_policy", GENERATION_POLICY),
    }


def load_state(path: Path) -> dict:
    state = load_json(path)
    if not isinstance(state, dict) or state.get("schema_version") != SCHEMA_VERSION:
        raise RunStateError("STATE_SCHEMA_INVALID")
    if not isinstance(state.get("groups"), list):
        raise RunStateError("STATE_GROUPS_INVALID")
    return state


def verify_input_hashes(state: dict) -> None:
    for name, entry in state.get("inputs", {}).items():
        path = Path(entry.get("path", ""))
        if not path.is_file():
            raise RunStateError(f"INPUT_MISSING:{name}")
        if file_hash(path) != entry.get("sha256"):
            raise RunStateError(f"INPUT_CHANGED:{name}")
    for group in state.get("groups", []):
        packet_path = Path(group.get("packet", ""))
        if not packet_path.is_file():
            raise RunStateError("PACKET_MISSING")
        if file_hash(packet_path) != group.get("packet_sha256"):
            raise RunStateError("PACKET_CHANGED")
        if group.get("status") == "DONE":
            artifact = group.get("artifact") or {}
            artifact_path = Path(artifact.get("path", ""))
            if not artifact_path.is_file() or file_hash(artifact_path) != artifact.get("sha256"):
                raise RunStateError("GROUP_ARTIFACT_CHANGED")
    if state.get("status") == "COMPLETE":
        final_artifact = state.get("final_artifact") or {}
        final_path = Path(final_artifact.get("path", ""))
        if not final_path.is_file() or file_hash(final_path) != final_artifact.get("sha256"):
            raise RunStateError("FINAL_ARTIFACT_CHANGED")


def verify_managed_artifact_path(path: Path, state_path: Path, prefix: str, code: str) -> None:
    if path.parent != state_path.parent or path.suffix.lower() != ".json" or not path.name.startswith(prefix):
        raise RunStateError(code)


ERROR_MESSAGES = {
    "EVALUATION_DATA_MISSING": "학생별 점수, 등급, 관찰 메모가 한 건도 없어 작성을 시작하지 않았습니다. "
                               "tokenize-score나 tokenize-memo로 교사의 평가를 먼저 연결하세요.",
    "RETRY_LIMIT_REACHED": "이 묶음은 이미 한 번 다시 시도했습니다. 멈추고 교사에게 알리세요. "
                           "교사가 다시 해 보자고 하면 새 결과를 save로 저장할 수 있습니다.",
}
EVALUATION_KEYS = ("점수", "등급", "요소점수", "수준", "메모")
OUTPUT_FORMAT = {
    "students": [{
        "토큰": "S-0000",
        "세특": "완성한 세특",
        "짝": [{"id": "P01", "출처": "답안", "세특": "세특에 있는 구절 그대로",
               "원문": "본문이나 메모에 있는 구절 그대로"}],
        "짝없음": [{"id": "N01", "세특": "근거를 찾지 못한 구절 그대로", "상태": "승인대기"}],
        "의미검수대상": False,
        "예외": False,
    }],
    "규칙": [
        "모든 문장에 짝이나 짝없음을 하나 이상 단다",
        "짝의 출처는 답안, 관찰 메모, 채점표 가운데 하나로 적는다",
        "평가 표현의 강도는 학생의 점수, 등급, 수준, 요소점수, 메모를 넘지 않는다",
        "평가자료가 '없음'인 학생에게는 평가하는 말을 쓰지 않는다",
    ],
}


def _items_by_token(path: Path) -> dict[str, dict]:
    if not path.is_file():
        return {}
    return {record_token(item): item for item in records_from(load_json(path))}


def _level_for(score, profile_path: Path):
    """교사가 활동프로파일에 확정한 총점구간으로만 수준을 정한다. 없으면 None이다."""
    if not profile_path.is_file() or isinstance(score, bool) or not isinstance(score, (int, float)):
        return None
    structure = load_json(profile_path).get("평가구조")
    bands = structure.get("총점구간") if isinstance(structure, dict) else None
    if not isinstance(bands, dict):
        return None
    valid = [(low, name) for name, low in bands.items()
             if isinstance(low, (int, float)) and not isinstance(low, bool) and low <= score]
    return max(valid)[1] if valid else None


def attach_evaluation(records: list[dict], work: Path) -> tuple[list[dict], dict[str, Path], int]:
    """점수와 관찰 메모를 학생 항목에 붙인다. (학생 항목, 사용한 파일, 평가 자료가 없는 인원)

    모델은 학생 묶음 파일 하나만 보고 쓰므로, 여기서 붙지 않은 평가는 초안에 반영될 수 없다.
    """
    files = {"scores": work / "점수.json", "memos": work / "관찰메모.json"}
    loaded = {name: _items_by_token(path) for name, path in files.items()}
    out, missing = [], 0
    for record in records:
        token = record_token(record)
        item = dict(record)
        for source, keys in (("scores", ("점수", "등급", "요소점수")), ("memos", ("메모",))):
            for key in keys:
                value = loaded[source].get(token, {}).get(key)
                if value not in (None, "", {}):
                    item[key] = value
        if item.get("수준") in (None, ""):
            level = item.get("등급") or _level_for(item.get("점수"), work / "활동프로파일.json")
            if level:
                item["수준"] = level
        if not any(item.get(key) not in (None, "", {}) for key in EVALUATION_KEYS):
            item["평가자료"] = "없음"
            missing += 1
        out.append(item)
    return out, {name: path for name, path in files.items() if path.is_file()}, missing


def prepare(args) -> dict:
    source_path = Path(args.source).resolve()
    plan_path = Path(args.plan).resolve()
    contract_path = Path(args.contract).resolve()
    out_dir = Path(args.out_dir).resolve()
    state_path = Path(args.state).resolve()
    if out_dir != state_path.parent:
        raise RunStateError("OUTPUT_DIR_MUST_MATCH_STATE_DIR")
    if state_path.exists():
        raise RunStateError("STATE_ALREADY_EXISTS")

    records, source_meta = records_with_origin(load_json(source_path))
    records, evaluation_files, no_evaluation = attach_evaluation(records, source_path.parent)
    if records and no_evaluation == len(records):
        # 채점은 교사가 한다. 점수나 관찰 메모가 한 명도 없으면 작성을 시작하지 않는다.
        raise RunStateError("EVALUATION_DATA_MISSING")
    contract = load_json(contract_path)
    plan = load_json(plan_path)
    if not isinstance(plan, dict) or not plan:
        raise RunStateError("PLAN_INVALID")

    by_token = {}
    for record in records:
        token = record_token(record)
        if token in by_token:
            raise RunStateError("SOURCE_TOKEN_DUPLICATE")
        by_token[token] = record

    assigned = set()
    groups = []
    packet_values = []
    for index, (group_id, assignment) in enumerate(plan.items(), start=1):
        members = plan_members(assignment)
        contexts = plan_contexts(assignment)
        if len(members) != len(set(members)):
            raise RunStateError("PLAN_TOKEN_DUPLICATE")
        unknown = set(members) - set(by_token)
        if unknown:
            raise RunStateError("PLAN_TOKEN_UNKNOWN")
        if assigned.intersection(members):
            raise RunStateError("PLAN_TOKEN_ASSIGNED_TWICE")
        assigned.update(members)
        class_id = str(assignment.get("class_id", "UNSPECIFIED")) if isinstance(assignment, dict) else "UNSPECIFIED"
        if class_id != "UNSPECIFIED":
            member_classes = {record_class(by_token[token]) for token in members}
            if member_classes != {class_id}:
                raise RunStateError("PLAN_CLASS_MISMATCH")
        packet_path = out_dir / f"세특학생묶음-{index:02d}.json"
        if packet_path.exists():
            raise RunStateError("PACKET_ALREADY_EXISTS")
        packet_values.append((packet_path, {
            "schema_version": SCHEMA_VERSION,
            "worker_id": str(group_id),
            "phase": args.phase,
            "contract": contract,
            "generation_policy": GENERATION_POLICY,
            "assignment": assignment,
            "output_format": OUTPUT_FORMAT,
            "items": [by_token[token] for token in members],
        }))
        groups.append({
            "id": str(group_id),
            "packet": str(packet_path),
            "packet_sha256": None,
            "expected_count": len(members),
            "batch_id": str(assignment.get("batch_id", group_id)) if isinstance(assignment, dict) else str(group_id),
            "context_ids": contexts,
            "class_id": class_id,
            "class_id_required": source_meta["class_required"],
            "status": "PENDING",
            "artifact": None,
            "attempts": 0,
            "error_code": None,
        })

    if assigned != set(by_token):
        raise RunStateError("PLAN_TOKEN_UNASSIGNED")

    now = datetime.now(timezone.utc).isoformat()
    state = {
        "schema_version": SCHEMA_VERSION,
        "activity": args.activity,
        "phase": args.phase,
        "status": "IN_PROGRESS",
        "created_at": now,
        "updated_at": now,
        "inputs": {
            "source": {"path": str(source_path), "sha256": file_hash(source_path)},
            "plan": {"path": str(plan_path), "sha256": file_hash(plan_path)},
            "contract": {"path": str(contract_path), "sha256": file_hash(contract_path)},
            **{name: {"path": str(path), "sha256": file_hash(path)} for name, path in evaluation_files.items()},
        },
        "source_meta": source_meta,
        "groups": groups,
        "generation_policy": GENERATION_POLICY,
        "final_artifact": None,
    }
    for (path, value), group in zip(packet_values, groups):
        atomic_write_json(path, value)
        group["packet_sha256"] = file_hash(path)
    atomic_write_json(state_path, state)
    return {**summarize(state), "students_without_evaluation": no_evaluation}


def status(args) -> dict:
    state = load_state(Path(args.state).resolve())
    verify_input_hashes(state)
    return summarize(state)


def complete(args) -> dict:
    state_path = Path(args.state).resolve()
    artifact_path = Path(args.artifact).resolve()
    if not any(
        artifact_path.parent == state_path.parent
        and artifact_path.suffix.lower() == ".json"
        and artifact_path.name.startswith(prefix)
        for prefix in ("세특작성결과-", "세특실행결과-")
    ):
        raise RunStateError("ARTIFACT_PATH_UNMANAGED")
    state = load_state(state_path)
    verify_input_hashes(state)
    group = next((item for item in state["groups"] if item["id"] == args.group), None)
    if group is None:
        raise RunStateError("GROUP_NOT_FOUND")
    if not artifact_path.is_file():
        raise RunStateError("ARTIFACT_MISSING")
    artifact_hash = file_hash(artifact_path)
    if group["status"] == "DONE":
        saved = group.get("artifact") or {}
        if saved.get("path") == str(artifact_path) and saved.get("sha256") == artifact_hash:
            return summarize(state)
        raise RunStateError("GROUP_ALREADY_DONE")

    packet = load_json(Path(group["packet"]))
    expected_records = records_from(packet)
    artifact_records = records_from(load_json(artifact_path))
    expected_tokens = [record_token(record) for record in expected_records]
    artifact_tokens = [record_token(record) for record in artifact_records]
    if len(artifact_tokens) != len(set(artifact_tokens)):
        raise RunStateError("ARTIFACT_TOKEN_DUPLICATE")
    if set(artifact_tokens) != set(expected_tokens):
        raise RunStateError("ARTIFACT_TOKEN_MISMATCH")
    if group.get("class_id_required"):
        expected_by_token = {record_token(record): record_class(record) for record in expected_records}
        for record in artifact_records:
            token = record_token(record)
            if not any(record.get(key) not in (None, "") for key in CLASS_KEYS):
                continue  # 반은 병합할 때 원본에서 붙인다
            if record_class(record) != expected_by_token[token]:
                raise RunStateError("ARTIFACT_CLASS_MISMATCH")

    group["status"] = "DONE"
    group["attempts"] += 1
    group["error_code"] = None
    group["artifact"] = {
        "path": str(artifact_path),
        "sha256": artifact_hash,
        "count": len(artifact_tokens),
    }
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(state_path, state)
    return summarize(state)


def merge(args) -> dict:
    """완료된 조각을 원본의 반·순서로 결정적 병합한다."""
    state_path = Path(args.state).resolve()
    out_path = Path(args.out).resolve()
    verify_managed_artifact_path(out_path, state_path, "토큰초안", "FINAL_ARTIFACT_PATH_UNMANAGED")
    if out_path.exists():
        raise RunStateError("FINAL_ARTIFACT_ALREADY_EXISTS")
    state = load_state(state_path)
    verify_input_hashes(state)
    if any(group["status"] != "DONE" for group in state["groups"]):
        raise RunStateError("GROUPS_INCOMPLETE")

    generated = {}
    for group in state["groups"]:
        artifact = load_json(Path(group["artifact"]["path"]))
        for record in records_from(artifact):
            token = record_token(record)
            if token in generated:
                raise RunStateError("FINAL_TOKEN_DUPLICATE")
            generated[token] = dict(record)

    source_data = load_json(Path(state["inputs"]["source"]["path"]))
    source_records, meta = records_with_origin(source_data)
    # 원본 모양과 관계없이 반별로 묶는다. 검증, 재결합, 검수가 모두 이 모양을 읽는다.
    names = {classroom["class_id"]: classroom["name"] for classroom in meta["classes"]}
    classes: dict[str, dict] = {}
    for source_record in source_records:
        token = record_token(source_record)
        if token not in generated:
            raise RunStateError("FINAL_TOKEN_MISMATCH")
        class_id = record_class(source_record)
        record = {key: value for key, value in generated[token].items() if key not in CLASS_KEYS}
        record["class_id"] = class_id
        classes.setdefault(class_id, {
            "name": names.get(class_id, "반 미지정" if class_id == "UNSPECIFIED" else class_id),
            "class_id": class_id, "students": [],
        })["students"].append(record)
    if len(source_records) != len(generated):
        raise RunStateError("FINAL_TOKEN_MISMATCH")
    atomic_write_json(out_path, {"classes": list(classes.values())})
    return {"ok": True, "students": len(source_records), "classes": len(classes), "file": out_path.name}


def quality(args) -> dict:
    """전수 초안의 반복·유사도를 FAIL과 분리한 품질 신호로 요약한다."""
    records = records_from(load_json(Path(args.drafts).resolve()))
    drafts = []
    for record in records:
        text_value = record.get("세특") or record.get("draft") or record.get("초안")
        if isinstance(text_value, str) and text_value.strip():
            drafts.append(" ".join(text_value.split()))
    exact_counts = Counter(drafts)
    exact_groups = sum(count > 1 for count in exact_counts.values())
    similar_pairs = 0
    for left in range(len(drafts)):
        for right in range(left + 1, len(drafts)):
            if drafts[left] == drafts[right]:
                continue
            if SequenceMatcher(None, drafts[left], drafts[right]).ratio() >= args.threshold:
                similar_pairs += 1
    endings = Counter()
    for draft in drafts:
        for sentence in re.split(r"[.!?\n]+", draft):
            sentence = sentence.strip()
            if sentence:
                endings[sentence.split()[-1]] += 1
    repeated_endings = [
        {"ending": ending, "count": count}
        for ending, count in endings.most_common(10)
        if count >= args.min_repeat
    ]
    return {
        "ok": True,
        "students": len(records),
        "drafts": len(drafts),
        "exact_duplicate_groups": exact_groups,
        "exact_duplicate_records": sum(count for count in exact_counts.values() if count > 1),
        "high_similarity_pairs": similar_pairs,
        "similarity_threshold": args.threshold,
        "repeated_endings": repeated_endings,
        "blocking": False,
    }


def finish(args) -> dict:
    state_path = Path(args.state).resolve()
    final_path = Path(args.artifact).resolve()
    verify_managed_artifact_path(
        final_path, state_path, "토큰초안", "FINAL_ARTIFACT_PATH_UNMANAGED"
    )
    state = load_state(state_path)
    verify_input_hashes(state)
    if any(group["status"] != "DONE" for group in state["groups"]):
        raise RunStateError("GROUPS_INCOMPLETE")
    if not final_path.is_file():
        raise RunStateError("FINAL_ARTIFACT_MISSING")

    expected_tokens = []
    for group in state["groups"]:
        saved = group.get("artifact") or {}
        artifact_path = Path(saved.get("path", ""))
        if not artifact_path.is_file() or file_hash(artifact_path) != saved.get("sha256"):
            raise RunStateError("GROUP_ARTIFACT_CHANGED")
        packet = load_json(Path(group["packet"]))
        expected_tokens.extend(record_token(record) for record in records_from(packet))

    final_records = records_from(load_json(final_path))
    final_tokens = [record_token(record) for record in final_records]
    if len(final_tokens) != len(set(final_tokens)):
        raise RunStateError("FINAL_TOKEN_DUPLICATE")
    if set(final_tokens) != set(expected_tokens):
        raise RunStateError("FINAL_TOKEN_MISMATCH")

    state["status"] = "COMPLETE"
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    state["final_artifact"] = {
        "path": str(final_path),
        "sha256": file_hash(final_path),
        "count": len(final_tokens),
    }
    atomic_write_json(state_path, state)
    return summarize(state)


def discover(args) -> dict:
    directory = Path(args.dir).resolve()
    if not directory.is_dir():
        raise RunStateError("DISCOVER_DIR_MISSING")
    runs = []
    candidates = {
        path
        for base in (directory, directory / "세특 결과" / "작업파일")
        for pattern in ("세특작성상태*.json", "세특실행상태*.json")
        for path in base.glob(pattern)
    }
    for path in sorted(candidates, key=lambda item: item.name):
        try:
            state = load_state(path)
            verify_input_hashes(state)
            item = summarize(state)
            item["stale"] = False
        except RunStateError as exc:
            item = {
                "activity": None,
                "phase": None,
                "status": "STALE",
                "groups": None,
                "resume": {"available": False, "next_groups": [], "next_packets": []},
                "stale": True,
                "error_code": str(exc),
            }
        item = {"file": path.name, **item}
        runs.append(item)
    return {"count": len(runs), "runs": runs}


def fail(args) -> dict:
    if not ERROR_CODE.fullmatch(args.code):
        raise RunStateError("ERROR_CODE_INVALID")
    state_path = Path(args.state).resolve()
    state = load_state(state_path)
    verify_input_hashes(state)
    group = next((item for item in state["groups"] if item["id"] == args.group), None)
    if group is None:
        raise RunStateError("GROUP_NOT_FOUND")
    if group["status"] == "DONE":
        raise RunStateError("GROUP_ALREADY_DONE")
    if group.get("attempts", 0) >= GENERATION_POLICY["max_generation_attempts"] - 1:
        raise RunStateError("RETRY_LIMIT_REACHED")
    group["status"] = "FAILED"
    group["attempts"] += 1
    group["error_code"] = args.code
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    atomic_write_json(state_path, state)
    return summarize(state)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="세특 학생 묶음·작성 진행 상태 관리")
    subparsers = parser.add_subparsers(dest="command", required=True)
    command = subparsers.add_parser("plan", help="반·맥락·분량 기준으로 실행 묶음을 자동 편성한다")
    command.add_argument("--source", required=True)
    command.add_argument("--out", required=True)
    command.add_argument("--max-students", type=int, default=5)
    command.add_argument("--max-chars", type=int, default=24000)
    command.set_defaults(handler=make_plan)
    command = subparsers.add_parser("prepare", help="학생 묶음 파일과 작성 상태를 만든다")
    command.add_argument("--activity", required=True)
    command.add_argument("--source", required=True)
    command.add_argument("--plan", required=True)
    command.add_argument("--contract", required=True)
    command.add_argument("--out-dir", required=True)
    command.add_argument("--state", required=True)
    command.add_argument("--phase", default="generation")
    command.set_defaults(handler=prepare)
    command = subparsers.add_parser("status", help="완료 학생과 남은 학생을 요약한다")
    command.add_argument("--state", required=True)
    command.set_defaults(handler=status)
    command = subparsers.add_parser("complete", help="학생 묶음 결과를 검증하고 즉시 저장 상태로 기록한다")
    command.add_argument("--state", required=True)
    command.add_argument("--group", required=True)
    command.add_argument("--artifact", required=True)
    command.set_defaults(handler=complete)
    command = subparsers.add_parser("save", help="완성된 학생 묶음을 즉시 저장 상태로 기록한다")
    command.add_argument("--state", required=True)
    command.add_argument("--batch", dest="group", required=True)
    command.add_argument("--artifact", required=True)
    command.set_defaults(handler=complete)
    command = subparsers.add_parser("finish", help="전체 산출물 대사를 통과한 실행을 닫는다")
    command.add_argument("--state", required=True)
    command.add_argument("--artifact", required=True)
    command.set_defaults(handler=finish)
    command = subparsers.add_parser("merge", help="완료 조각을 원본의 반·순서로 병합한다")
    command.add_argument("--state", required=True)
    command.add_argument("--out", required=True)
    command.set_defaults(handler=merge)
    command = subparsers.add_parser("quality", help="전수 초안의 반복·유사도를 요약한다")
    command.add_argument("--drafts", required=True)
    command.add_argument("--threshold", type=float, default=0.82)
    command.add_argument("--min-repeat", type=int, default=4)
    command.set_defaults(handler=quality)
    command = subparsers.add_parser("discover", help="활동 폴더의 재개 가능한 실행을 찾는다")
    command.add_argument("--dir", required=True)
    command.set_defaults(handler=discover)
    command = subparsers.add_parser("fail", help="생성 실패 코드를 기록하고 1회 재시도 대상으로 남긴다")
    command.add_argument("--state", required=True)
    command.add_argument("--group", required=True)
    command.add_argument("--code", required=True)
    command.set_defaults(handler=fail)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.handler(args)
    except RunStateError as exc:
        failure = {"ok": False, "code": str(exc)}
        if failure["code"] in ERROR_MESSAGES:
            failure["message"] = ERROR_MESSAGES[failure["code"]]
        print(json.dumps(failure, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
