// Static artwork for Starstride's touch deck. All game strings are supplied
// separately via textContent, including authored track and character names.
const symbols = {
  arrow: '<path d="M15.5 5 8 12l7.5 7" stroke-width="3.5"/>',
  play: '<path d="M5 3v18l15-9z" fill="currentColor"/>',
  pause: '<path d="M8 5v14m8-14v14" stroke-width="4.5"/>',
  expand: '<path d="M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6"/>',
  shrink: '<path d="M4 10h6V4m4 0v6h6M4 14h6v6m4 0v-6h6"/>',
  sound: '<path d="M3 9h4l5-4v14l-5-4H3z" fill="currentColor"/><path d="M16 8q4 4 0 8m3-11q7 7 0 14"/>',
  silent: '<path d="M3 9h4l5-4v14l-5-4H3z" fill="currentColor"/><path d="m16 9 6 6m-6 0 6-6"/>',
  help: '<circle cx="12" cy="12" r="9.5"/><path d="M9 9a3.2 3.2 0 1 1 5.2 2.6Q12 13 12 14m0 3v.1"/>',
  close: '<path d="m5 5 14 14M5 19 19 5" stroke-width="3.3"/>',
  retry: '<path d="M4 12a8 8 0 1 0 3-6L4 9m0-6v6h6"/>',
  home: '<path d="m2 11 10-8 10 8m-17-1v11h5v-7h4v7h5V10"/>',
  garage: '<path d="M2 9 12 3l10 6v12H2zM6 21V10h12v11M6 14h12M6 18h12"/>',
  check: '<path d="m4 12 5 5L20 6" stroke-width="3.5"/>',
  swap: '<path d="M3 8h17l-5-5M21 16H4l5 5"/>',
  pin: '<path d="M20 10q0 4-8 12-8-8-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="2.8"/>',
  special: '<path fill="currentColor" stroke-width="1.2" d="m12 1 3.2 7 7.6 1-5.5 5.4 1.3 7.5-6.6-3.6-6.6 3.6 1.3-7.5L1.2 9l7.6-1z"/>',
  charge: '<path fill="currentColor" stroke="none" d="M1 14 12 3l11 11v6L12 9 1 20zm4 6 7-7 7 7v4l-7-6-7 6z"/>',
  spin: '<path d="M5 8c3-6 13-7 16 1 2 6-4 11-10 9-5-1-5-7-1-8 2-1 4 0 4 2"/><path d="M3 13c-1 7 8 12 15 7"/>',
  item: '<path d="m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10"/>',
  wing: '<path d="M2 5h20l-5 5h-6l-2 3h7l-7 6H5v-8z" fill="currentColor" stroke-width="1.4"/>',
};

export function icon(name) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.3">${symbols[name]}</svg>`;
}

function tool(action, name, label) {
  return `<button type="button" class="round tool" data-action="${action}" aria-label="${label}">${icon(name)}</button>`;
}

function button(action, name, label, style = "") {
  return `<button type="button" class="cta ${style}" data-action="${action}">${icon(name)}<span>${label}</span></button>`;
}

function option(role, label, field, extra = "") {
  return `<div class="selector ${role}">
    <button data-menu="${role}Prev" aria-label="Previous ${label}">${icon("arrow")}</button>
    <div><small id="label-${role}">${field}</small><strong id="value-${role}"></strong>${extra}</div>
    <button data-menu="${role}Next" aria-label="Next ${label}">${icon("arrow")}</button>
  </div>`;
}

const stats = ["speed", "handling", "boost", "glide"];
const comparisons = [...stats, "acceleration", "charge"].map(s =>
  `<div data-stat="${s}"><b>${s === "acceleration" ? "Accel" : s}</b><i></i><em></em></div>`).join("");
const ratings = stats.map(s => `<div><b>${s}</b><i id="stat-${s}"></i></div>`).join("");

function pad(control, symbol, label, title) {
  return `<button type="button" class="round pad" data-control="${control}" aria-label="${title}">
    ${icon(symbol)}<span>${label}</span>
  </button>`;
}

export const markup = `
<section id="phone-menu" class="screen" aria-label="Choose your ride" hidden>
  <div class="showroom">
    <img src="assets/ui/starstride_logo.png" alt="Starstride" draggable="false">
    <div class="pit-tools">
      ${button("garage", "garage", "Garage", "mint")}
      <button id="tip" data-action="help" aria-label="How to ride">${icon("help")}<span>Hold to charge. Release to boost!</span></button>
    </div>
  </div>
  <div class="selector-list" aria-live="polite">
    ${option("track", "course", "Air Ride")}
    ${option("rider", "rider", "Rider", '<em id="signature-name"></em>')}
    ${option("machine", "machine", "Machine", '<div class="stats">'+ratings+'</div>')}
    <div class="starts">
      ${button("start", "play", "Play race", "gold")}
      ${button("freeRunIsland", "wing", "Free run", "mint")}
      ${button("cancelStart", "close", "Cancel", "mint")}
    </div>
  </div>
</section>
<section id="phone-garage" class="screen" aria-label="Garage" hidden>
  <header>
    <button class="round" data-garage="back" aria-label="Back without changing rides">${icon("arrow")}</button>
    <h1>Garage</h1>
  </header>
  <div class="ride-name" aria-live="polite">
    <small id="ride-class"></small><h2 id="ride-title"></h2><p id="ride-tagline"></p>
  </div>
  <div class="hangar">
    <div id="ride-options" role="group" aria-label="Preview a ride"></div>
    <div class="comparison">
      <strong id="compare-title"></strong>
      <div id="ride-stats" class="stats">${comparisons}</div>
    </div>
    <button class="cta gold" data-garage="equip">${icon("check")}<span></span></button>
  </div>
</section>
<section id="phone-drive" class="screen" aria-label="Driving controls" hidden>
  <div id="left-score" class="stamp"><strong id="primary"></strong><small id="secondary"></small></div>
  <div id="right-score"><strong id="rank" class="stamp"></strong>${tool("pause", "pause", "Pause")}</div>
  <div id="race-cue" role="status"></div>
  <div id="feedback" role="status"><strong></strong><small></small></div>
  <button id="pit-stop" class="stamp" data-action="garage" hidden>${icon("garage")}<span>Garage</span></button>
  <div id="steer" data-control="stick" aria-label="Drag to steer and pitch" role="group">
    <div class="compass">${icon("arrow").repeat(4)}<i id="stick"></i></div>
  </div>
  <div id="gauges">
    <div id="flight-note"></div>
    <div class="velocity">
      <strong id="speed">0</strong><div><small id="motion"></small><b>km/h</b></div>
    </div>
    <div class="energy"><i></i></div>
  </div>
  <div id="actions">
    ${pad("charge", "charge", "Charge", "Hold to charge or level, release to boost")}
    ${pad("spin", "spin", "Spin", "Quick spin")}
    ${pad("signature", "special", "Special", "Rider special")}
    ${pad("ability", "item", "Item", "Use item")}
  </div>
</section>
<section class="shade" id="phone-pause" aria-label="Paused" hidden>
  <div class="panel">
    <h1>Paused</h1><p id="pause-location"></p>
    <div class="rows">
      ${button("resume", "play", "Resume", "gold wide")}
      ${button("warps", "pin", "Warp", "mint free")}
      ${button("garage", "garage", "Garage", "mint")}
      ${button("respawn", "retry", "Respawn", "mint free wide")}
      ${button("stadium", "special", "Stadium finale", "mint")}
      ${button("restart", "retry", "Restart")}
      ${button("mainMenu", "home", "Menu")}
    </div>
    <div class="utilities">
      <button data-action="help">${icon("help")}Controls</button>
      <label>Graphics<select aria-label="Graphics quality" id="quality">
        <option value="auto">Auto</option><option value="battery">Battery</option><option value="sharp">Sharp</option>
      </select></label>
    </div>
  </div>
</section>
<section class="shade" id="phone-results" aria-label="Results" hidden>
  <div class="panel">
    <h1 id="finish"></h1><p id="result-course"></p>
    <ol id="podium"></ol><p id="result-stats"></p>
    <div class="rows">${button("restart", "retry", "Again", "gold")}${button("mainMenu", "home", "Menu")}</div>
  </div>
</section>
<div class="tools">
  ${tool("mute", "sound", "Mute sound")}${tool("expand", "expand", "Fullscreen")}
</div>
<section id="sheet" class="shade" role="dialog" aria-modal="true" aria-labelledby="sheet-title" hidden>
  <div class="panel">
    <div class="sheet-title"><h1 id="sheet-title"></h1>${tool("dismiss", "close", "Close")}</div>
    <div id="warps"></div>
    <dl id="help">
      <dt>Steer</dt><dd>Drag the blue stick left or right. Pull down to extend a glide, or push up to dive.</dd>
      <dt>Charge</dt><dd>Hold the gold button to drift and brake, then release to boost. Hold in the air to level out.</dd>
      <dt>Spin</dt><dd>Tap to spin into a rival or break a crate.</dd>
      <dt>Special</dt><dd>Tap the star for your rider’s move. Use the box when you’re carrying an item.</dd>
      <dt>Garage</dt><dd>Tap a ride to preview it, then equip it. Near a parked ride, trade to leave your old one in its place.</dd>
      <dt>Island</dt><dd>Pause in Free Run to warp to another part of the island.</dd>
    </dl>
  </div>
</section>`;
