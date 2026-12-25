(() => {
  "use strict";

  const token = document.querySelector('meta[name="seteuk-token"]').content;
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const roleLabels = {
    answer: "답안", evaluation: "채점표", population: "명단",
    reference: "안내·기준", observation: "관찰 메모",
  };
  const codeLabels = {
    NO_POPULATION_SOURCE: "대상 학생을 확인할 명단이나 채점표가 없습니다.",
    NO_EVALUATION_SOURCE: "채점표·평가 자료가 없습니다.",
    NO_ANSWER_SOURCE: "학생 답안이 없습니다.",
    IDENTITY_CONFLICT: "같은 학번에 서로 다른 이름이 연결되어 있습니다.",
    POPULATION_FROM_ANSWERS: "답안만으로는 미제출 학생을 확정할 수 없습니다.",
    UNMAPPABLE_ANSWER: "학생에게 연결할 수 없는 답안이 있습니다.",
    DUPLICATE_STUDENT_ID: "중복 학번을 확인해야 합니다.",
    ROSTER_EXTERNAL_STUDENT: "명단에 없는 학생 답안이 있습니다.",
  };

  let scanData = null;
  let draggedSourceId = null;
  let currentStep = 1;

  function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  }

  function sourceById(sourceId) {
    return scanData?.sources.find((source) => source.source_id === sourceId) || null;
  }

  function sourceIsVisible() {
    return true;
  }

  function inferredActivityName() {
    const folder = String(scanData?.activity_dir || "").split(/[\\/]/).filter(Boolean).pop() || "";
    return folder;
  }

  function roleSources(role) {
    const roles = role === "extra" ? ["reference", "observation"] : [role];
    return scanData.sources.filter((source) => roles.some((item) => source._roles.includes(item)));
  }

  function setRole(source, role, enabled) {
    if (!source || source.kind === "table-error") return;
    const actualRole = role === "extra"
      ? (source.suggested_roles.includes("observation") ? "observation" : "reference")
      : role;
    const roles = new Set(source._roles);
    if (enabled === undefined ? !roles.has(actualRole) : enabled) roles.add(actualRole);
    else roles.delete(actualRole);
    if (actualRole === "evaluation" && roles.has("evaluation") && source.kind === "table-sheet") {
      roles.add("population");
    }
    source._roles = Array.from(roles);
    renderAll();
  }

  function renderActivityPicker() {
    // 추천 활동 묶음 필터는 노출하지 않고 처음부터 전체 자료를 보여 준다.
  }

  function sourceMeta(source) {
    if (source.kind === "individual-files") return `학생별 ${source.file_count}개 · ${source.student_count}명`;
    if (source.kind === "table-sheet") return `${source.student_count}명 · 표 자료`;
    if (source.kind === "table-error") return "읽기 실패";
    return source.class_label ? `${source.class_label} · 통합 파일` : "통합 파일";
  }

  function roleButton(source, role, label) {
    const button = node("button", "", label);
    button.type = "button";
    const actual = role === "extra" ? ["reference", "observation"] : [role];
    if (actual.some((item) => source._roles.includes(item))) button.classList.add("active");
    button.addEventListener("click", () => setRole(source, role));
    return button;
  }

  function renderSources() {
    const list = $("#source-list");
    const query = $("#source-filter").value.trim().toLocaleLowerCase("ko");
    list.replaceChildren();
    const visible = scanData.sources.filter((source) => {
      if (!sourceIsVisible(source)) return false;
      return !query || `${source.display_name} ${source.class_label || ""}`.toLocaleLowerCase("ko").includes(query);
    });
    visible.forEach((source) => {
      const card = node("article", `source-card${source._changed ? " changed" : ""}`);
      card.draggable = source.kind !== "table-error";
      card.dataset.sourceId = source.source_id;
      const head = node("div", "source-card-head");
      head.append(node("h3", "", source.display_name), node("span", "source-meta", sourceMeta(source)));
      card.append(head);

      const badges = node("div", "source-badges");
      source._roles.forEach((role) => badges.append(node("span", "badge applied", roleLabels[role])));
      if (source._changed) badges.append(node("span", "badge changed", "자료 변경됨"));
      if (badges.childElementCount) card.append(badges);

      if (source.kind !== "table-error") {
        const actions = node("div", "source-actions");
        actions.append(
          roleButton(source, "answer", "답안"),
          roleButton(source, "evaluation", "채점표"),
          roleButton(source, "population", "명단"),
          roleButton(source, "extra", "추가 자료"),
        );
        card.append(actions);
        const classField = node("label", "source-class");
        classField.append(node("span", "", "반"));
        const classInput = document.createElement("input");
        classInput.value = source._class;
        classInput.placeholder = "예: 2-1 또는 전체";
        classInput.addEventListener("input", (event) => { source._class = event.target.value; });
        classField.append(classInput);
        card.append(classField);
      }
      (source.warnings || []).forEach((warning) => card.append(node("p", "source-warning", warning)));
      card.addEventListener("dragstart", () => {
        draggedSourceId = source.source_id;
        card.classList.add("dragging");
      });
      card.addEventListener("dragend", () => {
        draggedSourceId = null;
        card.classList.remove("dragging");
      });
      list.append(card);
    });
    if (!visible.length) list.append(node("p", "source-empty", "조건에 맞는 자료가 없습니다."));
    $("#source-count").textContent = `${visible.length}개`;
  }

  function renderAssigned(role) {
    const container = $(`[data-assigned-role="${role}"]`);
    const sources = roleSources(role);
    container.replaceChildren();
    sources.forEach((source) => {
      const item = node("div", "assigned-item");
      const copy = node("div", "");
      copy.append(node("span", "name", source.display_name), node("span", "meta", sourceMeta(source)));
      const remove = node("button", "", "×");
      remove.type = "button";
      remove.setAttribute("aria-label", `${source.display_name} 연결 해제`);
      remove.addEventListener("click", () => {
        if (role === "extra") {
          source._roles = source._roles.filter((itemRole) => !["reference", "observation"].includes(itemRole));
          renderAll();
        } else setRole(source, role, false);
      });
      item.append(copy, remove);
      container.append(item);
    });
    const empty = $(`[data-empty-role="${role}"]`);
    if (empty) empty.hidden = sources.length > 0;
  }

  function blockingSourceWarnings(role) {
    return roleSources(role).flatMap((source) => (source.warnings || [])
      .filter((warning) => /읽지 못|중복|구분.*못|충돌/.test(warning))
      .map((warning) => ({ source, warning })));
  }

  function renderSlotState(role) {
    const sources = roleSources(role);
    const state = $(`[data-slot-state="${role}"]`);
    state.className = "slot-state";
    if (role === "population" && sources.length && sources.every((source) => source._roles.includes("evaluation"))) {
      state.textContent = "채점표에서 확인";
      state.classList.add("resolved");
    } else if (sources.length) {
      state.textContent = `${sources.length}개 연결`;
      state.classList.add("done");
    } else {
      state.textContent = role === "population" ? "선택 사항" : "연결 필요";
    }
    const message = $(`[data-message-role="${role}"]`);
    const blocking = blockingSourceWarnings(role);
    if (blocking.length) {
      message.hidden = false;
      message.replaceChildren(document.createTextNode(blocking[0].warning));
      const rescan = node("button", "", "파일 변경");
      rescan.type = "button";
      rescan.addEventListener("click", scan);
      const inspect = node("button", "", "구분 기준 확인");
      inspect.type = "button";
      inspect.addEventListener("click", () => $(`[data-source-id="${blocking[0].source.source_id}"]`)?.scrollIntoView({ behavior: "smooth", block: "center" }));
      message.append(rescan, inspect);
    } else message.hidden = true;
  }

  function connectionState() {
    const answer = roleSources("answer");
    const evaluation = roleSources("evaluation");
    const population = roleSources("population");
    const blocking = ["answer", "evaluation", "population"].some((role) => blockingSourceWarnings(role).length);
    return { answer, evaluation, population, complete: answer.length > 0 && evaluation.length > 0 && population.length > 0 && !blocking };
  }

  function renderConnectionAlert() {
    const alert = $("#connection-alert");
    const state = connectionState();
    const populationCount = state.population.reduce((sum, source) => sum + (source.student_count || 0), 0);
    const individualAnswers = state.answer.filter((source) => source.kind === "individual-files");
    const answerCount = individualAnswers.reduce((sum, source) => sum + (source.student_count || 0), 0);
    const hasUnified = state.answer.some((source) => source.kind !== "individual-files");
    if (populationCount && answerCount && !hasUnified && populationCount > answerCount) {
      alert.hidden = false;
      alert.className = "notice changed";
      alert.innerHTML = `<div><strong>미제출 추정 ${populationCount - answerCount}명</strong><span>준비는 계속할 수 있으며, 검수 파일에서 다시 확인할 수 있습니다.</span></div>`;
    } else {
      alert.hidden = true;
      alert.replaceChildren();
    }
  }

  function renderRecommendation() {
    // 자동 추천 배너를 표시하지 않는다.
  }

  function renderAll() {
    renderActivityPicker();
    renderSources();
    ["answer", "evaluation", "population", "extra"].forEach(renderAssigned);
    ["answer", "evaluation", "population"].forEach(renderSlotState);
    renderConnectionAlert();
    renderRecommendation();
    const state = connectionState();
    $("#connection-count").textContent = `${[state.answer.length > 0, state.evaluation.length > 0].filter(Boolean).length} / 2 필수 확인`;
    $("#to-step-2").disabled = !state.complete;
  }

  function assignments() {
    return scanData.sources.filter((source) => source._roles.length).map((source) => ({
      source_id: source.source_id,
      roles: source._roles,
      class_label: source._class.trim() || source.class_label || "전체",
    }));
  }

  function goStep(step) {
    if (step === 2 && !connectionState().complete) return;
    currentStep = step;
    $("#step-1").hidden = step !== 1;
    $("#step-2").hidden = step !== 2;
    $("#result").hidden = step !== 3;
    $$(".steps .step").forEach((item, index) => item.classList.toggle("current", index === step - 1));
    renderActivityPicker();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function restorePrevious() {
    const previous = scanData.previous || {};
    if (!previous.available) return;
    const byId = new Map(previous.assignments.map((item) => [item.source_id, item]));
    scanData.sources.forEach((source) => {
      const saved = byId.get(source.source_id);
      if (saved) {
        source._roles = [...saved.roles];
        source._class = saved.class_label || source._class;
      }
      source._changed = previous.changed_source_ids.includes(source.source_id);
    });
    const settings = previous.settings || {};
    if (settings.activity_name) $("[name=activity_name]").value = settings.activity_name;
    if (settings.target_bytes) $("[name=target_bytes]").value = settings.target_bytes;
    if (settings.max_bytes) $("[name=max_bytes]").value = settings.max_bytes;
    if (settings.evaluation_date) $("[name=evaluation_date_override]").value = String(settings.evaluation_date).slice(0, 10);
    if (!previous.unchanged) $("#resume-notice").hidden = false;
  }

  async function scan() {
    $("#scan-status").textContent = "활동 폴더 확인 중";
    try {
      const response = await fetch(`/api/scan?token=${encodeURIComponent(token)}`, { cache: "no-store" });
      if (!response.ok) throw new Error("자료 목록을 읽지 못했습니다.");
      scanData = await response.json();
      // 반이 하나뿐이면 이름에 반이 없는 스캔 파일도 그 반으로 본다. 화면에서 고칠 수 있다.
      const labels = [...new Set(scanData.sources.map((source) => source.class_label).filter(Boolean))];
      scanData.sources.forEach((source) => {
        source._roles = [];
        source._class = source.class_label || (labels.length === 1 ? labels[0] : "");
        source._changed = false;
      });
      const activityInput = $("[name=activity_name]");
      activityInput.value = inferredActivityName();
      restorePrevious();
      $("#scan-status").textContent = `전체 자료 ${scanData.source_count}개(파일 ${scanData.file_count}개)입니다. 자료별 역할을 선택하세요.`;
      renderAll();
      if (window.innerWidth <= 940) $("#source-drawer").open = false;
    } catch (error) {
      $("#scan-status").textContent = error.message;
    }
  }

  function renderResult(payload) {
    const summary = payload.summary;
    $("#result-copy").textContent = payload.ready
      ? "자료 연결과 작성 기준을 이 컴퓨터에 저장했습니다."
      : `저장했지만 확인할 항목이 남았습니다: ${summary.확인코드.map((code) => codeLabels[code] || code).join(" · ")}`;
    const settings = summary.작성설정;
    const sourceSummary = summary.자료현황;
    const studentCount = summary.반별현황.reduce((sum, row) => sum + row.대상, 0);
    const stats = [
      ["활동", summary.활동명],
      ["반·학생", `${summary.반별현황.length}개 반 · ${studentCount}명`],
      ["연결 자료", `답안 ${sourceSummary.답안} · 평가 ${sourceSummary.채점표}`],
      ["분량", `${settings.목표바이트} / 최대 ${settings.최대바이트}B`],
    ];
    const resultSummary = $("#result-summary");
    resultSummary.replaceChildren();
    stats.forEach(([label, value]) => {
      const stat = node("div", "result-stat");
      stat.append(node("span", "", label), node("strong", "", value));
      resultSummary.append(stat);
    });
    const classes = $("#class-summary");
    classes.replaceChildren();
    summary.반별현황.forEach((row) => {
      const line = node("div", "summary-row");
      line.append(
        node("b", "", row.반),
        node("span", "", `대상 ${row.대상}명`),
        node("span", "", row.통합답안자료 ? `통합 답안 ${row.통합답안자료}개` : `개별 답안 ${row.개별답안연결}명`),
        node("span", "", row.미제출추정 === null ? "미제출 추정 보류" : `미제출 추정 ${row.미제출추정}명`),
        node("span", "", `평가 자료 ${row.평가자료}개`),
      );
      classes.append(line);
    });
    goStep(3);
  }

  async function finalize(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const target = Number(form.elements.target_bytes.value);
    const maximum = Number(form.elements.max_bytes.value);
    const byteError = $("#byte-error");
    byteError.hidden = target > 0 && maximum >= target;
    if (!byteError.hidden || !form.reportValidity()) return;
    const finish = $("#finish");
    finish.disabled = true;
    $("#form-status").textContent = "자료 연결과 개인정보 분리 확인 중";
    const payload = {
      activity_name: form.elements.activity_name.value,
      target_bytes: target,
      max_bytes: maximum,
      evaluation_complete: form.elements.evaluation_complete.checked,
      evaluation_date_override: form.elements.evaluation_date_override.value,
      assignments: assignments(),
    };
    try {
      const response = await fetch("/api/finalize", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Seteuk-Token": token },
        body: JSON.stringify(payload),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.message || "준비 파일을 저장하지 못했습니다.");
      renderResult(body);
    } catch (error) {
      $("#form-status").textContent = error.message;
      finish.disabled = false;
    }
  }

  function setupDropZones() {
    $$('[data-drop-role]').forEach((zone) => {
      zone.addEventListener("dragover", (event) => { event.preventDefault(); zone.classList.add("drag-over"); });
      zone.addEventListener("dragleave", () => zone.classList.remove("drag-over"));
      zone.addEventListener("drop", (event) => {
        event.preventDefault();
        zone.classList.remove("drag-over");
        setRole(sourceById(draggedSourceId), zone.dataset.dropRole, true);
      });
    });
  }

  $("#source-filter").addEventListener("input", renderSources);
  $("#to-step-2").addEventListener("click", () => goStep(2));
  $("#back-to-step-1").addEventListener("click", () => goStep(1));
  $$('[data-go-step]').forEach((button) => button.addEventListener("click", () => goStep(Number(button.dataset.goStep))));
  $("[name=activity_name]").addEventListener("input", (event) => { event.target.dataset.edited = "true"; });
  $("#prepare-form").addEventListener("submit", finalize);
  $("#rescan").addEventListener("click", scan);
  setupDropZones();
  scan();
})();
