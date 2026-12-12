// Run with node --test tools/mobile_controls.test.mjs (Node 22.7+).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { Controls, FrameBudget, renderScale } from "../web/controls.js";

const device = readFileSync(new URL("../web/device.js", import.meta.url), "utf8");
function preferTouch(override, coarse, touchPoints, width, height) {
  let touch;
  const classList = {
    toggle(name, value) {
      assert.equal(name, "touch");
      touch = value;
    },
  };
  runInNewContext(device, {
    URLSearchParams,
    location: { search: override == null ? "" : "?touch=" + override },
    matchMedia: () => ({ matches: coarse }),
    navigator: { maxTouchPoints: touchPoints },
    innerWidth: width,
    innerHeight: height,
    document: { documentElement: { classList } },
  });
  return touch;
}

test("phones and tablets pick touch automatically, with explicit overrides on hybrids", () => {
  assert(preferTouch(null, true, 0, 844, 390));
  assert(preferTouch(null, false, 5, 390, 844));
  assert(preferTouch(null, false, 10, 1366, 1024));
  assert(!preferTouch(null, false, 0, 390, 844));
  assert(!preferTouch(null, false, 10, 1920, 1080));
  assert(!preferTouch("0", true, 5, 390, 844));
  assert(preferTouch("1", false, 0, 1920, 1080));
});

// Exercise the actual inline loader before executing either generated module.
const loader = readFileSync(new URL("./release_loader.html", import.meta.url), "utf8")
  .split("<script>")[1].split("</script>")[0];

function startDownload(touch, fetch) {
  const builds = {};
  for (const name of ["desktop", "touch"]) {
    builds[name] = {
      js: name + ".js", jsIntegrity: "js-" + name,
      wasm: name + ".wasm", wasmIntegrity: "wasm-" + name,
    };
  }
  const links = [];
  const document = {
    querySelector: () => ({ textContent: JSON.stringify(builds) }),
    documentElement: { classList: { contains: name => name === "touch" && touch } },
    createElement: () => ({}),
    head: { append: link => links.push(link) },
  };
  const engine = runInNewContext(loader + "\nengine", { document, fetch });
  return { engine, links };
}

test("each device requests a single matching engine and passes its response through", async () => {
  for (const name of ["touch", "desktop"]) {
    const calls = [];
    const response = { ok: true };
    const { engine, links } = startDownload(name === "touch", async (url, options) => {
      calls.push([url, options.integrity]);
      return response;
    });
    assert.equal(await engine.download, response);
    assert.deepEqual(calls, [[name + ".wasm", "wasm-" + name]]);
    assert.equal(engine.js, name + ".js");
    assert.equal(links.length, 1);
    assert.equal(links[0].href, engine.js);
    assert.equal(links[0].integrity, "js-" + name);
  }
});

test("an HTTP error or rejected download reaches the reload path", async () => {
  for (const fetch of [async () => ({ ok: false }), async () => { throw new Error("offline"); }]) {
    const { engine } = startDownload(true, fetch);
    assert.equal(await engine.download, null);
  }
});

function ride() {
  const controls = new Controls();
  controls.transition("playing");
  controls.read();
  return controls;
}
const read = controls => JSON.parse(controls.read());

test("one thumb can steer and pitch while another charges and releases", () => {
  const controls = ride();
  assert(controls.start(11, "stick"));
  assert(controls.start(22, "charge"));
  controls.move(11, -3, 4);
  assert.deepEqual(read(controls).input, { x: -0.6, y: 0.8, charge: true });
  assert.equal(controls.read(), undefined);
  controls.end(22);
  controls.end(22, true); // lostpointercapture after pointerup
  assert.deepEqual(read(controls).input, { x: -0.6, y: 0.8, charge: false, release: true });
  controls.end(11);
  assert.equal(read(controls).input.x, 0);
  assert.equal(controls.read(), undefined);
});

test("no second owner, stuck button, or boost on cancellation", () => {
  const controls = ride();
  assert(controls.start(0, "charge"));
  assert(!controls.start(1, "charge"));
  assert(!controls.start(0, "spin"));
  controls.end(1);
  assert(read(controls).input.charge);
  controls.end(0, true);
  const { input } = read(controls);
  assert(!input.charge && !input.release);
  controls.start(0, "charge");
  controls.start(1, "stick");
  controls.move(1, 0.7, -0.2);
  controls.cancel();
  assert.equal(controls.owners.size, 0);
  assert.deepEqual(read(controls).input, { x: 0, y: 0, charge: false });
});

test("a re-press before the next sample supersedes an old release", () => {
  const controls = ride();
  controls.start(30, "charge");
  controls.end(30);
  controls.start(31, "charge");
  const { input } = read(controls);
  assert(input.charge && !input.release);
});

test("fast taps latch for one sample, across concurrent holds", () => {
  const controls = ride();
  controls.start(4, "charge");
  for (const key of ["ability", "spin", "signature"]) {
    controls.start(9, key);
    controls.end(9);
  }
  const { input } = read(controls);
  assert(input.spin && input.ability && input.signature && input.charge);
  controls.move(33, 1, 1);
  assert.equal(controls.read(), undefined);
  controls.end(4);
  assert(!read(controls).input.spin);
});

test("only the countdown-to-race transition preserves held input", () => {
  const controls = new Controls();
  assert(!controls.start(1, "charge"));
  controls.command({ menu: "trackNext" });
  controls.command({ menu: "start" });
  assert.deepEqual(read(controls).actions, [{ menu: "trackNext" }, { menu: "start" }]);
  controls.transition("countdown");
  controls.start(3, "stick");
  controls.move(3, 0.82, -0.25);
  controls.transition("playing");
  assert.equal(read(controls).input.x, 0.82);
  controls.transition("paused");
  assert.equal(read(controls).input.x, 0);
  assert(!controls.start(4, "spin"));
  controls.command({ warp: 5 });
  controls.transition("results");
  assert.deepEqual(read(controls).actions, []);
});

test("backing resolution respects high-DPI, rotates symmetrically and never upscales", () => {
  for (const [width, height, ratio] of [[320,568,2], [390,844,3], [412,915,2.625], [2048,1536,2], [800,360,1]]) {
    let previous = 0;
    for (const level of [0,1,2,3]) {
      const k = renderScale(level, width, height, ratio);
      assert(k > 0 && k >= previous && k <= 1);
      assert.equal(k, renderScale(level, height, width, ratio));
      const pixels = width * height * (k * ratio) ** 2;
      assert(pixels <= [425000, 650000, 1000000, 1550000][level] + 0.01);
      previous = k;
    }
  }
});

test("adaptive quality ignores a hitch, drops under sustained load and recovers slowly", () => {
  const quality = new FrameBudget();
  let now = 100;
  function frames(n, ms) {
    for (let i = 0; i < n; i++) quality.tick(now += ms);
  }
  frames(30, 16);
  frames(1, 900);
  frames(55, 16);
  assert.equal(quality.level, 2);
  frames(60, 55);
  assert.equal(quality.level, 1);
  frames(61, 55);
  assert.equal(quality.level, 0);
  frames(200, 16);
  assert.equal(quality.level, 0);
  frames(600, 16);
  assert.equal(quality.level, 2);
  quality.select("battery");
  frames(500, 16);
  assert.equal(quality.level, 0);
  quality.select("sharp");
  frames(100, 50);
  assert.equal(quality.level, 3);
});

test("alternating long and short frames quickly switch to battery resolution", () => {
  const quality = new FrameBudget();
  let now = 0;
  const tick = ms => quality.tick(now += ms);
  tick(0);
  for (const dt of [670, 11, 16, 115, 16, 17]) assert.equal(tick(dt), false);
  assert.equal(quality.level, 2);
  for (const dt of [346, 12, 298, 9, 260]) assert.equal(tick(dt), false);
  assert(tick(8));
  assert.equal(quality.level, 0);
  quality.select("sharp");
  for (let i = 0; i < 25; i++) assert.equal(tick(210), false);
  assert.equal(quality.level, 3);
});

test("opening the garage cancels both thumbs and keeps a tap to equip after preview", () => {
  const controls = ride();
  controls.start(1, "stick");
  controls.move(1, -0.9, 0);
  controls.start(2, "charge");
  controls.cancel();
  controls.command({ garage: "open" });
  assert.deepEqual(read(controls), {
    screen: "playing", input: { x: 0, y: 0, charge: false }, actions: [{ garage: "open" }],
  });
  controls.transition("garage");
  assert.equal(controls.end(2), undefined);
  assert(!controls.start(3, "charge"));
  controls.command({ garage: { pick: 3 } });
  controls.command({ garage: "equip" });
  const packet = read(controls);
  assert.equal(packet.screen, "garage");
  assert.deepEqual(packet.actions, [{ garage: { pick: 3 } }, { garage: "equip" }]);
  controls.transition("playing");
  assert.deepEqual(read(controls).input, { x: 0, y: 0, charge: false });
  assert.equal(controls.read(), undefined);
});
