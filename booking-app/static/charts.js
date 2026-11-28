// Analytics charts: reveal each chart as it scrolls into view, count up the key figures,
// and show a tooltip on hover or keyboard focus. Without JavaScript the charts are simply static.
(function () {
  const root = document.documentElement;
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  root.classList.add("viz-js");

  // 1. Reveal charts on scroll
  const charts = document.querySelectorAll(".viz");
  if (calm || !("IntersectionObserver" in window)) {
    charts.forEach((c) => c.classList.add("in"));
  } else {
    const seen = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (e.isIntersecting) { e.target.classList.add("in"); seen.unobserve(e.target); }
      });
    }, { threshold: 0.2, rootMargin: "0px 0px -8% 0px" });
    charts.forEach((c) => seen.observe(c));
  }

  // 2. Count up the key figures
  document.querySelectorAll("[data-count]").forEach((el) => {
    const target = parseFloat(el.dataset.count);
    const decimals = parseInt(el.dataset.decimals || "0", 10);
    const suffix = el.dataset.suffix || "";
    const show = (v) => { el.textContent = v.toLocaleString("en-GB", { minimumFractionDigits: decimals, maximumFractionDigits: decimals }) + suffix; };
    if (calm || !isFinite(target)) { show(target); return; }
    const start = performance.now(), length = 1100;
    const step = (now) => {
      const t = Math.min(1, (now - start) / length);
      show(target * (1 - Math.pow(1 - t, 3)));
      if (t < 1) requestAnimationFrame(step);
    };
    show(0);
    requestAnimationFrame(step);
  });

  // 3. Tooltips. Text only (textContent), so names typed into the system can never become markup.
  const tip = document.querySelector(".viz-tip");
  if (!tip) return;
  const title = document.createElement("b");
  const body = document.createElement("span");
  tip.append(title, body);
  const place = (x, y) => {
    const r = tip.getBoundingClientRect();
    const left = Math.min(window.innerWidth - r.width - 12, Math.max(12, x - r.width / 2));
    const top = y - r.height - 14 < 8 ? y + 18 : y - r.height - 14;
    tip.style.transform = `translate(${left}px, ${top}px)`;
  };
  const open = (el, x, y) => {
    title.textContent = el.dataset.tt || "";
    body.textContent = el.dataset.tip || "";
    tip.hidden = false;
    el.classList.add("hover");
    place(x, y);
  };
  const close = (el) => { tip.hidden = true; if (el) el.classList.remove("hover"); };
  document.querySelectorAll("[data-tip]").forEach((el) => {
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "0");
    el.addEventListener("pointerenter", (e) => open(el, e.clientX, e.clientY));
    el.addEventListener("pointermove", (e) => place(e.clientX, e.clientY));
    el.addEventListener("pointerleave", () => close(el));
    el.addEventListener("focus", () => { const r = el.getBoundingClientRect(); open(el, r.left + r.width / 2, r.top); });
    el.addEventListener("blur", () => close(el));
  });
  window.addEventListener("scroll", () => { if (!tip.hidden) tip.hidden = true; }, { passive: true });
})();
