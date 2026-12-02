# Grand City Trial Island balance

## Crossing the 520 m island

Straight-line benchmarks use Pip, level road, a rolling start and no steering. Each speed cell gives m/s and seconds over 520 m. C is cruise and B is the normal boosted ceiling. Five Horizon Arrows add 10 m/s to B. Their cruise time equals the first column. The last two time columns simulate an initial launch at the indicated ceiling followed by ordinary ground drag at 60 Hz. They exclude setup and charging time. City intersections, Forest bends and Harbor ramps lengthen actual runs.

| Machine | C / time | B / time held | B+10 / time held | One launch B (s) | One launch B+10 (s) |
|---|---:|---:|---:|---:|---:|
| Comet Star | 34 / 15.29 | 58 / 8.97 | 68 / 7.65 | 14.23 | 13.78 |
| Zephyr Wing | 30 / 17.33 | 54 / 9.63 | 64 / 8.12 | 16.12 | 15.62 |
| Turbo Wedge | 38 / 13.68 | 68 / 7.65 | 78 / 6.67 | 12.48 | 12.08 |
| Anvil Cruiser | 36 / 14.44 | 62 / 8.39 | 72 / 7.22 | 13.35 | 12.93 |
| Shadow Dart | 40 / 13.00 | 74 / 7.03 | 84 / 6.19 | 11.72 | 11.33 |
| Jet Skimmer | 35 / 14.86 | 60 / 8.67 | 70 / 7.43 | 13.78 | 13.35 |
| Swerve Blade | 32 / 16.25 | 55 / 9.45 | 65 / 8.00 | 15.17 | 14.68 |
| Sky Chariot | 33 / 15.76 | 57 / 9.12 | 67 / 7.76 | 14.67 | 14.20 |

A release above 0.12 charge adds impulse × (0.35 + 0.65 × charge), capped at B before drag. Charging also brakes. A full charge from rest on Pip’s Comet adds 26 m/s, below its 34 m/s cruise. Reaching a ceiling requires enough entry speed or an external impulse. Pads can briefly reach 1.15B.

## Sky Garden flight envelope

The Volcano peak is 46 m high. Its thermal at (135, −120) supplies a 72 m exit, 12 m above the deck. Western Mesa at (−160, 145) starts 24 m below the deck. The specified layout gives no deck footprint or exit velocities. For a reproducible layout target, use a landing edge at (80, −80), a 68.01 m Volcano crossing and a 328.98 m Mesa crossing (horizontal x,z). Treat these as proposed route tests. Aim directly at the edge, enter at rider-adjusted B with zero vertical velocity, hold full nose-up, release brake and exclude abilities, obstacles and further lift volumes. Heights reference clearance above the same hover offset throughout.

For timestep h = 1/60 s, effective cruise C and lift L = min(80, base lift × rider glide multiplier + 0.8 × glide patches), use the following airborne recurrence. Velocities are in m/s. Weight has no direct term in this integrator.

~~~text
a = L × clamp(v/C, 0.2, 1.8) − gravity
w = clamp(w + a × h, −35, 28)
v = clamp(v − 6.5 × h, 0.4C, B)
x += v × h
y += w × h
~~~

Sink rate is −w and changes every tick. For each route, interpolate y at the edge between the two bracketing ticks and require y ≥ 60 m. Mesa also needs clearance of the cliff lip. Results assume clear air after departure. For a new footprint use distance to the intersected landing edge and repeat.

Each cell below gives the minimum number of Slipfeathers for Volcano / Mesa under this launch profile. Zero means stock passage. Counts include only glide tiers and are mathematical thresholds, independent of loot availability.

| Machine | Pip | Nimba | Blitz | Bolder | Vesper | Tock | Mr. Flying Jelly Bean |
|---|---:|---:|---:|---:|---:|---:|---:|
| Comet Star | 0 / 24 | 0 / 27 | 0 / 21 | 0 / 20 | 0 / 17 | 0 / 28 | 0 / 25 |
| Zephyr Wing | 0 / 15 | 0 / 16 | 0 / 12 | 0 / 12 | 0 / 7 | 0 / 18 | 0 / 15 |
| Turbo Wedge | 0 / 18 | 0 / 18 | 0 / 17 | 0 / 18 | 0 / 17 | 0 / 19 | 0 / 18 |
| Anvil Cruiser | 3 / 29 | 3 / 32 | 3 / 27 | 3 / 27 | 2 / 26 | 4 / 32 | 3 / 30 |
| Shadow Dart | 0 / 12 | 0 / 11 | 0 / 12 | 0 / 12 | 0 / 11 | 0 / 12 | 0 / 11 |
| Jet Skimmer | 0 / 27 | 0 / 30 | 0 / 24 | 0 / 24 | 0 / 22 | 1 / 31 | 0 / 28 |
| Swerve Blade | 0 / 34 | 0 / 37 | 0 / 31 | 0 / 29 | 0 / 25 | 0 / 38 | 0 / 35 |
| Sky Chariot | 0 / 12 | 0 / 14 | 0 / 9 | 0 / 9 | 0 / 6 | 0 / 15 | 0 / 12 |

Stock Volcano arrivals on the proposed line (height and instantaneous vertical velocity at the edge):

- Mr. Flying Jelly Bean on Sky Chariot reaches the edge plane at 78.78 m with vertical velocity +9.30 m/s.
- Nimba on Zephyr Wing reaches the edge plane at 86.80 m with vertical velocity +19.34 m/s.
- Bolder on Anvil Cruiser reaches the edge plane at 57.80 m with vertical velocity -25.02 m/s.

Stock level-deck reach for those same three riders, measured where they cross 60 m on descent, is Sky Chariot 251.35 m, Zephyr Wing 281.48 m, Anvil Cruiser 62.84 m.

A flight above deck height still needs room to descend. Extend the landing strip along the approach or allow the rider to nose down and brake. A cruise-speed Mesa departure with zero upward velocity cannot climb when L ≤ gravity under sustained full pitch, since speed falls from C. A boosted entry can briefly climb even with L below gravity. Provide a rail or thermal return for heavy builds.

## Rider pairings

| Rider | Favorite and benefit | Off-meta pairing and tradeoff |
|---|---|---|
| Pip | Comet Star, +3% charge | Swerve Blade reaches 5.30 rad/s drift turn for City switchbacks. |
| Nimba | Zephyr Wing, 21.06 lift | Anvil gets 7.02 lift but retains 32 m/s² gravity. |
| Blitz | Turbo Wedge, 36.72 boost impulse | Jet Skimmer gets 23.76 impulse and loses 5% steering. |
| Bolder | Anvil Cruiser, 1.76 weight | Zephyr cruises at 30.90 m/s but loses 6% lift. |
| Vesper | Shadow Dart, 42 m/s cruise | Swerve cruises at 33.60 m/s with 3.01 rad/s steering. |
| Tock | Jet Skimmer, 1.728 charge/s | Turbo Wedge fills in 0.69 s but loses 3% impulse. |
| Mr. Flying Jelly Bean | Sky Chariot, 18.19 lift | Zephyr reaches 20.865 lift with 29.70 m/s cruise. |

The favorite field identifies the intended pairing. Effective stats use rider multipliers followed by absolute patch additions.

## Proposed M2 tuning

Grind rails target 1.30C on Harbor and City routes and 1.45C uphill on the Mesa feeder. Approach target at 18 m/s² along the rail, cap at B, and preserve tangent velocity on exit. A 100 m level rail at Comet target takes 2.26 s versus 2.94 s on road before entry and exit costs.

Quick-spin has a 1.5 s cooldown from activation, 0.20 s active window, 3 m radius and 6 base damage. Hit each target once per activation. Against the catalog boxes at full health this gives 2, 3, 3 and 5 spins for Cobalt, Emerald, Crimson and Solar respectively.

Apply the surface multiplier to grounded braking deceleration. For lateral grip, use the same multiplier if lateral slip is introduced. The current yaw-based model needs an explicit lateral velocity state to produce sliding.

| Surface | Friction × | Intended feel |
|---|---:|---|
| Road | 1.00 | City reference |
| Grass | 0.85 | Forest clearings, longer braking |
| Ice | 0.35 | Long stopping distance |
| Sand | 1.25 | Harbor beach, short stops |
| LavaRock | 1.10 | Controlled braking on crater rim |
| Wood | 0.90 | Harbor dock approaches |
| SkyDeck | 1.15 | Catch short landings |

Retain the item catalog values for the first playtest. Start cooldown on activation. Apply damage once per target per cast unless a separately specified tick budget exists.

| Ability | Duration (s) | Cooldown (s) | Catalog power |
|---|---:|---:|---:|
| Arc Splinter | 0.4 | 4 | 14 |
| Rime Bell | 2 | 6 | 8 |
| Cinder Halo | 1 | 6 | 16 |
| Gyre Fang | 3 | 7 | 9 |
| Flux Hook | 5 | 8 | 7 |
| Prism Ward | 4 | 9 | 22 |
| Sprint Ampoule | 2 | 5 | 12 |
| Bristle Spark | 10 | 5 | 20 |

For rider signatures, proposed duration / cooldown in seconds is Star Spark 0.25 / 6, Updraft 0.8 / 10, Afterburner 1.5 / 8, Ground Pound 0.3 / 6, Phase Dash 0.4 / 8, Overclock 2 / 10 and Sugar Flutter 1.2 / 9. Keep the two vertical signatures available for recovery and measure their additional reach separately from the stock flight table.

## First balance pass

Five ceiling patches save less than half a second on a single ceiling launch across the island. Place a boost pad before a City straight where riders can spend that headroom. On the opposite extreme, repeated glide tiers can produce sustained climb even at the 0.4C speed floor when 0.4L exceeds gravity. If unrestricted airtime crowds out route choice, cap low-speed lift below gravity outside thermal volumes. Preserve the glider reward at high entry speed.

Record entry speed, vertical velocity, deck-edge clearance, route time and patch count for each approach. Compare cruise and boosted starts before moving a platform or adjusting the roster.
