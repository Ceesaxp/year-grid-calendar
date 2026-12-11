// Live preview of the calendar sheet: mirrors calendar_core.generate_calendar_cells.
(function () {
  "use strict";

  const MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
  const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const MON = { jan: 0, feb: 1, mar: 2, apr: 3, may: 4, jun: 5, jul: 6, aug: 7, sep: 8, oct: 9, nov: 10, dec: 11 };
  const PAPER = { A1: "A1, 841 × 594 mm.", A2: "A2, 594 × 420 mm.", A3: "A3, 420 × 297 mm." };

  const $ = (id) => document.getElementById(id);
  const form = $("controls"), grid = $("grid"), sheet = $("sheet");

  function isoWeek(d) {
    const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
    const day = t.getUTCDay() || 7;
    t.setUTCDate(t.getUTCDate() + 4 - day);
    const y0 = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
    return Math.ceil(((t - y0) / 864e5 + 1) / 7);
  }

  function parseEvents(text) {
    const events = new Map();
    const add = (m, d, label) => {
      const k = m * 100 + d;
      if (!events.has(k)) events.set(k, []);
      events.get(k).push(label);
    };
    for (const raw of text.split("\n")) {
      const line = raw.trim();
      if (!line || line.startsWith("#")) continue;
      const m = line.match(/^(\d{2})([a-z]{3})(?:-(\d{2})([a-z]{3}))?\s+(.+)$/i);
      if (!m || !(m[2].toLowerCase() in MON)) continue;
      const start = new Date(2000, MON[m[2].toLowerCase()], +m[1]);
      const end = m[3] && m[4].toLowerCase() in MON ? new Date(2000, MON[m[4].toLowerCase()], +m[3]) : start;
      for (let d = new Date(start); d <= end; d.setDate(d.getDate() + 1)) add(d.getMonth(), d.getDate(), m[5]);
    }
    return events;
  }

  function cells(year, events) {
    const out = [];
    const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
    for (let mo = 0; mo < 12; mo++) {
      out.push({ type: "month", label: MONTHS[mo] });
      const days = new Date(year, mo + 1, 0).getDate();
      for (let d = 1; d <= days; d++) {
        out.push({ type: "day", date: new Date(year, mo, d), ev: events.get(mo * 100 + d) });
        if (mo === 1 && d === 28 && !leap) out.push({ type: "empty" });
      }
    }
    out.push({ type: "year", label: String(year + 1), next: true });
    out.push({ type: "month", label: "JAN", next: true });
    for (let d = 1; d <= 23; d++) out.push({ type: "day", date: new Date(year + 1, 0, d), next: true, ev: events.get(d) });
    return out;
  }

  function render(animate) {
    const year = Math.min(2200, Math.max(1900, +$("year").value || 2027));
    const weeks = $("weeks").checked;
    const list = cells(year, parseEvents($("events").value));
    // month group of every cell: the boundary is drawn wherever neighbours differ
    let group = -1;
    const groups = list.map((c) => (c.type === "month" || c.type === "year" ? ++group : group));
    const frag = document.createDocumentFragment();
    list.forEach((c, i) => {
      const el = document.createElement("div");
      el.className = "cell " + c.type + (c.next ? " next" : "");
      if (i % 31 > 0 && groups[i - 1] !== groups[i]) el.classList.add("month-start");
      if (c.type === "month") {
        el.innerHTML = "<span></span>";
        el.firstChild.textContent = c.label;
      } else if (c.type === "year") {
        el.innerHTML = "<span></span><b></b>";
        el.firstChild.textContent = c.label.slice(0, 2);
        el.lastChild.textContent = c.label.slice(2);
      } else if (c.type === "day") {
        const dow = c.date.getDay();
        if (dow === 0 || dow === 6) el.classList.add("weekend");
        const d = document.createElement("div"); d.className = "d";
        const n = document.createElement("span"); n.className = "n"; n.textContent = String(c.date.getDate()).padStart(2, "0");
        const w = document.createElement("span"); w.className = "w"; w.textContent = WEEKDAYS[dow];
        d.append(n, w);
        el.append(d);
        if (c.ev) {
          el.classList.add("has-event");
          const ev = document.createElement("div"); ev.className = "ev"; ev.textContent = c.ev.join("; ");
          el.append(ev);
        }
        if (weeks && dow === 1) {
          const wk = document.createElement("div"); wk.className = "wk"; wk.textContent = "W" + isoWeek(c.date);
          el.append(wk);
        }
      }
      frag.append(el);
    });
    grid.replaceChildren(frag);

    const title = $("title").value.trim() || String(year);
    $("sheet-title").textContent = title;
    document.querySelectorAll("[data-title-sample]").forEach((n) => (n.textContent = title));
    document.querySelectorAll("[data-year]").forEach((n) => (n.textContent = year));
    $("title").placeholder = String(year);

    if (animate && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      const kids = grid.children;
      grid.classList.add("reflowing");
      requestAnimationFrame(() => {
        grid.classList.remove("reflowing");
        for (let i = 0; i < kids.length; i++) kids[i].style.transitionDelay = (i * 1.2) + "ms";
        setTimeout(() => { for (const k of kids) k.style.transitionDelay = ""; }, 900);
      });
    }
  }

  function sync() {
    const data = new FormData(form);
    sheet.dataset.style = data.get("style");
    sheet.dataset.notes = data.get("notes");
    const paper = data.get("paper");
    $("paper-caption").textContent = PAPER[paper];
    $("download").textContent = "Download " + paper + " PDF";
  }

  $("year-prev").addEventListener("click", () => { $("year").value = +$("year").value - 1; render(true); });
  $("year-next").addEventListener("click", () => { $("year").value = +$("year").value + 1; render(true); });
  $("year").addEventListener("change", () => render(true));
  $("title").addEventListener("input", () => render(false));
  $("events").addEventListener("input", () => render(false));
  $("weeks").addEventListener("change", () => render(false));
  form.addEventListener("change", sync);
  form.addEventListener("submit", (e) => e.preventDefault());
  $("zoom").addEventListener("click", (e) => {
    const on = sheet.classList.toggle("zoomed");
    e.currentTarget.setAttribute("aria-pressed", String(on));
    e.currentTarget.textContent = on ? "Fit to width" : "Zoom in";
  });

  sync();
  render(false);
})();
