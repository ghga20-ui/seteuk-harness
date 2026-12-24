#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""세특 로컬 검수 서버 — 팝업 없는 실시간 자동 저장 & 자동 복원.

브라우저는 교사의 컴퓨터에서만 열리고 서버는 127.0.0.1에만 바인드된다.
검수 중 변경이 생길 때마다 세특 결과 폴더에 검수diff(AI용).json을 먼저,
검수본(실명·보관용).json을 다음 순서로 원자적 저장하며, 실명·학번은
stdout에 절대 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pseudonymize import _open_private

OUTPUT_DIR_NAME = "세특 결과"
WORK_DIR_NAME = "작업파일"
STATE_FILENAME = "검수본_임시상태.json"


def _atomic_write_json(path: Path, obj: dict, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = Path(str(path) + ".tmp")
    text = json.dumps(obj, ensure_ascii=False, indent=1)
    try:
        if private:
            with _open_private(tmp_path) as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
        else:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


class _ReviewServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, addr, result_dir: Path, token: str):
        super().__init__(addr, _ReviewHandler)
        self.result_dir = result_dir
        self.work_dir = result_dir / WORK_DIR_NAME
        self.html_path = result_dir / "검수.html"
        self.diff_path = result_dir / "검수diff(AI용).json"
        self.reviewed_path = result_dir / "검수본(실명·보관용).json"
        self.state_path = self.work_dir / STATE_FILENAME
        self.token = token


class _ReviewHandler(BaseHTTPRequestHandler):
    server: _ReviewServer

    def log_message(self, format, *args):  # noqa: A003
        return

    def _authorized(self) -> bool:
        parsed = urlparse(self.path)
        q_tok = parse_qs(parsed.query).get("token", [""])[0]
        h_tok = self.headers.get("X-Seteuk-Token", "")
        return secrets.compare_digest(q_tok or h_tok, self.server.token)

    def _send_json(self, value: dict, status=HTTPStatus.OK):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        if not self._authorized():
            self._send_json({"ok": False, "message": "세션 토큰이 유효하지 않습니다."}, HTTPStatus.FORBIDDEN)
            return
        if parsed.path in ("/", "/검수.html"):
            if not self.server.html_path.is_file():
                self._send_json({"ok": False, "message": "검수.html을 찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)
                return
            body = self.server.html_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/scan":
            # 검수 화면이 보여 줄 수 있는 그림은 이름 칸을 가린 마스킹 사본뿐이다.
            folder = (self.server.work_dir / "마스킹사본").resolve()
            target = (self.server.work_dir / parse_qs(parsed.query).get("path", [""])[0]).resolve()
            if folder not in target.parents or target.suffix.lower() != ".png" or not target.is_file():
                self._send_json({"ok": False, "message": "원본 그림을 찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)
                return
            body = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/state":
            draft_state = None
            if self.server.state_path.is_file():
                try:
                    draft_state = json.loads(self.server.state_path.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    draft_state = None
            self._send_json({"ok": True, "draftState": draft_state})
            return
        self._send_json({"ok": False, "message": "찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):  # noqa: N802
        parsed = urlparse(self.path)
        if not self._authorized():
            self._send_json({"ok": False, "message": "세션 토큰이 유효하지 않습니다."}, HTTPStatus.FORBIDDEN)
            return
        if parsed.path != "/api/autosave":
            self._send_json({"ok": False, "message": "찾을 수 없습니다."}, HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 20_000_000:
                raise ValueError("요청 크기가 올바르지 않습니다.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            diff = payload.get("diff")
            reviewed = payload.get("검수본")
            draft_state = payload.get("draftState")
            if not isinstance(diff, dict) or not isinstance(reviewed, dict):
                raise ValueError("저장 데이터 형식이 올바르지 않습니다.")
            # 순서 강제: AI용 diff 먼저, 실명 검수본 다음
            _atomic_write_json(self.server.diff_path, diff, private=False)
            _atomic_write_json(self.server.reviewed_path, reviewed, private=True)
            if isinstance(draft_state, dict):
                _atomic_write_json(self.server.state_path, draft_state, private=True)
            done = int(diff.get("검수완료", 0))
            total = int(diff.get("총원", 0))
            edited = int(diff.get("수정", 0))
            print(f"자동 저장 완료: 검수완료 {done}/{total}명, 수정 {edited}건", flush=True)
            self._send_json({"ok": True, "done": done, "total": total, "edited": edited})
        except (ValueError, json.JSONDecodeError, OSError) as exc:
            self._send_json({"ok": False, "message": str(exc)}, HTTPStatus.BAD_REQUEST)


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="세특 로컬 검수 서버 — 자동 저장·복원")
    parser.add_argument("--activity", required=True, help="활동 폴더 경로")
    parser.add_argument("--port", type=int, default=0, help="로컬 포트(기본: 자동)")
    parser.add_argument("--no-open", action="store_true", help="브라우저 자동 실행 안 함")
    args = parser.parse_args(argv)

    root = Path(args.activity).resolve()
    result_dir = root if root.name == OUTPUT_DIR_NAME else root / OUTPUT_DIR_NAME
    if not (result_dir / "검수.html").is_file():
        print(f"검수.html을 찾을 수 없습니다: {result_dir}")
        return 1

    token = "seteuk-" + secrets.token_urlsafe(24)  # 훅이 AI 접속을 알아보는 접두어
    server = _ReviewServer(("127.0.0.1", int(args.port)), result_dir, token)
    url = f"http://127.0.0.1:{server.server_port}/?token={token}"
    print(f"세특 자동 저장 검수 화면을 열었습니다: {url}", flush=True)
    print("고칠 때마다 세특 결과 폴더에 검수diff(AI용).json과 검수본(실명·보관용).json이 자동 저장됩니다.", flush=True)
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
