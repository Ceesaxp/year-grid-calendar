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
  const ELLIPSIS = "…";
  const HYPHEN = "-";
  const MONTH_NUMBERS = Object.fromEntries(MONTH_ABBR.map((m, i) => [m.toLowerCase(), i + 1]));

  // Python's str.isspace() set, used by str.strip(), str.split() and re's \s
  // (JavaScript's trim() and \s also take U+FEFF and leave out U+001C-1F, U+0085).
  const WS = "\\t\\n\\v\\f\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000";
  const STRIP = new RegExp(`^[${WS}]+|[${WS}]+$`, "gu");
  const RSTRIP = new RegExp(`[${WS}]+$`, "u");
  const SPLIT = new RegExp(`[${WS}]+`, "u");
  // DDmmm, DDmmm-DDmmm or DD-DDmmm, whitespace, then the event text. Python's
  // \d is any Unicode decimal digit, hence \p{Nd}.
  const EVENT_LINE = new RegExp(
    `^(\\p{Nd}{2})([a-zA-Z]{3})?(?:-(\\p{Nd}{2})([a-zA-Z]{3}))?[${WS}]+(.+)$`, "su");

  const chars = (s) => Array.from(s); // code points, as Python slices strings
  const pyStrip = (s) => s.replace(STRIP, "");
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

  // The days an event line covers, in order, or null if its dates are invalid.
  function lineDays(match, year) {
    const [, day1, month1, day2, month2] = match;
    const start = [MONTH_NUMBERS[(month1 || month2).toLowerCase()], twoDigits(day1)];
    const end = day2 === undefined ? start : [MONTH_NUMBERS[month2.toLowerCase()], twoDigits(day2)];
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
      if (!match || !(match[2] || match[4])) continue;
      const covered = lineDays(match, year);
      if (!covered) continue;
      if (covered.length > 1) ranges++;
      const label = chars(match[5]).slice(0, MAX_EVENT_LENGTH).join("");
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
    return capped.slice(0, lo).join("").replace(RSTRIP, "") + ELLIPSIS;
  }

  function longestFittingPrefix(word, maxWidth, measure) {
    const cs = chars(word);
    let lo = 1, hi = cs.length;
    while (lo < hi) {
      const mid = Math.floor((lo + hi + 1) / 2);
      if (measure(cs.slice(0, mid).join("") + HYPHEN) <= maxWidth) lo = mid;
      else hi = mid - 1;
    }
    return cs.slice(0, lo).join("");
  }

  // Greedy wrap on spaces into at most maxLines lines of maxWidth; an
  // over-long word breaks with a hyphen; text that does not fit ends in "…".
  function wrapEvent(text, maxWidth, measure, maxLines) {
    if (maxLines === undefined) maxLines = EVENT_MAX_LINES;
    const all = chars(text);
    const capped = all.slice(0, MAX_EVENT_LENGTH).join("");
    const words = pySplit(capped);
    const space = measure(" ");
    const lines = [];
    let line = "", lineWidth = 0, hyphenated = false, i = 0;
    while (i < words.length && lines.length < maxLines) {
      const word = words[i];
      const wordWidth = measure(word);
      if (!line && wordWidth > maxWidth) {
        const head = longestFittingPrefix(word, maxWidth, measure);
        lines.push(head + HYPHEN);
        words[i] = word.slice(head.length);
        hyphenated = true;
      } else if (!line) {
        line = word; lineWidth = wordWidth; i++;
      } else if (lineWidth + space + wordWidth <= maxWidth) {
        line = line + " " + word; lineWidth += space + wordWidth; i++;
      } else {
        lines.push(line);
        line = ""; hyphenated = false;
      }
    }
    if (line) { lines.push(line); hyphenated = false; }

    const rest = words.slice(i).join(" ");
    if (lines.length && rest) {
      const lastLine = lines[lines.length - 1];
      const joined = hyphenated
        ? (lastLine.endsWith(HYPHEN) ? lastLine.slice(0, -1) : lastLine) + rest
        : lastLine + " " + rest;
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

  const api = {
    parseEvents, calendarCells, firstDayIndices, eventLabels,
    wrapEvent, eventLines, sheetLines, isoWeek, WEEKDAYS,
  };
  if (typeof globalThis === "object" && !globalThis.YGCPreview) {
    globalThis.YGCPreview = Object.freeze(api);
  }
})();
