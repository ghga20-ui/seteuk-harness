#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""세특 하네스 설치·업데이트·삭제 (Claude / ChatGPT의 Codex / Antigravity).

docs/install.cmd와 docs/install.sh가 파이썬과 최신 스킬을 받은 뒤 이 파일을 실행한다.

  (인자 없음)  이 컴퓨터에 있는 AI 앱마다 스킬을 복사하고 개인정보 훅을 등록한다.
               이미 설치돼 있으면 새것으로 바꾼다. 성장 기록은 ~/.seteuk-harness/wiki에 있어 그대로 남는다.
  check        새 버전이 있는지만 확인한다.
  remove       설치한 스킬과 훅 등록을 지운다. 성장 기록은 남긴다.

git으로 받은 폴더와 다른 곳을 가리키는 링크는 개발용으로 보고 건드리지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import setup_guard  # noqa: E402

SOURCE = Path(os.path.abspath(__file__)).parents[1]
NAME = "seteuk-harness"
RAW = f"https://raw.githubusercontent.com/ghga20-ui/{NAME}/master/pyproject.toml"
GUIDE = f"https://ghga20-ui.github.io/{NAME}/install.md"
MARK = ".설치정보.json"
FILES = ("SKILL.md", "AGENTS.md", "LICENSE", "pyproject.toml", "requirements.txt")
FOLDERS = ("scripts", "tools", "references", "wiki", "examples")
RECORDS = ("성장", "활동이력")

# 이름, 스킬 폴더 후보(뒤쪽이 새로 설치할 자리), 설치 뒤 사용자가 할 일
HOSTS = {
    "claude": ("Claude", (), "새 대화부터 쓸 수 있습니다. Claude 앱에서는 Code 탭에서 활동 폴더를 엽니다."),
    "codex": ("ChatGPT(Codex)", (".codex", ".agents"),
              "앱을 다시 시작한 뒤 '설정 > Hooks'나 입력창 위의 'Review hooks'에서 pii_guard_hook.py를 한 번 승인합니다. "
              "승인해야 개인정보 차단이 켜집니다. 터미널의 Codex에서는 /hooks에서 승인합니다."),
    "antigravity": ("Antigravity", (".gemini/config", ".agents"), "새 대화부터 쓸 수 있습니다. 보이지 않으면 앱을 다시 시작합니다."),
}


def base() -> Path:
    return Path.home() / f".{NAME}"


def version(folder: Path) -> str:
    return re.search(r'^version = "([^"]+)"', (folder / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# 어디에 설치할까 ──────────────────────────────
def used(host: str) -> bool:
    """이 컴퓨터에서 쓰는 앱인가. 앱이 한 번이라도 켜졌으면 설정 폴더가 있다."""
    folder = Path.home() / ".gemini" if host == "antigravity" else setup_guard.config_path(host).parent
    return folder.is_dir()


def spot(host: str) -> Path:
    """스킬을 둘 자리. 예전에 설치한 자리가 있으면 그곳을 쓴다."""
    if host == "claude":
        return setup_guard.config_path("claude").parent / "skills" / NAME
    places = [Path.home() / root / "skills" / NAME for root in HOSTS[host][1]]
    return next((p for p in places if (p / "SKILL.md").is_file()), places[-1])


def hands_off(target: Path) -> bool:
    if not target.exists():
        return False
    linked = os.path.realpath(target) != os.path.join(os.path.realpath(target.parent), target.name)
    return linked or (target / ".git").exists()


# 파일 놓기 ───────────────────────────────────
def program() -> dict[str, bytes]:
    """설치할 파일. 시험 파일과 개인 기록은 넣지 않는다."""
    out = {name: (SOURCE / name).read_bytes() for name in FILES}
    for folder in FOLDERS:
        for path in sorted((SOURCE / folder).rglob("*")):
            parts = path.relative_to(SOURCE).parts
            if path.is_dir() or {"tests", "__pycache__"} & set(parts):
                continue
            if parts[0] == "wiki" and set(parts) & set(RECORDS) and not path.name.startswith("_"):
                continue
            out["/".join(parts)] = path.read_bytes()
    text = out["SKILL.md"].decode("utf-8")
    for label, value in (("파이썬", setup_guard.python_path()), ("성장 기록 폴더", (base() / "wiki").as_posix())):
        text, n = re.subn(rf"(?m)^- {label}: `[^`]*`", lambda _: f"- {label}: `{value}`", text)
        if n != 1:
            raise SystemExit(f"SKILL.md에서 '{label}' 줄을 찾지 못했습니다.")
    out["SKILL.md"] = text.encode("utf-8")
    return out


def put(target: Path, files: dict[str, bytes], kept: Path) -> int:
    """새 파일로 바꾼다. 사용자가 직접 고친 파일은 따로 남기고 그 수를 돌려준다."""
    mark = target / MARK
    old = json.loads(mark.read_text(encoding="utf-8"))["파일"] if mark.is_file() else {}
    if not old:
        copy_records(target / "wiki")
    saved = 0
    for rel in sorted({*files, *old}):
        path, data = target / rel, files.get(rel)
        if path.is_file():
            now = path.read_bytes()
            if now == data:
                continue
            if digest(now) != old.get(rel):
                spare = kept / rel
                spare.parent.mkdir(parents=True, exist_ok=True)
                spare.write_bytes(now)
                saved += 1
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    mark.write_text(json.dumps({"버전": version(SOURCE), "파일": {k: digest(v) for k, v in files.items()}}, ensure_ascii=False),
                    encoding="utf-8")
    return saved


def copy_records(wiki: Path) -> None:
    """예전 설치의 스킬 폴더에 쌓인 성장 기록을, 업데이트해도 남는 자리에 옮겨 적는다."""
    for part in RECORDS:
        for path in sorted((wiki / part).glob("*")):
            to = base() / "wiki" / part / path.name
            if path.is_file() and not to.exists():
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, to)


# 설치 ───────────────────────────────────────
def packages() -> None:
    """설치 프로그램이 받은 전용 파이썬에만 꾸러미를 넣는다. 다른 파이썬은 바꾸지 않는다."""
    if not Path(os.path.realpath(sys.executable)).is_relative_to(os.path.realpath(base())):
        return
    done = subprocess.run([sys.executable, "-I", "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-warn-script-location",
                           "--only-binary", ":all:", "-r", str(SOURCE / "requirements.txt")], capture_output=True)
    if done.returncode:
        sys.stderr.write(done.stderr.decode("utf-8", "replace")[-600:])
        raise SystemExit("필요한 꾸러미를 받지 못했습니다. 인터넷 연결이나 학교 통신망의 차단(pypi.org)을 확인한 뒤 다시 설치하세요.")


def guard_works(command: str) -> bool:
    """훅을 AI 앱처럼 실행해, 학생 정보가 없는 가짜 명단을 막는지 본다."""
    fake = setup_guard.canary()
    ask = {"tool_name": "Read", "tool_input": {"file_path": str(fake)}, "cwd": str(fake.parent)}
    try:
        got = subprocess.run(command, shell=True, input=json.dumps(ask, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False
    return b'"deny"' in got.stdout


def install() -> int:
    packages()
    files, spots, notes, bad = program(), {}, [], 0
    for host in [h for h in HOSTS if used(h)] or list(HOSTS):
        spots.setdefault(spot(host), []).append(host)
    print(f"세특 하네스 {version(SOURCE)}")
    for target, hosts in spots.items():
        label = ", ".join(HOSTS[h][0] for h in hosts)
        if hands_off(target):
            print(f"- {label}: 개발용 폴더나 링크로 설치되어 있어 그대로 두었습니다. ({target})")
            continue
        kept = base() / "이전 파일" / time.strftime("%Y%m%d-%H%M%S") / hosts[0]
        saved = put(target, files, kept)
        print(f"- {label}: 설치했습니다. ({target})")
        if saved:
            print(f"  직접 고친 파일 {saved}개는 여기에 남겼습니다: {kept}")
        hook = target / "scripts" / setup_guard.HOOK_NAME
        for host in hosts:
            if host == "claude":  # Claude는 SKILL.md에 적힌 훅을 스킬과 함께 켠다
                command = f'{"" if os.name == "nt" else "sh "}"{hook.with_name("pii_guard.cmd")}"'
            else:
                command = setup_guard.hook_command(hook)
                if setup_guard.register(host, hook, quiet=True):
                    bad += 1
                    continue
            if not guard_works(command):
                bad += 1
                print(f"  {HOSTS[host][0]}의 개인정보 차단이 작동하지 않습니다. 이 앱에서는 학생 자료를 다루지 마세요.")
                continue
            notes.append(f"- {HOSTS[host][0]}: {HOSTS[host][2]}")
    for part in RECORDS:
        (base() / "wiki" / part).mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE / "wiki" / part / "_템플릿.md", base() / "wiki" / part)
    if notes:
        print("\n사용자에게 알릴 다음 할 일\n" + "\n".join(notes))
        print("- 시작: 채점을 마친 활동 폴더를 열고 새 대화에 '세특 쓰자'라고 적습니다. 처음에는 '연습용 자료로 세특 써 보자'를 권합니다.")
    return 1 if bad else 0


def check() -> int:
    if (SOURCE / ".git").exists():
        print("git으로 받은 스킬입니다. git fetch로 확인하세요.")
        return 0
    try:
        with urllib.request.urlopen(RAW, timeout=15) as got:
            new = re.search(r'^version = "([^"]+)"', got.read().decode("utf-8"), re.M).group(1)
    except (OSError, AttributeError, UnicodeDecodeError):
        print("새 버전을 확인하지 못했습니다. 지금 버전으로 계속합니다.")
        return 0
    old = version(SOURCE)
    if [int(x) for x in re.findall(r"\d+", new)] > [int(x) for x in re.findall(r"\d+", old)]:
        print(f"새 버전 {new}이 있습니다(지금 {old}). 사용자가 승인하면 {GUIDE}의 설치 명령을 다시 실행하세요.")
    else:
        print(f"최신 버전입니다({old}).")
    return 0


def remove() -> int:
    targets = {host: spot(host) for host in HOSTS}
    for host, target in targets.items():
        if not hands_off(target):
            setup_guard.unregister(host, target / "scripts" / setup_guard.HOOK_NAME)
    for target in sorted(set(targets.values())):
        mark = target / MARK
        if hands_off(target) or not mark.is_file():
            continue
        for rel in [*json.loads(mark.read_text(encoding="utf-8"))["파일"], MARK]:
            (target / rel).unlink(missing_ok=True)
        for folder in sorted((p for p in [target, *target.rglob("*")] if p.is_dir()), key=lambda p: -len(p.parts)):
            if folder.name == "__pycache__":
                shutil.rmtree(folder)
            elif not any(folder.iterdir()):
                folder.rmdir()
        print(f"지웠습니다: {target}")
    print(f"성장 기록은 남겨 두었습니다: {base() / 'wiki'}\n전용 파이썬은 {base() / 'python'} 폴더를 지우면 없어집니다.")
    return 0


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    jobs = {"install": install, "check": check, "remove": remove}
    if len(argv) > 1 or (argv and argv[0] not in jobs):
        print(__doc__)
        return 2
    return jobs[argv[0] if argv else "install"]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
