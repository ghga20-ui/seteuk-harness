(() => {
  "use strict";

  const one = (selector, root = document) => root.querySelector(selector);
  const all = (selector, root = document) => [...root.querySelectorAll(selector)];

  function setupFlowAccordion() {
    const accordion = one("[data-accordion]");
    if (!accordion) return;

    all(".flow-trigger", accordion).forEach((trigger) => {
      trigger.addEventListener("click", () => {
        const willOpen = trigger.getAttribute("aria-expanded") !== "true";

        all(".flow-trigger", accordion).forEach((other) => {
          const panel = document.getElementById(other.getAttribute("aria-controls"));
          other.setAttribute("aria-expanded", "false");
          if (panel) panel.hidden = true;
        });

        if (willOpen) {
          const panel = document.getElementById(trigger.getAttribute("aria-controls"));
          trigger.setAttribute("aria-expanded", "true");
          if (panel) panel.hidden = false;
        }
      });
    });
  }

  function setupInterviewChoices() {
    const output = one("#selected-focus");
    const choices = all(".choice[data-choice]");
    if (!output || !choices.length) return;

    choices.forEach((choice) => {
      choice.addEventListener("click", () => {
        choices.forEach((other) => {
          other.classList.remove("is-selected");
          other.setAttribute("aria-pressed", "false");
        });
        choice.classList.add("is-selected");
        choice.setAttribute("aria-pressed", "true");
        output.textContent = choice.dataset.choice;
      });
    });
  }

  function setupEvidence() {
    const buttons = all(".evidence-button[data-pair]");
    const marks = all("mark[data-pair-mark]");
    if (!buttons.length || !marks.length) return;

    function activate(pair) {
      buttons.forEach((button) => {
        const active = button.dataset.pair === pair;
        button.classList.toggle("is-active", active);
        button.setAttribute("aria-pressed", String(active));
      });

      marks.forEach((mark) => {
        mark.classList.toggle("is-active", pair === "all" || mark.dataset.pairMark === pair);
      });
    }

    buttons.forEach((button) => button.addEventListener("click", () => activate(button.dataset.pair)));
    activate("1");
  }

  function setupGrowthDemo() {
    const button = one("#approve-rule");
    const draft = one("#next-draft-text");
    const note = one("#next-draft-note");
    const panel = one(".next-draft");
    if (!button || !draft || !note || !panel) return;

    button.addEventListener("click", () => {
      const approved = button.getAttribute("aria-pressed") !== "true";
      button.setAttribute("aria-pressed", String(approved));
      button.textContent = approved ? "승인 취소" : "규칙 승인";
      draft.textContent = approved ? draft.dataset.after : draft.dataset.before;
      note.textContent = approved
        ? "승인한 규칙을 다음 활동의 초안에 적용한 모습입니다."
        : "규칙을 승인하면 문장이 어떻게 달라지는지 볼 수 있습니다.";
      panel.classList.toggle("is-learned", approved);
    });
  }

  function setupSubjectTabs() {
    const data = {
      "국어": "관점 선택, 근거 활용, 해석의 연결, 글의 구성과 수정 과정을 살펴봅니다.",
      "수학": "해결 방법 선택, 풀이 비교, 오류 확인, 조건과 결론을 설명하는 과정을 살펴봅니다.",
      "과학": "실험 절차, 관찰 결과의 해석, 변인 검토, 예상과 다른 결과를 고친 과정을 살펴봅니다.",
      "사회": "자료 선택, 주장과 근거의 연결, 반론 검토, 여러 관점을 종합한 과정을 살펴봅니다.",
      "정보": "요구 사항 파악, 설계와 구현, 시험 결과, 오류를 찾아 수정한 과정을 살펴봅니다.",
      "예체능": "교사가 기록한 수행, 표현 선택, 움직임이나 결과를 조절하고 개선한 과정을 살펴봅니다."
    };

    const tabs = all(".subject-tabs [role='tab']");
    const name = one("#subject-name");
    const description = one("#subject-description");
    const panel = one("#subject-panel");
    if (!tabs.length || !name || !description || !panel) return;

    function select(tab, focus = false) {
      tabs.forEach((item) => {
        const selected = item === tab;
        item.setAttribute("aria-selected", String(selected));
        item.tabIndex = selected ? 0 : -1;
      });
      name.textContent = `${tab.dataset.subject}에서 살펴보는 것`;
      description.textContent = data[tab.dataset.subject];
      panel.setAttribute("aria-labelledby", tab.id);
      if (focus) tab.focus();
    }

    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => select(tab));
      tab.addEventListener("keydown", (event) => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        let next = index;
        if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
        if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
        if (event.key === "Home") next = 0;
        if (event.key === "End") next = tabs.length - 1;
        select(tabs[next], true);
      });
    });

    select(tabs[0]);
  }

  function setupAgentTabs() {
    const tabs = all(".agent-tabs [role='tab']");
    const name = one("#agent-name");
    const panel = one("#install-panel");
    const support = one("#agent-support");
    const steps = all("[data-agent-step]");
    if (!tabs.length || !name || !panel) return;

    function select(tab, focus = false) {
      tabs.forEach((item) => {
        const selected = item === tab;
        item.setAttribute("aria-selected", String(selected));
        item.tabIndex = selected ? 0 : -1;
      });
      name.textContent = `${tab.dataset.agent}에서 시작하기`;
      if (support) support.textContent = tab === tabs[0] ? support.dataset.basic : support.dataset.trial;
      steps.forEach((step) => { step.hidden = step.dataset.agentStep !== tab.dataset.agent; });
      panel.setAttribute("aria-labelledby", tab.id);
      if (focus) tab.focus();
    }

    tabs.forEach((tab, index) => {
      tab.addEventListener("click", () => select(tab));
      tab.addEventListener("keydown", (event) => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        let next = index;
        if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
        if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
        if (event.key === "Home") next = 0;
        if (event.key === "End") next = tabs.length - 1;
        select(tabs[next], true);
      });
    });

    select(tabs[0]);
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }

    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    const copied = document.execCommand("copy");
    textarea.remove();
    if (!copied) throw new Error("copy failed");
  }

  function setupCopy() {
    const button = one("#copy-install");
    const prompt = one("#install-prompt");
    const status = one("#copy-status");
    if (!button || !prompt || !status) return;

    button.addEventListener("click", async () => {
      try {
        await copyText(prompt.textContent.trim());
        button.textContent = "복사했습니다";
        status.textContent = "설치 문장을 복사했습니다. 새 대화에 붙여 넣으세요.";
      } catch (_) {
        button.textContent = "직접 선택해 주세요";
        status.textContent = "자동 복사가 되지 않았습니다. 문장을 직접 선택해 복사해 주세요.";
      }
    });
  }

  function setupActiveNavigation() {
    if (!("IntersectionObserver" in window)) return;
    const links = all(".nav-links a[href^='#']");
    const map = new Map(links.map((link) => [link.getAttribute("href").slice(1), link]));
    const sections = [...map.keys()].map((id) => document.getElementById(id)).filter(Boolean);

    const observer = new IntersectionObserver((entries) => {
      const visible = entries
        .filter((entry) => entry.isIntersecting)
        .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
      if (!visible) return;
      links.forEach((link) => link.removeAttribute("aria-current"));
      const active = map.get(visible.target.id);
      if (active) active.setAttribute("aria-current", "location");
    }, { rootMargin: "-20% 0px -65%", threshold: [0, .2, .5] });

    sections.forEach((section) => observer.observe(section));
  }

  setupFlowAccordion();
  setupInterviewChoices();
  setupEvidence();
  setupGrowthDemo();
  setupSubjectTabs();
  setupAgentTabs();
  setupCopy();
  setupActiveNavigation();
})();
