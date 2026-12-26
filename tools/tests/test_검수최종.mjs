// 검수템플릿.html(최종 검수 화면)의 계산·산출 로직을 DOM 없이 검증한다.
// 등장인물은 전부 가상이다.
import { readFileSync } from "node:fs";
import { reporter, RULES } from "./harness.mjs";

/** 검수템플릿.html의 메인 스크립트를 DOM 껍데기 위에서 실행한다. */
function loadFinal() {
  const html = readFileSync(new URL("../검수템플릿.html", import.meta.url), "utf-8");
  const js = html.split("<script>")[1].split("</script>")[0];

  const els = new Map();
  const make = () => ({
    innerHTML: "", textContent: "", value: "", disabled: false, hidden: false,
    files: [], dataset: {}, style: {},
    addEventListener() {}, removeEventListener() {}, setAttribute() {}, removeAttribute() {},
    click() {}, focus() {}, appendChild() {}, remove() {}, scrollIntoView() {},
    querySelector: () => null, querySelectorAll: () => [],
    closest: () => null,
    classList: { toggle() {}, add() {}, remove() {}, contains: () => false },
  });
  const document = {
    getElementById(id) {
      if (!els.has(id)) els.set(id, make());
      return els.get(id);
    },
    createElement: make,
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {},
  };
  const window = { addEventListener() {} };
  new Function("document", "window", "alert", "confirm", "TextEncoder",
    js.replace(/^"use strict";/, "") + "\nwindow.TOOLS = window.TOOLS;"
  )(document, window, () => {}, () => true, TextEncoder);
  return { ...window.TOOLS, els, document };
}

const T = loadFinal();
const { ok, done } = reporter();

const BUNDLE = () => ({
  활동명: "가상 활동",
  목표바이트: 700, 상한바이트: 760,
  금지어: RULES.금지어휘, 금지문자패턴: RULES.금지문자패턴,
  students: [
    { 토큰: "S-0001", 학번: "30101", 이름: "가상갑", 반: "1반", 톤등급: "중",
      핵심소재: "가상의 책(작가)", 세특: "가상 활동에서 성실히 참여함.", 비고: "", 예외: false,
      원문: "개령동 무덤 앞에서 제문을 읽는 대목이 오래 남았다.", 우선검토: [],
      짝: [{ n: 1, 세특: "성실히 참여함", 원문: "제문을 읽는 대목" }] },
    { 토큰: "S-0002", 학번: "30102", 이름: "가상을", 반: "1반", 톤등급: "상",
      핵심소재: "", 세특: "가상 활동에서 깊이 탐구함.", 비고: "검토 필요", 예외: false,
      원문: "원문 둘", 우선검토: ["검토 필요", "분량 미달"] },
    { 토큰: null, 학번: "30103", 이름: "가상병", 반: "2반", 톤등급: "중하",
      핵심소재: "", 세특: "가상 활동에 참여함.", 비고: "미제출", 예외: true,
      원문: "", 우선검토: ["토큰 없음"] },
  ],
});

// ── 기본 계산 ──────────────────────────────────────────────────
ok(T.U8("가나다") === 9, "UTF-8은 한글 3바이트", T.U8("가나다"));
ok(T.U8("abc") === 3, "영문은 1바이트");

// ── 짝 렌더 — 번호가 양쪽에 붙는다 ──────────────────────────────
{
  const 원문 = "학생이 개령동 무덤 앞에서 제문을 읽는 장면을 골랐다.";
  const 세특 = "개령동 제문 장면을 근거로 삼아 해석함.";
  const plan = T.planPairMarks(원문, 세특,
    [{ n: 1, 세특: "개령동 제문 장면", 원문: "개령동 무덤 앞에서 제문을 읽는" }], []);
  ok(plan.실패 === 0, "양쪽 다 있으면 실패 0", plan.실패);
  ok(plan.짝.length === 1, "짝 1건이 잡힌다");
  const srcHtml = T.renderMarked(원문, plan.짝.map(p =>
    ({ start: p.원문시작, end: p.원문끝, cls: "mk", attr: ` data-n="${T.numLabel(p.n)}"` })));
  const dstHtml = T.renderMarked(세특, plan.짝.map(p =>
    ({ start: p.세특시작, end: p.세특끝, cls: "mk", attr: ` data-n="${T.numLabel(p.n)}"` })));
  ok(srcHtml.includes('data-n="①"'), "원문 쪽에 번호 ①이 붙는다", srcHtml);
  ok(dstHtml.includes('data-n="①"'), "세특 쪽에도 같은 번호 ①이 붙는다", dstHtml);
  ok(T.numLabel(2) === "②" && T.numLabel(3) === "③", "번호는 ①②③ 순서다");
}

// ── 짝 매칭 실패 — 조용히 생략하지 않고 센다 ─────────────────────
{
  const plan = T.planPairMarks("원문에 그 말이 없다", "세특에도 그 말이 없다",
    [{ n: 1, 세특: "없는 구절", 원문: "역시 없는 구절" }], []);
  ok(plan.짝.length === 0 && plan.실패 === 1, "못 찾은 짝은 표시하지 않고 실패로 센다",
     JSON.stringify(plan));
  // 한쪽만 맞아도 짝으로 그리지 않는다 — 반쪽 표시는 오독을 만든다
  const half = T.planPairMarks("여기 있는 구절", "세특에는 없다",
    [{ n: 1, 세특: "없는 구절", 원문: "있는 구절" }], []);
  ok(half.짝.length === 0 && half.실패 === 1, "한쪽만 맞으면 실패로 센다");
}

// ── 짝없음 — 본문 안 꼬리표 대상, 못 찾으면 역시 센다 ─────────────
{
  const 세특 = "모둠 토의에서 상반된 해석을 검토함. 남은 문장.";
  const plan = T.planPairMarks("원문", 세특, [], ["모둠 토의에서 상반된 해석을 검토함."]);
  ok(plan.짝없음.length === 1 && plan.실패 === 0, "짝없음 구절을 찾는다");
  const html = T.renderMarked(세특, plan.짝없음.map(m =>
    ({ start: m.시작, end: m.끝, cls: "nopair" })));
  ok(html.includes('class="nopair"'), "짝없음 구절에 꼬리표 표식이 붙는다");
  const miss = T.planPairMarks("원문", 세특, [], ["세특에 없는 문장"]);
  ok(miss.짝없음.length === 0 && miss.실패 === 1, "못 찾은 짝없음도 실패로 센다");
}

// ── </script> 이스케이프 — 렌더와 주입 규약 왕복 ─────────────────
{
  const 원문 = "학생이 이렇게 썼다면: </script><h1>깨짐</h1>";
  const html = T.renderMarked(원문, []);
  ok(!html.includes("</script>"), "렌더된 본문에 닫는 스크립트 태그가 없다", html);
  ok(html.includes("&lt;/script&gt;"), "꺾쇠가 문자로 이스케이프된다");
  // 생성기와 같은 규약: JSON 문자열의 < 를 < 로 바꿔도 파싱하면 원문 그대로다
  const bundle = BUNDLE();
  bundle.students[0].원문 = 원문;
  const payload = JSON.stringify(bundle).replace(/</g, "\\u003c");
  ok(!payload.includes("<"), "심을 payload에 꺾쇠가 남지 않는다");
  const back = JSON.parse(payload);
  ok(back.students[0].원문 === 원문, "이스케이프 왕복 후 원문이 그대로다");
}

// ── 로드 — 학번순 단일 명렬, 검수완료 존중 ─────────────────────
T.REVIEW.load(BUNDLE());
{
  const d = T.REVIEW.getData();
  ok(d.students.map(s => s.학번).join(",") === "30101,30102,30103",
     "우선 검토 대상도 학번순 단일 명렬을 유지함");
}
{
  const b = BUNDLE();
  b.students[0].검수완료 = true;
  T.REVIEW.load(b);
  const d = T.REVIEW.getData();
  ok(d.students.some(s => s.검수완료 === true), "심은 데이터의 검수완료 표시를 지우지 않는다");
}
{
  const b = BUNDLE();
  b.students[0].우선검토 = [{ code: "NO_EVIDENCE", 설명: "근거 연결 확인 필요" }];
  T.REVIEW.load(b);
  const s = T.REVIEW.getData().students[0];
  ok(s.우선검수사유[0].code === "NO_EVIDENCE",
     "구형 우선검토 배열에 구조화 사유가 섞여도 객체를 문자열로 뭉개지 않는다",
     JSON.stringify(s.우선검수사유));
  ok(T.REVIEW.priorityLabel(s) === "근거 없음", "구조화 사유를 짧은 한국어 라벨로 표시한다");
}
{
  const b = BUNDLE();
  T.REVIEW.load(b);
  const rosterHtml = T.els.get("roster-list").innerHTML;
  ok(!rosterHtml.includes("분량 미달") && rosterHtml.includes("우선 검수"),
     "명단에는 우선 검수 표지만 보이고 세부 사유는 숨긴다", rosterHtml);
  ok(rosterHtml.includes('<span class="nm">가상을</span><span class="state warn">우선 검수</span></span>'),
     "우선 검수 표지는 학생 이름과 같은 줄의 identity 안에 둔다", rosterHtml);
  T.REVIEW.openStudent(1);
  ok(T.els.get("stu-head").innerHTML.includes("분량 미달"),
     "학생을 열면 이름 아래에 우선 검수 사유를 보여 준다");
}
{
  const b = BUNDLE();
  T.REVIEW.load(b);
  ok(T.els.get("pairs-panel").hidden === true,
     "자동 확인을 마친 정상 근거는 확인할 내용에서 숨긴다");
  b.students[0].짝[0].상태 = "승인대기";
  T.REVIEW.load(b);
  ok(T.els.get("pairs-panel").hidden === false
     && T.els.get("pairs-list").innerHTML.includes("data-approve="),
     "교사 판단이 필요한 근거만 확인할 내용에 표시한다");
}

// ── 마치고 다음 — 검수 완료 행으로는 이동하지 않는다 ─────────────
{
  const students = [
    { 검수완료: false }, { 검수완료: true }, { 검수완료: false }, { 검수완료: true },
  ];
  ok(T.nextUndoneIndex(students, 0) === 2, "다음 미검수 행으로 건너뛴다",
     T.nextUndoneIndex(students, 0));
  ok(T.nextUndoneIndex(students, 2) === 0, "뒤에 없으면 앞의 미검수 행으로 돈다");
  const allDone = [{ 검수완료: true }, { 검수완료: true }];
  ok(T.nextUndoneIndex(allDone, 0) === null, "전원 마치면 이동할 곳이 없다");
}

// ── 금지어 ─────────────────────────────────────────────────────
T.REVIEW.load(BUNDLE());
ok(T.REVIEW.bannedHits("승패를 넘어선 태도").includes("넘어"), "금지어를 잡는다");
ok(T.REVIEW.bannedHits('그는 "말했다"').includes('"'), "금지문자(큰따옴표)를 잡는다");
ok(T.REVIEW.bannedHits("평범한 문장을 적었다").length === 0, "깨끗하면 잡지 않는다");
{
  const b = BUNDLE();
  T.REVIEW.load(b);
  ok(T.els.get("banword").hidden === true, "검증된 최초 초안에서는 금지 표현 영역을 숨긴다");
  T.REVIEW.getData().students[0].세특 += ' "새 표현"';
  T.REVIEW.openStudent(0);
  ok(T.els.get("banword").hidden === false
     && T.els.get("banword").textContent.includes("금지 표현: "),
     "교사가 수정하며 새 금지 표현을 남기면 그때만 경고한다");
}

// ── 의미 REVIEW는 상태가 자동확인이어도 저장 전 미해결로 센다 ───
{
  const b = BUNDLE();
  b.students[0].짝[0].id = "P01";
  b.students[0].짝[0].상태 = "자동확인";
  b.students[0].의미검수 = [{ pair_id: "P01", verdict: "REVIEW",
    code: "SOURCE_MISMATCH", reason: "근거 의미 재확인" }];
  T.REVIEW.load(b);
  const un = T.REVIEW.unresolvedCounts();
  ok(un.승인대기 === 1, "의미 REVIEW를 저장 전 승인대기로 센다", JSON.stringify(un));
}

// ── 구형 포괄 REVIEW는 이력에만 남고 확인 목록·미해결에는 나오지 않는다 ──
{
  const b = BUNDLE();
  b.students[0].짝[0].id = "P01";
  b.students[0].짝[0].상태 = "승인대기";
  b.students[0].의미검수 = [{ pair_id: "P01", verdict: "REVIEW",
    code: "TEACHER_REVIEW", reason: "근거의 충분성 또는 예외 상태를 교사가 확인할 필요가 있음" }];
  T.REVIEW.load(b);
  ok(T.REVIEW.unresolvedCounts().승인대기 === 0,
     "구형 포괄 REVIEW를 교사의 미해결 항목으로 세지 않는다");
  ok(T.els.get("pairs-panel").hidden === true,
     "구형 포괄 REVIEW를 확인 목록에서 숨긴다");
}

// ── 교사가 고친 구절은 다시 확인하라고 하지 않는다 ────────────
{
  const make = () => {
    const b = BUNDLE();
    b.금지어 = []; b.금지문자패턴 = ""; b.상한바이트 = 5000;
    Object.assign(b.students[0], {
      세특: "상인의 손을 관찰함. 태도가 성실함.", 원문: "상인의 손을 보았다.", 의미검수: [], 재작성요청: null,
      짝: [{ id: "P01", n: 1, 세특: "상인의 손을 관찰함", 원문: "상인의 손을 보았다", 상태: "승인대기" }],
      짝없음: [{ id: "N01", 세특: "태도가 성실함", 상태: "승인대기" }] });
    b.students = [b.students[0]];
    return b;
  };
  const type = text => { T.els.get("editor").value = text; T.REVIEW.refreshEditor(); };
  T.REVIEW.load(make());
  ok(JSON.stringify([...T.REVIEW.warnKinds()]) === '[["근거 연결 확인",1],["근거 없음",1]]',
     "미확인 항목을 종류별로 센다", JSON.stringify([...T.REVIEW.warnKinds()]));
  T.REVIEW.requestFinish();
  ok(T.els.get("confirm-msg").textContent.includes("미확인 2건: 근거 연결 확인 1, 근거 없음 1"),
     "완료할 때 종류별 건수를 보여 준다", T.els.get("confirm-msg").textContent);

  type("상인의 손을 살펴봄. 태도가 성실함.");
  ok(JSON.stringify([...T.REVIEW.warnKinds()]) === '[["근거 없음",1]]', "고친 구절만 빠지고 나머지는 남는다");
  type("상인의 손을 살펴봄. 맡은 일을 끝까지 함.");
  const un = T.REVIEW.unresolvedCounts();
  ok(un.승인대기 === 0 && un.재검수필요 === 0 && T.REVIEW.warnKinds().size === 0, "모두 고치면 미해결이 없다", JSON.stringify(un));
  ok(T.els.get("pairs-panel").hidden === true, "고친 구절은 확인 목록에도, 표시 실패 안내에도 나오지 않는다");
  ok(T.els.get("edit-cap-r").textContent === "수정 2건", "교사 수정 건수만 조용히 보여 준다");
  const change = T.REVIEW.buildOutputs().diff.짝상태변경.find(x => x.pair_id === "P01");
  ok(change && change.사유코드 === "PAIR_STALE", "고침 기록에는 연결이 끊긴 사실이 남는다", JSON.stringify(change));
  type("상인의 손을 관찰함. 태도가 성실함.");
  ok(T.REVIEW.unresolvedCounts().승인대기 === 2, "원래 문장으로 되돌리면 확인 항목도 돌아온다");

  const broken = make();
  broken.students[0].세특 = "처음부터 구절이 없음. 태도가 성실함.";
  T.REVIEW.load(broken);
  ok(T.REVIEW.unresolvedCounts().재검수필요 === 1, "처음부터 어긋난 연결은 계속 알린다");
}

// ── 같은 원인은 접힌 묶음 하나로 표시한다 ────────────────────
{
  const b = BUNDLE();
  b.students[0].짝 = [
    { id: "P01", n: 1, 세특: "성실히 참여함", 원문: "제문을 읽는 대목", 상태: "자동확인" },
    { id: "P02", n: 2, 세특: "가상 활동", 원문: "개령동 무덤", 상태: "자동확인" },
  ];
  b.students[0].의미검수 = [
    { pair_id: "P01", verdict: "REVIEW", code: "SOURCE_MISMATCH", reason: "뜻 확인" },
    { pair_id: "P02", verdict: "REVIEW", code: "SOURCE_MISMATCH", reason: "뜻 확인" },
  ];
  T.REVIEW.load(b);
  const html = T.els.get("pairs-list").innerHTML;
  ok((html.match(/class="check-group"/g) || []).length === 1 && html.includes("2건"),
     "같은 확인 이유 두 건을 묶음 하나로 표시한다", html);
  ok(!html.includes("<details") && (html.match(/data-approve=/g) || []).length === 2,
     "확인할 문장은 접지 않고 문장마다 승인 단추를 둔다", html);
}

// ── 학생별 재작성 요청은 토큰 기반 AI용 diff에만 실린다 ──────
{
  const b = BUNDLE();
  T.REVIEW.load(b);
  ok(T.REVIEW.setRewriteMode("전체") === true, "전체 다시 작성 요청을 선택할 수 있다");
  T.REVIEW.getData().students[0].재작성요청.지시 = "줄거리보다 인물 선택의 비판적 해석을 중심으로 작성";
  const out = T.REVIEW.buildOutputs();
  ok(out.diff.재작성요청.length === 1
     && out.diff.재작성요청[0].토큰 === "S-0001"
     && out.diff.재작성요청[0].방식 === "전체",
     "AI용 diff에 토큰·방식·지시를 기록한다", JSON.stringify(out.diff.재작성요청));
  ok(!JSON.stringify(out.diff.재작성요청).includes("가상갑")
     && !JSON.stringify(out.diff.재작성요청).includes("30101"),
     "재작성 요청에 이름과 학번을 넣지 않는다");
  ok(out.검수본.classes[0].students[0].재작성요청.방식 === "전체",
     "실명 보관본에도 교사의 요청 상태를 보존한다");
  T.REVIEW.clearRewriteRequest();
  ok(T.REVIEW.buildOutputs().diff.재작성요청.length === 0, "재작성 요청을 취소할 수 있다");
}
{
  const b = BUNDLE();
  T.REVIEW.load(b);
  T.REVIEW.setRewriteMode("일부");
  ok(T.REVIEW.incompleteRewriteStudents().length === 1,
     "다시 작성 방향이 비어 있으면 미완성 요청으로 잡는다");
  T.REVIEW.openStudent(2);
  ok(T.REVIEW.setRewriteMode("전체") === false,
     "토큰이 없는 학생에게는 안전한 개별 재작성 요청을 만들지 않는다");
}

// ── 짝없음은 교사가 정하기 전까지 미확인이다 ─────────────────────
{
  const s = T.normalizeStudent({ 세특: "가상 문장", 짝없음: ["가상 문장", { id: "N1", 세특: "가상", 상태: "자동확인" }] });
  ok(s.짝없음.every(o => o.상태 === "승인대기"), "근거 없는 구절은 승인대기로 시작한다");
  const e = T.normalizeStudent({ 세특: "가상 문장", 예외: true, 짝없음: ["가상 문장"] });
  ok(e.짝없음[0].상태 === "자동확인", "예외 학생의 고정 문장은 따로 묻지 않는다");
}

// ── diff 무실명 / 검수본 실명 ──────────────────────────────────
T.REVIEW.load(BUNDLE());
{
  const d = T.REVIEW.getData();
  d.students.find(s => s.토큰 === "S-0001").세특 = "가상 활동에서 차분하게 참여함.";
  const out = T.REVIEW.buildOutputs();
  ok(out.diff.변경.length === 1, "수정 1건이 잡힌다");
  ok(out.diff.변경[0].전.includes("성실히") && out.diff.변경[0].후.includes("차분하게"),
     "전/후 문장이 실린다");
  const diffText = JSON.stringify(out.diff);
  const names = ["가상갑", "가상을", "가상병"], ids = ["30101", "30102", "30103"];
  ok(!names.some(n => diffText.includes(n)), "diff에 이름이 없다");
  ok(!ids.some(i => diffText.includes(i)), "diff에 학번이 없다");
  const bonText = JSON.stringify(out.검수본);
  ok(names.every(n => bonText.includes(n)), "검수본에는 실명이 남는다");
  ok(out.검수본.classes.length === 2, "검수본은 반별로 나뉜다");
  ok(out.검수본.classes.every(c => c.students.every(s => typeof s.검수완료 === "boolean" && Number.isInteger(s.미확인))),
    "검수본에 학생별 검수 완료와 남은 확인 건수가 담긴다");
}

// ── 메모만 남겨도 diff에 잡힌다 ────────────────────────────────
T.REVIEW.load(BUNDLE());
{
  const d = T.REVIEW.getData();
  d.students[0].검수메모 = "표현이 과함";
  const out = T.REVIEW.buildOutputs();
  ok(out.diff.변경.length === 1 && out.diff.변경[0].검수메모 === "표현이 과함",
     "수정 없이 메모만 있어도 잡힌다");
}

// ── 저장 한 번, 순서는 코드가 ─────────────────────────────────
// 1단계/2단계 의식은 올리기 시절의 잔재라 걷어냈다. 남는 계약은 둘이다:
// 상태 표시가 저장 여부를 정확히 말할 것, 저장 표시 함수가 살아 있을 것
// (핸들러가 diff→검수본 순서로 부른다 — 중간에 멈춰도 실명만 남지 않는다).
ok(T.REVIEW.canSaveLocal() === false, "로드 직후에는 저장 전 상태다");
T.REVIEW.markAiSaved();
ok(T.REVIEW.canSaveLocal() === true, "고침 기록 저장이 상태에 기록된다");
T.REVIEW.load(BUNDLE());
ok(T.REVIEW.canSaveLocal() === false, "다시 로드하면 저장 전 상태로 돌아간다");
{
  const html = readFileSync(new URL("../검수템플릿.html", import.meta.url), "utf-8");
  ok(!html.includes("btn-save-ai") && !html.includes("btn-save-local"),
     "저장 버튼이 하나다(1단계/2단계 버튼 없음)");
  ok(html.includes('id="btn-savebox"') && html.includes("검수 결과 저장"),
     "저장 버튼은 동작 목적을 이름으로 설명한다");
  ok(/#ghost,#editor\{[^}]*letter-spacing:normal/.test(html),
    "밑줄 층과 편집 칸의 자간이 같아야 줄바꿈 위치가 맞는다");
  ok(/#ghost\{[^}]*color:transparent/.test(html),
     "근거 형광펜 층은 글자를 투명하게 두어 초안 문구와 겹쳐 그리지 않는다");
  ok(html.includes("#ghost span.orphan{color:transparent"),
     "근거를 못 찾은 표식도 평상시 세특 문구와 겹쳐 그리지 않는다");
  ok(!html.includes("AI에게 주는 것") && !html.includes("1단계"),
     "역할 상자 의식이 화면에서 사라졌다");
  const iDiff = html.indexOf('saveFile("검수diff(AI용).json"');
  const iBon = html.indexOf('saveFile("검수본(실명·보관용).json"');
  ok(iDiff >= 0 && iBon > iDiff, "코드가 고침 기록을 검수본보다 먼저 저장한다");
}

// ── 미저장 수정 감지 (beforeunload 조건) ────────────────────────
T.REVIEW.load(BUNDLE());
ok(T.REVIEW.isDirty() === false, "로드 직후에는 미저장 수정이 없다");
{
  const d = T.REVIEW.getData();
  d.students[0].세특 = d.students[0].세특 + " 고침.";
  ok(T.REVIEW.isDirty() === true, "고치면 미저장 수정으로 잡힌다");
  T.REVIEW.markAiSaved();
  ok(T.REVIEW.isDirty() === false, "저장하면 미저장 수정이 풀린다");
}

// ── 화면 문구는 이름표처럼 짧게 — 긴 설명은 교사가 읽지 않는다 ──────
{
  const html = readFileSync(new URL("../검수템플릿.html", import.meta.url), "utf-8");
  const body = html.split("<body>")[1].split("<script")[0].replace(/<!--[\s\S]*?-->/g, "");
  const long = body.replace(/<[^>]+>/g, "\n").split("\n").map(s => s.trim()).filter(s => s.length > 25);
  ok(long.length === 0, "화면에 25자를 넘는 설명이 없다", long);
  ok(html.includes("학생 실명 포함, 화면 공유 주의"), "실명 주의는 짧게 남긴다");
  ok(!html.includes("명조") && !html.includes("고딕이"), "교사에게 서체 용어를 말하지 않는다");
  ok(!html.includes("순서가 곧 경계"), "격언식 문구가 없다");
  ok(html.includes("__검수데이터__"), "데이터 플레이스홀더가 있다");
}


// ── 회수는 폴더에서 — 교사에게 파일을 올리라고 시키지 않는다 ──
// 입력에서 올리기를 없앤 방향과 어긋나게, 저장 안내가 "대화창에 넣으세요"라고
// 시키던 것을 고쳤다. diff는 토큰뿐이라 에이전트가 활동 폴더에서 직접 읽는다.
const html = readFileSync(new URL("../검수템플릿.html", import.meta.url), "utf-8");
ok(!html.includes("대화창에 넣는 건") && !html.includes("대화창에는 이 파일만")
   && !html.includes("끌어다") && !html.includes("첨부"),
   "diff를 대화창에 올리라는 지시가 예비 경로로도 없다");
ok(html.includes("검수 완료"),
   "\"검수 완료\" 입력 안내가 있다");

done();
