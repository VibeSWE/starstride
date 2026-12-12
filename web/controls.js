// The simulation polls once per rendered frame. Keep one latest position per
// thumb, and latch momentary taps so a short press survives a slow frame.
export const driving = screen => screen === "playing" || screen === "countdown";

// A tablet with a mouse may report a fine primary pointer. Avoid
// switching ordinary desktop browsers just because the window is small.
export function preferTouch(override, coarse, touchPoints, width, height) {
  if (override === "1" || override === "0") return override === "1";
  return coarse || (touchPoints > 0 && Math.min(width, height) <= 1024);
}

const neutral = () => ({ x: 0, y: 0, charge: false, garage: false });
const activeControls = new Set(["stick", "charge", "garage", "spin", "signature", "ability"]);

export class Controls {
  owners = new Map();
  held = neutral();
  edges = {};
  actions = [];
  screen = "mainMenu";
  dirty = false;

  transition(next) {
    if (next === this.screen) return;
    // Holding the stick before "GO" lets you steer on the first tick.
    if (!(this.screen === "countdown" && next === "playing")) this.cancel();
    this.screen = next;
  }

  command(action) {
    if (this.actions.length < 16) this.actions.push(action);
    this.dirty = true;
  }

  start(id, key) {
    if (!driving(this.screen) || !activeControls.has(key) || this.owners.has(id)) return false;
    for (const taken of this.owners.values()) if (taken === key) return false;
    this.owners.set(id, key);
    if (key === "charge" || key === "garage") {
      this.held[key] = true;
      if (key === "charge") delete this.edges.release;
    } else if (key !== "stick") {
      this.edges[key] = true;
    }
    this.dirty = true;
    return true;
  }

  move(id, x, y) {
    if (this.owners.get(id) !== "stick") return;
    const distance = Math.max(1, Math.hypot(x, y));
    this.held.x = Math.round(x / distance * 1000) / 1000;
    this.held.y = Math.round(y / distance * 1000) / 1000;
    this.dirty = true;
  }

  end(id, cancelled = false) {
    const key = this.owners.get(id);
    if (!key) return;
    this.owners.delete(id);
    if (key === "stick") {
      this.held.x = this.held.y = 0;
    } else if (key === "charge" || key === "garage") {
      this.held[key] = false;
      if (key === "charge" && !cancelled) this.edges.release = true;
    }
    this.dirty = true;
    return key;
  }

  cancel() {
    this.owners.clear();
    this.held = neutral();
    this.edges = {};
    this.actions = [];
    this.dirty = true;
  }

  read() {
    if (!this.dirty) return;
    const result = JSON.stringify({
      screen: this.screen, input: { ...this.held, ...this.edges }, actions: this.actions,
    });
    this.dirty = false;
    this.actions = [];
    this.edges = {};
    return result;
  }
}

// Pixel budgets apply to the WebGL surface only. Menus, labels and controls
// always render at the device's native resolution.
export const profiles = [
  { scale: 0.85, pixels: 425000 },
  { scale: 1.1, pixels: 650000 },
  { scale: 1.55, pixels: 1000000 },
  { scale: 2, pixels: 1550000 },
];

export function renderScale(level, width, height, ratio) {
  const { scale, pixels } = profiles[level];
  return Math.min(1, scale / ratio, Math.sqrt(pixels / Math.max(1, width * height)) / ratio);
}

export class FrameBudget {
  level = 2;
  mode = "auto";

  constructor() {
    this.reset();
  }

  reset() {
    this.last = null;
    this.frames = 0;
    this.total = 0;
    this.slow = 0;
    this.fast = 0;
    this.stalls = 0;
    this.samples = 0;
  }

  select(mode) {
    this.mode = mode;
    this.level = mode === "sharp" ? 3 : mode === "battery" ? 0 : 2;
    this.reset();
  }

  tick(now) {
    if (this.mode !== "auto") return false;
    const last = this.last;
    this.last = now;
    if (last === null || now <= last) return false;
    const dt = now - last;
    // A device presenting fewer than about 12 frames/s shouldn't spend
    // several seconds struggling through two full averaging periods. A
    // single load hitch or a pair of shader stalls must not trigger this.
    this.samples++;
    if (dt >= 80) this.stalls++;
    if (this.samples === 6) {
      if (this.stalls >= 3 && this.level > 0) {
        this.level = 0;
        this.reset();
        return true;
      }
      this.samples = this.stalls = 0;
    }
    // Ignore one-off shader compilation and tab-switch stalls. Recover
    // detail more slowly than we shed it to avoid visible oscillation.
    this.total += Math.min(100, dt);
    this.frames++;
    if (this.total < 1100) return false;
    const average = this.total / this.frames;
    this.total = this.frames = 0;
    this.slow = average > 36 ? this.slow + 1 : 0;
    this.fast = average < 21 ? this.fast + 1 : 0;
    if (this.slow >= 2 && this.level > 0) this.level--;
    else if (this.fast >= 5 && this.level < 2) this.level++;
    else return false;
    this.reset();
    return true;
  }
}
