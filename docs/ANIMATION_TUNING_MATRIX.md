# Starstride Animation State Machine & Tuning Matrix

A developer reference for Starstride's **15-state procedural animation, squash-and-stretch, secondary spring, audio, and VFX system**, grounded in `src/mechanics/flight.rs`, `assets/data/machines.json`, and `assets/data/characters.json`.

---

## 1. Full 15-State Animation Transition Graph

The state machine partitions all rider-and-machine motion into seven functional groups: **Ground Locomotion** (2), **Charge / Boost** (2), **Takeoff / Flight / Stall** (4), **Stunts** (2), **Cannon Launch** (1), **Landing Grades** (3), and **Signature Flourishes** (1).

```mermaid
stateDiagram-v2
    state "Idle Hover" as IdleHover
    state "Cruise Hover" as CruiseHover
    state "Charge Crouch" as ChargeCrouch
    state "Boost Release" as BoostRelease
    state "Takeoff Lift" as TakeoffLift
    state "Air Glide" as AirGlide
    state "Low Lift" as LowLift
    state "Stall Flutter" as StallFlutter
    state "Quick Spin" as QuickSpin
    state "Air Trick" as AirTrick
    state "Cannon Launch" as CannonLaunch
    state "Perfect Landing" as PerfectLanding
    state "Normal Landing" as NormalLanding
    state "Nose Bonk" as NoseBonk
    state "Signature Flourish" as SignatureFlourish

    [*] --> IdleHover

    %% Ground locomotion
    IdleHover --> CruiseHover : speed ≥ 4 m/s
    CruiseHover --> IdleHover : speed below 4 m/s
    IdleHover --> ChargeCrouch : action held
    CruiseHover --> ChargeCrouch : action held
    IdleHover --> QuickSpin : quick-spin input
    CruiseHover --> QuickSpin : quick-spin input
    IdleHover --> SignatureFlourish : signature cast
    CruiseHover --> SignatureFlourish : signature cast
    IdleHover --> TakeoffLift : ramp or updraft
    CruiseHover --> TakeoffLift : ramp or ledge drop
    CruiseHover --> BoostRelease : boost pad
    CruiseHover --> CannonLaunch : enter Star Cannon

    %% Charge and boost
    ChargeCrouch --> BoostRelease : release charge ≥ 0.12
    ChargeCrouch --> CruiseHover : release low charge
    ChargeCrouch --> IdleHover : release at standstill
    ChargeCrouch --> TakeoffLift : ramp or updraft
    ChargeCrouch --> CannonLaunch : enter Star Cannon
    BoostRelease --> CruiseHover : burst hold ends
    BoostRelease --> ChargeCrouch : action held
    BoostRelease --> TakeoffLift : ramp launch
    BoostRelease --> QuickSpin : quick-spin input
    BoostRelease --> SignatureFlourish : signature cast
    BoostRelease --> CannonLaunch : enter Star Cannon

    %% Takeoff, flight, and finite-energy stall
    TakeoffLift --> AirGlide : takeoff hold ends
    TakeoffLift --> AirTrick : stunt input or Sky Ring
    TakeoffLift --> SignatureFlourish : airborne signature
    TakeoffLift --> NormalLanding : short-hop touchdown
    AirGlide --> LowLift : energy ≤ 28% or slow airspeed
    AirGlide --> StallFlutter : deep stall or 14 s cap
    AirGlide --> AirTrick : stunt input or Sky Ring
    AirGlide --> QuickSpin : quick-spin input
    AirGlide --> SignatureFlourish : airborne signature
    AirGlide --> CannonLaunch : enter Star Cannon
    AirGlide --> PerfectLanding : touchdown slope ≤ 12°
    AirGlide --> NormalLanding : touchdown slope 12°–32°
    AirGlide --> NoseBonk : slope over 32° or nose-down
    LowLift --> AirGlide : Sky Ring +35% or updraft refill
    LowLift --> StallFlutter : energy ≤ 5% or half stall speed
    LowLift --> SignatureFlourish : airborne signature
    LowLift --> PerfectLanding : touchdown slope ≤ 12°
    LowLift --> NormalLanding : touchdown slope 12°–32°
    LowLift --> NoseBonk : slope over 32° or nose-down
    StallFlutter --> AirGlide : Sky Ring or updraft recovery
    StallFlutter --> SignatureFlourish : lift pulse recovery
    StallFlutter --> NormalLanding : level-out touchdown
    StallFlutter --> NoseBonk : steep stall impact

    %% Stunts
    QuickSpin --> CruiseHover : grounded spin ends
    QuickSpin --> AirGlide : airborne spin ends
    QuickSpin --> NormalLanding : touchdown mid-spin
    AirTrick --> AirGlide : trick hold ends
    AirTrick --> LowLift : trick ends low lift
    AirTrick --> PerfectLanding : aligned stunt touchdown ≤ 12°
    AirTrick --> NoseBonk : mistimed trick impact

    %% Cannon launch
    CannonLaunch --> AirGlide : ballistic apex release
    CannonLaunch --> AirTrick : mid-arc stunt input
    CannonLaunch --> PerfectLanding : aligned ramp catch
    CannonLaunch --> NormalLanding : ballistic touchdown

    %% Landing grades
    PerfectLanding --> BoostRelease : +12% speed burst handoff
    PerfectLanding --> CruiseHover : burst settled
    PerfectLanding --> ChargeCrouch : immediate action held
    NormalLanding --> CruiseHover : recovery ends
    NormalLanding --> IdleHover : low-speed settle
    NormalLanding --> ChargeCrouch : action held
    NoseBonk --> CruiseHover : 0.58× stumble ends
    NoseBonk --> IdleHover : stalled settle
    NoseBonk --> ChargeCrouch : cancel after lock

    %% Signature flourishes
    SignatureFlourish --> CruiseHover : grounded cast ends
    SignatureFlourish --> BoostRelease : Afterburner or StarSpark
    SignatureFlourish --> TakeoffLift : Updraft launch
    SignatureFlourish --> AirGlide : SugarFlutter or airborne cast
    SignatureFlourish --> NormalLanding : GroundPound impact
```

### Transition Priority Rules

When multiple triggers fire on the same simulation tick (`dt <= 0.05 s`), resolve state transitions in strict descending order:

1. **Cannon capture** (`CannonLaunch`) overrides ground and glide states on contact with a `star_cannon.glb` trigger.
2. **Touchdown grading** (`PerfectLanding` / `NormalLanding` / `NoseBonk`) fires on the first frame `grounded` flips `false -> true`.
3. **Finite-flight thresholds** (`LowLift` at `glide_energy <= 0.28` or `speed_ratio < 1.0`; `StallFlutter` at `glide_energy <= 0.05`, `speed_ratio <= 0.5`, or `airtime_secs >= 14.0`) emit edge-triggered cues once per crossing (`just_entered_low_lift`, `just_stalled`).
4. **Active inputs** (`SignatureFlourish`, `QuickSpin`, `AirTrick`, `ChargeCrouch`, `BoostRelease`) preempt passive locomotion (`IdleHover`, `CruiseHover`, `AirGlide`).

---

## 2. 15-State Parameter Tuning Matrix

All squash-and-stretch springs integrate against the core stiffness/damping baseline (`k = 170.0`, `c = 11.0`) with volume-preserving scale vectors `(sx, sy, sz)`. Secondary spring impulses drive rider accessories (scarf, cape, ears, antenna, wind-up key, top hat) and winged machine tips (`zephyr_wing`, `sky_chariot`).

| # | State | Group | Blend-In (ms) | Hold (ms) | Camera-Facing Silhouette Cue | Audio SFX Cue | VFX Mesh Cue | Secondary Spring Impulse |
|---:|---|---|---:|---:|---|---|---|---|
| 1 | **`IdleHover`** | Ground | 140 | Loop | Upright rider, gentle `1.8 Hz` hover bob (`+/-0.08 m`), relaxed shoulders and subtle idle head scan. | Ambient hover hum (no one-shot) | Subtle hover-cushion glow ring beneath hull | `sy: +0.03` sinusoidal pulse; soft `0.15` drape settle on scarves/capes |
| 2 | **`CruiseHover`** | Ground | 110 | Loop | Forward torso lean (`+10 deg`), speed-scaled steering bank (`roll` up to `+/-0.28 rad`), wide clear read of rider back + machine fins. | Continuous speed-pitched hover hum | Dual rear speed-ribbon trail (scales above `cruise_speed`) | Pitch-back drag `0.45 * speed_ratio`; steady wing/tail flutter |
| 3 | **`ChargeCrouch`** | Charge/Boost | 65 | Loop | Deep coiled crouch (`sy: 0.84`), widened drift bank (`roll` up to `+/-0.48 rad`), glowing rim outline pulsing with `charge` (`0.0 -> 1.0`). | `cannon_charge.ogg` (pitched charge loop) | Contracting charge-corona rings + drift sparks under hull | Squash `(1.12, 0.84, 1.08)`; downward spring kick `-2.2`; tight backward accessory pull |
| 4 | **`BoostRelease`** | Charge/Boost | 40 | 320 | Explosive horizontal stretch (`sz: 1.24`), rider snapped back into aero tuck, thruster flare & camera pullback (`+2.4 m`, FOV toward `78 deg`). | `boost_release.ogg` (or `boost_pad.ogg` / `speed_overdrive.ogg`) | Elongated thruster cone + shockwave burst ring | Stretch `(0.88, 0.90, 1.24)`; rear whip impulse `+6.5` on scarves/capes/ears; shake trauma `0.35` |
| 5 | **`TakeoffLift`** | Flight | 55 | 240 | Vertical stretch (`sy: 1.18`), nose pitched up (`+18 deg`), rider elbows/wings flared wide to sell liftoff height against the horizon. | `ramp_launch.ogg` (or `geyser_whoosh.ogg`) | Expanding launch plume + `glide_wind_rings.glb` wake | Stretch `(0.92, 1.18, 0.94)`; upward spring pop `+4.8`; wing spread `+0.35 rad` |
| 6 | **`AirGlide`** | Flight | 120 | Loop | Clean delta-wing silhouette; pitch directly mirrors stick input (`+/-0.42 rad`), rider lies flat on nose-down dives and arches open on nose-up flares. | `glide_wind.ogg` (airspeed-modulated loop) | `glide_wind_rings.glb` slipstream ribbons along wingtips | Smooth aero tension `0.60`; rhythmic `2.4 Hz` wingtip flex on `glider` / `soarer` archetypes |
| 7 | **`LowLift`** | Flight | 90 | Loop | Asymmetric roll wobble (`+/-0.11 rad` at `4.5 Hz`), slight nose dip and rapid tail/wing flutter signaling `<= 28%` glide energy or sub-stall speed. | `stall_warning.ogg` (single edge chime on entry) | Amber pulsing `glide_wind_rings.glb` + intermittent `stall_sparks.glb` | High-frequency jitter `+/-1.4` on wingtips/accessories; damping reduced `20%` for nervous feel |
| 8 | **`StallFlutter`** | Flight | 70 | Loop | Pronounced nose-down pitch drop (`-22 deg`), fluttering rider arms/cape whipping upward as gravity + `stall_sink_accel` (`0.4 * g`) take over. | `stall_warning.ogg` (urgent repeating pulse) | Dense red-orange `stall_sparks.glb` shedding off rear vents | Violent flutter impulse `+/-3.2` at `7.5 Hz`; upward scarf/cape inversion `+5.0` |
| 9 | **`QuickSpin`** | Stunt | 45 | 380 | Crisp `360 deg` yaw-axis tornado blur with extended arms/blades, unmistakable horizontal slash ring readable from any camera distance. | `quick_spin.ogg` | Radial kinetic slash disc around machine equator | Lateral squash `(1.16, 0.92, 1.16)`; centrifugal outward whip `+7.0` on trailing bones |
| 10 | **`AirTrick`** | Stunt | 60 | 460 | Full celebratory `360 deg` barrel roll or front tuck mid-air (triggered off ramps, rails, or `sky_boost_ring.glb`), rider silhouette pops cleanly above board. | `sky_ring_pass.ogg` (bright harmonic arpeggio) | Star-burst confetti trail + `sky_boost_ring.glb` halo echo | Twirl stretch `(0.94, 1.14, 0.96)`; rotational spring impulse `+5.5` with `0.25 s` follow-through |
| 11 | **`CannonLaunch`** | Cannon | 45 | 650 | Compact ballistic cannonball curl during barrel charge, bursting into a blazing meteor streak on fire before unfurling into `AirGlide` at apex. | `cannon_charge.ogg` -> `cannon_fire.ogg` | `star_cannon.glb` muzzle flash + streaming plasma trail | Pre-fire compress `(1.20, 0.78, 1.20)` -> fire stretch `(0.82, 0.85, 1.32)`; trail whip `+8.5` |
| 12 | **`PerfectLanding`** | Landing | 35 | 260 | Tight spring-loaded cushion (`sy: 0.82`) snapping immediately into forward surge (`sz: 1.18`), crisp rider fist-pump/lean-in confirming clean touchdown. | `perfect_landing.ogg` | Gold emissive **`landing_ring.glb`** expanding on terrain plane | Crisp bounce `(1.12, 0.82, 1.12)` -> `(0.92, 1.06, 1.18)`; upbeat pop `+3.8`; subtle FOV punch |
| 13 | **`NormalLanding`** | Landing | 50 | 220 | Balanced vertical suspension squash (`sy: 0.86`) absorbing downward velocity before smoothly leveling pitch back to `0.0 rad`. | `landing_thud.ogg` | Neutral translucent `landing_ring.glb` hover dust ripple | Medium squash `(1.10, 0.86, 1.08)`; downward settle `-2.8`; light camera trauma `0.18` |
| 14 | **`NoseBonk`** | Landing | 30 | 480 | Heavy front-end nose crunch (`pitch` slammed `-26 deg`, `sy: 0.74`), rider jolted forward then rebounding in an unmistakable dizzy stumble. | `hard_bonk.ogg` | Shattered impact burst (`stall_sparks.glb` + dense dust puff) | Harsh crunch `(1.24, 0.74, 0.88)`; forward head/accessory whiplash `-7.5`; trauma `0.60` |
| 15 | **`SignatureFlourish`** | Signature | 50 | 420 | High-contrast bespoke hero silhouette per rider (hat tip, crystal slam, cape vanish, tail flare, star antenna pulse, updraft swirl, wind-up spin). | `ability_cast.ogg` | Character-tinted aura ring + ability-specific VFX mesh | Per-character impulse (`+3.5` to `+6.5`, see Section 4) preserving instant silhouette read |

> **WASM & Fallback Note:** Every VFX mesh cue resolves through `assets/models/interact/<mesh>.glb` with a procedural Bevy mesh fallback (torus/cone/icosphere) when a `.glb` is absent, keeping both native and `wasm32-unknown-unknown` builds boot-safe.

---

## 3. Landing Grade Mastery: `Perfect Landing` vs. `Nose Bonk`

Starstride translates Kirby Air Ride's high-skill aerial discipline into a three-tier touchdown evaluator driven by **slope alignment error** (`theta_err = |machine_pitch - terrain_slope_pitch|`) and **impact attitude**.

### Landing Evaluation Matrix

| Landing Grade | Trigger Condition | Speed Result | Audio SFX Cue | VFX Mesh Cue | Camera & Spring Response |
|---|---|---|---|---|---|
| **`Perfect Landing`** | `theta_err <= 12°` **and** level/positive flare attitude (not steep nose-down or stalled crash) | **`+12%` speed burst** (`1.12×`, capped at `max_speed * 1.15`) | `perfect_landing.ogg` | **Gold `landing_ring.glb`** (bright emissive shock ring aligned to ground normal) | Crisp squat-to-surge bounce, `+4°` temporary FOV kick, positive boost flash (`0.65`) |
| **`Normal Landing`** | `12° < theta_err <= 32°` **and** non-stalled moderate descent | **`1.00×`** (clean momentum preservation, standard drag) | `landing_thud.ogg` | Neutral hover ripple (`landing_ring.glb`, translucent cyan-white) | Standard suspension squash (`sy: 0.86`), mild shake (`0.18`) |
| **`Nose Bonk`** | **`theta_err > 32°`** **or** steep nose-down impact (`pitch < -24°` / stalled vertical slam) | **`0.58×` speed stumble** (`-42%` instant speed loss + `480 ms` stumble hold) | `hard_bonk.ogg` | `stall_sparks.glb` nose-scrape burst + heavy impact dust | Heavy crunch (`sy: 0.74`), forward whiplash (`-7.5`), max landing shake (`SHAKE_HARD_LANDING = 0.60`) |

### Quantitative Speed Payoff Across Machine Archetypes

Using `KMH_PER_MPS = 3.6` (`src/mechanics/flight.rs`) and base machine specs (`assets/data/machines.json`), touching down at cruise speed yields a **`1.93×` exit-speed swing** between a `Perfect Landing` (`1.12×`) and a `Nose Bonk` (`0.58×`):

| Machine (`machines.json`) | Archetype | Cruise Speed | Stall Speed (`stall_speed_ratio`) | Max Glide (`max_glide_secs`) | `Perfect Landing` Exit (`+12%`) | `Nose Bonk` Exit (`0.58×`) | Net Swing |
|---|---|---:|---:|---:|---:|---:|---:|
| **Shadow Dart** | `top_speed` | 144.0 km/h (40.0 m/s) | 89.3 km/h (0.62) | 4.2 s | **161.3 km/h** | **83.5 km/h** | **+77.8 km/h** |
| **Turbo Wedge** | `drift_boost` | 136.8 km/h (38.0 m/s) | 88.9 km/h (0.65) | 3.0 s | **153.2 km/h** | **79.3 km/h** | **+73.9 km/h** |
| **Anvil Cruiser** | `heavy` | 129.6 km/h (36.0 m/s) | 90.7 km/h (0.70) | 2.2 s | **145.2 km/h** | **75.2 km/h** | **+70.0 km/h** |
| **Jet Skimmer** | `sprinter` | 126.0 km/h (35.0 m/s) | 75.6 km/h (0.60) | 3.4 s | **141.1 km/h** | **73.1 km/h** | **+68.0 km/h** |
| **Comet Star** | `balanced` | 122.4 km/h (34.0 m/s) | 66.1 km/h (0.54) | 5.5 s | **137.1 km/h** | **71.0 km/h** | **+66.1 km/h** |
| **Sky Chariot** | `soarer` | 118.8 km/h (33.0 m/s) | 57.0 km/h (0.48) | 8.0 s | **133.1 km/h** | **68.9 km/h** | **+64.2 km/h** |
| **Swerve Blade** | `handling` | 115.2 km/h (32.0 m/s) | 59.9 km/h (0.52) | 5.0 s | **129.0 km/h** | **66.8 km/h** | **+62.2 km/h** |
| **Zephyr Wing** | `glider` | 108.0 km/h (30.0 m/s) | 47.5 km/h (0.44) | 9.5 s | **121.0 km/h** | **62.6 km/h** | **+58.4 km/h** |

### Why This Rewards Skillful Kirby Air Ride Flight Control

1. **Finite-Flight Budgeting Prevents Passive Holding:** In `src/mechanics/flight.rs`, pulling full nose-up (`pitch = +1.0`) drains `glide_energy` **`1.45×` faster** (`PITCH_UP_DRAIN_MULT`) while adding `1.5 * pitch_up + 5.0 * flare` airspeed drag. Greedily holding back on the stick drains past `LOW_LIFT_THRESHOLD (0.28)` into `STALL_THRESHOLD (0.05)` (or hits the `ABSOLUTE_MAX_GLIDE_SECS = 14.0 s` hard cap), engaging `stall_sink_accel = 0.4 * gravity` and pitching the nose downward into **`Nose Bonk`** territory.
2. **Active Pitch-Matching Turns Every Hill Into a Speed Pad:** Because `Perfect Landing` requires matching the landing slope within **`<= 12°`**, riders must read terrain contour early — pitching slightly down onto downhill landing ramps (`mega_ski_jump.glb`, volcano ridges) or flaring flat onto rooftops and flat avenues (`<= 12°`). Nailing the angle turns a finite descent into an instant **`+12%` surge**, gold **`landing_ring.glb`** confirmation, and crisp **`perfect_landing.ogg`** chime.
3. **One-Button Drop Timing (`action_held`):** Holding the single action button mid-air adds `0.75 * gravity` downward velocity (`src/physics.rs`) to cut airtime short before energy hits `0.05`. Skilled riders tap-drop onto a slope, release `action_held` right before contact to level the nose within `<= 12°`, collect the `+12%` burst, and immediately recharge `glide_energy` at `GROUND_RECHARGE_PER_SEC = 1.25 / s` (`0.80 s` full refill) for the next ramp chain.
4. **Risk-Reward for Heavy vs. Glider Machines:** Heavy machines like **Anvil Cruiser** (`2.2 s` glide, `0.70` stall ratio) stall quickly if nose-up is held too long, making crisp `Perfect Landing` discipline essential to avoid dropping from `129.6 km/h` to `75.2 km/h`. Dedicated gliders like **Zephyr Wing** (`9.5 s` glide, `0.44` stall ratio) and **Sky Chariot** (`8.0 s` glide, `0.48` stall ratio) retain pitch authority down to `47.5–57.0 km/h`, letting players surf **Sky Boost Rings** (`+35%` energy refill) and updrafts (`+45%/s`) and still feather the nose smoothly into a gold `Perfect Landing`.

---

## 4. Rider Signature Flourish & Secondary Spring Map

Every rider in `assets/data/characters.json` drives a bespoke `SignatureFlourish` silhouette and secondary spring rig so all 7 characters remain instantly distinguishable from behind at `200+ km/h`:

| Rider (`characters.json`) | Signature Ability | Favorite Machine | `SignatureFlourish` Silhouette Cue | Primary Secondary Spring Rig | Flourish Spring Impulse |
|---|---|---|---|---|---|
| **Pip** | `star_spark` | `comet_star` | Star antenna flashes gold; goggles tilt up in an eager lean-in as charge jumps `+35%`. | Star antenna bobber + oversized goggle strap | Antenna snap `+5.0`, quick squash `(1.08, 0.90, 1.08)` |
| **Nimba** | `updraft` | `zephyr_wing` | Arms spread in a dreamy levitation arch while long blue-tinted scarf spirals upward. | 3-segment long scarf ribbon + cloud tuft | Upward lift stretch `(0.92, 1.18, 0.94)`, scarf billow `+6.2` |
| **Blitz** | `afterburner` | `turbo_wedge` | Low predator lunge over the nosecone as orange tail fur ignites into a horizontal streak. | Fox ears + tufted tail + scarf knot | Rear whip `+6.8`, lunge stretch `(0.86, 0.92, 1.24)` |
| **Bolder** | `ground_pound` | `anvil_cruiser` | Heavy hands clasped overhead in a glowing teal crystal pike slam (`-24 m/s` vertical drop). | Floating crystal crest shards | Downward compress `(1.22, 0.76, 1.22)`, crest flare `+5.5` |
| **Vesper** | `phase_dash` | `shadow_dart` | High-collar twilight cape snaps across torso during `6 m` intangible magenta blink. | Split cape panels + collar wingtips | Snap-blur stretch `(0.82, 1.02, 1.30)`, cape whip `+7.2` |
| **Tock** | `overclock` | `jet_skimmer` | Back wind-up key spins into a blur (`1.6x` charge rate) while arms pump like pistons. | Rotating dorsal wind-up key + copper antennae | Rapid oscillation `+/-4.5` at `9 Hz`, squash `(1.06, 0.94, 1.06)` |
| **Mr. Flying Jelly Bean** | `sugar_flutter` | `sky_chariot` | Dapper mid-air **top-hat tip** + brisk wing-flutter pulse (`+7.5 m/s` lift, `1.5 s` cooldown) with an unruffled mustache. | Floating top hat + pastel flutter wings + rigid mustache (`0.05` micro-wiggle) | Hat pop `+4.2` (`0.12 m` hover), wing beat `+5.8`, `(0.94, 1.14, 0.96)` |
