# Starstride Machine Speed & Flight Comparison

A field reference comparing all **8 Starstride hover machines** (`assets/data/machines.json`) and **7 riders** (`assets/data/characters.json`) across top speed, cruise pace, finite flight endurance, and **1,600 m Sunport Mega Island** traversal.

---

## 1. Speed Envelope & Finite Flight Endurance

All speeds convert simulation meters per second directly to real-world **`km/h` (`m/s × 3.6`)**. Across the roster, base cruising spans **108–144 km/h**, full-charge top speeds span **194–266 km/h**, and finite glide endurance (`max_glide_secs`) spans **2.2 s to 9.5 s** — a **4.3× gap** between ground bruisers and dedicated gliders.

### Top Speed vs. Cruise Speed (`km/h`)

Bars show **Top Speed (`max_speed`)**; the overlaid line shows **Cruise Speed (`cruise_speed`)**.

```mermaid
xychart-beta
    title "Machine Speed Envelope: Top Speed (bars) vs. Cruise Speed (line) in km/h"
    x-axis ["Shadow Dart", "Turbo Wedge", "Anvil Cruiser", "Jet Skimmer", "Comet Star", "Sky Chariot", "Swerve Blade", "Zephyr Wing"]
    y-axis "Speed (km/h)" 0 --> 280
    bar [266.4, 244.8, 223.2, 216.0, 208.8, 205.2, 198.0, 194.4]
    line [144.0, 136.8, 129.6, 126.0, 122.4, 118.8, 115.2, 108.0]
```

### Finite Flight Endurance (`max_glide_secs`)

Every machine has a finite airborne glide budget before lift tapers off, keeping ramps, thermals, and Sky Boost Rings meaningful instead of letting gliders camp indefinitely at ceiling altitude.

```mermaid
xychart-beta
    title "Finite Flight Endurance Across All 8 Machines (max_glide_secs)"
    x-axis ["Anvil Cruiser", "Turbo Wedge", "Jet Skimmer", "Shadow Dart", "Swerve Blade", "Comet Star", "Sky Chariot", "Zephyr Wing"]
    y-axis "Max Glide Endurance (s)" 0 --> 10
    bar [2.2, 3.0, 3.4, 4.2, 5.0, 5.5, 8.0, 9.5]
```

### Complete Machine Telemetry

| Machine | Archetype | Cruise (`km/h` / `m/s`) | Top Speed (`km/h` / `m/s`) | Boost Impulse | Full Charge | Drift Turn | Max Glide | Lift Cap | Stall Ratio | Weight | 1,600 m Crossing* |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Shadow Dart** | Top Speed | 144.0 / 40.0 | **266.4** / 74.0 | +108.0 km/h | 1.18 s | 3.4 rad/s | 4.2 s | 74% | 0.62 | 0.90 | 22–40 s |
| **Turbo Wedge** | Drift Boost | 136.8 / 38.0 | **244.8** / 68.0 | **+122.4 km/h** | 0.74 s | 4.5 rad/s | 3.0 s | 65% | 0.65 | 1.25 | 24–42 s |
| **Anvil Cruiser** | Heavy | 129.6 / 36.0 | **223.2** / 62.0 | +100.8 km/h | 1.25 s | 3.1 rad/s | **2.2 s** | 56% | 0.70 | **1.60** | 26–44 s |
| **Jet Skimmer** | Sprinter | 126.0 / 35.0 | **216.0** / 60.0 | +79.2 km/h | **0.63 s** | 3.6 rad/s | 3.4 s | 68% | 0.60 | 1.10 | 27–46 s |
| **Comet Star** | Balanced | 122.4 / 34.0 | **208.8** / 58.0 | +93.6 km/h | 1.05 s | 3.8 rad/s | 5.5 s | 80% | 0.54 | 1.00 | 28–47 s |
| **Sky Chariot** | Soarer | 118.8 / 33.0 | **205.2** / 57.0 | +97.2 km/h | 1.11 s | 3.3 rad/s | **8.0 s** | 90% | 0.48 | 1.35 | 28–48 s |
| **Swerve Blade** | Handling | 115.2 / 32.0 | **198.0** / 55.0 | +86.4 km/h | 0.83 s | **5.2 rad/s** | 5.0 s | 78% | 0.52 | 0.85 | 29–50 s |
| **Zephyr Wing** | Glider | 108.0 / 30.0 | **194.4** / 54.0 | +82.8 km/h | 0.91 s | 4.2 rad/s | **9.5 s** | **93%** | **0.44** | **0.75** | 30–53 s |

*\*Theoretical 1,600 m straight-line window: lower bound = sustained top speed; upper bound = uninterrupted cruise speed. Real City Trial runs with charge-boost chaining typically land between **25 and 45 seconds** end-to-end.*

### How Finite Flight Tunes Machine Identity

Three flight parameters separate dedicated gliders from road racers:

1. **Flight Endurance (`max_glide_secs`)**: Sets how long a machine sustains active glide lift after leaving a ramp or ledge — from **Anvil Cruiser (2.2 s)** short hops to **Sky Chariot (8.0 s)** and **Zephyr Wing (9.5 s)** cross-biome sails.
2. **Lift Cap (`glide_lift_cap_ratio`)**: Caps maximum aerodynamic lift as a fraction of gravity (`56%` on Anvil Cruiser vs. `90–93%` on Sky Chariot and Zephyr Wing), so stock machines always settle gracefully unless carried by a thermal, wind tunnel, or signature lift pulse.
3. **Stall Floor (`stall_speed_ratio`)**: Defines how slow a machine can nose-up before losing lift. **Zephyr Wing (`0.44`, 47.5 km/h)** and **Sky Chariot (`0.48`, 57.0 km/h)** stay controllable at slow approach speeds for rooftop and Citadel landings, whereas **Anvil Cruiser (`0.70`, 90.7 km/h)** drops like a stone if it bleeds airspeed.

---

## 2. Rider × Machine Synergy Guide (1,600 m Mega Island)

Each rider applies subtle stat multipliers (`assets/data/characters.json`) plus a unique **signature ability**. Choosing the right combo turns Sunport Mega Island's districts, thermals, and box clusters into tailor-made playgrounds.

### Signature Pairings

| Pairing | Role on the Mega Island | Why It Clicks | Best Districts & Routes |
|---|---|---|---|
| **Mr. Flying Jelly Bean + Sky Chariot** | **Agile Thermal Soaring** | Combines Sky Chariot's **8.0 s** glide, **90% lift cap**, and **1.35 heavy stability** with Jelly Bean's `+7%` glide, `+3%` boost, and **`sugar_flutter`** (+7.5 m/s airborne wing pulse on a crisp **1.5 s cooldown**). Cancels descent mid-air to hop between thermals without getting tossed around by gusts. | Magma Volcano chimney thermal, World Tree updraft, Meadow Windmills, Cloud Islets |
| **Nimba + Zephyr Wing** | **Longest Sky Citadel Glides** | Maximum stock airtime in the game: **9.5 s** endurance, **93% lift cap**, **0.44 stall ratio**, and Nimba's `+8%` glide (`21.06 m/s²` base lift vs. `21.0 m/s²` gravity). **`updraft`** (+11.0 m/s vertical launch) works even from flat ground, letting Nimba turn any ridge into a Sky Citadel approach. | Floating Sky Citadel (Y = 165 m), Spire-to-Lighthouse ring chain, Frostpeak Ski Jump |
| **Vesper + Shadow Dart** | **266+ km/h Grand Freeway Sprints** | Vesper's `+5%` speed multiplier pushes Shadow Dart's **266.4 km/h** base ceiling to **279.7 km/h** (and **151.2 km/h** cruise). Because Shadow Dart has the widest turn radius (`1.6 rad/s`), **`phase_dash`** (6 m forward blink + 0.5 s intangibility) lets Vesper thread intersections and oncoming hazards without braking. | Grand Freeway loops, Sunport Downtown straightaways, Harbor-to-Downtown coastal run |
| **Blitz + Turbo Wedge** | **Quick-Charge Box Smashing** | Turbo Wedge pairs the roster's biggest boost impulse (**+122.4 km/h**) with a fast **0.74 s** charge and sharp **4.5 rad/s** drift carve. Blitz amplifies that burst (`+8%` boost → **+132.2 km/h**, `+2%` speed) and chains **`afterburner`** (+6 m/s instant kick + 8 m/s buff) to plow through dense box alleys and cracked secret walls. | Sunport Downtown plazas, Turbo Bunker underpass, Redrock Boomtown box clusters |
| **Bolder + Anvil Cruiser** | **Heavy City Trial Combat** | The undisputed bruiser: Anvil Cruiser's **1.60** weight climbs to **1.76** with Bolder (`+10%` weight, `+3%` speed → **229.9 km/h** top speed). Low **2.2 s** hops keep Bolder glued to the pavement, while **`ground_pound`** (-24 m/s slam) converts every small ramp into an instant landing shockwave for contested item drops. | Downtown demolition skirmishes, Forge Hangar rim, Harbor Drydock & secret wall breaches |
| **Tock + Jet Skimmer** | **Rapid-Fire Micro-Boost Farming** | Jet Skimmer leads the roster in acceleration (`36.0 m/s²`) and charge speed (**0.63 s** full charge). Tock's `+8%` charge drops that to **0.58 s**, and **`overclock`** (`1.6×` charge rate for 4 s) turns stop-and-go box routes into a blur of near-instant micro-boosts. | Harbor Drydock, Ice Chalet, tight multi-box loot loops |
| **Pip + Comet Star** *(or Swerve Blade)* | **All-Rounder / Hairpin Specialist** | Pip's balanced `+3%` charge and `+2%` turn rate paired with **`star_spark`** (+35% instant charge) smooths out Comet Star's already forgiving **208.8 km/h / 5.5 s** envelope. Swap Pip onto **Swerve Blade** (`5.30 rad/s` effective drift turn, **5.0 s** glide) to dominate technical switchbacks. | Full-island touring, Whisperwood trails, Crystal Cavern & Ice Chalet hairpins |

### Off-Meta Cross-Pairings Worth Trying

- **Tock + Turbo Wedge**: Drops Turbo Wedge's full charge from `0.74 s` to **`0.69 s`** (and under `0.45 s` during `overclock`), trading Blitz's raw boost ceiling for relentless charge-release spam on box-smashing circuits.
- **Mr. Flying Jelly Bean + Zephyr Wing**: Stacks `sugar_flutter` onto the **9.5 s** glider frame — sacrificing Sky Chariot's weight stability for unmatched slow-speed hover recovery around the orbiting Cloud Islets.
- **Vesper + Swerve Blade**: Uses Vesper's `+5%` speed (`207.9 km/h` top speed) to patch Swerve Blade's main weakness while preserving its ultra-tight `5.04 rad/s` drift carve for subterranean cavern routes.

### Where to Swap Mid-Run (Themed Garages)

| Need Mid-Match | Target Machine(s) | Garage Anchor |
|---|---|---|
| Sky Citadel climb or long glide | **Zephyr Wing**, **Sky Chariot** | Sky Vault Hangar, Root Vault, Harbor Drydock, Meadow Barn Hangar |
| Endgame freeway speed | **Shadow Dart**, **Turbo Wedge** | Turbo Bunker, Root Vault, Sunport Turntable Garage |
| Box-smashing & wall breaking | **Turbo Wedge**, **Anvil Cruiser** | Forge Hangar, Sunport Turntable Garage, Dusty Roundhouse |
| Tight canyon / glacier carving | **Swerve Blade**, **Jet Skimmer** | Ice Chalet, Dusty Roundhouse, Harbor Drydock |

---

## 3. Why the Kirby Air Ride Speed Feel Works on a 1,600 m Island

Starstride models its pacing directly on the **Kirby Air Ride** one-button hover-racer loop: machines **auto-accelerate** toward cruise speed while holding the single action button brakes, carves a sharp drift, and builds boost charge — then releasing snaps the machine forward with a high-impulse surge.

### Real-Time Pacing at Mega Island Scale

On a **1,600 m diameter** island (roughly **10× the span / 100× the area** of a classic 160 m arena):

- **Cruising (`108–144 km/h` / `30–40 m/s`) feels readable and tactile.** You have enough reaction window to read minimap landmarks, line up garage turntables, spot cracked secret walls, and drift cleanly into alleys without clipping geometry.
- **Full-charge boosts (`194–266 km/h` / `54–74 m/s`) feel genuinely explosive.** Because every machine's top speed sits **60–85% above its cruise speed**, releasing a charged drift produces an unmistakable surge of velocity, camera momentum, and boost flash before natural drag gently bleeds speed back toward cruise.
- **End-to-end crossings take ~25–45 seconds on surface routes.** Crossing 1,600 m at pure cruise takes **40–53 s**, while actively chaining charge-boosts along open lanes trims that to roughly **25–35 s** (down to ~22 s theoretical flat-out on Shadow Dart). That window is fast enough to keep City Trial matches energetic, yet broad enough that every biome feels like a real destination rather than a single hallway.

### Macro Traversal: Breaking the 25–45 Second Floor

Because raw ground speed intentionally leaves the 1,600 m island feeling spacious, **fast players route through the island's macro traversal network** to slash travel times and chain momentum across biomes:

1. **8 Star Launch Cannons**: Ballistic cross-biome arcs connecting Downtown, Magma Volcano, Floating Sky Citadel, Redrock mesas, Whisperwood, Frostpeak, Harbor, and Meadows — bypassing terrain climbs in seconds.
2. **16 Aerial Sky Boost Rings**: Six aerial ring lines (volcano updraft, glacier ski jump, citadel-to-mesa dive, mesa-to-spire run, spire-to-lighthouse glide, and forest canopy) that inject mid-air speed bursts and sustain a **Flight Combo**, rewarding gliders and soarers that stay cleanly on-line.
3. **Express Grind Rails**: High-speed rail lines (such as the Redrock Gold Mine Grind Rails and urban/harbor connectors) that lock riders above ordinary cruise speed (`1.30×–1.45×` cruise) and preserve exit velocity onto straightaways or ramps.
4. **12 Lift & Wind Zones**: Super-thermals (Magma Volcano chimney, World Tree updraft), canyon wind tunnels, pulsing harbor geysers, and meadow windmill drafts that refresh altitude and turn finite `max_glide_secs` envelopes into linked cross-island sky highways.

Together, the **108–144 km/h** cruise floor, **194–266 km/h** charge-boost ceiling, **2.2–9.5 s** finite flight spectrum, and interconnected cannons, rings, and grind rails create the signature Air Ride rhythm: **punchy micro-control in every corner, and exhilarating macro-speed whenever you chain the island together.**
