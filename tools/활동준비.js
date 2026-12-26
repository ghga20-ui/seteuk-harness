(() => {
  "use strict";

  const token = document.querySelector('meta[name="seteuk-token"]').content;
  const $ = (selector, root = document) => root.querySelector(selector);
  const form = $("#prepare-form");
  const ROLES = [["answer", "답안"], ["evaluation", "채점표"], ["population", "명단"], ["extra", "참고"]];
  const EXTRA = ["reference", "observation"];
  const codeLabels = {
    NO_POPULATION_SOURCE: "명단 필요",
    NO_EVALUATION_SOURCE: "채점표 필요",
    NO_ANSWER_SOURCE: "답안 필요",
    IDENTITY_CONFLICT: "같은 학번에 다른 이름",
    POPULATION_FROM_ANSWERS: "답안만으로 미제출 확인 불가",
    UNMAPPABLE_ANSWER: "학생을 찾지 못한 답안",
    DUPLICATE_STUDENT_ID: "중복 학번",
    ROSTER_EXTERNAL_STUDENT: "명단에 없는 학생 답안",
  };

  let scanData = null;

  function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  }

  const hasRole = (source, role) => (role === "extra" ? EXTRA : [role]).some((item) => source._roles.includes(item));
  const roleSources = (role) => scanData.sources.filter((source) => hasRole(source, role));
  /** 그대로 두면 학생 연결이 틀어지는 경고만 골라 보여 준다. */
  const blocking = (source) => (source.warnings || []).filter((warning) => /읽지 못|중복|구분.*못|충돌/.test(warning));

  function toggleRole(source, role) {
    const roles = new Set(source._roles);
    if (role === "extra") {
      if (hasRole(source, role)) EXTRA.forEach((item) => roles.delete(item));
      else roles.add(source.suggested_roles.includes("observation") ? "observation" : "reference");
    } else if (roles.has(role)) roles.delete(role);
    else {
      roles.add(role);
      // 채점표에 학생이 모두 있으면 명단을 따로 고르지 않아도 된다.
      if (role === "evaluation" && source.kind === "table-sheet") roles.add("population");
    }
    source._roles = Array.from(roles);
    update();
  }

  function sourceMeta(source) {
    if (source.kind === "individual-files") return `학생 ${source.student_count}명`;
    if (source.kind === "table-sheet") return `학생 ${source.student_count}명`;
    if (source.kind === "table-error") return "읽기 실패";
    return "";
  }

  function buildRow(source) {
    const row = node("li");
    const text = node("div");
    text.append(node("div", "name", source.display_name));
    const meta = [sourceMeta(source), source._changed ? "변경됨" : ""].filter(Boolean).join(" · ");
    if (meta) text.append(node("div", "meta", meta));
    const classInput = node("input", "field");
    classInput.value = source._class;
    classInput.placeholder = "반";
    classInput.setAttribute("aria-label", `${source.display_name} 반`);
    classInput.addEventListener("input", (event) => { source._class = event.target.value; });
    const roles = node("div", "roles");
    roles.setAttribute("role", "group");
    roles.setAttribute("aria-label", `${source.display_name} 역할`);
    const buttons = ROLES.map(([role, label]) => {
      const button = node("button", "", label);
      button.type = "button";
      button.disabled = source.kind === "table-error";
      button.addEventListener("click", () => toggleRole(source, role));
      roles.append(button);
      return [role, button];
    });
    const warn = node("p", "warn");
    row.append(text, classInput, roles, warn);
    source._row = row;
    source._update = () => {
      buttons.forEach(([role, button]) => button.setAttribute("aria-pressed", String(hasRole(source, role))));
      classInput.style.visibility = source._roles.length ? "visible" : "hidden";
      const message = source.kind === "table-error" ? (source.warnings || [])[0] : (source._roles.length ? blocking(source)[0] : "");
      warn.textContent = message || "";
      warn.hidden = !message;
    };
    return row;
  }

  function missingEstimate() {
    const population = roleSources("population").reduce((sum, source) => sum + (source.student_count || 0), 0);
    const answers = roleSources("answer");
    if (!population || !answers.length || answers.some((source) => source.kind !== "individual-files")) return 0;
    return Math.max(0, population - answers.reduce((sum, source) => sum + (source.student_count || 0), 0));
  }

  function update() {
    scanData.sources.forEach((source) => source._update());
    const states = $("#states");
    states.replaceChildren();
    const add = (text, need) => states.append(node("span", need ? "need" : "", text));
    [["answer", "답안"], ["evaluation", "채점표"]].forEach(([role, label]) => {
      const count = roleSources(role).length;
      add(count ? `${label} ${count}개` : `${label} 필요`, !count);
    });
    const population = roleSources("population");
    if (population.some((source) => !hasRole(source, "evaluation"))) add(`명단 ${population.length}개`);
    else if (!population.length && roleSources("evaluation").length) add("명단 필요", true);
    const missing = missingEstimate();
    if (missing) add(`미제출 추정 ${missing}명`);
    $("#form-status").textContent = "";
  }

  function filterRows() {
    const query = $("#source-filter").value.trim().toLocaleLowerCase("ko");
    let shown = 0;
    scanData.sources.forEach((source) => {
      const hit = !query || `${source.display_name} ${source._class}`.toLocaleLowerCase("ko").includes(query);
      source._row.hidden = !hit;
      if (hit) shown += 1;
    });
    const status = $("#scan-status");
    status.hidden = shown > 0;
    status.textContent = scanData.sources.length ? "검색 결과 없음" : "활동 폴더에 자료 없음";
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
    if (settings.activity_name) form.elements.activity_name.value = settings.activity_name;
    if (settings.target_bytes) form.elements.target_bytes.value = settings.target_bytes;
    if (settings.max_bytes) form.elements.max_bytes.value = settings.max_bytes;
    if (settings.evaluation_date) form.elements.evaluation_date_override.value = String(settings.evaluation_date).slice(0, 10);
  }

  async function scan() {
    // 다시 읽어도 고르던 역할과 반은 그대로 둔다.
    const chosen = new Map((scanData?.sources || []).map((source) => [source.source_id, source]));
    const status = $("#scan-status");
    $("#rescan").disabled = true;
    try {
      const response = await fetch(`/api/scan?token=${encodeURIComponent(token)}`, { cache: "no-store" });
      if (!response.ok) throw new Error("자료를 읽지 못했습니다.");
      scanData = await response.json();
      // 반이 하나뿐이면 이름에 반이 없는 스캔 파일도 그 반으로 본다. 화면에서 고칠 수 있다.
      const labels = [...new Set(scanData.sources.map((source) => source.class_label).filter(Boolean))];
      scanData.sources.forEach((source) => {
        source._roles = [];
        source._class = source.class_label || (labels.length === 1 ? labels[0] : "");
        source._changed = false;
      });
      if (!chosen.size) {
        form.elements.activity_name.value = String(scanData.activity_dir || "").split(/[\\/]/).filter(Boolean).pop() || "";
        restorePrevious();
      } else scanData.sources.forEach((source) => {
        const before = chosen.get(source.source_id);
        if (before) { source._roles = before._roles; source._class = before._class; source._changed = before._changed; }
      });
      $("#source-list").replaceChildren(...scanData.sources.map(buildRow));
      $("#source-filter").hidden = scanData.sources.length < 9;
      filterRows();
      update();
    } catch (error) {
      status.hidden = false;
      status.textContent = error.message;
    } finally {
      $("#rescan").disabled = false;
    }
  }

  /** 빠진 것을 하나만 알려 주고 그 자리로 데려간다. 없으면 null. */
  function problem() {
    const fields = form.elements;
    if (!roleSources("answer").length) return ["답안을 선택하세요."];
    if (!roleSources("evaluation").length) return ["채점표를 선택하세요."];
    if (!roleSources("population").length) return ["명단을 선택하세요."];
    const bad = scanData.sources.find((source) => source._roles.length && blocking(source).length);
    if (bad) return [blocking(bad)[0], bad._row.querySelector("button")];
    if (!fields.activity_name.value.trim()) return ["활동명을 입력하세요.", fields.activity_name];
    const target = Number(fields.target_bytes.value);
    const maximum = Number(fields.max_bytes.value);
    if (!(target > 0)) return ["목표 바이트를 입력하세요.", fields.target_bytes];
    if (!(maximum > 0)) return ["최대 바이트를 입력하세요.", fields.max_bytes];
    if (maximum < target) return ["최대 바이트는 목표 이상이어야 합니다.", fields.max_bytes];
    if (!fields.evaluation_complete.checked) return ["교사 평가 완료 여부를 확인하세요.", fields.evaluation_complete];
    return null;
  }

  function renderResult(payload) {
    const { summary } = payload;
    const issues = $("#result-issues");
    issues.hidden = !!payload.ready;
    if (!payload.ready) issues.replaceChildren(...summary.확인코드.map((code) => node("li", "", codeLabels[code] || code)));
    $("#class-summary").replaceChildren(...summary.반별현황.map((row) => {
      const line = node("tr");
      line.append(
        node("td", "", row.반),
        node("td", "", `${row.대상}명`),
        node("td", "", row.통합답안자료 ? `파일 ${row.통합답안자료}개` : `${row.개별답안연결}명`),
        node("td", "", row.미제출추정 === null ? "확인 불가" : `${row.미제출추정}명`),
      );
      return line;
    }));
    $("#work").hidden = true;
    $("#rescan").hidden = true;
    $("#result").hidden = false;
    $("#result").focus();
  }

  async function finalize(event) {
    event.preventDefault();
    if (!scanData) return;
    const status = $("#form-status");
    Array.from(form.elements).forEach((item) => item.removeAttribute("aria-invalid"));
    const wrong = problem();
    if (wrong) {
      status.textContent = wrong[0];
      if (wrong[1]) {
        if (wrong[1].matches(".field")) wrong[1].setAttribute("aria-invalid", "true");
        wrong[1].focus();
      }
      return;
    }
    const finish = $("#finish");
    finish.disabled = true;
    finish.textContent = "저장 중";
    status.textContent = "";
    const fields = form.elements;
    try {
      const response = await fetch("/api/finalize", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Seteuk-Token": token },
        body: JSON.stringify({
          activity_name: fields.activity_name.value.trim(),
          target_bytes: Number(fields.target_bytes.value),
          max_bytes: Number(fields.max_bytes.value),
          evaluation_complete: fields.evaluation_complete.checked,
          evaluation_date_override: fields.evaluation_date_override.value,
          assignments: scanData.sources.filter((source) => source._roles.length).map((source) => ({
            source_id: source.source_id,
            roles: source._roles,
            class_label: source._class.trim() || source.class_label || "전체",
          })),
        }),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.message || "저장 실패");
      renderResult(body);
    } catch (error) {
      status.textContent = error.message;
      finish.disabled = false;
      finish.textContent = "준비 완료";
    }
  }

  $("#source-filter").addEventListener("input", filterRows);
  $("#rescan").addEventListener("click", scan);
  form.addEventListener("submit", finalize);
  scan();
})();
