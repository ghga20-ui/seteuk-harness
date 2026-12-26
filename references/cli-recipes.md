# 단계별 CLI 호출 정본

아래 이름은 예시다. 실제 활동 폴더의 확정 경로를 명시하고, 명렬·매핑·실명 산출물의 내용을 에이전트가 직접 열지 않는다. 각 명령이 0이 아닌 종료코드를 내면 다음 단계로 가지 않는다. `python`과 `scripts/`는 SKILL.md의 `실행 환경`대로 바꿔 적는다.

## 파일 위치

산출물을 활동 폴더에 흩어 놓지 않는다.

- `<결과>` = `<활동폴더>/세특 결과`: 교사가 여는 파일만 둔다(`검수.html`, `확인.html`, `<활동명> 세특 초안.xlsx`, `<활동명> 세특 확정본.xlsx`). 엑셀 이름은 활동프로파일의 `활동명`으로 CLI가 붙이므로 폴더만 지정한다.
- `<작업>` = `<결과>/작업파일`: 그 밖의 모든 입력 사본·중간 산출물·상태 파일을 둔다. 임시로 만든 변환 파일도 여기에만 두고, 이름은 파기 대상 패턴(`생성입력*.json`, `책정보*.json` 등)을 따른다.
- 첫 명령 전에 `<작업>` 폴더를 만든다. 예전처럼 활동 폴더 바로 아래에 있는 진행 중 작업은 그 위치에서 이어간다.
- 한 폴더에 활동이 여러 개면 활동마다 하위 활동 폴더를 따로 지정한다.

## 개인정보 훅 점검

새 대화마다 활동 폴더의 목록이나 파일을 보기 전에 위에서부터 실행한다. `scan`은 폴더에 활동 표시를 남기고, 그때부터 훅이 원본을 막는다. 출력된 점검 파일을 열어 막히면 정상이다. 열리면 멈추고, 사용자 승인을 받아 등록한다. 등록은 기존 설정을 유지하고 바꾸기 전 사본(`.seteuk-backup`)을 남긴다.

```powershell
python scripts/prepare_activity.py scan --activity "<활동폴더>"
python scripts/setup_guard.py check
python scripts/setup_guard.py register --host <claude|codex|antigravity>
```

## 입력과 가명화

먼저 교사가 지정한 활동 폴더의 준비 상태를 확인한다. 준비 이력이 없거나 입력이 바뀌었을 때만 로컬 준비실을 연다. 준비가 끝났고 입력이 그대로면 문장 인터뷰로 바로 간다. 수동 재확인은 `--force`를 붙인다.

```powershell
python scripts/prepare_activity.py status --activity "<활동폴더>"
python scripts/prepare_activity.py serve --activity "<활동폴더>"
python scripts/prepare_activity.py serve --activity "<활동폴더>" --force
python scripts/prepare_activity.py scan --activity "<활동폴더>"
python scripts/prepare_activity.py inspect --activity "<활동폴더>"
python scripts/prepare_activity.py sync-roster --activity "<활동폴더>"
python scripts/prepare_activity.py tokenize-answers --activity "<활동폴더>"
python scripts/prepare_activity.py tokenize-score --activity "<활동폴더>" --column "<총점열>"
python scripts/prepare_activity.py tokenize-memo --activity "<활동폴더>" --column "<메모열>"
python scripts/prepare_activity.py check-names --activity "<활동폴더>"
python scripts/prepare_activity.py check-names --activity "<활동폴더>" --hide "<번호들>"
python scripts/prepare_activity.py serve-mask --activity "<활동폴더>"
python scripts/prepare_activity.py mask-pages --activity "<활동폴더>" --preview
python scripts/prepare_activity.py mask-pages --activity "<활동폴더>" --mask-box "0.0,0.0,1.0,0.14" --pages-per-student 1
python scripts/prepare_activity.py merge-transcriptions --activity "<활동폴더>" --input "<전사1.json>" --input "<전사2.json>"
```

스캔·사진 답안은 `serve-mask` → 전사 → `merge-transcriptions` 순서로 처리한다. `mask-pages`는 화면을 열 수 없을 때만 쓴다(학생별 쪽 수가 모두 같아야 하고 이름·학번 칸만 가린다).

- `check-names`: `하늘`처럼 흔한 낱말과 같은 이름은 사람인지 알 수 없어 자동으로 가리지 않는다. 토큰화 결과에 `이름확인필요`가 있으면 실행한다. `<결과>/확인_이름.html`이 만들어지면 교사에게 열어 보게 하고, 이름인 번호를 받아 `--hide 2,5`(모두면 `--hide all`)로 가린다. 이름이 없다고 하면 그대로 진행한다. 화면은 실명이 있으므로 에이전트가 열지 않는다.
- `serve-mask`: 교사가 답안지 모양과 쪽별 학생을 확정하는 로컬 화면이다. 교사가 확정하거나 취소하면 명령이 끝난다. 다시 확정하면 앞서 만든 사본은 새 사본으로 바뀌므로 전사도 다시 한다. 양식 이름과 칸 좌표는 `~/.seteuk-harness/답안지양식.json`에 저장되어 다른 활동에서도 쓸 수 있다(학생 정보는 담지 않는다).
- 전사: [전사 지침](transcription-guide.md)의 안내문과 출력 형식을 쓴다.
- `merge-transcriptions`: 한 학생의 쪽을 번호순으로 잇는다. 같은 쪽의 글이 서로 다르거나 여러 쪽인데 `쪽`이 없으면 멈춘다. 전사에 없는 학생의 기존 `토큰본.json` 항목(타자 답안 등)은 그대로 둔다.
- answer-reader(찬찬)에서 내려받은 `글로 옮긴 답안` 엑셀은 준비실에서 `학생 답안`으로 연결하고 `tokenize-answers`를 실행한다. 항목별 칸과 비고까지 읽으므로 전사를 다시 하지 않는다.

`merge-transcriptions`는 스캔 답안 전사본에 점수·요소점수·등급을 붙여 `토큰본.json`을 만든다. `수준`은 채점표의 등급을 그대로 쓰거나, 교사가 확정해 활동프로파일 `평가구조.총점구간`에 적은 최저 점수로만 정한다. 둘 다 없으면 비워 두고 `점수는있고수준없음`으로 알린다. 구간을 나중에 정하거나 고치면 다시 실행한다.

준비 완료 뒤 에이전트는 `<작업>/활동준비요약(AI용).json`과 `prepare_activity.py inspect`의 비식별 출력만 읽는다. `<작업>/활동준비(로컬전용).json`은 실제 경로·실명·학번을 담으므로 열지 않고, 위 `prepare_activity.py` 명령들이 로컬에서 직접 읽어 가명화·마스킹까지 처리한다. 아래 `pseudonymize.py` 단독 명령은 준비실 없이 개별 파일을 직접 지정할 때 사용한다.

```powershell
python scripts/pseudonymize.py detect --dir "<활동폴더>"
python scripts/pseudonymize.py roster "<명단.xlsx>" --out "<작업>/명렬.json" --profile "<작업>/활동프로파일.json"
python scripts/pseudonymize.py confirm-html --roster "<작업>/명렬.json" --out "<결과>/확인.html"
python scripts/pseudonymize.py issue --roster "<작업>/명렬.json" --submitted-from-answers "<답안.xlsx>" --out "<작업>/매핑.json"
python scripts/pseudonymize.py answers "<답안.xlsx>" --roster "<작업>/명렬.json" --mapping "<작업>/매핑.json" --title-column "제목" --out "<작업>/토큰본.json"
python scripts/pseudonymize.py mask "<학생본문.json>" --roster "<작업>/명렬.json" --mapping "<작업>/매핑.json" --out "<작업>/토큰본.json"
python scripts/pseudonymize.py memo "<관찰메모.xlsx>" --roster "<작업>/명렬.json" --mapping "<작업>/매핑.json" --column "관찰 메모" --out "<작업>/관찰메모.json"
```

점수 열·시트·평가요소는 교사가 확정한 값만 넣는다. `inspect`가 머리글로 찾은 `추천열`(총점·요소·등급·메모·답안)은 확인받을 때 보일 추천안이지 확정값이 아니다. 요소별 점수는 `--element-column "요소명=C"`를 반복하고, 총점도 필요하면 `--column`을 함께 쓴다.

```powershell
python scripts/pseudonymize.py score "<채점표.xlsx>" --roster "<작업>/명렬.json" --mapping "<작업>/매핑.json" --out "<작업>/점수.json" --column "총점" --element-column "근거 활용=C"
```

## 토큰 초안 검증과 실명 저장

```powershell
python scripts/verify_seteuk.py "<토큰초안.json>" --profile "<작업>/활동프로파일.json" --sources "<작업>/토큰본.json" --memos "<작업>/관찰메모.json"
python scripts/verify_seteuk.py "<의미검수병합초안.json>" --profile "<작업>/활동프로파일.json" --sources "<작업>/토큰본.json" --memos "<작업>/관찰메모.json" --require-semantic-review
python scripts/pseudonymize.py finalize "<의미검수병합초안.json>" --roster "<작업>/명렬.json" --mapping "<작업>/매핑.json" --out "<작업>/실명초안.json"
python scripts/verify_seteuk.py "<작업>/실명초안.json" --profile "<작업>/활동프로파일.json" --roster "<작업>/명렬.json" --mapping "<작업>/매핑.json" --submitted "<작업>/매핑.json" --expected-count <확정인원> --save "<결과>"
```

`--memos`는 관찰메모를 쓰는 활동에서만 붙인다. 검증기는 짝의 `세특` 구절이 본문에, `원문` 구절이 `출처`가 가리키는 자료에 실제로 있는지 대조한다(띄어쓰기 차이는 무시). 없으면 `PAIR_NOT_IN_DRAFT`·`PAIR_NOT_IN_SOURCE`, 구절이 네 글자보다 짧으면 `PAIR_TOO_SHORT`, 짝도 `짝없음`도 걸리지 않은 문장이 있으면 `UNPAIRED_SENTENCE` FAIL이다. 채점표가 출처인 짝처럼 대조할 자료가 없으면 `PAIR_SOURCE_UNCHECKED` WARN으로 남는다. `--save`는 의미검수 결과의 완결성을 항상 함께 검사한다.

`finalize`는 매핑과 같은 폴더의 `토큰본.json`·`관찰메모.json`으로 근거 구절을 한 번 더 대조하고, 반과 학생 순서를 명렬대로 맞춘다. `<확정인원>`은 교사가 말한 대상 인원이다. 세특을 쓰지 않은 미제출 학생은 `--submitted`와 명렬로 가려 인원에 더한다.

초안을 저장한 뒤 작성 상태를 닫는다. 검증에서 FAIL이 남았으면 닫지 않는다.

```powershell
python scripts/manage_run.py finish --state "<작업>/세특작성상태.json" --artifact "<작업>/토큰초안_전체.json"
```

## 전체 초안 생성과 자동 재개

활동 폴더를 확정한 직후 작성 중인 상태를 비재귀 탐지한다. 하나면 이미 저장된 학생은 건너뛰고 남은 학생부터 이어간다. 여러 개이거나 `STALE`이면 사용자에게 확인받는다.

```powershell
python scripts/manage_run.py discover --dir "<활동폴더>"
python scripts/manage_run.py status --state "<작업>/세특작성상태.json"
```

구조 시연 승인 뒤 `생성계약.json`을 한 번 만들고, 반·맥락·답안 길이로 학생 묶음을 자동 편성한다. 기본은 5명이며 긴 답안은 3~4명으로 줄인다. 모든 토큰을 중복·누락 없이 정확히 한 학생 묶음에 배정한다.

```powershell
python scripts/manage_run.py plan --source "<작업>/토큰본.json" --out "<작업>/배분.json" --max-students 5 --max-chars 24000
```

```json
{
  "묶음1": {"맥락키": "C-001", "학생": ["S-0001", "S-0002"]},
  "묶음2": {"맥락키": "C-002", "학생": ["S-0003"]}
}
```

`생성계약.json`에는 활동프로파일과 승인된 위키에서 이번 실행에 실제로 쓰는 값만 둔다. 학생 원문·실명·학번·매핑은 넣지 않는다.

```powershell
python scripts/manage_run.py prepare --activity "<활동명>" --source "<작업>/토큰본.json" --plan "<작업>/배분.json" --contract "<작업>/생성계약.json" --out-dir "<작업>" --state "<작업>/세특작성상태.json"
```

`prepare`는 토큰본과 같은 폴더의 `점수.json`·`관찰메모.json`에서 학생별 점수·등급·요소점수·메모를, 활동프로파일의 `평가구조.총점구간`에서 수준을 찾아 학생 묶음에 붙인다. 평가 자료가 한 건도 없으면 `EVALUATION_DATA_MISSING`으로 멈춘다. 일부 학생만 없으면 그 인원을 `students_without_evaluation`으로 알리고 그 학생에게 `평가자료: 없음`을 적는다. 이때는 교사에게 알린 뒤 진행한다.

모델은 `세특학생묶음-XX.json` 하나만 사용해 학생별 JSON을 호출 1회에 작성한다. 출력 모양과 규칙은 묶음 안의 `output_format`에 있다. 셀·임시 스크립트·자체 검증·반복 수정은 하지 않는다. 응답을 받으면 즉시 `세특작성결과-XX.json`에 저장하고 상태에 반영한다.

```powershell
python scripts/manage_run.py save --state "<작업>/세특작성상태.json" --batch "묶음1" --artifact "<작업>/세특작성결과-01.json"
python scripts/manage_run.py fail --state "<작업>/세특작성상태.json" --group "묶음2" --code "GENERATION_LIMIT"
```

전체 학생 묶음을 원본의 반·학생 순서로 병합하고 전수 반복도를 점검한다. `quality`의 결과는 FAIL이 아니라 교사가 우선 확인할 품질 신호다.

```powershell
python scripts/manage_run.py merge --state "<작업>/세특작성상태.json" --out "<작업>/토큰초안_전체.json"
python scripts/manage_run.py quality --drafts "<작업>/토큰초안_전체.json"
```

병합 결과는 늘 `{"classes": [{"name", "class_id", "students"}]}` 모양이다. 이어서 앞의 `토큰 초안 검증과 실명 저장`을 하고, 저장이 끝나면 `finish`로 닫는다.

## 교사 검수와 AI용 diff 회수

```powershell
python scripts/pseudonymize.py review-bundle --drafts "<작업>/실명초안.json" --mapping "<작업>/매핑.json" --sources "<작업>/토큰본.json" --profile "<작업>/활동프로파일.json" --out "<작업>/검수번들.json"
python scripts/make_review_html.py "<작업>/검수번들.json" --out "<결과>/검수.html"
python scripts/serve_review.py --activity "<활동폴더>"
python scripts/pseudonymize.py check-review-diff "<결과>/검수diff(AI용).json" --roster "<작업>/명렬.json"
```

`serve_review.py`는 `127.0.0.1` 로컬 전용 자동 저장 서버로 `검수.html`을 띄우며, 수정·완료·승인 시 팝업 없이 `<결과>/검수diff(AI용).json` → `<결과>/검수본(실명·보관용).json` 순서로 원자적 자동 저장하고 `<작업>/검수본_임시상태.json`(파기 대상)에 복원 상태를 보관한다. 검수가 끝나면 서버를 종료한 뒤 `check-review-diff`를 실행한다. 마지막 검사가 통과한 뒤에만 AI용 diff를 읽는다. 실명 검수본은 읽지 않는다.

## 확정본 저장

회고를 마치고 교사가 요청하면 파기하기 전에 실행한다. 검수본을 로컬에서 읽어 초안과 같은 양식(반별 시트, `학번·이름·세특·바이트수·비고`)으로 저장하고, 화면에는 인원과 건수만 낸다. 명렬과 다른 학생, 남은 재작성 요청, 세특에 남은 이름·학번·토큰, 검수를 마치지 않은 학생, 교사가 정하지 않은 문장이 있거나 같은 이름의 확정본이 이미 있으면 저장하지 않는다. 검수를 다 마치지 않았어도 교사가 대화에서 이대로 확정한다고 말했을 때만 `--teacher-confirmed`를 붙인다. 에이전트가 스스로 판단해 붙이지 않는다.

```powershell
python scripts/pseudonymize.py export-final "<결과>/검수본(실명·보관용).json" --roster "<작업>/명렬.json" --profile "<작업>/활동프로파일.json" --out "<결과>"
```

## 승인 후 파기

`--dir`에 활동 폴더를 주면 `세특 결과`와 `작업파일`까지 함께 찾는다.

먼저 목록만 확인하고, 교사가 그 목록을 승인한 뒤 같은 폴더에 `--yes`를 붙인다. 그 밖의 하위 폴더는 보지 않으므로 민감 임시 산출물이 다른 곳에 있으면 먼저 안전한 위치와 범위를 확인한다.

```powershell
python scripts/pseudonymize.py destroy --dir "<활동폴더>"
python scripts/pseudonymize.py destroy --dir "<활동폴더>" --yes
```
