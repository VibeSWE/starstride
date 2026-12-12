# Sunport Grand Island

From the Plaza Spire, a rider can see the next decision: blue cache bands beneath the trees, a gold glint across a lava bridge, or garden petals drifting sixty metres overhead. Give the rider five minutes to build a machine and one stadium event to prove it.

## Island geography

Expand the existing `sunport_city` arena to a 520 m diameter (260 m radius). Positions below are (x,z) in metres, north is −z, and y is elevation. All roads and grind rails carry traffic in both directions. Glide arrows show the intended descent or thermal-assisted approach.

```mermaid
flowchart TB
  W[Whisperwood] ---|Ring Highway| V[Magma Volcano]
  V ---|Ring Highway| H[Coastal Harbor]
  H ---|Ring Highway| R[Redrock Frontier]
  R ---|Ring Highway| W
  D[Downtown] ---|Radial Boulevard| W
  D ---|Radial Boulevard| V
  D ---|Radial Boulevard| R
  D ---|Radial Boulevard| H
  W --- C[Crystal Cavern] --- V
  W ---|Canopy rail| D
  R ---|Mine-cart rail| H
  D ---|Monorail| H
  V -->|Thermal chimney| G[Floating Sky Garden]
  G -->|Petal trail| D
  G -->|Coastal glide| H
  R -->|Mesa glide| D
  H -->|Lighthouse glide| D
```

| Zone and centre | Rider line and decision |
|---|---|
| City Downtown (0,0) | Four boulevards meet beneath the Plaza Spire. Enter the two-level Parking Deck at street level for a machine swap. The upper level offers a second swap and a rolling transfer onto the harbor Monorail. Put the next boulevard’s landmark in sight at every exit. |
| Whisperwood Forest (−125,−110) | Follow lanterns from the Great Tree through three hidden patch clearings and back to the trunk. Wide bends let a starter machine farm safely. Cut between exposed roots to reach the cavern mouth or climb the bank onto the Canopy grind rail to Downtown. |
| Magma Volcano (+125,−110) | A steep outer spiral gains elevation safely. Narrow lava bridges cut across switchbacks to rare solar caches. A missed bridge returns the rider to the previous switchback after 2 s. At the summit, the chimney lifts even a stock heavy machine to y=85 m and aims it toward the garden landing apron. |
| Redrock Mountain & Western Frontier (−125,+115) | Ride Frontier Saloon main street onto the wooden trestle. Take the mine-cart grind rail across the southern shore to Harbor, or leave at the trestle junction to climb Redrock Mesa. The cliff points straight at the Plaza Spire. |
| Sunport Coastal Harbor (+125,+115) | Weave through the container stunt yard to the seaside machine pad. The tugboat ramp skips the lower switchback of the striped Lighthouse. Launch from its tower toward Downtown or drop to the Monorail station. |
| Floating Sky Garden (0,−35), y=60 m | Land on the broad outer leaf. The exposed inner terrace holds jackpot caches and rare rainbow Spectrum Crests. Petal trails mark downhill returns to the Spire and Harbor. A missed approach drops onto the northern boulevard. |
| Crystal Cavern Underpass (x=−60…+60, z=−85) | A straight recessed lane joins the forest roots to the volcano foot beneath the northern highway. Crystal alcoves shelter waiting rivals and combat loot. Stay on the centre stripe for speed or take the surface highway to avoid an ambush. |

## Five-minute round

Use elapsed simulation time. At 0:00 start riders around the plaza with their selected machine and zero upgrade steps. Keep earned steps with the rider through swaps. Open the garage at a machine pad to compare the parked ride’s base stats, then confirm the trade to leave the old machine in its slot.

| Elapsed | Round beat |
|---|---|
| 0:00–0:45 | Quiet opening. Riders can complete the Great Tree loop or reach a distant biome before the first warning. |
| 0:45–2:30 | First and second event warnings at 0:45 and 1:45. Riders choose whether to contest the event or use the newly quiet roads. |
| 2:30–4:15 | Reveal the stadium at 2:30. Third and fourth warnings at 2:45 and 3:45. Leave time for a final machine swap after the reveal. |
| 4:15–5:00 | Fourth event winds down. Give ten one-second countdown ticks from 4:50. At 5:00 freeze collection and swaps before processing that tick, transfer every rider automatically, refill hulls and clear held items, abilities and temporary effects. Carry machine, rider modifiers and permanent patch steps into the stadium. |

Select the stadium uniformly at round start. Shuffle the eight event IDs with a separate seeded draw and use the first four without replacement. Each warning names the event and marks affected zones for 5 s. Every event then runs for 30 s. Remove event modifiers and unclaimed event-only loot at expiry.

| Event | Rule, cue and counterplay |
|---|---|
| MeteorShower | Every 5 s mark three distinct outdoor road sockets with contracting 8 m circles. After 2 s deal 18 hull damage once to each rider inside a circle at road height (within 3 m). Cross after impact, duck into the cavern or take an elevated rail. |
| VolcanoEruption | At active seconds 0, 8, 16 and 24, flash the lava bridges for 2 s, then vent for 3 s. Contact deals 15 damage once per rider per wave. Follow the outer spiral or wait at the striped bridge sill. The chimney stays open. |
| AllBoxesRare | Give all standing and newly spawned boxes a sunburst silhouette and solar HP/drop rules. Preserve remaining HP fraction on conversion in either direction. Break a nearby overlooked box to avoid the plaza crowd. Ordinary socket timers continue. |
| FogBlanket | Fade surface scenery between 15 and 35 m. Keep pickups, road-edge reflectors and warning markers legible within 15 m. Follow the lit ring or enter the clear cavern. Garden and surfaces above y=45 m remain clear. |
| SuperBoostPads | Double each pad’s configured impulse on entry. Animate twin chevrons and keep one normal-width bypass lane beside each pad. Line up before entering or brake on the bypass to make a tight turn. |
| RailFrenzy | Running lights chase along all grind rails. Multiply grind travel speed by 1.5 while attached. Dismount before a busy terminal or ride the parallel road to intercept its exit. |
| MysteryPatches | Show each loose patch as a question mark. Within 4 m reveal its true icon and keep it visible to that rider until collected or expired. Preserve its underlying roll. Brake on approach to inspect a possible Fault Shard or skip the cluster. |
| SkyGardenJackpot | A vertical petal beacon marks three temporary solar boxes spaced around the inner terrace. Each opens once. The chimney emits a visible ribbon to the apron. Take the updraft immediately, guard a return route, or farm uncontested ground sockets. |

## Loot economy

Author separate box and loose-patch sockets. Each starts full. The box timer starts on break and the loose-patch timer on pickup. Each timer refills only its own socket. Box drops expire after 15 s. Roll each column independently on refill. Box percentages are ordered cobalt / emerald / crimson / solar. For patches, roll the two special percentages first on one percentile roll, then choose uniformly from the listed ordinary pool in the remaining cases.

| Biome | Box sockets / refill | Box % | Patch sockets / refill | Ordinary patch IDs | all_up / curse_down % |
|---|---:|---|---:|---|---|
| Downtown | 4 / 35 s | 55/25/20/0 | 4 / 22 s | charge, boost, turn | 0/0 |
| Whisperwood | 3 / 30 s | 80/20/0/0 | 6 / 18 s | turn, charge, glide | 0/0 |
| Volcano | 4 / 55 s | 40/15/35/10 | 3 / 30 s | boost, offense, top_speed | 1/8 |
| Redrock | 4 / 40 s | 55/10/33/2 | 4 / 25 s | weight, defense, max_hp | 0/3 |
| Harbor | 4 / 35 s | 45/35/18/2 | 4 / 24 s | top_speed, glide, turn | 0/2 |
| Sky Garden | 2 / 70 s | 25/10/15/50 | 3 / 45 s | glide, boost, top_speed | 8/0 |
| Crystal Cavern | 3 / 42 s | 35/15/45/5 | 3 / 28 s | offense, defense, charge | 1/10 |

Use catalog HP and drop counts. Cobalt rolls two independent biome patches. Emerald grants one single-use field item (use one activation of nitro_cell or aegis_orb, equal odds). Crimson rolls one equippable ability uniformly from the ability catalog. Solar drops three independent biome patches, one field item and one ability. Reserve volcano box sockets for bridge landings so the solar roll rewards the climb.

## Stadium finales

Disable island spawns, rails and city events. Use identical start geometry for each rider. Compare distance at centimetre precision and time at simulation-tick precision. Award shared place if all listed comparisons tie.

| Finale | Course and scoring | Build and tie-break |
|---|---|---|
| HighJump | Two attempts from rest on a 50 m runway and fixed kicker. Record peak rider height above the ramp lip from takeoff until first ground contact or 15 s after launch. Highest peak wins. Failure to launch within 15 s scores zero. | Nimba on zephyr_wing with boost and glide. Release a full charge into the kicker, then pitch up. Compare the other attempt on a tie. |
| TargetFlight | Two launches from a 40 m tower. Score first landing by horizontal distance from target centre: ≤3 m earns 100, ≤7 m earns 60, ≤12 m earns 30. A miss or 30 s timeout earns zero. Sum both shots. | Sky_chariot with glide and turn can correct late. Break ties by closest landing, then second closest. A timeout counts as infinite distance. |
| DragRace | One 400 m straight from rest, isolated lanes, simultaneous green, empty charge at start. Earliest forward finish-plane crossing wins. At 45 s rank unfinished riders behind finishers by forward distance. | Blitz on turbo_wedge with top_speed and boost. Time the release so the machine reaches its ceiling early. Break same-tick finishes by fractional crossing time interpolated between tick positions. Equal unfinished distances share place. |
| DestructionDerby | 90 s in a 60 m radius bowl. A knockout earns 3 points for the last opposing rider to damage the victim within 5 s. Uncredited falls earn zero. Respawn after 3 s at full hull with 2 s contact immunity. Highest points wins. | Bolder on anvil_cruiser with weight, offense and defense. Force rivals away from the centre. Break ties by total opposing hull damage dealt (exclude overkill), then fewer deaths. |

Keep dimensions, timers and probabilities in game data when implementing. Headless acceptance checks should cover a stock cruiser reaching the garden via the chimney, a box spanning both boundaries of AllBoxesRare, a pickup exactly at 5:00, and equal results in every stadium.
