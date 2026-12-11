// Live preview of the calendar sheet. The pure functions below mirror
// src/calendar_core.py (parse_events_text, generate_calendar_cells,
// first_day_indices, event_labels, event_lines, wrap_event), so the preview
// shows the days, labels and "+N more" lines the PDF will have.
// Served as a file to satisfy the Content-Security-Policy.
(function () {
  "use strict";

  // --- constants shared with calendar_core -----------------------------------
  const MONTH_ABBR = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
  const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const MAX_EVENT_LENGTH = 200;
  const MAX_EVENTS_PER_DAY = 10;
  const MAX_EVENT_LINES = 1000;
  const EVENT_MAX_LINES = 3;
  // A day's event text width, in ems of the event size: the cell less its
  // padding on both sides, in points, over EVENT_SIZE.
  const CELL_WIDTH_MM = 26;
  const PADDING_MM = 2;
  const EVENT_SIZE_PT = 8;
  const LINE_WIDTH_EM = ((CELL_WIDTH_MM - 2 * PADDING_MM) * 72 / 25.4) / EVENT_SIZE_PT;
  // web/app.py MAX_FILE_SIZE
  const MAX_FILE_BYTES = 1024 * 1024;
  const ELLIPSIS = "…";
  const HYPHEN = "-";
  const MONTH_NUMBERS = Object.fromEntries(MONTH_ABBR.map((m, i) => [m.toLowerCase(), i + 1]));

  // Python's str.isspace() set, used by str.strip(), str.split() and re's \s
  // (JavaScript's trim() and \s also take U+FEFF and leave out U+001C-1F, U+0085).
  // Every one is a single UTF-16 code unit. No regex here is anchored at the
  // end after a "+" (that retries at each position of a long run: quadratic).
  const WS = "\\t\\n\\v\\f\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000";
  const IS_WS = new RegExp(`[${WS}]`, "u");
  const SPLIT = new RegExp(`[${WS}]+`, "u");
  // One date or a range of two, whitespace, then the event text. A date token
  // is DDmmm, mmmDD, or a bare DD (only as the start of DD-DDmmm). Python's
  // \d is any Unicode decimal digit, hence \p{Nd}. Linear: anchored at the
  // start, and "(.+)$" with the s flag always matches the rest at once.
  const DATE_TOKEN = "(?:\\p{Nd}{2}[a-zA-Z]{3}|[a-zA-Z]{3}\\p{Nd}{2}|\\p{Nd}{2})";
  const EVENT_LINE = new RegExp(
    `^(${DATE_TOKEN}(?:-${DATE_TOKEN})?)[${WS}]+(.+)$`, "su");
  const DAY_FIRST = /^(\p{Nd}{2})([a-zA-Z]{3})$/u;
  const MONTH_FIRST = /^([a-zA-Z]{3})(\p{Nd}{2})$/u;

  const chars = (s) => Array.from(s); // code points, as Python slices strings
  const isSpaceAt = (s, i) => IS_WS.test(s[i]);
  function pyRstrip(s) {
    let end = s.length;
    while (end > 0 && isSpaceAt(s, end - 1)) end--;
    return s.slice(0, end);
  }
  function pyStrip(s) {
    let start = 0;
    while (start < s.length && isSpaceAt(s, start)) start++;
    return pyRstrip(s.slice(start));
  }
  const pySplit = (s) => pyStrip(s).split(SPLIT).filter(Boolean);
  const key = (m, d) => m + "-" + d;

  // int() of two Unicode decimal digits: each digit's value is its offset in
  // its run of consecutive digits, which always starts at a zero.
  function digitValue(ch) {
    let cp = ch.codePointAt(0), start = cp;
    while (/\p{Nd}/u.test(String.fromCodePoint(start - 1))) start--;
    return (cp - start) % 10;
  }
  const twoDigits = (s) => chars(s).reduce((n, ch) => n * 10 + digitValue(ch), 0);

  function isLeap(year) {
    return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  }
  function daysInMonth(year, month) { // month 1-12
    return new Date(Date.UTC(year, month, 0)).getUTCDate();
  }
  // Every (month, day) of a leap year in order, so 29 Feb has a place in ranges.
  const LEAP_YEAR_DAYS = [];
  for (let m = 1; m <= 12; m++) {
    for (let d = 1; d <= daysInMonth(2000, m); d++) LEAP_YEAR_DAYS.push([m, d]);
  }
  const LEAP_YEAR_INDEX = new Map(LEAP_YEAR_DAYS.map(([m, d], i) => [key(m, d), i]));

  // [month name, day digits] of a DDmmm or mmmDD date, else null.
  function monthDay(token) {
    let m = DAY_FIRST.exec(token);
    if (m) return [m[2], m[1]];
    m = MONTH_FIRST.exec(token);
    return m ? [m[1], m[2]] : null;
  }

  // [start, end] of an event line's dates as [month name, day digits], or
  // null if they don't follow the format: DDmmm or mmmDD, either form at
  // either end of a range, or DD-DDmmm, which takes the end's month.
  function lineDates(dates) {
    const dash = dates.indexOf("-");
    const first = dash < 0 ? dates : dates.slice(0, dash);
    const second = dash < 0 ? "" : dates.slice(dash + 1);
    let start = monthDay(first);
    if (!second) return start ? [start, start] : null;
    const end = monthDay(second);
    if (!start && end && DAY_FIRST.test(second)) start = [end[0], first];
    return start && end ? [start, end] : null;
  }

  // The days an event line covers, in order, or null if its dates are invalid.
  function lineDays(dates, year) {
    const [start, end] = dates.map(
      ([name, day]) => [MONTH_NUMBERS[name.toLowerCase()], twoDigits(day)]);
    const first = LEAP_YEAR_INDEX.get(key(...start));
    const last = LEAP_YEAR_INDEX.get(key(...end));
    if (first === undefined || last === undefined || first > last) return null;
    let days = LEAP_YEAR_DAYS.slice(first, last + 1);
    if (first < last && !isLeap(year)) days = days.filter(([m, d]) => !(m === 2 && d === 29));
    return days;
  }

  function dayEvents(text, count, rangeId) {
    if (count === 1) return [{ text, rangeId: null, pos: "single" }];
    const out = [{ text, rangeId, pos: "start" }];
    for (let i = 0; i < count - 2; i++) out.push({ text, rangeId, pos: "mid" });
    out.push({ text, rangeId, pos: "end" });
    return out;
  }

  // Events text -> { days: {"m-d": [{text, rangeId, pos}]}, dropped: {"m-d": n} }.
  function parseEvents(text, year) {
    const days = {}, dropped = {};
    let ranges = 0, parsed = 0;
    for (const raw of text.split("\n")) {
      const line = pyStrip(raw);
      if (!line || line.startsWith("#")) continue;
      if (parsed === MAX_EVENT_LINES) break;
      parsed++;
      const match = EVENT_LINE.exec(line);
      const dates = match ? lineDates(match[1]) : null;
      if (!dates) continue;
      const covered = lineDays(dates, year);
      if (!covered) continue;
      if (covered.length > 1) ranges++;
      const label = chars(match[2]).slice(0, MAX_EVENT_LENGTH).join("");
      const events = dayEvents(label, covered.length, ranges);
      let started = false; // a range whose start day is full starts later
      covered.forEach(([m, d], i) => {
        const k = key(m, d);
        const kept = days[k] || (days[k] = []);
        if (kept.length < MAX_EVENTS_PER_DAY) {
          let event = events[i];
          if (!started && (event.pos === "mid" || event.pos === "end")) {
            event = Object.assign({}, event, { pos: "start" });
          }
          kept.push(event);
          started = true;
        } else {
          dropped[k] = (dropped[k] || 0) + 1;
        }
      });
    }
    return { days, dropped };
  }

  // The sheet's 403 cells: {type, value, date: [y, m, d] | null, gray, events, hidden}.
  function calendarCells(year, parsed) {
    const cells = [];
    const marker = (value, gray) => cells.push(
      { type: "month", value, date: null, gray, events: null, hidden: 0 });
    const day = (y, m, d, gray) => cells.push({
      type: "day", value: d, date: [y, m, d], gray,
      events: parsed.days[key(m, d)] || [], hidden: parsed.dropped[key(m, d)] || 0,
    });
    for (let m = 1; m <= 12; m++) {
      marker(MONTH_ABBR[m - 1], false);
      for (let d = 1; d <= daysInMonth(year, m); d++) {
        day(year, m, d, false);
        if (m === 2 && d === 28 && !isLeap(year)) {
          cells.push({ type: "empty", value: null, date: null, gray: false, events: null, hidden: 0 });
        }
      }
    }
    cells.push({ type: "year", value: String(year + 1), date: null, gray: true, events: null, hidden: 0 });
    marker(MONTH_ABBR[0], true);
    for (let d = 1; d <= 23; d++) day(year + 1, 1, d, true);
    return cells;
  }

  // Index of the first day cell in each grid row of 31.
  function firstDayIndices(cells) {
    const firsts = new Map();
    cells.forEach((c, i) => {
      const row = Math.floor(i / 31);
      if (c.type === "day" && !firsts.has(row)) firsts.set(row, i);
    });
    return [...firsts.values()];
  }

  // [text, muted] labels: singles and range starts; later range days only
  // on the first day of a row, muted.
  function eventLabels(events, firstInRow) {
    const labels = [];
    for (const e of events) {
      if (e.pos === "single" || e.pos === "start") labels.push([e.text, false]);
      else if (firstInRow) labels.push([e.text, true]);
    }
    return labels;
  }

  // Longest prefix of text, plus an ellipsis, fitting maxWidth ("" if none).
  function fitText(text, maxWidth, measure) {
    const all = chars(text);
    const capped = all.slice(0, MAX_EVENT_LENGTH);
    if (capped.length === all.length && measure(text) <= maxWidth) return text;
    if (measure(ELLIPSIS) > maxWidth) return "";
    let lo = 0, hi = capped.length;
    while (lo < hi) {
      const mid = Math.floor((lo + hi + 1) / 2);
      if (measure(capped.slice(0, mid).join("") + ELLIPSIS) <= maxWidth) lo = mid;
      else hi = mid - 1;
    }
    return pyRstrip(capped.slice(0, lo).join("")) + ELLIPSIS;
  }

  // Length of the longest prefix of cs (code points), from 1 to hi, that
  // fits (1 if none).
  function longestPrefix(cs, hi, fits) {
    let lo = 1;
    while (lo < hi) {
      const mid = Math.floor((lo + hi + 1) / 2);
      if (fits(cs.slice(0, mid).join(""))) lo = mid;
      else hi = mid - 1;
    }
    return lo;
  }

  const BREAK_AFTER = "-/";
  const MIN_FRAGMENT = 2;
  const DIGITS_ONLY = /^\p{Nd}+$/u; // Python's str.isdecimal()

  // calendar_core._break_word: split a word wider than a line into
  // [head, the head as drawn]. After the last hyphen or slash that fits;
  // else the longest prefix fitting with a hyphen drawn (none after digits
  // only). Each side keeps MIN_FRAGMENT characters unless the line is too
  // narrow, when the head is the longest prefix fitting with a hyphen.
  function breakWord(word, maxWidth, measure) {
    const cs = chars(word);
    const fits = longestPrefix(cs, cs.length, (p) => measure(p) <= maxWidth);
    const last = Math.min(fits, cs.length - MIN_FRAGMENT);
    for (let end = last; end >= MIN_FRAGMENT; end--) {
      if (BREAK_AFTER.includes(cs[end - 1])) {
        const head = cs.slice(0, end).join("");
        return [head, head];
      }
    }
    const hyphened = longestPrefix(cs, fits, (p) => measure(p + HYPHEN) <= maxWidth);
    let end = Math.min(hyphened, cs.length - MIN_FRAGMENT);
    if (end < MIN_FRAGMENT) end = hyphened;
    const head = cs.slice(0, end).join("");
    return [head, DIGITS_ONLY.test(head) ? head : head + HYPHEN];
  }

  // Greedy wrap on spaces into at most maxLines lines of maxWidth; an
  // over-long word breaks (breakWord); text that does not fit ends in "…".
  function wrapEvent(text, maxWidth, measure, maxLines) {
    if (maxLines === undefined) maxLines = EVENT_MAX_LINES;
    const all = chars(text);
    const capped = all.slice(0, MAX_EVENT_LENGTH).join("");
    const words = pySplit(capped);
    const space = measure(" ");
    const lines = [];
    // broken: the head of the word the last line breaks, if it does
    let line = "", lineWidth = 0, broken = null, i = 0;
    while (i < words.length && lines.length < maxLines) {
      const word = words[i];
      const wordWidth = measure(word);
      if (!line && wordWidth > maxWidth) {
        const [head, drawn] = breakWord(word, maxWidth, measure);
        lines.push(drawn);
        words[i] = word.slice(head.length);
        broken = head;
      } else if (!line) {
        line = word; lineWidth = wordWidth; i++;
      } else if (lineWidth + space + wordWidth <= maxWidth) {
        line = line + " " + word; lineWidth += space + wordWidth; i++;
      } else {
        lines.push(line);
        line = ""; broken = null;
      }
    }
    if (line) { lines.push(line); broken = null; }

    const rest = words.slice(i).join(" ");
    if (lines.length && rest) {
      const joined = broken !== null
        ? broken + rest
        : lines[lines.length - 1] + " " + rest;
      lines[lines.length - 1] = fitText(joined, maxWidth, measure);
    } else if (lines.length && chars(capped).length < all.length) {
      let last = lines[lines.length - 1] + ELLIPSIS;
      if (measure(last) > maxWidth) last = fitText(last, maxWidth, measure);
      lines[lines.length - 1] = last;
    }
    return lines;
  }

  function fillLines(labels, maxWidth, measure, maxLines) {
    let lines = [], shown = 0;
    for (const [text, muted] of labels) {
      const left = maxLines - lines.length;
      if (left <= 0) break;
      const wrapped = wrapEvent(text, maxWidth, measure, left);
      lines = lines.concat(wrapped.map((l) => [l, muted]));
      if (wrapped.length) shown++;
    }
    return [lines, shown];
  }

  // A day's labels as [line, muted] within maxLines; if some labels get no
  // line, or events were dropped (hidden), the last line is a muted "+N more".
  function eventLines(labels, maxWidth, measure, maxLines, hidden) {
    if (maxLines === undefined) maxLines = EVENT_MAX_LINES;
    hidden = hidden || 0;
    let [lines, shown] = fillLines(labels, maxWidth, measure, maxLines);
    if (shown === labels.length && !hidden) return lines;
    [lines, shown] = fillLines(labels, maxWidth, measure, maxLines - 1);
    return lines.concat([["+" + (labels.length - shown + hidden) + " more", true]]);
  }

  // Each cell's event lines ([] for cells without events), as the PDF lays them out.
  function sheetLines(year, text, maxWidth, measure) {
    const cells = calendarCells(year, parseEvents(text, year));
    const starts = new Set(firstDayIndices(cells));
    return cells.map((c, i) => (c.type === "day" && c.events.length
      ? eventLines(eventLabels(c.events, starts.has(i)), maxWidth, measure, EVENT_MAX_LINES, c.hidden)
      : []));
  }

  // ISO week number of a UTC date.
  function isoWeek(y, m, d) {
    const t = new Date(Date.UTC(y, m - 1, d));
    const dow = t.getUTCDay() || 7;
    t.setUTCDate(t.getUTCDate() + 4 - dow);
    const y0 = Date.UTC(t.getUTCFullYear(), 0, 1);
    return Math.ceil(((t - y0) / 864e5 + 1) / 7);
  }

  // --- the sheet title --------------------------------------------------------

  // Characters Python's str.isprintable() refuses (other than the space),
  // which web/app.py sanitize_title drops, keeping only tab and newline.
  const UNPRINTABLE = /(?![ \t\n])[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Cn}\p{Zl}\p{Zp}\p{Zs}]/gu;

  // The title as the server's sanitize_title cleans it: unprintable characters
  // dropped, then runs of whitespace collapsed to one space and the ends trimmed.
  function sanitizeTitle(raw) {
    return pySplit(raw.replace(UNPRINTABLE, "")).join(" ");
  }

  // calendar_core.title_size: a title wider than the grid's inside is shrunk
  // to fit it; a narrower one keeps its size. Widths in any one unit.
  function titleScale(textWidth, inside) {
    return textWidth > inside ? inside / textWidth : 1;
  }

  // --- the events file --------------------------------------------------------

  // The server parses typed events and the file as one text, typed first.
  function mergeEventsText(typed, fileText) {
    return typed + "\n" + fileText;
  }

  // The events box after a file is accepted: the untouched sample events
  // (initial, compared with line endings normalised) are cleared so the file
  // replaces them; anything the user typed is kept, to go before the file.
  function textAfterUpload(current, initial) {
    const lf = (s) => s.replace(/\r\n/g, "\n");
    return lf(current) === lf(initial) ? "" : current;
  }

  // {error} if the server would refuse the file, else {text}: its contents
  // decoded as the server does. Without bytes, only the name and size are
  // checked ({text: null} when they pass), so a file can be refused unread.
  function checkEventsFile(name, size, bytes) {
    if (!name.toLowerCase().endsWith(".txt")) {
      return { error: "Events file must be a .txt file" }; // the server's wording
    }
    if (size > MAX_FILE_BYTES) {
      return { error: "That file is larger than 1 MB. Keep events files under 1 MB." };
    }
    if (bytes === undefined) return { text: null };
    try {
      // fatal: refuse invalid UTF-8 as the server does; ignoreBOM: keep a
      // BOM in the text, as the server's decode does.
      return { text: new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes) };
    } catch (e) {
      return { error: "That file is not UTF-8 text. Save it as UTF-8 and try again." };
    }
  }

  // The chosen file's text. Each read takes a token from begin(); a read that
  // finishes after a clear() or a newer begin() is stale and accept() drops it.
  function eventsFileSlot() {
    let generation = 0, text = "";
    return {
      get text() { return text; },
      begin() { return ++generation; },
      isCurrent(token) { return token === generation; },
      accept(token, value) {
        if (token !== generation) return false;
        text = value;
        return true;
      },
      clear() { generation++; text = ""; },
    };
  }

  // --- custom fonts -----------------------------------------------------------

  // The PDF's three font slots (calendar_core.with_font_overrides): regular
  // for day numbers, weekdays and events; bold for weekend numbers, month
  // markers and the next year's digits; title for the title.
  const FONT_SLOTS = ["regular", "bold", "title"];

  // The CSS family drawing each slot: the chosen font's family if the preview
  // has its web font, else the style's. overrides: {slot: {value, family}},
  // value the chosen font ("" for the style's) and family its data-family.
  // Unlike the PDF, there is no per-string fallback to another face of the
  // style: a title Prata lacks letters for (Classic, "Ćevapi") stays in Prata
  // here, the browser filling in the missing glyphs, while the PDF draws it
  // in the style's bold face.
  function effectiveFaces(styleFaces, overrides) {
    const faces = {};
    for (const slot of FONT_SLOTS) {
      const chosen = overrides[slot];
      faces[slot] = chosen && chosen.value && chosen.family ? chosen.family : styleFaces[slot];
    }
    return faces;
  }

  // Slots with a chosen font the preview cannot draw: the PDF still uses it.
  function unpreviewedSlots(overrides) {
    return FONT_SLOTS.filter((slot) => {
      const chosen = overrides[slot];
      return !!(chosen && chosen.value && !chosen.family);
    });
  }

  // A new style takes all its own faces: choosing one (a change of the
  // "style" field) sets every custom font select back to "Style default".
  // True if the selects were reset.
  function fontsAfterChange(fieldName, fontSelects) {
    if (fieldName !== "style") return false;
    for (const select of fontSelects) select.value = "";
    return true;
  }

  const api = {
    parseEvents, calendarCells, firstDayIndices, eventLabels,
    wrapEvent, eventLines, sheetLines, isoWeek, pyStrip, WEEKDAYS,
    mergeEventsText, textAfterUpload, checkEventsFile, eventsFileSlot, sanitizeTitle, titleScale,
    effectiveFaces, unpreviewedSlots, fontsAfterChange,
  };
  if (typeof globalThis === "object" && !globalThis.YGCPreview) {
    globalThis.YGCPreview = Object.freeze(api);
  }

  if (typeof document === "object" && document.getElementById("grid")) initPage();

  // --- the page: draw the sheet from the form ---------------------------------
  function initPage() {
    const $ = (id) => document.getElementById(id);
    const form = $("calendarForm"), grid = $("grid"), sheet = $("sheet");
    const yearInput = $("year"), titleInput = $("title"), eventsInput = $("events_text");
    const weeksInput = $("week_numbers"), fileInput = $("events_file");
    const PAPER = { A1: "A1, 841 × 594 mm.", A2: "A2, 594 × 420 mm.", A3: "A3, 420 × 297 mm." };
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
    const fileSlot = eventsFileSlot();

    const minYear = +yearInput.min, maxYear = +yearInput.max;
    const defaultYear = +yearInput.defaultValue;
    function currentYear() {
      const y = parseInt(yearInput.value, 10);
      return Math.min(maxYear, Math.max(minYear, Number.isNaN(y) ? defaultYear : y));
    }

    // Custom fonts: each select's chosen font drives one slot of the sheet
    // through --face-<slot>; site.css falls back to the style's --style-<slot>.
    const FONT_SELECTS = { regular: "font", bold: "bold_font", title: "title_font" };
    const unquote = (s) => s.trim().replace(/^["']|["']$/g, "");
    let faces = { regular: "", bold: "", title: "" }, facesKey = "";
    function fontOverrides() {
      const overrides = {};
      for (const slot of FONT_SLOTS) {
        const select = $(FONT_SELECTS[slot]);
        const option = select.options[select.selectedIndex];
        overrides[slot] = { value: select.value, family: (option && option.dataset.family) || "" };
      }
      return overrides;
    }
    // Applies the selects to the sheet; true if a slot's face changed.
    function applyFonts() {
      const overrides = fontOverrides();
      const styleFaces = {};
      for (const slot of FONT_SLOTS) {
        const chosen = overrides[slot];
        if (chosen.value && chosen.family) {
          sheet.style.setProperty("--face-" + slot, JSON.stringify(chosen.family));
        } else {
          sheet.style.removeProperty("--face-" + slot);
        }
        styleFaces[slot] = unquote(getComputedStyle(sheet).getPropertyValue("--style-" + slot));
      }
      const missing = unpreviewedSlots(overrides);
      for (const slot of FONT_SLOTS) $(FONT_SELECTS[slot] + "-note").hidden = !missing.includes(slot);
      faces = effectiveFaces(styleFaces, overrides);
      const key = JSON.stringify(faces);
      if (key === facesKey) return false;
      facesKey = key;
      // Widths change once a face's web font arrives.
      if (document.fonts) {
        for (const family of new Set(Object.values(faces))) {
          if (!family) continue;
          document.fonts.load("16px " + JSON.stringify(family)).then(() => {
            resetMeasure();
            render(false);
          }, () => {});
        }
      }
      return true;
    }

    // Text widths in ems of the sheet's regular face (the effective one:
    // custom or the style's), measured on a canvas.
    const ctx = document.createElement("canvas").getContext("2d");
    let widths = new Map();
    function measure(s) {
      let w = widths.get(s);
      if (w === undefined) {
        w = ctx.measureText(s).width / 100;
        widths.set(s, w);
      }
      return w;
    }
    function resetMeasure() {
      ctx.font = faces.regular
        ? "100px " + JSON.stringify(faces.regular) + ", sans-serif"
        : "100px " + getComputedStyle(sheet).fontFamily;
      widths = new Map();
    }

    const make = (tag, className, text) => {
      const el = document.createElement(tag);
      if (className) el.className = className;
      if (text !== undefined) el.textContent = text;
      return el;
    };

    function dayCell(c, el, firstInRow) {
      const [y, m, d] = c.date;
      const dow = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
      if (dow === 0 || dow === 6) el.classList.add("weekend");
      const line = make("div", "d");
      line.append(make("span", "n", String(d).padStart(2, "0")), make("span", "w", WEEKDAYS[dow]));
      el.append(line);
      if (c.events.length) {
        el.classList.add("has-event");
        const ev = make("div", "ev");
        const labels = eventLabels(c.events, firstInRow);
        for (const [text, muted] of eventLines(labels, LINE_WIDTH_EM, measure, EVENT_MAX_LINES, c.hidden)) {
          ev.append(make("div", muted ? "ln muted" : "ln", text));
        }
        el.append(ev);
      }
      if (weeksInput.checked && dow === 1) el.append(make("div", "wk", "W" + isoWeek(y, m, d)));
    }

    function render(animate) {
      const year = currentYear();
      const cells = calendarCells(year, parseEvents(mergeEventsText(eventsInput.value, fileSlot.text), year));
      const starts = new Set(firstDayIndices(cells));
      const frag = document.createDocumentFragment();
      cells.forEach((c, i) => {
        const el = make("div", "cell " + c.type + (c.gray ? " next" : ""));
        if (c.type === "month") {
          el.classList.add("month-start");
          el.append(make("span", "", c.value));
        } else if (c.type === "year") {
          el.classList.add("month-start");
          el.append(make("span", "", c.value.slice(0, 2)), make("b", "", c.value.slice(2)));
        } else if (c.type === "day") {
          dayCell(c, el, starts.has(i));
        }
        frag.append(el);
      });
      grid.replaceChildren(frag);

      document.querySelectorAll("[data-year]").forEach((n) => { n.textContent = String(year); });
      titleInput.placeholder = String(year);
      renderTitle();

      if (animate && !reducedMotion.matches) reflow();
    }

    // The title, cleaned as the server does, on the sheet and the style tiles;
    // on the sheet it shrinks to fit inside the grid, as the PDF's title_size.
    const sheetTitle = $("sheet-title");
    const titleCtx = document.createElement("canvas").getContext("2d");
    let titleFit = 1;
    function renderTitle() {
      const title = sanitizeTitle(titleInput.value) || String(currentYear());
      sheetTitle.textContent = title;
      document.querySelectorAll("[data-title-sample]").forEach((n) => { n.textContent = title; });
      const face = getComputedStyle(sheetTitle);
      titleCtx.font = face.fontWeight + " 100px " + face.fontFamily;
      const nominalPx = parseFloat(face.fontSize) / titleFit; // the size before shrinking
      const widthPx = titleCtx.measureText(title).width / 100 * nominalPx;
      const inside = grid.clientWidth; // between the grid's outer lines
      if (!(widthPx > 0 && inside > 0)) return;
      titleFit = titleScale(widthPx, inside);
      sheetTitle.style.setProperty("--title-fit", String(titleFit));
    }

    // The year-change motion: cells fade in along the ribbon.
    function reflow() {
      const kids = grid.children;
      grid.classList.add("reflowing");
      requestAnimationFrame(() => {
        grid.classList.remove("reflowing");
        for (let i = 0; i < kids.length; i++) kids[i].style.transitionDelay = (i * 1.2) + "ms";
        setTimeout(() => { for (const k of kids) k.style.transitionDelay = ""; }, 900);
      });
    }

    let pending = 0, titlePending = 0;
    function renderSoon() { // at most once a frame while typing
      if (!pending) pending = requestAnimationFrame(() => { pending = 0; render(false); });
    }
    function renderTitleSoon() { // a title keystroke leaves the 403 cells alone
      if (!titlePending) titlePending = requestAnimationFrame(() => { titlePending = 0; renderTitle(); });
    }

    function sync() {
      const data = new FormData(form);
      const style = data.get("style") || "clear";
      document.querySelectorAll(".style-option").forEach((tile) => {
        tile.classList.toggle("is-checked", tile.dataset.key === style);
      });
      sheet.dataset.style = style;
      if (applyFonts()) { // the style or a custom font changed a face
        resetMeasure();
        render(false);
      }
      sheet.dataset.notes = data.get("notes") || "lines";
      $("paper-caption").textContent = PAPER[data.get("paper")] || "";
    }

    // --- the events file: read in the browser, merged after the typed text;
    // it replaces the sample events if they are untouched (Remove keeps them gone) ---
    const fileStatus = $("file-status"), fileError = $("file-error");
    let pendingReader = null;
    function clearFile(message) {
      if (pendingReader) pendingReader.abort();
      pendingReader = null;
      fileSlot.clear();
      fileInput.value = "";
      fileStatus.hidden = true;
      $("file-name").textContent = "";
      fileError.textContent = message || "";
      render(false);
    }
    function readFile(file) {
      const unread = checkEventsFile(file.name, file.size);
      if (unread.error) {
        clearFile(unread.error);
        return;
      }
      if (pendingReader) pendingReader.abort();
      const token = fileSlot.begin();
      const reader = pendingReader = new FileReader();
      const current = () => fileSlot.isCurrent(token);
      reader.onload = () => {
        if (!current()) return;
        pendingReader = null;
        const checked = checkEventsFile(file.name, file.size, reader.result);
        if (checked.error) {
          clearFile(checked.error);
          return;
        }
        fileSlot.accept(token, checked.text);
        eventsInput.value = textAfterUpload(eventsInput.value, eventsInput.defaultValue);
        $("file-name").textContent = file.name;
        fileStatus.hidden = false;
        fileError.textContent = "";
        render(false);
      };
      reader.onerror = () => { if (current()) clearFile("That file could not be read."); };
      reader.readAsArrayBuffer(file);
    }

    function stepYear(delta) {
      yearInput.value = String(Math.min(maxYear, Math.max(minYear, currentYear() + delta)));
      yearInput.dispatchEvent(new Event("change", { bubbles: true }));
    }

    $("year-prev").addEventListener("click", () => stepYear(-1));
    $("year-next").addEventListener("click", () => stepYear(1));
    yearInput.addEventListener("change", () => render(true));
    titleInput.addEventListener("input", renderTitleSoon);
    eventsInput.addEventListener("input", renderSoon);
    weeksInput.addEventListener("change", () => render(false));
    form.addEventListener("change", (e) => {
      fontsAfterChange(e.target.name, FONT_SLOTS.map((slot) => $(FONT_SELECTS[slot])));
      sync(); // applies the selects: hides the notes and re-renders on a face change
    });
    $("events-upload").addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => {
      if (fileInput.files.length) readFile(fileInput.files[0]);
      else clearFile();
    });
    $("file-remove").addEventListener("click", () => {
      clearFile();
      $("events-upload").focus();
    });
    $("zoom").addEventListener("click", (e) => {
      const on = sheet.classList.toggle("zoomed");
      e.currentTarget.setAttribute("aria-pressed", String(on)); // the label stays "Zoom in"
    });
    // Widths change once the web fonts arrive.
    if (document.fonts) {
      document.fonts.addEventListener("loadingdone", () => { resetMeasure(); render(false); });
      document.fonts.ready.then(() => { resetMeasure(); render(false); });
    }

    // The PDF's credit line (data-credit, from the server), under the grid.
    if (sheet.dataset.credit) sheet.append(make("div", "sheet-credit", sheet.dataset.credit));
    sheet.dataset.style = new FormData(form).get("style") || "clear";
    resetMeasure();
    sync();
    if (fileInput.files.length) readFile(fileInput.files[0]); // kept by a reload
    render(false);
  }
})();
