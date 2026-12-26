(() => {
  "use strict";
  // 내용은 모두 index.html에 있다. 이 파일은 움직임과 조작만 맡는다.
  const root = document.documentElement;
  root.classList.add("js");
  const one = (s, r = document) => r.querySelector(s);
  const all = (s, r = document) => [...r.querySelectorAll(s)];
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  const wait = (ms) => new Promise((r) => setTimeout(r, calm.matches ? 0 : ms));
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
  const onceSeen = (el, run, threshold = .35) => {
    const io = new IntersectionObserver((es) => {
      if (es.some((e) => e.isIntersecting)) { io.disconnect(); run(); }
    }, { threshold });
    io.observe(el);
  };
  const tween = (ms, step) => new Promise((done) => {
    if (calm.matches) { step(1); done(); return; }
    const t0 = performance.now();
    const tick = (t) => {
      const p = clamp((t - t0) / ms);
      step(1 - (1 - p) ** 3);
      if (p < 1) requestAnimationFrame(tick); else done();
    };
    requestAnimationFrame(tick);
  });
  const toggleLabel = (b, on) => { b.setAttribute("aria-pressed", String(on)); b.textContent = on ? b.dataset.on : b.dataset.off; };

  // 0. 등장: 제목 글자, 구역
  (() => {
    const h1 = one("#hero-title"), text = h1.firstChild;
    if (!calm.matches) {
      h1.setAttribute("aria-label", text.data);
      let i = 0;
      const words = text.data.split(" ").map((w) => {
        const word = document.createElement("span");
        word.style.whiteSpace = "nowrap"; word.setAttribute("aria-hidden", "true");
        word.append(...[...w].map((c) => { const s = document.createElement("span"); s.className = "char"; s.textContent = c; s.style.setProperty("--i", i++); return s; }));
        return word;
      });
      words.at(-1).append(one(".dot", h1));
      text.replaceWith(...words.flatMap((w, k) => k ? [" ", w] : [w]));
    }
    all(".lead, .strengths .panel, .sheet, .split > *, .screens-head").filter((el) => !el.closest(".finale")).forEach((el) => {
      el.classList.add("reveal");
      onceSeen(el, () => el.classList.add("in"), .12);
    });
  })();

  // 1. 첫 화면: 근거 잇기
  (() => {
    const box = one("#review"), svg = one(".link", box), path = one("path", svg), knob = one("circle", svg), quote = one("#quote");
    const marks = all("mark", box);
    const pair = (n) => [one(`.answer mark[data-n="${n}"]`, box), one(`.draft mark[data-n="${n}"]`, box)];
    let current = null, pinned = null, touched = false, run = 0;

    const draw = (n) => {
      const [a, d] = pair(n), o = box.getBoundingClientRect();
      // 글자 위를 지나지 않도록 답안의 오른쪽 여백에서 초안의 왼쪽 여백으로 잇는다.
      const ra = [...a.getClientRects()].sort((x, y) => y.right - x.right)[0], rd = [...d.getClientRects()].sort((x, y) => x.left - y.left)[0];
      const edgeA = a.closest("p").getBoundingClientRect().right, edgeD = d.closest("p").getBoundingClientRect().left;
      const x1 = edgeA - o.left + 4, y1 = ra.top + ra.height / 2 - o.top, x2 = edgeD - o.left - 12, y2 = rd.top + rd.height / 2 - o.top;
      const m = (x2 - x1) * .6;
      path.setAttribute("d", `M${x1} ${y1} C${x1 + m} ${y1} ${x2 - m} ${y2} ${x2} ${y2}`);
      const len = path.getTotalLength(), id = ++run;
      path.style.strokeDasharray = len;
      svg.classList.add("show");
      tween(420, (p) => {
        if (id !== run) return;
        path.style.strokeDashoffset = len * (1 - p);
        const at = path.getPointAtLength(len * p);
        knob.setAttribute("cx", at.x); knob.setAttribute("cy", at.y);
      });
    };
    const show = (n) => {
      if (n === current) return;
      current = n;
      marks.forEach((m) => { m.classList.toggle("on", m.dataset.n === n); m.setAttribute("aria-pressed", String(m.dataset.n === n)); });
      quote.hidden = !n;
      if (!n) { svg.classList.remove("show"); return; }
      quote.textContent = `${n}. ${pair(n)[0].textContent}`;
      draw(n);
    };
    marks.forEach((m) => {
      const n = m.dataset.n;
      m.setAttribute("aria-pressed", "false");
      m.setAttribute("aria-label", `근거 ${n}: ${m.textContent}`);
      const take = () => { touched = true; box.classList.add("drawn"); };
      m.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") { take(); show(n); } });
      m.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") show(pinned); });
      m.addEventListener("focus", () => { if (m.matches(":focus-visible")) { take(); show(n); } });
      const pin = () => { take(); pinned = pinned === n ? null : n; show(pinned); };
      m.addEventListener("click", pin);
      m.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pin(); } });
    });
    addEventListener("resize", () => { if (current) { const n = current; current = null; show(n); } });
    onceSeen(box, async () => {
      if (calm.matches) { box.classList.add("drawn"); return; }
      await wait(700);
      for (const n of ["1", "2", "3", "4"]) {
        if (touched) break;
        show(n);
        pair(n).forEach((m) => m.classList.add("seen"));
        await wait(1100);
      }
      box.classList.add("drawn");
      if (!touched) show(null);
    }, .25);

    // 근거 없는 문장 지우기
    const orphan = one("#orphan"), flag = one("#orphan-flag"), button = one("#orphan-toggle"), out = one("#draft-bytes"), text = one("#draft-text");
    const size = () => new TextEncoder().encode(all("mark, #orphan", text).length && [...text.childNodes].filter((x) => !(x.hidden)).map((x) => x.textContent).join("").trim()).length;
    let bytes = size();
    out.textContent = bytes;
    button.addEventListener("click", async () => {
      const remove = !orphan.hidden;
      button.textContent = remove ? button.dataset.on : button.dataset.off;
      flag.hidden = remove;
      if (remove) { orphan.classList.add("leaving"); await wait(250); }
      orphan.hidden = remove;
      if (!remove) requestAnimationFrame(() => orphan.classList.remove("leaving"));
      const from = bytes; bytes = size();
      const to = bytes;
      tween(500, (p) => { out.textContent = Math.round(from + (to - from) * p); });
    });
  })();

  // 2. 개인정보: 가린 사본 비교, 이름 합치기
  (() => {
    const sheet = one("#sheet"), range = one("input", sheet);
    const set = (v) => { sheet.style.setProperty("--x", `${v}%`); };
    let used = false;
    range.addEventListener("input", () => { used = true; set(range.value); });
    set(range.value);
    onceSeen(sheet, () => {
      if (calm.matches) return;
      tween(1500, (p) => { if (!used) { const v = 100 - 62 * p; range.value = v; set(v); } });
    }, .6);

    const merge = one("#merge"), button = one("button", merge), names = all("li b", merge);
    names.forEach((b) => { b.dataset.token = b.textContent; });
    const pool = "0123456789ABCDEF강김나연견습본";
    let on = false, run = 0;
    button.addEventListener("click", () => {
      on = !on; const id = ++run;
      toggleLabel(button, on);
      names.forEach(async (b, i) => {
        const to = on ? b.dataset.name : b.dataset.token;
        await wait(i * 140);
        await tween(620, (p) => {
          if (id !== run) return;
          const fixed = Math.floor(to.length * p);
          b.textContent = to.slice(0, fixed) + [...to.slice(fixed)].map((c) => c === " " ? c : pool[Math.floor(Math.random() * pool.length)]).join("");
        });
      });
    });
  })();

  // 3. 인터뷰: 고른 초점과 문체로 문장 바꾸기
  (() => {
    const form = one("#interview"), answers = all("[data-key]", form);
    answers.forEach((p) => { p.dataset.text = p.textContent; });
    form.addEventListener("submit", (e) => e.preventDefault());
    form.addEventListener("change", () => {
      const key = `${form.elements.focus.value}-${form.elements.style.value}`;
      answers.forEach((p) => {
        p.textContent = p.dataset.text;
        p.hidden = p.dataset.key !== key;
        if (p.hidden || calm.matches) return;
        p.replaceChildren(...p.dataset.text.split(" ").flatMap((w, i) => {
          const s = document.createElement("span");
          s.className = "word"; s.textContent = w; s.style.animationDelay = `${i * 35}ms`;
          return i ? [" ", s] : [s];
        }));
      });
    });
  })();

  // 4. 채점표를 끌어다 놓거나 눌러서 넣기
  (() => {
    const box = one("#grading"), file = one("#score-file"), slot = one("#slot"), tray = one(".tray", box), hint = slot.firstElementChild;
    const status = one("#grading-status"), remove = one("#score-remove");
    let start = null, moved = false;
    const over = () => {
      const a = file.getBoundingClientRect(), b = slot.getBoundingClientRect();
      return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
    };
    const glide = (change) => {
      const a = file.getBoundingClientRect();
      file.style.transform = "";
      change();
      const b = file.getBoundingClientRect();
      if (!calm.matches) file.animate([{ transform: `translate(${a.left - b.left}px, ${a.top - b.top}px)` }, { transform: "none" }], { duration: 320, easing: "cubic-bezier(.22,1,.36,1)" });
    };
    const put = (on) => {
      glide(() => {
        hint.hidden = on;
        (on ? slot : tray).append(file);
        slot.classList.toggle("filled", on);
        box.classList.toggle("ready", on);
      });
      remove.hidden = !on;
      status.textContent = on ? status.dataset.on : status.dataset.off;
    };
    file.addEventListener("pointerdown", (e) => {
      if (box.classList.contains("ready") || e.button) return;
      file.getAnimations().forEach((x) => x.cancel()); // 움직이는 중에 잡아도 손을 따라오게 한다
      start = [e.clientX, e.clientY]; moved = false;
      file.setPointerCapture(e.pointerId);
    });
    file.addEventListener("pointermove", (e) => {
      if (!start) return;
      const dx = e.clientX - start[0], dy = e.clientY - start[1];
      if (!moved && Math.hypot(dx, dy) < 5) return;
      moved = true;
      file.classList.add("drag");
      file.style.transform = `translate(${dx}px, ${dy}px)`;
      slot.classList.toggle("over", over());
    });
    const end = (e) => {
      if (!start) return;
      start = null;
      file.classList.remove("drag"); slot.classList.remove("over");
      if (!moved) return;
      if (e.type === "pointerup" && over()) put(true); else glide(() => {});
    };
    file.addEventListener("pointerup", end);
    file.addEventListener("pointercancel", end);
    file.addEventListener("keydown", () => { moved = false; });
    onceSeen(box, async () => {
      if (calm.matches) return;
      await wait(700);
      if (start || box.classList.contains("ready")) return;
      const a = file.getBoundingClientRect(), b = slot.getBoundingClientRect();
      const dx = (b.left + b.width / 2 - a.left - a.width / 2) * .35, dy = (b.top - a.top) * .35;
      file.animate([{ transform: "none" }, { transform: `translate(${dx}px, ${dy}px) rotate(3deg)`, offset: .45 }, { transform: "none" }], { duration: 1100, easing: "cubic-bezier(.4,0,.2,1)" });
    }, .8);
    file.addEventListener("click", () => {
      if (moved) { moved = false; return; }
      if (!box.classList.contains("ready")) { put(true); remove.focus({ preventScroll: true }); }
    });
    remove.addEventListener("click", () => { put(false); file.focus({ preventScroll: true }); });
  })();

  // 5. 규칙 승인: 다음 초안이 차례로 바뀐다
  (() => {
    const box = one("#rules"), button = one("button", box), items = all("li", box);
    const hide = (li, on) => { one(".before", li).setAttribute("aria-hidden", String(on)); one(".after", li).setAttribute("aria-hidden", String(!on)); };
    items.forEach((li) => hide(li, false));
    let on = false, run = 0;
    button.addEventListener("click", () => {
      on = !on; const id = ++run;
      toggleLabel(button, on);
      items.forEach(async (li, i) => {
        await wait(i * 260);
        if (id !== run) return;
        if (on) { li.classList.add("striking"); await wait(380); if (id !== run) return; }
        else li.classList.remove("striking");
        li.classList.toggle("changed", on);
        hide(li, on);
      });
    });
  })();

  // 6. 고르는 단추: 화면 보기, 설치할 앱
  all(".tabs").forEach((list) => {
    const tabs = all("[role='tab']", list);
    const pill = document.createElement("span");
    pill.className = "pill"; pill.setAttribute("aria-hidden", "true");
    list.prepend(pill); list.classList.add("moving");
    const place = () => {
      const t = tabs.find((x) => x.getAttribute("aria-selected") === "true");
      pill.style.width = `${t.offsetWidth}px`;
      pill.style.transform = `translateX(${t.offsetLeft}px)`;
    };
    const select = (tab) => {
      const before = tabs.findIndex((x) => x.getAttribute("aria-selected") === "true"), after = tabs.indexOf(tab);
      if (before === after) return;
      tabs.forEach((item) => {
        const on = item === tab, panel = document.getElementById(item.getAttribute("aria-controls"));
        item.setAttribute("aria-selected", String(on));
        item.tabIndex = on ? 0 : -1;
        panel.hidden = !on;
        panel.style.setProperty("--from", after > before ? "24px" : "-24px");
        panel.classList.toggle("enter", on);
      });
      place();
    };
    tabs.forEach((tab, i) => {
      tab.addEventListener("click", () => select(tab));
      tab.addEventListener("keydown", (e) => {
        const next = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: tabs.length - 1 }[e.key];
        if (next === undefined) return;
        e.preventDefault();
        const target = tabs[(next + tabs.length) % tabs.length];
        select(target); target.focus();
      });
    });
    new ResizeObserver(place).observe(list);
  });

  // 7. 스크롤: 메뉴의 점, 작업 순서의 점, 일어나는 화면, 커지는 온점
  (() => {
    const track = one("#track"), items = all("li", track), shots = one("#shots");
    const burst = one("#burst"), stage = one(".burst-stage", burst), fill = one(".burst-fill", burst), point = one(".dot", burst);
    const nav = one("nav"), links = all("a", nav), targets = links.map((a) => one(a.getAttribute("href")));
    const navDot = document.createElement("span");
    navDot.className = "nav-dot"; navDot.setAttribute("aria-hidden", "true"); nav.append(navDot);
    let queued = false;
    const update = () => {
      queued = false;
      const vh = innerHeight, live = !calm.matches;
      root.classList.toggle("live", live);

      let at = -1;
      targets.forEach((t, i) => { if (t.getBoundingClientRect().top < vh * .45) at = i; });
      links.forEach((a, i) => { if (i === at) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current"); });
      navDot.style.setProperty("--on", at < 0 ? 0 : 1);
      if (at >= 0) navDot.style.setProperty("--at", `${links[at].offsetLeft + links[at].offsetWidth / 2}px`);

      const r = track.getBoundingClientRect(), p = live ? clamp((vh * .62 - r.top) / r.height) : 1;
      track.style.setProperty("--p", p);
      let now = -1;
      items.forEach((li, i) => { const done = p > 0 && p >= i / (items.length - 1) - .001; li.classList.toggle("done", done); if (done) now = i; });
      items.forEach((li, i) => li.classList.toggle("now", i === now && p < 1));

      if (!live) { fill.style.clipPath = ""; return; }
      shots.style.setProperty("--flat", clamp((vh - shots.getBoundingClientRect().top) / (vh * .7)));

      const s = burst.getBoundingClientRect(), q = clamp(-s.top / ((s.height - vh) * .85));
      const o = stage.getBoundingClientRect(), d = point.getBoundingClientRect();
      const x = d.left + d.width / 2 - o.left, y = d.top + d.height / 2 - o.top;
      const full = Math.hypot(Math.max(x, o.width - x), Math.max(y, o.height - y));
      fill.style.clipPath = `circle(${d.width / 2 + q ** 2.4 * full}px at ${x}px ${y}px)`;
    };
    const ask = () => { if (!queued) { queued = true; requestAnimationFrame(update); } };
    addEventListener("scroll", ask, { passive: true });
    addEventListener("resize", ask);
    calm.addEventListener("change", ask);
    document.fonts.ready.then(ask);
    update();
  })();

  // 8. 설치 문장 복사
  (() => {
    const button = one("#copy-install"), prompt = one("#install-prompt"), status = one("#copy-status");
    let timer;
    button.addEventListener("click", async () => {
      clearTimeout(timer);
      try {
        await navigator.clipboard.writeText(prompt.textContent.trim());
        status.textContent = "";
        button.textContent = "복사됨";
        if (!calm.matches) {
          const r = button.getBoundingClientRect();
          for (let i = 0; i < 12; i++) {
            const dot = document.createElement("span"), turn = Math.PI * 2 * i / 12, far = 60 + (i % 3) * 22;
            dot.className = "spark";
            dot.style.left = `${r.left + r.width / 2 - 5}px`; dot.style.top = `${r.top + r.height / 2 - 5}px`;
            document.body.append(dot);
            dot.animate([{ transform: "none" }, { transform: `translate(${Math.cos(turn) * (far + r.width / 2)}px, ${Math.sin(turn) * far}px) scale(0)` }], { duration: 700, easing: "cubic-bezier(.16,1,.3,1)" }).finished.then(() => dot.remove());
          }
        }
        timer = setTimeout(() => { button.textContent = "문장 복사"; }, 2000);
      } catch (_) {
        getSelection().selectAllChildren(prompt);
        status.textContent = "복사에 실패했습니다. 문장을 직접 선택하세요.";
      }
    });
  })();
})();
