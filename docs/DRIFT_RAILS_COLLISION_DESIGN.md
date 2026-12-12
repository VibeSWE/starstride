# Starstride handling guide

The corner is the basic lesson. Brake on entry, let momentum carry the machine sideways, point the nose down the exit, then release. Walls, rails and landing cues should help the rider read where that next release will send them.

## The one-button drift

In *Kirby Air Ride*, holding A while rounding a corner charges the machine. Releasing A gives the post-turn boost. Starstride takes this control rhythm as its reference. The machine profiles, surface coefficients and timing windows below belong to Starstride. [Nintendo’s description of Kirby Air Ride](https://www.nintendo.com/en-za/Games/Nintendo-GameCube/Kirby-Air-Ride-268214.html)

1. **Brake.** Enter at cruise speed and hold the action button. Speed falls while charge accumulates. A longer hold buys aim at the cost of distance and speed.
2. **Slide.** Steering rotates the nose while the horizontal velocity vector continues to carry the machine across the corner. Resolve velocity into forward and lateral components in the nose frame. Signed slip is `atan2(lateral, forward)`. At rest, clear slip so a stationary pivot cannot earn a slingshot.
3. **Aim.** Read the nose for the exit direction and the trail for the current line. Lateral speed decays by `exp(-grip × dt)`. On ice, start aiming earlier because the old line persists longer.
4. **Snap.** A charged release redirects travel toward the nose. Drift depth rewards a committed carve, and a 0.20 s window of increased grip catches the exit. Below the 0.12 release-charge threshold, a tap should feel like a steering correction.

### Eight machines on the same corner

Compare at equal entry speed, steering input and charge. Yaw is the machine’s drift turn rate in rad/s. Road and Ice numbers are effective held-drift lateral grip in inverse seconds before countersteer and snap modifiers. Higher values shed sideways velocity sooner. Multiply the archetype rate by the inverse square root of weight, then by 1.00 on Road or 0.45 on Ice. The line descriptions are playtest expectations derived from these settings. [Machine specifications](../assets/data/machines.json) · [Drift profiles](../src/mechanics/drift.rs) · [Surface properties](../src/mechanics/terrain.rs)

| Machine | Yaw | Road grip and line | Ice grip and line |
| --- | ---: | --- | --- |
| Comet Star | 3.8 | 7.50 · settles into a medium-radius exit | 3.38 · aim inside earlier and let the trail catch up |
| Zephyr Wing | 4.2 | 5.77 · light nose rotates ahead of the slide | 2.60 · leave room outside the apex despite quick yaw |
| Turbo Wedge | 4.5 | 4.92 · deep carve builds a strong charged exit | 2.21 · point down the straight before spending the burst |
| Anvil Cruiser | 3.1 | 3.16 · slow pivot and persistent lateral carry | 1.42 · begin braking furthest upstream at matched speed |
| Shadow Dart | 3.4 | 4.64 · use a broad arc to preserve entry speed | 2.09 · its high ceiling magnifies runout at racing speed |
| Jet Skimmer | 3.6 | 6.67 · quick charge suits short brake pulses | 3.00 · release earlier between successive bends |
| Swerve Blade | 5.2 | 14.10 · sharpest hairpin and strongest countersteer | 6.35 · still catches a slide about as quickly as Jet on Road |
| Sky Chariot | 3.3 | 4.48 · plan a steady sweep toward the ramp | 2.01 · finish aiming before reaching the lip |

## Solid walls and arcade deflection

Sweep each machine from its previous position to its proposed position before resolving overlap. The circuit road edges use the same centerline and width as the rendered deck. A brief brush redirects the rider, while sustained contact with a curb adds drag. After movement, check all six pairings in a four-racer field and resolve the displacement against nearby walls. [Circuit geometry](../src/mechanics/circuit.rs) · [Racer contact](../src/game/bumps.rs)

Measure incidence from the **wall tangent** using incoming horizontal velocity. Zero degrees runs parallel and 90° drives straight in. A scrape below 45° should turn the nose toward the travel tangent, produce a contact-side spark trail and retain over 90% of incoming speed on an isolated hit. The solver redirects 91–97% along the tangent. Its normalized angle from the normal uses a 0.45 cutoff, which extends scraping through 49.5° from the tangent. A strict 45° split would require a 0.50 cutoff. [Wall collision solver](../src/mechanics/wall_collision.rs)

A steep impact at 12 units/s or faster triggers a bumper bounce. Surface bounciness controls normal recoil, scaled by inverse square root of machine weight. A heavier machine rebounds less and retains more forward speed. A slow steep bump clears the wall with a small kick. Reserve the 22 ms hitstop and impact accent for a slam. Raycast from the camera target toward the desired eye and pull the eye in front of the nearest blocker with clearance for the camera.

~~~mermaid
flowchart TD
    A["Predict movement and query nearby solids"] --> B["Check height and horizontal overlap"]
    B --> C{"Penetrating contact?"}
    C -->|Yes| D["Push out along normal plus skin"]
    D --> E{"Incoming velocity?"}
    E -->|Glancing| F["Redirect along tangent and align nose"]
    E -->|Steep and fast| G["Apply weight-scaled bumper recoil"]
    E -->|Slow or resting| H["Clear inward motion or apply small kick"]
    F --> I{"Another pass needed and fewer than three used?"}
    G --> I
    H --> I
    I -->|Yes| B
    I -->|No| J["Publish strongest contact and resolve camera clearance"]
    C -->|No| J
~~~

Test a single shallow hit for retention, a square hit with Zephyr and Anvil for recoil ordering, and a two-wall corner for bounded correction. A seam should produce one readable impact accent even when several contacts contribute.

## Grind rails

The rail mesh and contact path follow the same curves. On a catch, blend the remaining offset into the moving rail position over 0.12 s. This keeps the rider moving forward while closing the gap to the rail. Adjust `rail_feel.capture_secs` in [drift_and_rails.json](../assets/data/drift_and_rails.json).

Approach the rail in the air. The outer funnel begins at 7 units and pulls progressively harder toward the nearest valid polyline. Within 2.5 units the machine locks on. Near the apex or descending (vertical speed below +2 units/s), the snap radius widens to 4.25. A faster climb gets 35% of the usual pull. This makes a falling catch forgiving while preserving the rider’s choice to jump across a rail. [Rail geometry and motion](../src/mechanics/rails.rs) · [Magnetism and combo tuning](../src/mechanics/rail_feel.rs)

- **Ride.** Follow the tangent in the entry direction at a minimum of 24 units/s. Automatic acceleration adds 14 units/s² before slope adjustment. Blend tangents at joints so the nose reads the rail ahead.
- **Charge and jump.** Hold action on the rail to charge at 1.6/s. Release to hop in the travel direction and spend stored charge on a forward burst. The base full-charge impulse is 22 units/s. Hard steering also permits a lateral exit.
- **Link.** Catch a different rail during the 1.6 s chain window. The first rail establishes the chain. Rails two through six grant +6%, +12%, +18%, +24% and +30%. Later links keep the cap. Ground contact drains the window four times faster. Test same-rail reattachment separately from a successful transfer.
- **Late exit.** An endpoint pops the machine automatically. Preserve charge for 0.18 s so a just-late release can still jump, then consume the grace once. The 0.45 s reattach cooldown prevents an immediate recapture. Coyote grace governs the outgoing jump and the chain timer governs the next catch.

## Flight and touchdown

Race ramps support the machine up to the visible lip. Neutral pitch produces a short arc, and pulling back (`S` or Down) gives full lift. Released steering follows the upcoming bend on a circuit. Deliberate steering overrides that correction. At cruise speed each machine keeps its own airborne turn rate. Across the next 25% of speed, the rate increases as needed to keep a boosted full-steer turn within a 36 m radius. Island flight keeps full lift at neutral pitch and has no circuit steering assist.

A glide spends a finite energy reserve. In a stall, ease the nose toward −0.36 rad (about 21° down) and convert descent into forward speed with bounded acceleration. The rider pays for recovery in altitude. Holding Space in the air requests a fast drop with extra downward acceleration and eases pitch toward the local slope along travel. Pitching to world level on a downhill approach would teach the wrong landing angle. [Base kinematics](../src/physics.rs) · [Finite glide](../src/mechanics/flight.rs) · [Flight assists](../src/mechanics/flight_assist.rs)

During approach, predict the grade from slope-relative pitch, bank, airtime and impact speed. Use the same grader at contact. The prediction windows are 1.35 s and 14 units. The halo gives the rider time to act before a banner confirms the result. [Readiness prediction](../src/mechanics/flight_assist.rs) · [Landing grades and poses](../src/animation/landing.rs)

| Readiness | Meaning | Rider cue |
| --- | --- | --- |
| `PerfectAligned` | Predicted Perfect, including airtime and impact eligibility | Show the locked `align_halo`. Give one lock accent per approach. Hold the line. |
| `Adjusting` | Predicted Clean or Hard | Keep the lock halo off. Continue matching pitch and bank to the surface. |
| `DangerNoseBonk` | Predicted NoseBonk | Show the warning halo. Correct the nose or bank before contact. |

### Contact feedback hierarchy

Trigger feedback once at the airborne-to-grounded transition. The grade owns the HUD, the impact owns the camera impulse, and the pose carries the rebound. Audio directions below specify the intended mix. [Feedback state and priorities](../src/mechanics/touchdown_feedback.rs)

| Grade | Timing and HUD | Camera, motion and sound direction |
| --- | --- | --- |
| Perfect | 28 ms micro-freeze, gold PERFECT LANDING banner, +12% boost and streak | Small celebratory shake (0.22), expanding ring, bright resolved chime |
| NoseBonk | Crimson NOSE BONK banner and −42% speed | Strong shake (0.55), forward stumble, short blunt knock |
| Hard | Amber hard-landing banner | Pronounced compression and heavy low thud |
| Clean | Subtle banner only from impact speed 5 units/s | Short settle, soft contact tick, room for engine audio |

Cap accumulated hitstop at 40 ms. Keep the HUD readable through the freeze and decay camera trauma after the initial impulse. For a slope test, approach level ground, an uphill face and a downhill face with the same world pitch. The halo and confirmed grade should change with the surface. For a timing test, release just inside and outside coyote grace and confirm exactly one pop inside and no extra pop outside.
