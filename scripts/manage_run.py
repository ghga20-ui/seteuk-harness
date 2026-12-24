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
    return summarize(state)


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
                raise RunStateError("ARTIFACT_CLASS_MISSING")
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
    ordered = []
    for source_record in source_records:
        token = record_token(source_record)
        if token not in generated:
            raise RunStateError("FINAL_TOKEN_MISMATCH")
        record = generated[token]
        if meta["class_required"]:
            record.setdefault("class_id", record_class(source_record))
        ordered.append(record)
    if len(ordered) != len(generated):
        raise RunStateError("FINAL_TOKEN_MISMATCH")

    if meta["shape"] == "classes":
        by_token = {record_token(record): record for record in ordered}
        value = {"classes": [
            {"name": classroom["name"], "class_id": classroom["class_id"],
             "students": [by_token[token] for token in classroom["tokens"]]}
            for classroom in meta["classes"]
        ]}
    elif meta["shape"] == "students":
        value = {"students": ordered}
    elif meta["shape"] == "list":
        value = ordered
    else:
        value = {"items": ordered}
    atomic_write_json(out_path, value)
    return {"ok": True, "students": len(ordered), "classes": len(meta["classes"]), "file": out_path.name}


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
        print(json.dumps({"ok": False, "code": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
