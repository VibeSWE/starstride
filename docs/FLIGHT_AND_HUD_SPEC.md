# Flight and HUD specification

## Real-time speed scale

Physics advances in meters and seconds. Multiply forward speed by 3.6 to get the speedometer reading in km/h. The table gives base machine tuning before City Trial patches. Boost impulse is the speed a full charge adds on release, subject to the machine's top-speed cap. A boost pad can briefly push a rider above that cap.

| Machine | Archetype | Cruise (m/s) | Cruise (km/h) | Top (m/s) | Top speed (km/h) | Boost impulse (m/s) |
|---|---|---:|---:|---:|---:|---:|
| Comet Star | balanced | 34 | 122.4 | 58 | 208.8 | 26 |
| Zephyr Wing | glider | 30 | 108.0 | 54 | 194.4 | 23 |
| Turbo Wedge | drift_boost | 38 | 136.8 | 68 | 244.8 | 34 |
| Anvil Cruiser | heavy | 36 | 129.6 | 62 | 223.2 | 28 |
| Shadow Dart | top_speed | 40 | 144.0 | 74 | 266.4 | 30 |
| Jet Skimmer | sprinter | 35 | 126.0 | 60 | 216.0 | 22 |
| Swerve Blade | handling | 32 | 115.2 | 55 | 198.0 | 24 |
| Sky Chariot | soarer | 33 | 118.8 | 57 | 205.2 | 27 |

At steady cruise, a straight 300 m stretch takes Zephyr Wing 10 seconds and Shadow Dart 7.5 seconds. Braking to charge, lining up a ramp and turning for pickups all change that time. A cinematic island flythrough can sweep between landmarks at a camera director's chosen pace. Use ridden distances and elapsed simulation time to judge whether a player can reach a ring or landing.

## Finite flight in City Trial

The Kirby Air Ride-style design gives each flight a destination. With infinite lift, a rider could stay above street hazards, skip ramp approaches and cross every gap with the same machine. A finite lift budget makes the far rooftop a choice. Anvil Cruiser can use a short hop to clear a street, while Zephyr Wing can take a longer line toward a rooftop pickup.

Flight Endurance is the machine's usable glide energy. Its capacity, `max_glide_secs`, measures seconds of neutral glide from full charge. The base design ranges from **2.2 s for Anvil Cruiser** to **9.5 s for Zephyr Wing**. Endurance complements lift and gravity. Zephyr Wing already pairs the highest base lift (19.5) with the lowest gravity (21), while Anvil Cruiser pairs the lowest lift (6.5) with the highest gravity (32). Sky Chariot favors sustained glides with 17 lift and 22 gravity.

- **Pitch and drain.** Neutral glide spends one second of endurance per second airborne. Full nose-up spends 1.45 times that amount while trading forward speed for lift. A full Zephyr Wing therefore has about 6.6 seconds of continuous full-pull glide before depletion, space permitting.
- **Low lift and stall.** Below 28% remaining, taper lift smoothly and display `LOW LIFT!`. Below 5%, enter stall and replace the warning with `STALL!`. The rider keeps moving under gravity and existing momentum. A high launch can leave the rider airborne after usable lift runs out.
- **Glide patches.** Each additional Glide stat patch buys fewer extra seconds than the previous patch. Clamp the final capacity to **14.0 s** for every machine, including a fully upgraded Zephyr Wing.
- **Chaining routes.** Land to recharge, then carry speed up a ramp to begin the next leg. A Sky Boost Ring restores 35% of the current endurance capacity, up to full. Crossing one at 20% brings the meter to 55%. A Star Launch Cannon supplies a new launch trajectory. Volcano, Forest and Geyser updrafts supply vertical lift inside their columns. Aim for a ring, another column or a reachable landing before leaving the rising air.

## Bottom-left instrument cluster

Anchor the cluster inside the bottom-left screen edge. This airborne Comet Star is cruising at 122 km/h with one quarter of its glide energy left. Each mark around the dial represents one speed segment.

```text
              # # # # . .
           #               .
         #                   .
        #      122 km/h       .
         #                   .
           #               .
             #           .
        BOOST  [--------]
        GLIDE  [##------]   <v> LOW LIFT!
        ALT    +42 m
```

The digital readout shows current forward speed rounded to the nearest whole km/h. Fill the **18-segment arc** clockwise from the lower left using the fraction of the machine's effective top speed. At or above top speed the arc is full and the digits continue to show actual speed.

The boost bar tracks brake-button charge through release. The glide bar tracks remaining energy divided by patched capacity. Pair the wing icon with a text status so the rider can read it without color. Show recharge on the ground, normal glide at 28% or higher in flight, and the corresponding warning below each threshold. The altitude readout uses signed world elevation in meters so a rider can distinguish a tunnel from an elevated deck at the same map position.
