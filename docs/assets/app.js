(() => {
  "use strict";

  // 앱 선택: 고른 앱의 설치 순서만 보인다.
  const tabs = [...document.querySelectorAll(".tabs [role='tab']")];
  const select = (tab) => tabs.forEach((item) => {
    const on = item === tab;
    item.setAttribute("aria-selected", String(on));
    item.tabIndex = on ? 0 : -1;
    document.getElementById(item.getAttribute("aria-controls")).hidden = !on;
  });
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => select(tab));
    tab.addEventListener("keydown", (event) => {
      const next = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: tabs.length - 1 }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      const target = tabs[(next + tabs.length) % tabs.length];
      select(target);
      target.focus();
    });
  });

  // 설치 문장 복사
  const button = document.getElementById("copy-install");
  const prompt = document.getElementById("install-prompt");
  const status = document.getElementById("copy-status");
  let timer;
  button.addEventListener("click", async () => {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(prompt.textContent.trim());
      status.textContent = "";
      button.textContent = "복사됨";
      timer = setTimeout(() => { button.textContent = "문장 복사"; }, 2000);
    } catch (_) {
      getSelection().selectAllChildren(prompt);
      status.textContent = "복사에 실패했습니다. 문장을 직접 선택하세요.";
    }
  });
})();
