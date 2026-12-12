import { Controls, FrameBudget, driving, renderScale } from "./controls.js";
import { icon, markup } from "./view.js";

const active = document.documentElement.classList.contains("touch");
const controls = new Controls();
const budget = new FrameBudget();
const game = document.getElementById("game-container");
const canvas = document.getElementById("starstride-canvas");
const ui = document.createElement("div");
const get = selector => ui.querySelector(selector);
const text = (node, value) => {
  if (node.textContent !== String(value)) node.textContent = value;
};
let scene, stick, thumb, origin, previousFocus, current;
let lastWidth = 0;
let lastHeight = 0;
let goUntil = 0;
let lastCount;

function resizeScene() {
  const w = game.clientWidth, h = game.clientHeight;
  if (!w || !h) return;
  const ratio = devicePixelRatio || 1;
  const k = renderScale(budget.level, w, h, ratio);
  // Winit observes the canvas' parent. Change the actual backing-store size
  // via layout, then scale the 3D surface back to the full display area.
  scene.style.width = w * k + "px";
  scene.style.height = h * k + "px";
  scene.style.transform = "scale(" + 1 / k + ")";
  if (w !== lastWidth || h !== lastHeight) {
    if (controls.owners.size) cancelTouches();
    lastWidth = w;
    lastHeight = h;
    budget.reset();
  }
}

function chooseQuality(mode) {
  budget.select(mode);
  get("#quality").value = mode;
  resizeScene();
}

function move(event) {
  if (!origin || controls.owners.get(event.pointerId) !== "stick") return;
  const { x, y, radius } = origin;
  controls.move(event.pointerId, (event.clientX - x) / radius, (event.clientY - y) / radius);
  const dx = controls.held.x * radius, dy = controls.held.y * radius;
  thumb.style.transform = "translate(" + dx + "px," + dy + "px)";
}

function press(event) {
  const target = event.target.closest("[data-control]");
  if (!target || event.button !== 0) return;
  event.preventDefault();
  const key = target.dataset.control;
  if (!controls.start(event.pointerId, key)) return;
  target.classList.add("down");
  // Window listeners also cover WebViews where capture can fail mid-resize.
  if (target.hasPointerCapture && !target.hasPointerCapture(event.pointerId)) {
    try { target.setPointerCapture(event.pointerId); } catch { /* pointer already left */ }
  }
  if (target === stick) {
    const rect = stick.getBoundingClientRect();
    origin = {
      x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, radius: rect.width * 0.31,
    };
    move(event);
  }
}

function lift(event) {
  const key = controls.end(event.pointerId, event.type !== "pointerup");
  if (!key) return;
  get('[data-control="' + key + '"]').classList.remove("down");
  if (key === "stick") {
    thumb.style.transform = "";
    origin = null;
  }
}

function cancelTouches() {
  controls.cancel();
  origin = null;
  thumb.style.transform = "";
  for (const node of ui.querySelectorAll(".down")) node.classList.remove("down");
}

function interrupt() {
  cancelTouches();
  if (driving(controls.screen)) controls.command("pause");
  else if (current?.loading) controls.command("cancelStart");
  budget.reset();
}

function sheet(which) {
  const dialog = get("#sheet");
  const open = Boolean(which);
  if (dialog.hidden && open) previousFocus = document.activeElement;
  for (const s of ui.children) if (s !== dialog) s.inert = open;
  dialog.hidden = !open;
  if (open) {
    text(get("#sheet-title"), which === "warps" ? "Warp to a hub" : "How to ride");
    get("#warps").hidden = which !== "warps";
    get("#help").hidden = which !== "help";
    get("#sheet .panel").scrollTop = 0;
    get('[data-action="dismiss"]').focus({ preventScroll: true });
  } else if (previousFocus?.isConnected) {
    previousFocus.focus({ preventScroll: true });
    previousFocus = null;
  }
}

function activate(event) {
  const button = event.target.closest("button");
  if (!button || button.disabled) return;
  const { action, menu, hub, control, garage, ride } = button.dataset;
  if (action === "garage") {
    cancelTouches();
    return controls.command({ garage: "open" });
  }
  if (garage) return controls.command({ garage });
  if (ride !== undefined) return controls.command({ garage: { pick: Number(ride) } });
  if (menu) return controls.command({ menu });
  if (hub !== undefined) {
    sheet(null);
    controls.command({ warp: Number(hub) });
    return;
  }
  if (control) {
    // Screen reader and keyboard activation have no pointerdown.
    if (event.detail === 0 && ["signature", "ability", "spin"].includes(control)) {
      controls.start(-1, control);
      controls.end(-1);
    }
    return;
  }
  switch (action) {
    case "dismiss": return sheet(null);
    case "help": case "warps": return sheet(action);
    case "expand": return document.getElementById("fullscreen").click();
    case "pause": return interrupt();
    case "mute": case "respawn": case "stadium": case "cancelStart": return controls.command(action);
    default: if (action) controls.command({ menu: action });
  }
}

function toggleIcon(button, label, name) {
  if (button.getAttribute("aria-label") === label) return;
  button.setAttribute("aria-label", label);
  button.innerHTML = icon(name);
}

function fullscreen() {
  const expanded = Boolean(document.fullscreenElement);
  const button = get('[data-action="expand"]');
  button.hidden = !document.fullscreenEnabled;
  toggleIcon(button, expanded ? "Exit fullscreen" : "Fullscreen", expanded ? "shrink" : "expand");
}

export function enabled() {
  if (!active || ui.isConnected) return active;
  scene = document.createElement("div");
  scene.id = "scene";
  canvas.before(scene);
  scene.append(canvas);
  ui.id = "touch-ui";
  ui.innerHTML = markup;
  game.append(ui);
  stick = get("#steer");
  thumb = get("#stick");
  ui.addEventListener("click", activate);
  ui.addEventListener("contextmenu", event => event.preventDefault());
  ui.addEventListener("pointerdown", press);
  window.addEventListener("pointermove", move);
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    window.addEventListener(type, lift, true);
  }
  window.addEventListener("blur", interrupt);
  window.addEventListener("pagehide", interrupt);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) interrupt();
    else budget.reset();
  });
  document.addEventListener("fullscreenchange", fullscreen);
  fullscreen();
  let mode;
  try { mode = localStorage.getItem("starstride.graphics"); } catch { /* private mode */ }
  chooseQuality(["sharp", "battery"].includes(mode) ? mode : "auto");
  get("#quality").onchange = event => {
    chooseQuality(event.target.value);
    try { localStorage.setItem("starstride.graphics", budget.mode); } catch { /* private mode */ }
  };
  new ResizeObserver(resizeScene).observe(game);
  window.addEventListener("resize", resizeScene);
  return true;
}

export const economy = () => budget.level === 0;
export function read() {
  if (driving(controls.screen) && !document.hidden && budget.tick(performance.now())) resizeScene();
  return controls.read();
}

function renderPodium(result) {
  text(get("#finish"), result.headline);
  text(get("#result-course"), result.track_name);
  const list = get("#podium");
  list.replaceChildren();
  for (const entry of result.podium) {
    const row = document.createElement("li");
    row.classList.toggle("you", entry.is_player);
    for (const field of [entry.rank, entry.name, entry.metric_label]) {
      const span = document.createElement("span");
      text(span, field);
      row.append(span);
    }
    list.append(row);
  }
  const best = result.best_lap_secs ? "Best lap " + result.best_lap_secs.toFixed(2) + "s  ·  " : "";
  text(get("#result-stats"), best + "Top speed " + Math.round(result.stats.peak_speed_kmh) + " km/h");
}

function renderGarage({ rides, choice, equipped, offer }) {
  const grid = get("#ride-options");
  if (!grid.children.length) {
    for (const [index, ride] of rides.entries()) {
      const button = document.createElement("button");
      button.dataset.ride = index;
      const image = document.createElement("img");
      image.alt = "";
      image.draggable = false;
      image.onerror = () => { image.hidden = true; };
      image.src = "assets/ui/garage/" + encodeURIComponent(ride.id) + ".png";
      const label = document.createElement("span");
      text(label, ride.name);
      button.append(image, label);
      grid.append(button);
    }
  }
  for (const [i, button] of Array.from(grid.children).entries()) {
    button.setAttribute("aria-pressed", String(choice === i));
    button.classList.toggle("equipped", equipped === i);
    button.classList.toggle("offer", offer === i);
    button.setAttribute("aria-label", rides[i].name +
      (equipped === i ? ", current ride" : offer === i ? ", parked nearby" : ""));
  }
  const ride = rides[choice], currentRide = rides[equipped];
  const same = equipped === choice, trade = choice === offer;
  text(get("#ride-title"), ride.name);
  text(get("#ride-class"), ride.class);
  text(get("#ride-tagline"), ride.tagline);
  text(get("#compare-title"), same ? "Current ride" :
    (trade ? "Leave " + currentRide.name + " here" : "Compared with " + currentRide.name));
  for (const row of get("#ride-stats").children) {
    const key = row.dataset.stat;
    const value = ride.ratings[key], change = value - currentRide.ratings[key];
    row.style.setProperty("--rating", value);
    row.setAttribute("aria-label", key + " " + value + " out of 5");
    const delta = row.lastElementChild;
    text(delta, change > 0 ? "+" + change : change < 0 ? String(change) : "");
    delta.classList.toggle("lower", change < 0);
  }
  text(get('[data-garage="equip"] span'), same ? "Keep ride" : trade ? "Trade rides" : "Equip ride");
}

function renderScreen(view) {
  const { screen, mode, muted } = view;
  const change = screen !== controls.screen;
  const fromCountdown = controls.screen === "countdown" && screen === "playing";
  if (change && !fromCountdown) cancelTouches();
  if (change) {
    sheet(null);
    if (!fromCountdown) budget.reset();
    goUntil = fromCountdown ? performance.now() + 520 : 0;
    lastCount = null;
    get("#race-cue").hidden = true;
    get("#feedback").hidden = true;
  }
  controls.transition(screen);
  ui.dataset.screen = screen;
  ui.dataset.mode = mode;
  ui.classList.toggle("finale", view.stadium);
  get("#phone-menu").hidden = screen !== "mainMenu";
  get("#phone-garage").hidden = screen !== "garage";
  if (screen === "garage") renderGarage(view.garage);
  get("#pit-stop").hidden = screen !== "playing" || view.stadium;
  get("#phone-drive").hidden = !driving(screen);
  get("#phone-pause").hidden = screen !== "paused";
  get("#phone-results").hidden = screen !== "results";
  get(".tools").hidden = !["mainMenu", "paused"].includes(screen);
  toggleIcon(get('[data-action="mute"]'), muted ? "Unmute sound" : "Mute sound", muted ? "silent" : "sound");
  if (screen === "mainMenu") {
    text(get("#label-track"), view.label);
    for (const field of ["track", "rider", "machine"]) text(get("#value-" + field), view[field]);
    text(get("#signature-name"), view.signature);
    for (const meter of ui.querySelectorAll("#phone-menu .stats i")) {
      const rating = view.ratings[meter.id.slice(5)];
      meter.style.setProperty("--rating", rating);
      meter.setAttribute("aria-label", rating + " out of 5");
    }
    const start = get('[data-action="start"]');
    start.disabled = view.loading;
    text(start.querySelector("span"), view.loading ? "Loading…" : view.start);
    get('[data-action="freeRunIsland"]').hidden = view.loading || mode === "free_run";
    get('[data-action="cancelStart"]').hidden = !view.loading;
  }
  if (screen === "paused") {
    text(get("#pause-location"), view.track + "  ·  " + view.machine);
    for (const b of ui.querySelectorAll(".free")) b.hidden = mode !== "free_run";
    get('[data-action="stadium"]').hidden = mode !== "city_trial" || view.stadium;
    const garage = get('#phone-pause [data-action="garage"]');
    garage.hidden = view.stadium;
    garage.classList.toggle("wide", mode === "air_ride");
    const hubs = get("#warps");
    hubs.replaceChildren();
    view.hubs?.forEach(([name, visited], i) => {
      const choice = document.createElement("button");
      choice.dataset.hub = i;
      choice.classList.toggle("visited", visited);
      text(choice, name);
      hubs.append(choice);
    });
  }
  if (view.results) renderPodium(view.results);

  current = view;
}

function setAction(key, label, muted) {
  const button = get('[data-control="' + key + '"]');
  button.classList.toggle("cooling", muted);
  text(button.querySelector("span"), label);
}

function instruments(view) {
  const { airborne, countdown, status, banner } = view;
  text(get("#primary"), view.primary);
  text(get("#secondary"), view.secondary || "");
  text(get("#rank"), view.badge || "");
  text(get("#speed"), view.speed);
  text(get("#motion"), status);
  text(get("#flight-note"), airborne ? view.landing : "");
  get("#gauges").classList.toggle("boost", status === "Boost");
  const energy = get(".energy");
  energy.classList.toggle("glide", airborne);
  energy.style.setProperty("--fill", airborne ? view.glide : view.charge);
  get('[data-control="charge"]').style.setProperty("--charge", view.charge * 360 + "deg");
  setAction("charge", airborne ? "Level" : controls.held.charge ? "Release" : "Charge", false);
  setAction("spin", "Spin", !view.spin);
  setAction("signature", view.special > 0 ? Math.ceil(view.special) + "s" : "Special", view.special > 0);
  const pit = get("#pit-stop");
  pit.classList.toggle("nearby", Boolean(view.parked));
  text(pit.lastElementChild, view.parked || "Garage");
  const prompt = view.parked ? "Garage, trade for " + view.parked : "Garage";
  if (pit.getAttribute("aria-label") !== prompt) {
    pit.setAttribute("aria-label", prompt);
    pit.firstElementChild.outerHTML = icon(view.parked ? "swap" : "garage");
  }
  const item = get('[data-control="ability"]');
  item.hidden = !view.item;
  if (view.item) {
    item.setAttribute("aria-label", "Use " + view.item.replaceAll("_", " "));
    setAction("ability", view.cooldown > 0 ? Math.ceil(view.cooldown) + "s" : "Item", view.cooldown > 0);
  }
  const cue = countdown || (performance.now() < goUntil ? "GO!" : "");
  if (cue !== lastCount) {
    const node = get("#race-cue");
    node.hidden = !cue;
    text(node, cue);
    node.classList.toggle("go", !countdown);
    if (cue && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      node.animate([{ scale: 1.3, opacity: 0.5 }, { scale: 1, opacity: 1 }], { duration: 150 });
    }
    lastCount = cue;
  }
  const note = get("#feedback");
  note.hidden = !banner || !!cue;
  if (!note.hidden) {
    const [title, detail, opacity, rgb] = banner;
    text(note.firstElementChild, title);
    text(note.lastElementChild, detail);
    note.style.opacity = opacity;
    note.style.setProperty("--accent", "rgb(" + rgb.map(c => Math.round(c * 255)).join(",") + ")");
  }
}

export function show(message) {
  const view = JSON.parse(message);
  if (view.screen) renderScreen(view);
  else if (current && driving(current.screen)) instruments(view);
}
