# 단계별 CLI 호출 정본

아래 이름은 예시다. 실제 활동 폴더의 확정 경로를 명시하고, 명렬·매핑·실명 산출물의 내용을 에이전트가 직접 열지 않는다. 각 명령이 0이 아닌 종료코드를 내면 다음 단계로 가지 않는다.

## 입력과 가명화

```powershell
python scripts/pseudonymize.py detect --dir "<활동폴더>"
python scripts/pseudonymize.py roster "<명단.xlsx>" --out "<활동폴더>/명렬.json" --profile "<활동폴더>/활동프로파일.json"
python scripts/pseudonymize.py confirm-html --roster "<활동폴더>/명렬.json" --out "<활동폴더>/확인.html"
python scripts/pseudonymize.py issue --roster "<활동폴더>/명렬.json" --submitted-from "<제출자학번.txt>" --out "<활동폴더>/매핑.json"
python scripts/pseudonymize.py mask "<학생본문.json>" --roster "<활동폴더>/명렬.json" --mapping "<활동폴더>/매핑.json" --out "<활동폴더>/토큰본.json"
python scripts/pseudonymize.py memo "<관찰메모.xlsx>" --roster "<활동폴더>/명렬.json" --mapping "<활동폴더>/매핑.json" --out "<활동폴더>/관찰메모.json"
```

점수 열·시트·평가요소는 교사가 확정한 값만 넣는다. 요소별 점수는 `--element-column "요소명=C"`를 반복하고, 총점도 필요하면 `--column`을 함께 쓴다.

```powershell
python scripts/pseudonymize.py score "<채점표.xlsx>" --roster "<활동폴더>/명렬.json" --mapping "<활동폴더>/매핑.json" --out "<활동폴더>/점수.json" --column "총점" --element-column "근거 활용=C"
```

## 토큰 초안 검증과 실명 저장

```powershell
python scripts/verify_seteuk.py "<토큰초안.json>" --profile "<활동폴더>/활동프로파일.json" --sources "<활동폴더>/토큰본.json"
python scripts/verify_seteuk.py "<의미검수병합초안.json>" --profile "<활동폴더>/활동프로파일.json" --sources "<활동폴더>/토큰본.json" --require-semantic-review
python scripts/pseudonymize.py finalize "<의미검수병합초안.json>" --roster "<활동폴더>/명렬.json" --mapping "<활동폴더>/매핑.json" --out "<활동폴더>/실명초안.json"
python scripts/verify_seteuk.py "<활동폴더>/실명초안.json" --profile "<활동폴더>/활동프로파일.json" --roster "<활동폴더>/명렬.json" --mapping "<활동폴더>/매핑.json" --submitted "<활동폴더>/토큰본.json" --expected-count <확정인원> --save "<활동폴더>/세특초안.xlsx"
```

## 교사 검수와 AI용 diff 회수

```powershell
python scripts/pseudonymize.py review-bundle --drafts "<활동폴더>/실명초안.json" --mapping "<활동폴더>/매핑.json" --sources "<활동폴더>/토큰본.json" --profile "<활동폴더>/활동프로파일.json" --out "<활동폴더>/검수번들.json"
python scripts/make_review_html.py "<활동폴더>/검수번들.json" --out "<활동폴더>/검수.html"
python scripts/pseudonymize.py check-review-diff "<활동폴더>/검수diff(AI용).json" --roster "<활동폴더>/명렬.json"
```

마지막 검사가 통과한 뒤에만 AI용 diff를 읽는다. 실명 검수본은 읽지 않는다.

## 승인 후 파기

먼저 목록만 확인하고, 교사가 그 목록을 승인한 뒤 같은 폴더에 `--yes`를 붙인다. 비재귀이므로 민감 임시 산출물이 지정 활동 폴더 밖에 있으면 먼저 안전한 위치와 범위를 확인한다.

```powershell
python scripts/pseudonymize.py destroy --dir "<활동폴더>"
python scripts/pseudonymize.py destroy --dir "<활동폴더>" --yes
```
