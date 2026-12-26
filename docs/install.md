# 온점 설치 안내

사용자가 이 주소로 설치를 부탁하면 아래 순서대로 한다. 설명은 짧고 쉽게 한국어로 한다. 사용자는 터미널을 쓰지 않는 교사다. 온점의 예전 이름은 세특 하네스이고, 저장소와 스킬 폴더의 이름은 `seteuk-harness`다.

## 1. 설치할 수 있는 곳인지 확인

사용자의 컴퓨터에서 명령을 실행할 수 있어야 한다. 웹이나 휴대전화의 대화창, Claude 앱의 Chat·Cowork 탭에서는 설치할 수 없다. 이때는 컴퓨터에 설치한 앱에서 다음 중 하나를 열고 같은 문장을 다시 보내도록 안내하고 멈춘다.

- Claude 앱의 Code 탭
- ChatGPT 앱의 Codex
- Antigravity 앱

## 2. 설치 명령 실행

사용 중인 셸에 맞는 명령 하나를 그대로 실행한다. 1분쯤 걸리며, 느린 인터넷이면 더 걸리므로 제한 시간을 10분으로 둔다. 인터넷에서 파일을 받고 작업 폴더 밖(사용자 폴더)에 저장하므로, 권한이 제한된 환경이면 제한 없이 실행하도록 승인을 요청한다. 관리자 권한은 필요 없다.

Windows PowerShell

```powershell
curl.exe -fsSL https://ghga20-ui.github.io/seteuk-harness/install.cmd -o "$env:TEMP\seteuk-install.cmd"; & "$env:TEMP\seteuk-install.cmd"
```

Windows Git Bash

```bash
curl -fsSL https://ghga20-ui.github.io/seteuk-harness/install.cmd -o "$TEMP/seteuk-install.cmd" && "$TEMP/seteuk-install.cmd"
```

macOS, Linux

```sh
curl -fsSL https://ghga20-ui.github.io/seteuk-harness/install.sh | sh
```

이 명령이 하는 일은 다음과 같다. 사용자가 물으면 이대로 설명한다.

- 전용 파이썬을 사용자 폴더의 `.seteuk-harness`에 받는다. 컴퓨터에 있던 파이썬은 바꾸지 않는다.
- 이 컴퓨터에 있는 Claude, ChatGPT(Codex), Antigravity의 스킬 폴더에 온점을 복사한다.
- 명단과 채점표 원본을 AI가 열지 못하게 막는 개인정보 훅을 등록한다. 기존 설정은 그대로 두고 바꾸기 전 사본을 남긴다.
- 학생 자료를 찾거나 보내지 않는다.

이미 설치되어 있으면 새 버전으로 바꾼다. 승인한 작성 규칙과 활동 기록은 그대로 남는다.

## 3. 결과 안내

- 성공하면 출력 끝의 `사용자에게 알릴 다음 할 일` 가운데 **지금 쓰는 앱의 항목과 시작 방법만** 알려 준다. ChatGPT(Codex)는 훅 승인을 사용자가 직접 해야 한다. 대신 승인하거나 승인을 건너뛰는 설정을 쓰지 않는다.
- 실패하면 출력에 나온 까닭을 쉬운 말로 옮기고 멈춘다. 다른 방법으로 우회해 설치하지 않는다. 학교 통신망이 막은 경우 다른 인터넷(휴대전화 연결 등)에서 다시 설치하도록 안내한다.
- 설치한 대화에서 바로 세특 작업을 시작하지 않는다. 새 대화에서 시작해야 스킬과 훅이 함께 켜진다.

## 삭제

사용자가 삭제를 부탁하면 설치된 스킬 폴더의 `SKILL.md`에서 `실행 환경`의 파이썬 경로를 확인하고, 그 파이썬으로 같은 폴더의 `scripts/install.py remove`를 실행한다. 승인한 작성 규칙이 든 `.seteuk-harness/wiki`는 남는다.
