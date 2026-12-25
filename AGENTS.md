# AGENTS.md — 타 에이전트 진입점

이 저장소는 수행평가 근거로 과세특 초안을 만드는 `seteuk-harness`다. Claude Code 밖 런타임의 규율 준수는 실험적이며, 확신이 없으면 조용히 우회하지 말고 중단해 사용자에게 묻는다.

## 정본 읽기 순서

1. [SKILL.md](SKILL.md)의 핵심 불변식과 파이프라인
2. [wiki/규칙정본.md](wiki/규칙정본.md)와 [wiki/루브릭.md](wiki/루브릭.md)
3. 현재 단계에 필요한 reference 하나
   - 입력·자료유형: [references/input-and-adapter-contract.md](references/input-and-adapter-contract.md)
   - CLI·병렬·저장: [references/execution-contract.md](references/execution-contract.md)
   - 검수·위키 학습: [references/review-and-learning-contract.md](references/review-and-learning-contract.md)
4. SKILL.md가 지정한 위키 선독과 개인 성장 기록

SKILL.md는 절차 정본이고 AGENTS.md는 포인터다. 충돌하면 SKILL.md의 불변식이 우선한다.

## 개인정보 규율

- 명단·학번·이름·채점표 내용을 채팅으로 받지 않는다.
- `명렬*.json`, `매핑*.json`, 채점표 원본, 학생 답안 원본, 미마스킹 이미지, `확인*.html`, `검수*.html`, `검수번들*.json`, `검수본*.json`을 직접 열지 않는다.
- 로컬 CLI의 익명 요약과 토큰 산출물만 읽는다.
- 관찰 메모와 점수는 파일로 받아 로컬 CLI로 토큰화한 뒤 사용한다.
- 지정 파일이 없거나 실패하면 폴더를 탐색해 대안을 찾지 않는다.
- 이 규율은 `scripts/pii_guard_hook.py` 훅으로도 강제한다. Codex와 Antigravity는 `SKILL.md`에 적힌 훅을 읽지 않으므로 도구 설정에 등록해야 한다. **대화를 시작하면 활동 폴더의 목록이나 파일을 보기 전에 SKILL.md의 `0. 개인정보 훅 점검`부터 실행한다.** 이 단계의 `prepare_activity.py scan`이 폴더에 표시를 남겨야 훅이 원본을 막는다. 훅이 꺼져 있으면 `python scripts/setup_guard.py check`가 출력한 다음 할 일(이미 등록되어 있으면 사용자 승인 안내, 아니면 승인받아 등록)을 따르고, 점검이 막힐 때까지 학생 자료를 다루지 않는다.
- Codex는 사용자가 앱의 `설정 > Hooks`나 터미널의 `/hooks`에서 승인한 훅만 실행하고, 훅 설정이 바뀌면 다시 승인해야 한다. 승인은 사용자만 한다.
- 훅이 켜져 있어도 위 규율은 그대로 지킨다.
- 워커는 SKILL.md의 개인정보 계약을 상속하지 않으므로 브리프에 계약을 그대로 재주입한다.

## 실행 핵심

- 교사 평가 자료 없이는 생성하지 않는다.
- 기존 부분열은 안정 ID로 병합하고 누락값을 추정하지 않는다.
- 출처·확실성·평가구조에 맞춰 서술 강도를 제한한다.
- 짝없음은 교사 승인 전 REVIEW다.
- 의미 검수 결과는 이력으로 보존하고 입력 변경 시 PAIR_STALE로 만든다.
- REVIEW와 PAIR_STALE은 FAIL이 아니라 우선 검수 대상이다.
- 위키는 검수 diff에서 개인정보·고유 소재를 제거한 일반화 규칙만, 사용자 승인 후 기록한다.
- 초안은 교사 승인 전 NEIS에 입력하지 않는다.

모든 응답은 한국어로 하고, 행동과 결과를 먼저 말한다.
