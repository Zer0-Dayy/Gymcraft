"use strict";

const main = document.querySelector("#main");
const dialog = document.querySelector("#dialog");
const dialogInner = document.querySelector("#dialog-inner");
const notice = document.querySelector("#notice");
const csrf = document.querySelector('meta[name="csrf-token"]').content;
const views = { today: "Today", plan: "Plan", exercises: "Exercises", progress: "Progress", workout: "Workout" };
const weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const trackingNames = { weighted: "Reps & weight", reps: "Reps", timed: "Timed hold", assisted: "Reps & assistance", band: "Reps & band" };
const formats = {
  date: new Intl.DateTimeFormat("en", { dateStyle: "full", timeZone: "UTC" }),
  short: new Intl.DateTimeFormat("en", { month: "short", day: "numeric", timeZone: "UTC" }),
  day: new Intl.DateTimeFormat("en", { weekday: "short", timeZone: "UTC" }),
  month: new Intl.DateTimeFormat("en", { month: "short", timeZone: "UTC" }),
  monthLong: new Intl.DateTimeFormat("en", { month: "long", year: "numeric", timeZone: "UTC" }),
};
let state;
let exercises = [];
let byId = new Map();
let previewPlan;
let planDraft;
let previewTimer;
let previewVersion = 0;
let previewPending = false;
let flowDay;
let exerciseFilter = { query: "", gear: "", area: "", level: "", page: 1 };
let strengthExercise = "";
let strengthMode = "load";
let historyLimit = 8;
let modalContext;
let timerEnd = 0;
let toastTimeout;
let isSaving = false;
let openSlots = new Set();
let activeRoute = "";

const esc = (value = "") => String(value ?? "").replace(/[&<>"']/g, (char) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="#icon-${name}"/></svg>`;
const asset = (filename) => `/static/media/${encodeURIComponent(filename)}`;
const uid = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),
  (byte) => byte.toString(16).padStart(2, "0")).join("");
const atDay = (day) => new Date(`${day}T12:00:00Z`);
function addDays(day, offset) {
  const value = atDay(day);
  value.setUTCDate(value.getUTCDate() + offset);
  return value.toISOString().slice(0, 10);
}
const mondayIndex = (day) => (atDay(day).getUTCDay() + 6) % 7;
const monday = (day) => addDays(day, -mondayIndex(day));
const fmt = (day, kind = "date") => formats[kind].format(atDay(day));
const dayNumber = (day) => atDay(day).getUTCDate();
const countLabel = (count, singular, plural = singular + "s") => `${count} ${count === 1 ? singular : plural}`;
const duration = (minutes) => minutes < 60 ? `${minutes} min` :
  `${Math.floor(minutes / 60)}h${minutes % 60 ? ` ${minutes % 60}m` : ""}`;
const safeURL = (url) => {
  try {
    const link = new URL(url);
    return link.protocol === "https:" ? esc(link.href) : "#";
  } catch { return "#"; }
};

function workoutMinutes(items) {
  return Math.ceil((300 + items.filter((item) => !item.skipped).reduce((total, item) =>
    total + 120 + item.sets * 45 + (item.sets - 1) * 90, 0)) / 60);
}
function trained(workout) {
  return Boolean(workout.finished_at && workout.sets.some((set) => !set.warmup));
}
function statusFor(plan) {
  const session = state.sessions.find((workout) => workout.plan_id === plan.id);
  if (session) return session.finished_at ? "Finished" : "In progress";
  return plan.status === "skipped" ? "Skipped" : plan.day < state.today ? "Missed" : "Planned";
}
function route() {
  const [view, id] = location.hash.slice(1).split("/");
  return [views[view] ? view : "today", id];
}
function heading(name, description, action = "") {
  return `<header class="page-heading"><div><h1>${name}</h1><p>${description}</p></div>${action}</header>`;
}
function button(label, action, options = {}) {
  const { icon: symbol, id, classes = "", disabled = false, attrs = "" } = options;
  return `<button class="button ${classes}" type="button" data-action="${action}"
    ${id ? `data-id="${esc(id)}"` : ""} ${disabled ? "disabled" : ""} ${attrs}>${symbol ? icon(symbol) : ""}${esc(label)}</button>`;
}
function sectionLink(name, link) {
  return `<a class="section-link" href="${link}">${esc(name)}${icon("arrow")}</a>`;
}
function toast(message) {
  notice.textContent = message;
  notice.hidden = false;
  clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => { notice.hidden = true; }, 4600);
}
async function api(path, method = "GET", data) {
  let response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: method === "GET" ? {} : { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: data === undefined ? undefined : JSON.stringify(data),
    });
  } catch {
    throw new Error("Connection lost. Try again when you’re back online.");
  }
  if (response.status === 401) {
    location.assign("/login");
    throw new Error("Sign in to continue.");
  }
  const content = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(content.error || "Gymcraft could not save the change. Try again.");
  return content;
}
async function sync() {
  state = await api("/state");
  flowDay ||= state.today;
  if (flowDay < addDays(state.today, -364) || flowDay > state.today) flowDay = state.today;
}
async function mutate(control, callback, report = toast) {
  if (isSaving) return;
  isSaving = true;
  if (control) control.disabled = true;
  try {
    await callback();
  } catch (error) {
    report(error.message);
  } finally {
    if (control) control.disabled = false;
    isSaving = false;
  }
}
function navigate(to) {
  if (location.hash === `#${to}`) render();
  else location.hash = to;
}
function render({ top = false } = {}) {
  if (!state) return;
  const [view, id] = route();
  const routeKey = `${view}/${id || ""}`;
  const changedRoute = routeKey !== activeRoute;
  activeRoute = routeKey;
  document.title = `${views[view]} · Gymcraft`;
  document.querySelector("#breadcrumb").lastElementChild.textContent = views[view];
  document.querySelector("#top-date").textContent = fmt(state.today);
  document.querySelectorAll("[data-nav]").forEach((link) => {
    if (link.dataset.nav === (view === "workout" ? "today" : view)) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  if (view === "today") main.innerHTML = todayView();
  if (view === "plan") main.innerHTML = planView();
  if (view === "exercises") main.innerHTML = libraryView();
  if (view === "progress") main.innerHTML = progressView();
  if (view === "workout") main.innerHTML = workoutView(state.sessions.find((session) => session.id === id));
  main.setAttribute("aria-busy", "false");
  if (view === "exercises") renderLibraryResults();
  if (view === "progress") drawStrength();
  if (view === "today" || view === "progress") {
    renderFlowSelection();
    const scroll = document.querySelector(".flow-scroller");
    const selected = scroll?.querySelector('[aria-pressed="true"]');
    if (selected) scroll.scrollLeft = Math.max(0, selected.offsetLeft - scroll.offsetLeft - scroll.clientWidth * .75);
  }
  if (changedRoute || top) {
    window.scrollTo(0, 0);
    if (changedRoute && !top) main.focus({ preventScroll: true });
  }
  tick();
}

function flowCounts() {
  const counts = new Map();
  for (const session of state.sessions.filter(trained)) {
    counts.set(session.day, (counts.get(session.day) || 0) + 1);
  }
  return counts;
}
function flowPanel() {
  const counts = flowCounts();
  const first = addDays(state.today, -364);
  const start = monday(first);
  const columns = Math.ceil((365 + mondayIndex(first)) / 7);
  let previousMonth = "";
  let total = 0;
  const labels = [];
  const cells = [];
  for (let col = 0; col < columns; col++) {
    const week = addDays(start, col * 7);
    const labelDay = col ? week : first;
    const month = labelDay.slice(0, 7);
    labels.push(`<span>${month !== previousMonth ? fmt(labelDay, "month") : ""}</span>`);
    previousMonth = month;
    for (let row = 0; row < 7; row++) {
      const day = addDays(week, row);
      if (day < first || day > state.today) {
        cells.push("<span aria-hidden='true'></span>");
        continue;
      }
      const count = counts.get(day) || 0;
      total += count;
      const label = `${fmt(day)}, ${countLabel(count, "workout")}`;
      cells.push(`<button class="flow-cell" type="button" data-action="flow-day" data-id="${day}"
        data-level="${Math.min(count, 2)}" aria-label="${esc(label)}" title="${esc(label)}"
        aria-pressed="${day === flowDay}" tabindex="${day === flowDay ? 0 : -1}"></button>`);
    }
  }
  return `<section class="panel flow-panel" aria-labelledby="flow-heading">
    <div class="panel-header flow-header"><div><h2 id="flow-heading">Flow State</h2>
      <p class="faint">Workouts over the last 365 days</p></div>
      <span class="flow-total">${countLabel(total, "workout")}</span></div>
    <div class="flow-scroller"><div class="flow-calendar">
      <div class="flow-months" aria-hidden="true">${labels.join("")}</div>
      <div class="flow-weekdays" aria-hidden="true"><span>Mon</span><span></span><span>Wed</span><span></span><span>Fri</span></div>
      <div class="flow-grid" role="group" aria-label="Workout activity calendar">${cells.join("")}</div>
    </div></div>
    <div class="flow-footer"><p id="flow-detail" role="status"></p>
      <div class="flow-legend" aria-label="Workout count scale: zero, one, two or more">
        <span>Less</span><i class="legend-box"></i><i class="legend-box level-one"></i><i class="legend-box level-two"></i><span>More</span>
      </div>
    </div><div id="flow-day-details" class="flow-day-details"></div>
  </section>`;
}
function renderFlowSelection() {
  const detail = document.querySelector("#flow-detail");
  if (!detail) return;
  const sessions = state.sessions.filter((session) => session.day === flowDay && session.finished_at);
  const count = sessions.filter(trained).length;
  detail.textContent = `${fmt(flowDay, "short")} · ${countLabel(count, "workout")}`;
  document.querySelector("#flow-day-details").innerHTML = sessions.map((item) => historyRow(item)).join("");
  document.querySelectorAll(".flow-cell").forEach((cell) => {
    const selected = cell.dataset.id === flowDay;
    cell.setAttribute("aria-pressed", selected);
    cell.tabIndex = selected ? 0 : -1;
  });
}
function statCard(symbol, label, value, note) {
  return `<article class="panel stat-card"><span class="stat-title">${icon(symbol)}${label}</span>
    <strong class="stat-large">${value}</strong><span class="faint">${note}</span></article>`;
}
function planRow(plan) {
  const status = statusFor(plan);
  return `<div class="week-row"><div class="row-start">
    <span class="date-pill">${fmt(plan.day, "day")}<strong>${dayNumber(plan.day)}</strong></span>
    <div><span class="list-title">${esc(plan.title)}</span>
      <p class="faint">${duration(workoutMinutes(plan.items))} planned · ${duration(plan.budget)} available · ${status}</p></div></div>
    ${button("View", "plan-detail", { id: plan.id, classes: "small quiet", icon: "chevron" })}</div>`;
}
function historyRow(session) {
  const sets = session.sets.filter((set) => !set.warmup);
  return `<div class="history-row"><div><span class="list-title">${esc(session.title)}</span>
    <p class="faint">${fmt(session.day, "short")} · ${countLabel(sets.length, "working set")}</p></div>
    <a class="button small quiet" href="#workout/${session.id}">View sets ${icon("chevron")}</a></div>`;
}
function todayView() {
  const weekStart = monday(state.today);
  const weekEnd = addDays(weekStart, 6);
  const active = state.sessions.find((session) => !session.finished_at);
  const upcoming = state.plans.filter((plan) => plan.day >= state.today && statusFor(plan) === "Planned");
  const next = upcoming[0];
  const finished = state.sessions.filter(trained);
  const weekCount = finished.filter((session) => session.day >= weekStart && session.day <= weekEnd).length;
  const weekPlans = state.plans.filter((plan) => plan.day >= weekStart && plan.day <= weekEnd && plan.status !== "skipped");
  const weight = state.weigh_ins.at(-1);
  const heroMedia = byId.get("wg-371").media[0];
  const hero = active ? {
    title: active.title, label: "In progress", info: "Pick up where you left off.",
    action: `<a class="button primary" href="#workout/${active.id}">Resume workout ${icon("arrow")}</a>`,
  } : next ? {
    title: next.title, label: next.day === state.today ? "Today’s workout" : `Next workout · ${fmt(next.day, "day")}`,
    info: `${countLabel(next.items.length, "exercise")} · About ${duration(workoutMinutes(next.items))}`,
    action: button(next.day === state.today ? "Start workout" : "View workout",
      next.day === state.today ? "start-plan" : "plan-detail", { id: next.id, classes: "primary", icon: "arrow" }),
  } : {
    title: state.preferences ? "Plan your next session" : "Build your training week",
    label: "Workout plan", info: "Choose the days, time, and equipment you have. Gymcraft will put together your workouts.",
    action: `<a class="button primary" href="#plan">${state.preferences ? "Open plan" : "Set up my plan"} ${icon("arrow")}</a>`,
  };
  return `${heading("Today", "Your workouts and training activity.",
      button("Extra workout", "start-extra", { icon: "plus", classes: "quiet", disabled: Boolean(active) }))}
    <div class="today-view">
      <section class="hero"><img class="hero-image" src="${asset(heroMedia.poster || heroMedia.file)}" alt="">
        <div class="hero-content"><span class="hero-kicker">${icon("plan")}${esc(hero.label)}</span>
          <h2>${esc(hero.title)}</h2><p>${esc(hero.info)}</p>${hero.action}</div>
        <a class="hero-credit" href="${safeURL(heroMedia.license_url)}" target="_blank" rel="noopener"
          title="${esc(`${heroMedia.license} · resized video still`)}">${esc(heroMedia.credit)} · ${esc(heroMedia.license)}</a>
      </section>
      <div class="stats-grid">
        ${statCard("plan", "This week", String(weekCount), weekPlans.length ? `${weekPlans.length} planned` : "Workouts completed")}
        ${statCard("progress", "Workouts", String(finished.length), "All-time sessions")}
        ${statCard("weight", "Body weight", weight ? `${weight.kg} kg` : "—", weight ? fmt(weight.day, "short") : "Add in Progress")}
      </div>
      ${flowPanel()}
      <section class="panel"><div class="panel-header"><div><h2>Coming up</h2><p class="faint">Your upcoming sessions</p></div>
        ${sectionLink("View plan", "#plan")}</div>
        ${upcoming.length ? upcoming.slice(0, 3).map(planRow).join("") : '<p class="empty">No upcoming workouts.</p>'}
      </section>
    </div>`;
}

function defaultPreferences() {
  return state.preferences || {
    days: { 0: 45, 2: 45, 4: 45 }, count: 3,
    gear: ["Dumbbells", "Bench", "Incline bench", "Cable machine", "Leg press machine",
      "Chest press machine", "Lat pulldown machine", "Shoulder press machine", "Leg curl machine"],
  };
}
function availabilityForm() {
  const prefs = planDraft || defaultPreferences();
  return `<form id="availability" class="stack">
    <fieldset><legend><strong>Available days</strong></legend><div class="days-list">
      ${weekdays.map((weekday, index) => {
        const time = prefs.days[index] ?? 45;
        return `<div class="day-input">
          <label><input type="checkbox" name="day-${index}" ${index in prefs.days ? "checked" : ""}><span>${weekday}</span></label>
          <label><input type="number" name="hours-${index}" min="0" max="24" value="${Math.floor(time / 60)}"
              aria-label="${weekday} hours"><span>h</span></label>
          <label><input type="number" name="minutes-${index}" min="0" max="59" value="${time % 60}"
              aria-label="${weekday} minutes"><span>m</span></label>
        </div>`;
      }).join("")}</div>
    </fieldset>
    <label class="field">Workouts per week <select name="count">
      ${weekdays.map((_, index) => index + 1).map((n) => `<option ${n === prefs.count ? "selected" : ""}>${n}</option>`).join("")}</select></label>
    <fieldset><legend><strong>Equipment you can use</strong></legend>
      <p class="faint">Bodyweight exercises are always available.</p>
      <div class="gear-list">${state.gear.map((gear) => `<label class="gear-pill">
        <input type="checkbox" name="gear" value="${esc(gear)}" ${prefs.gear.includes(gear) ? "checked" : ""}>${esc(gear)}</label>`).join("")}</div>
    </fieldset>
    <button class="button primary" type="submit">Preview workouts ${icon("arrow")}</button>
    <p class="inline-status" data-plan-status role="status"></p>
  </form>`;
}
function renderPreview() {
  if (previewPending) return `<p class="empty" role="status">Updating workout preview…</p>`;
  if (!previewPlan) return `<p class="empty">Preview your availability to see a four-week plan.</p>`;
  const prefs = previewPlan.preferences;
  const selectable = Object.keys(prefs.days).map(Number);
  const allowed = Math.min(prefs.count, selectable.filter((day) => prefs.days[day] >= previewPlan.minimum).length);
  const groups = new Map();
  for (const row of previewPlan.plans) {
    const week = monday(row.day);
    if (!groups.has(week)) groups.set(week, []);
    groups.get(week).push(row);
  }
  return `<p class="faint">${fmt(previewPlan.start, "short")} – ${fmt(previewPlan.end, "short")}</p>
    <form id="day-selection">
      <div class="gear-list">${selectable.map((day) => `<label class="gear-pill">
        <input type="checkbox" name="selected" value="${day}" ${prefs.selected.includes(day) ? "checked" : ""}
          ${prefs.days[day] < previewPlan.minimum ? "disabled" : ""}>${weekdays[day]}
        ${prefs.days[day] < previewPlan.minimum ? "· needs 20 min" : ""}</label>`).join("")}</div>
      <p class="faint">Select up to ${allowed} of your available days.</p>
    </form>
    <div class="preview-weeks">${[...groups].map(([week, rows]) => `<div class="preview-week">
      <h3>Week of ${fmt(week, "short")}</h3>
      ${rows.map((row) => `<p>${fmt(row.day, "day")} · ${esc(row.title)} · ${duration(row.minutes)} planned
        <span class="muted">/ ${duration(row.budget)} available</span></p>
        <p class="faint">${row.items.map((item) => esc(byId.get(item.exercise_id).name)).join(" · ")}</p>`).join("")}</div>`).join("")}
      ${groups.size ? "" : '<p class="empty">Choose a future workout day with at least 20 minutes available.</p>'}
    </div>
    ${button("Save workout plan", "save-plan", { classes: "primary", icon: "check", disabled: !previewPlan.plans.length })}`;
}
function planView() {
  const planned = state.plans.filter((plan) => plan.day >= state.today);
  return `${heading("Plan", "Make a schedule that fits your week.",
    state.horizon ? button("Extend four weeks", "extend-plan", { icon: "plus", classes: "quiet" }) : "")}
    <div class="stack">
      <div class="two-column plan-layout">
        <section class="panel"><div class="panel-header"><h2>Availability</h2></div>${availabilityForm()}</section>
        <section class="panel"><div class="panel-header"><h2>Workout preview</h2></div><div id="preview-plan">${renderPreview()}</div></section>
      </div>
      <section class="panel"><div class="panel-header"><div><h2>Upcoming plan</h2>
        <p class="faint">${state.horizon ? `Scheduled through ${fmt(state.horizon, "short")}` : "Save your preview to schedule workouts."}</p></div></div>
        ${planned.length ? planned.map(planRow).join("") : '<p class="empty">No upcoming workouts.</p>'}
      </section>
    </div>`;
}
function readPlan(form) {
  const values = new FormData(form);
  const days = {};
  weekdays.forEach((_, index) => {
    if (values.has(`day-${index}`)) {
      days[index] = 60 * Number(values.get(`hours-${index}`)) + Number(values.get(`minutes-${index}`));
    }
  });
  const count = Number(values.get("count"));
  const preferences = { days, gear: values.getAll("gear"), count };
  const previous = planDraft || state.preferences;
  if (previous?.selected && previous.count === count &&
      previous.selected.every((day) => days[day] >= (previewPlan?.minimum ?? 20))) {
    preferences.selected = previous.selected;
  }
  return preferences;
}
function renderPreviewArea() {
  const area = document.querySelector("#preview-plan");
  if (area) area.innerHTML = renderPreview();
}
function queuePreview(preferences, delay = 0, focusDay) {
  const version = ++previewVersion;
  clearTimeout(previewTimer);
  planDraft = preferences;
  previewPlan = null;
  previewPending = true;
  renderPreviewArea();
  const status = document.querySelector("[data-plan-status]");
  if (status) status.textContent = "";

  async function load() {
    let result;
    let message;
    try {
      result = await api("/plan/preview", "POST", preferences);
      message = "Preview updated.";
    } catch (error) {
      message = error.message;
    }
    if (version !== previewVersion) return;
    previewPlan = result;
    previewPending = false;
    renderPreviewArea();
    const currentStatus = document.querySelector("[data-plan-status]");
    if (currentStatus) currentStatus.textContent = message;
    if (focusDay !== undefined) {
      document.querySelector(`#day-selection [value="${focusDay}"]`)?.focus({ preventScroll: true });
    }
  }

  previewTimer = setTimeout(load, delay);
}

function renderDialog(title, detail, html, context) {
  modalContext = context;
  dialogInner.innerHTML = `<header class="dialog-header"><div><h2 id="dialog-title">${esc(title)}</h2>
    ${detail ? `<p class="faint">${esc(detail)}</p>` : ""}</div>
    <button type="button" class="button icon-only quiet" data-action="dialog-close" aria-label="Close">${icon("close")}</button>
  </header><div class="dialog-body">${html}</div>`;
  if (!dialog.open) dialog.showModal();
  else dialog.scrollTop = 0;
}
function showExercise(id) {
  const entry = byId.get(id);
  const pictures = entry.media.map((media, i) => `<figure>
      ${media.kind === "video" ?
        `<video controls playsinline preload="metadata" src="${asset(media.file)}" poster="${asset(media.poster)}"
          aria-label="${esc(entry.name)} demonstration"></video>` :
        `<img src="${asset(media.file)}" alt="${esc(media.alt || `${entry.name} demonstration, image ${i + 1}`)}">`}
      <figcaption><a href="${safeURL(media.source)}" target="_blank" rel="noopener">${esc(media.credit)}</a> ·
        <a href="${safeURL(media.license_url)}" target="_blank" rel="noopener">${esc(media.license)}</a>${media.credit === "Gymcraft" ? "" : " · resized"}</figcaption>
      </figure>`).join("");
  renderDialog(entry.name, `${entry.gear.join(", ")} · ${entry.pattern} · ${trackingNames[entry.tracking]}`, `
    <div class="stack">
      <div class="demo-grid">${pictures}</div>
      <div><h3>How to do it</h3>
        <ol class="directions">${entry.directions.map((line) => `<li>${esc(line)}</li>`).join("")}</ol>
        ${entry.credit ? `<p class="faint">Instructions adapted from <a href="${safeURL(entry.source)}" target="_blank" rel="noopener">
          ${esc(entry.credit)}</a> · <a href="${safeURL(entry.license_url)}" target="_blank" rel="noopener">${esc(entry.license)}</a></p>` : ""}
        ${entry.tracking === "weighted" && entry.gear.includes("Dumbbells") ? '<p class="faint">Log kilograms per dumbbell.</p>' : ""}
      </div>
      <form id="note-form" class="stack" data-id="${entry.id}">
        <label class="field">Personal setup note<textarea name="note" maxlength="1000" rows="2"
          placeholder="Seat height, handle, or a cue to remember">${esc(state.notes[entry.id])}</textarea></label>
        <div class="button-row"><button class="button small" type="submit">Save note</button><span class="inline-status" data-note-status role="status"></span></div>
      </form>
    </div>`, { type: "exercise", id });
}
function filterEntries(filters) {
  const words = filters.query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  return exercises.filter((entry) => {
    const haystack = [entry.name, entry.pattern, ...entry.aliases, ...entry.muscles, ...entry.gear]
      .join(" ").toLowerCase().replace(/[-–]/g, " ");
    return words.every((word) => haystack.includes(word.replace(/[-–]/g, " ")))
      && (!filters.gear || entry.gear.includes(filters.gear))
      && (!filters.area || entry.area === filters.area)
      && (!filters.level || entry.level === filters.level);
  });
}
function selectOptions(values, selected, initial) {
  return `<option value="">${initial}</option>${values.map((value) => `<option value="${esc(value)}"
    ${value === selected ? "selected" : ""}>${esc(value)}</option>`).join("")}`;
}
function libraryView() {
  const gear = [...new Set(exercises.flatMap((item) => item.gear))].sort();
  const areas = [...new Set(exercises.map((item) => item.area))].sort();
  return `${heading("Exercises", `Browse ${exercises.length} exercises with technique demos.`)}
    <div class="library-tools" role="search" aria-label="Filter exercises">
      <label class="search-wrap">${icon("search")}<input type="search" id="exercise-query" aria-label="Search exercises"
        placeholder="Search exercises…" value="${esc(exerciseFilter.query)}"></label>
      <select id="exercise-gear" aria-label="Filter by equipment">${selectOptions(gear, exerciseFilter.gear, "All equipment")}</select>
      <select id="exercise-area" aria-label="Filter by muscle group">${selectOptions(areas, exerciseFilter.area, "All muscles")}</select>
      <select id="exercise-level" aria-label="Filter by level">${selectOptions(["Foundation", "Standard", "Advanced"], exerciseFilter.level, "All levels")}</select>
    </div>
    <div id="library-results"></div>`;
}
function renderLibraryResults() {
  const area = document.querySelector("#library-results");
  if (!area) return;
  const filtered = filterEntries(exerciseFilter);
  const tiles = filtered.slice(0, exerciseFilter.page * 24).map((entry) => {
    const media = entry.media[0];
    return `<button class="exercise-tile" type="button" data-action="exercise" data-id="${entry.id}">
      <span class="tile-art"><img src="${asset(media.poster || media.file)}" alt="" loading="lazy">
        ${media.kind === "video" ? `<span class="tile-play">${icon("play")}</span>` : ""}</span>
      <span class="tile-text"><strong>${esc(entry.name)}</strong><small>${esc(entry.gear.join(", "))} · ${esc(entry.area)}</small></span>
    </button>`;
  });
  area.innerHTML = `<p class="library-meta faint" role="status">${countLabel(filtered.length, "exercise")}</p>
    ${tiles.length ? `<div class="card-grid">${tiles.join("")}</div>` : '<p class="empty">No exercises match this search.</p>'}
    ${tiles.length < filtered.length ? `<div class="more-row">${button("Show more exercises", "library-more", { classes: "quiet" })}</div>` : ""}`;
}

function setValue(set, entry) {
  if (entry?.tracking === "timed") return `${set.quantity} sec`;
  if (entry?.tracking === "band") return `${countLabel(set.quantity, "rep")} · ${set.band}`;
  if (entry?.tracking === "assisted") return `${countLabel(set.quantity, "rep")} · ${set.load} kg assistance`;
  if (set.load !== null) return `${set.load} kg × ${countLabel(set.quantity, "rep")}`;
  return countLabel(set.quantity, "rep");
}
function lastPerformance(id, exclude) {
  const session = state.sessions.find((item) => item.id !== exclude && item.finished_at
    && item.sets.some((set) => set.exercise_id === id && !set.warmup));
  if (!session) return null;
  return {
    items: session.items.filter((item) => item.exercise_id === id && !item.skipped),
    sets: session.sets.filter((set) => set.exercise_id === id && !set.warmup),
  };
}
function progression(previous, entry) {
  if (entry.tracking !== "weighted" || !previous?.items.length) return false;
  const setTargets = previous.items.reduce((total, item) => total + item.sets, 0);
  const initial = previous.sets[0];
  return previous.sets.length >= setTargets && initial.load > 0
    && previous.sets.slice(0, setTargets).every((set) => set.quantity >= 12 && set.load === initial.load);
}
function formForSet(session, item, entry, values = null) {
  const logged = values || lastPerformance(entry.id, session.id)?.sets.at(-1);
  const legacy = logged || {};
  const timed = entry.tracking === "timed";
  const band = entry.tracking === "band";
  const assisted = entry.tracking === "assisted";
  const weighted = entry.tracking === "weighted";
  const typeField = band ? `<label class="field"><span>Band</span><input name="band" value="${esc(legacy.band)}" placeholder="Color or level" required maxlength="48"></label>` :
    timed ? "" : `<label class="field"><span>${assisted ? "Assisted kg" : weighted ? "Weight (kg)" : "Extra kg"}</span>
      <input name="load" type="number" min="0" step="0.001" max="2000" inputmode="decimal"
        value="${esc(legacy.load ?? "")}" ${weighted || assisted ? "required" : 'placeholder="Optional"'}></label>`;
  return `<form class="set-form" data-set-form data-session="${session.id}" data-slot="${item.slot}"
      data-id="${values ? values.id : uid()}">
    ${typeField}
    <label class="field"><span>${timed ? "Seconds" : "Reps"}</span>
      <input name="quantity" min="1" max="${timed ? 7200 : 500}" step="1" type="number" inputmode="numeric"
        value="${esc(values?.quantity ?? legacy.quantity ?? item.low)}" required></label>
    <label class="checkbox-label"><input type="checkbox" name="warmup" ${values?.warmup ? "checked" : ""}>Warm-up</label>
    <button class="button primary" type="submit">${icon(values ? "check" : "plus")}${values ? "Save set" : "Log set"}</button>
  </form><p class="form-error set-error" role="status" hidden></p>`;
}
function workoutItem(session, item, index) {
  const entry = byId.get(item.exercise_id);
  const previous = lastPerformance(item.exercise_id, session.id);
  const sets = session.sets.filter((set) => set.slot === item.slot);
  const workingSets = sets.filter((set) => !set.warmup);
  const finished = Boolean(session.finished_at);
  const unit = entry.tracking === "timed" ? "sec" : "reps";
  const showSetForm = !finished && !item.skipped && (workingSets.length < item.sets || openSlots.has(item.slot));
  return `<article class="panel exercise-workout${item.skipped ? " is-skipped" : ""}" id="slot-${item.slot}">
    <div class="workout-exercise-heading"><div><h2>${esc(entry.name)}</h2>
      <p class="faint">${esc(entry.gear.join(", "))} · ${finished ? countLabel(workingSets.length, "working set") : `${workingSets.length} / ${item.sets} sets · ${item.low}–${item.high} ${unit}`}</p></div>
      ${button("Demo", "exercise", { id: entry.id, classes: "small quiet", icon: "play" })}</div>
    ${!finished && previous ? `<p class="faint session-previous">Last workout · ${esc(setValue(previous.sets.at(-1), entry))}
      ${progression(previous, entry) ? " · Try the smallest weight increase if the reps felt controlled." : ""}</p>` : ""}
    ${sets.length ? `<div class="set-list">${sets.map((set, setIndex) => `<div class="set-row">
      <span class="set-index">${setIndex + 1}</span><strong>${esc(setValue(set, entry))}</strong>
      ${set.warmup ? '<span class="faint">Warm-up</span>' : ""}
      <button class="text-button" type="button" data-action="edit-set" data-id="${set.id}" data-session="${session.id}">Edit</button>
    </div>`).join("")}</div>` : ""}
    ${showSetForm ? formForSet(session, item, entry) : ""}
    ${!finished ? `<div class="button-row session-controls">
      ${!item.skipped && workingSets.length >= item.sets && !openSlots.has(item.slot) ?
        button("Log extra set", "extra-set", { id: item.slot, classes: "small quiet" }) : ""}
      ${sets.length === 0 ? button("Swap", "swap-session", { id: session.id, classes: "small quiet", icon: "swap", attrs: `data-index="${index}"` }) : ""}
      ${button(item.skipped ? "Restore" : "Skip exercise", "toggle-slot",
        { id: session.id, classes: "small quiet", attrs: `data-index="${index}"` })}</div>` : ""}
  </article>`;
}
function workoutView(session) {
  if (!session) return `${heading("Workout", "This workout could not be found.")}${sectionLink("Back to Today", "#today")}`;
  const finished = Boolean(session.finished_at);
  return `${heading(esc(session.title), fmt(session.day),
      finished ? sectionLink("Back to Progress", "#progress") : "")}
    <div class="stack">
      ${finished ? "" : `<div class="session-top"><section class="panel session-summary">
        <div><h2>Workout in progress</h2><p class="faint">${countLabel(session.sets.filter((set) => !set.warmup).length, "working set")} logged</p></div>
        <div class="button-row">
          <span class="timer" id="timer" hidden>${icon("clock")}<span>1:30</span></span>
          ${button("Rest timer", "start-timer", { classes: "quiet", icon: "clock" })}
          ${button("Finish workout", "finish-dialog", { id: session.id, classes: "primary", icon: "check" })}
        </div></section></div>`}
      ${session.items.length ? session.items.map((item, index) => workoutItem(session, item, index)).join("") :
        '<section class="panel"><p class="empty">Add an exercise to start logging your workout.</p></section>'}
      ${!finished ? `<div>${button("Add exercise", "add-session", { id: session.id, icon: "plus" })}</div>` : ""}
    </div>`;
}
function planDetail(id) {
  const row = state.plans.find((plan) => plan.id === id);
  const status = statusFor(row);
  const session = state.sessions.find((item) => item.plan_id === id);
  const upcoming = !session;
  renderDialog(row.title, `${fmt(row.day)} · ${status}`, `
    <div class="stack">
      <p>About ${duration(workoutMinutes(row.items))} · ${duration(row.budget)} available</p>
      <div>${row.items.map((item, index) => `<div class="plan-item"><div><strong>${esc(byId.get(item.exercise_id).name)}</strong>
        <p class="faint">${item.sets} sets · ${item.low}–${item.high} ${byId.get(item.exercise_id).tracking === "timed" ? "sec" : "reps"}</p></div>
        <div class="button-row">
          ${button("Demo", "exercise", { id: item.exercise_id, classes: "small quiet" })}
          ${upcoming ? button("Swap", "swap-plan", { id, classes: "small quiet", attrs: `data-index="${index}"` }) : ""}
          ${upcoming && row.items.length > 1 ? button("Remove", "remove-plan", { id, classes: "small quiet", attrs: `data-index="${index}"` }) : ""}
        </div></div>`).join("")}</div>
      ${upcoming ? `<div>${button("Add exercise", "add-plan", { id, icon: "plus", classes: "small" })}</div>
        <form id="move-plan" class="progress-controls" data-id="${id}">
          <label class="field"><span>Move to date</span><input name="day" type="date" value="${row.day}" min="${state.today}" required></label>
          <button class="button" type="submit">Move workout</button>
        </form>
        <div class="button-row">${row.status === "planned" ?
          button("Start now", "start-plan", { id, classes: "primary", icon: "play" }) : ""}
          ${button(row.status === "skipped" ? "Restore workout" : "Skip workout", "toggle-plan", { id, classes: "quiet" })}</div>` :
        `<a class="button primary" href="#workout/${session.id}" data-action="dialog-close">${session.finished_at ? "View workout" : "Resume workout"}</a>`}
    </div>`, { type: "plan", id });
}
function exercisePicker(kind, id, index) {
  const list = kind === "plan" ? state.plans : state.sessions;
  const current = list.find((entry) => entry.id === id);
  const item = Number.isInteger(index) ? current.items[index] : null;
  const original = item && byId.get(item.exercise_id);
  const equipment = new Set(state.preferences?.gear || defaultPreferences().gear);
  renderDialog(original ? "Swap exercise" : "Add exercise", original ? original.name : "", `
    <form id="picker-form" class="stack"><label class="search-wrap">${icon("search")}
      <input type="search" id="picker-query" placeholder="Search the exercise library…" aria-label="Search exercises"></label>
      <label class="checkbox-label"><input type="checkbox" id="picker-gear" checked> Use my equipment</label>
      <div class="picker-results" id="picker-results"></div>
    </form>`, { type: "picker", kind, id, index, original, equipment });
  renderPicker();
  document.querySelector("#picker-query").focus();
}
function renderPicker() {
  if (modalContext?.type !== "picker") return;
  const area = document.querySelector("#picker-results");
  const gear = document.querySelector("#picker-gear").checked;
  const { original, equipment } = modalContext;
  let results = filterEntries({ query: document.querySelector("#picker-query").value.trim() });
  results = results.filter((entry) => entry.id !== original?.id
    && (!gear || entry.gear.every((item) => item === "Bodyweight" || equipment.has(item))));
  if (original) results.sort((a, b) => Number(b.pattern === original.pattern) - Number(a.pattern === original.pattern));
  area.innerHTML = results.length ? results.map((entry) => `<button type="button" class="picker-row"
    data-action="pick-exercise" data-id="${entry.id}"><span><strong>${esc(entry.name)}</strong>
    <small class="muted">${esc(entry.gear.join(", "))} · ${esc(entry.pattern)}</small></span>${icon("plus")}</button>`).join("") :
    '<p class="empty">No exercises match. Try a different search or equipment filter.</p>';
}
function editSet(id, workoutId) {
  const workout = state.sessions.find((item) => item.id === workoutId);
  const set = workout.sets.find((item) => item.id === id);
  const item = workout.items.find((entry) => entry.slot === set.slot);
  const entry = byId.get(set.exercise_id);
  renderDialog("Edit set", entry.name, `${formForSet(workout, item, entry, set)}
    <div class="button-row session-controls">${button("Delete set", "delete-set", {
      id, classes: "quiet", attrs: `data-session="${workoutId}"`,
    })}</div>`, { type: "set", id });
}

function trendChart(points, title, unit, secondary = []) {
  if (!points.length) return '<p class="empty">Your chart appears after you log a result.</p>';
  const width = 520;
  const height = 174;
  const startX = 53;
  const endX = 495;
  const topY = 15;
  const bottomY = 139;
  const values = [...points, ...secondary].map((point) => point.value);
  const span = Math.max(1, Math.max(...values) - Math.min(...values));
  const min = Math.max(0, Math.floor(Math.min(...values) - span * .15));
  const max = Math.ceil(Math.max(...values) + span * .15);
  const y = (value) => bottomY - (value - min) / (max - min) * (bottomY - topY);
  const startDay = +atDay(points[0].day);
  const daySpan = +atDay(points.at(-1).day) - startDay;
  const x = (day) => daySpan ? startX + (+atDay(day) - startDay) / daySpan * (endX - startX) : (startX + endX) / 2;
  const line = (values) => values.map((point) => `${x(point.day).toFixed(1)},${y(point.value).toFixed(1)}`).join(" ");
  const ticks = Array.from({ length: 4 }, (_, i) => min + (max - min) * i / 3);
  return `<svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(title)}">
    ${ticks.map((value) => `<line class="chart-gridline" x1="${startX}" x2="${endX}" y1="${y(value)}" y2="${y(value)}"/>
      <text class="chart-label" x="46" y="${y(value) + 4}" text-anchor="end">${Number(value.toFixed(1))}${esc(unit)}</text>`).join("")}
    ${secondary.length > 1 ? `<polyline class="chart-alt-line" points="${line(secondary)}"/>` : ""}
    ${points.length > 1 ? `<polyline class="chart-line" points="${line(points)}"/>` : ""}
    ${points.map((point) => `<circle class="chart-dot" cx="${x(point.day)}" cy="${y(point.value)}" r="3.5">
      <title>${esc(`${fmt(point.day, "short")} · ${point.label}`)}</title></circle>`).join("")}
    <text class="chart-label" x="${startX}" y="159">${fmt(points[0].day, "short")}</text>
    ${points.length > 1 ? `<text class="chart-label" x="${endX}" y="159" text-anchor="end">${fmt(points.at(-1).day, "short")}</text>` : ""}
  </svg>
  <details class="chart-values"><summary>Chart values</summary>
    <ul>${[...points].reverse().map((point) => `<li>${fmt(point.day, "short")} · ${esc(point.label)}</li>`).join("")}</ul></details>`;
}
function strengthRows() {
  return state.sessions.filter((session) => session.finished_at).flatMap((session) =>
    session.sets.filter((set) => !set.warmup).map((set) => ({ ...set, day: session.day })));
}
function drawStrength() {
  const target = document.querySelector("#strength-chart");
  if (!target) return;
  const entry = byId.get(strengthExercise);
  if (!entry) {
    target.innerHTML = '<p class="empty">Finish a workout with a logged set to see your strength history.</p>';
    return;
  }
  const rows = strengthRows().filter((set) => set.exercise_id === entry.id);
  const hasLoad = rows.some((set) => set.load !== null);
  const mode = hasLoad && strengthMode === "load" ? "load" : "quantity";
  const values = new Map();
  for (const set of rows) {
    if (mode === "load" && set.load === null) continue;
    const prior = values.get(set.day);
    if (!prior || (mode === "load" && entry.tracking === "assisted" ? set.load < prior.load : set[mode] > prior[mode])
      || (mode === "load" && set.load === prior.load && set.quantity > prior.quantity)) values.set(set.day, set);
  }
  const points = [...values.values()].sort((a, b) => a.day.localeCompare(b.day)).slice(-30)
    .map((set) => ({ value: set[mode], label: setValue(set, entry), day: set.day }));
  target.innerHTML = `${hasLoad ? `<label class="field"><span>Measure</span><select id="strength-mode">
      <option value="load" ${mode === "load" ? "selected" : ""}>${entry.tracking === "assisted" ? "Least assistance" : "Heaviest working set"}</option>
      <option value="quantity" ${mode === "quantity" ? "selected" : ""}>Most reps</option></select></label>` : ""}
    ${trendChart(points, `${entry.name} history`, mode === "load" ? " kg" : entry.tracking === "timed" ? " s" : "")}`;
}
function progressView() {
  const history = state.sessions.filter((session) => session.finished_at);
  const trainedIds = [...new Set(strengthRows().map((set) => set.exercise_id))].filter((id) => byId.has(id));
  if (!trainedIds.includes(strengthExercise)) strengthExercise = trainedIds[0] || "";
  const points = state.weigh_ins.slice(-30).map((entry) => {
    const entries = state.weigh_ins.filter((row) => row.day >= addDays(entry.day, -6) && row.day <= entry.day);
    const average = entries.reduce((sum, row) => sum + row.kg, 0) / entries.length;
    return { day: entry.day, value: entry.kg, average, label: `${entry.kg} kg · 7-day average ${average.toFixed(1)} kg` };
  });
  return `${heading("Progress", "Track your training, strength, and body weight.")}
    <div class="progress-view">${flowPanel()}
      <div class="two-column">
        <section class="panel chart-panel"><div class="panel-header"><div><h2>Strength</h2><p class="faint">Working sets by exercise</p></div>${icon("progress")}</div>
          ${trainedIds.length ? `<label class="field"><span>Exercise</span><select id="strength-exercise">
            ${trainedIds.sort((a, b) => byId.get(a).name.localeCompare(byId.get(b).name)).map((id) => `<option value="${id}"
              ${id === strengthExercise ? "selected" : ""}>${esc(byId.get(id).name)}</option>`).join("")}</select></label>` : ""}
          <div id="strength-chart"></div>
        </section>
        <section class="panel chart-panel"><div class="panel-header"><div><h2>Body weight</h2><p class="faint">Recorded weight and seven-day average</p></div>${icon("weight")}</div>
          <form id="weight-form" class="progress-controls">
            <label class="field"><span>Date</span><input type="date" name="day" max="${state.today}" value="${state.today}" required></label>
            <label class="field"><span>Kilograms</span><input type="number" name="kg" inputmode="decimal"
              min="1" max="700" step="0.001" value="${state.weigh_ins.find((entry) => entry.day === state.today)?.kg ?? ""}" required></label>
            <button class="button primary" type="submit">Save</button>
          </form>
          ${trendChart(points, "Body weight", " kg", points.map((point) => ({ ...point, value: point.average })))}
        </section>
      </div>
      <section class="panel"><div class="panel-header"><h2>Workout history</h2></div>
        ${history.length ? history.slice(0, historyLimit).map(historyRow).join("") : '<p class="empty">Finished workouts will appear here.</p>'}
        ${history.length > historyLimit ? button("Show more", "history-more", { classes: "small quiet" }) : ""}
      </section>
      <div class="export-links">
        <a class="section-link" href="/api/export/workouts.csv">${icon("download")}Workout CSV</a>
        <a class="section-link" href="/api/export/body-weight.csv">${icon("download")}Body weight CSV</a>
      </div>
    </div>`;
}

function tick() {
  const timer = document.querySelector("#timer");
  if (!timer || !timerEnd) return;
  const remaining = Math.max(0, Math.ceil((timerEnd - Date.now()) / 1000));
  timer.hidden = false;
  timer.lastElementChild.textContent = remaining
    ? `${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}` : "Rest complete";
}
function finishDialog(id) {
  const session = state.sessions.find((item) => item.id === id);
  const total = session.sets.filter((set) => !set.warmup).length;
  renderDialog("Finish workout", session.title, `<div class="stack"><p>${countLabel(total, "working set")} logged.
    Your workout will be available in Progress.</p><div class="button-row">${button("Finish workout", "finish-workout", {
      id, classes: "primary", icon: "check",
    })}${button("Keep training", "dialog-close", { classes: "quiet" })}</div></div>`, { type: "finish", id });
}
async function startWorkout(planId) {
  const result = await api("/sessions", "POST", { id: uid(), plan_id: planId || null });
  await sync();
  if (dialog.open) dialog.close();
  openSlots = new Set();
  timerEnd = 0;
  navigate(`workout/${result.id}`);
}
async function refreshView(message) {
  await sync();
  render();
  if (message) toast(message);
}
async function updateItems(kind, id, items) {
  await api(`/${kind === "plan" ? "plans" : "sessions"}/${id}`, "PATCH", { items });
  await refreshView();
  if (kind === "plan") planDetail(id);
  else if (dialog.open) dialog.close();
}
function inlineError(target, message) {
  if (!target) return toast(message);
  target.textContent = message;
  target.hidden = false;
}

document.addEventListener("click", (event) => {
  if (event.target.closest(".skip-link")) {
    event.preventDefault();
    main.focus();
    return;
  }
  const control = event.target.closest("[data-action]");
  if (!control) return;
  const { action, id, session, index } = control.dataset;
  if (action === "dialog-close") { dialog.close(); return; }
  if (action === "exercise") return showExercise(id);
  if (action === "plan-detail") return planDetail(id);
  if (action === "edit-set") return editSet(id, session);
  if (action === "finish-dialog") return finishDialog(id);
  if (action === "flow-day") {
    flowDay = id;
    renderFlowSelection();
    return;
  }
  if (action === "library-more") { exerciseFilter.page++; return renderLibraryResults(); }
  if (action === "history-more") { historyLimit += 8; return render(); }
  if (action === "start-timer") { timerEnd = Date.now() + 90000; return tick(); }
  if (action === "extra-set") { openSlots.add(id); return render(); }
  if (action.startsWith("swap-") || action.startsWith("add-")) {
    const kind = action.endsWith("plan") ? "plan" : "session";
    return exercisePicker(kind, id, index === undefined ? undefined : Number(index));
  }

  mutate(control, async () => {
    if (action === "start-plan" || action === "start-extra") return startWorkout(id);
    if (action === "save-plan") {
      if (!previewPlan) return;
      const version = previewVersion;
      const result = await api("/plan", "POST", previewPlan.preferences);
      if (version === previewVersion) {
        previewPlan = null;
        planDraft = null;
      }
      return refreshView(`${countLabel(result.saved, "workout")} scheduled.`);
    }
    if (action === "extend-plan") {
      const result = await api("/plan/extend", "POST", {});
      return refreshView(`${countLabel(result.saved, "workout")} added.`);
    }
    if (action === "toggle-plan") {
      const current = state.plans.find((row) => row.id === id);
      const status = current.status === "skipped" ? "planned" : "skipped";
      await api(`/plans/${id}`, "PATCH", { status });
      await refreshView();
      return planDetail(id);
    }
    if (action === "toggle-slot") {
      const current = state.sessions.find((row) => row.id === id);
      const items = current.items.map((item, i) => i === Number(index) ? { ...item, skipped: !item.skipped } : item);
      return updateItems("session", id, items);
    }
    if (action === "remove-plan") {
      const plan = state.plans.find((row) => row.id === id);
      return updateItems("plan", id, plan.items.filter((_, i) => i !== Number(index)));
    }
    if (action === "pick-exercise") {
      const { kind, id: recordId, index: swapIndex } = modalContext;
      const current = (kind === "plan" ? state.plans : state.sessions).find((row) => row.id === recordId);
      const items = [...current.items];
      if (Number.isInteger(swapIndex)) {
        items[swapIndex] = { ...items[swapIndex], exercise_id: id, skipped: false };
      } else items.push({ exercise_id: id });
      return updateItems(kind, recordId, items);
    }
    if (action === "finish-workout") {
      await api(`/sessions/${id}`, "PATCH", { finish: true });
      dialog.close();
      timerEnd = 0;
      await sync();
      flowDay = state.sessions.find((row) => row.id === id).day;
      navigate("progress");
      return toast("Workout saved.");
    }
    if (action === "delete-set") {
      await api(`/sessions/${session}/sets/${id}`, "DELETE");
      dialog.close();
      return refreshView("Set deleted.");
    }
  });
});

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (!form.matches("#availability, #picker-form, #note-form, #move-plan, #weight-form, [data-set-form]")) return;
  event.preventDefault();
  if (form.id === "picker-form") return;
  if (form.id === "availability") return queuePreview(readPlan(form));
  const control = event.submitter || form.querySelector('button[type="submit"]');
  const values = new FormData(form);
  const { id, session, slot } = form.dataset;

  if (form.hasAttribute("data-set-form")) {
    const errorLine = form.nextElementSibling;
    errorLine.hidden = true;
    return mutate(control, async () => {
      const data = { slot, quantity: Number(values.get("quantity")), warmup: values.has("warmup") };
      if (values.get("load") !== null && values.get("load") !== "") data.load = Number(values.get("load"));
      if (values.has("band")) data.band = values.get("band");
      await api(`/sessions/${session}/sets/${id}`, "PUT", data);
      openSlots.delete(slot);
      if (dialog.open) dialog.close();
      await refreshView("Set saved.");
      document.querySelector(`#slot-${slot} [data-set-form] input`)?.focus({ preventScroll: true });
    }, (message) => inlineError(errorLine, message));
  }

  mutate(control, async () => {
    if (form.id === "note-form") {
      const value = String(values.get("note")).trim();
      await api(`/notes/${id}`, "PUT", { value });
      state.notes[id] = value;
      form.querySelector("[data-note-status]").textContent = "Note saved.";
      return;
    }
    if (form.id === "move-plan") {
      await api(`/plans/${id}`, "PATCH", { day: values.get("day") });
      await refreshView("Workout moved.");
      return planDetail(id);
    }
    if (form.id === "weight-form") {
      const day = values.get("day");
      await api(`/weigh-ins/${day}`, "PUT", { kg: Number(values.get("kg")) });
      return refreshView("Weigh-in saved.");
    }
  });
});

document.addEventListener("input", (event) => {
  if (event.target.id === "exercise-query") {
    exerciseFilter.query = event.target.value;
    exerciseFilter.page = 1;
    renderLibraryResults();
  }
  if (event.target.id === "picker-query") renderPicker();
  const availability = event.target.closest("#availability");
  if (availability) queuePreview(readPlan(availability), 250);
});
document.addEventListener("change", (event) => {
  const target = event.target;
  const filters = { "exercise-gear": "gear", "exercise-area": "area", "exercise-level": "level" };
  if (filters[target.id]) {
    exerciseFilter[filters[target.id]] = target.value;
    exerciseFilter.page = 1;
    renderLibraryResults();
  }
  if (target.id === "picker-gear") renderPicker();
  if (target.id === "strength-exercise") { strengthExercise = target.value; drawStrength(); }
  if (target.id === "strength-mode") { strengthMode = target.value; drawStrength(); }
  if (target.matches("#weight-form [name=day]")) {
    target.form.elements.kg.value = state.weigh_ins.find((item) => item.day === target.value)?.kg ?? "";
  }
  const selections = target.closest("#day-selection");
  if (selections && previewPlan) {
    const selected = new FormData(selections).getAll("selected").map(Number);
    if (selected.length > previewPlan.preferences.count) {
      target.checked = false;
      toast("Clear a selected day before choosing another.");
      return;
    }
    queuePreview({ ...previewPlan.preferences, selected }, 0, target.value);
  }
});
document.addEventListener("keydown", (event) => {
  const cell = event.target.closest(".flow-cell");
  const offsets = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -7, ArrowRight: 7 };
  if (!cell || !offsets[event.key]) return;
  event.preventDefault();
  const day = addDays(cell.dataset.id, offsets[event.key]);
  const next = document.querySelector(`.flow-cell[data-id="${day}"]`);
  if (!next) return;
  flowDay = day;
  renderFlowSelection();
  next.focus();
});
dialog.addEventListener("close", () => {
  if (!dialog.open) {
    dialogInner.replaceChildren();
    modalContext = null;
  }
});
window.addEventListener("hashchange", async () => {
  if (dialog.open) dialog.close();
  if (!state) return;
  const target = location.hash;
  if (!isSaving) {
    try {
      await sync();
    } catch (error) {
      toast(error.message);
    }
  }
  if (target === location.hash) render();
});
setInterval(tick, 1000);

async function initialize() {
  try {
    const [data] = await Promise.all([api("/exercises"), sync()]);
    exercises = data.exercises;
    byId = new Map(exercises.map((exercise) => [exercise.id, exercise]));
    render({ top: true });
  } catch (error) {
    main.innerHTML = `<p class="empty">${esc(error.message)}</p><a class="button" href="/">Try again</a>`;
    main.setAttribute("aria-busy", "false");
  }
}
initialize();
