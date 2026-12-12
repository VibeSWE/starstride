# Starstride field atlas · Sunport Mega Island

From the center of Sunport, follow the river northwest for the forest or southeast for the harbor. Look north for Frostpeak and straight up from the northern edge of downtown for the Sky Citadel. This atlas uses map ID `sunport_city`. Coordinates are in meters, with east along +X, north along −Z and altitude along +Y.

## Scale and shoreline

A classic City Trial map roughly 160 m across would fit ten times across Sunport's nominal 1,600 m diameter. At the same proportions that gives about **100 times the area**. The 800 m reference radius encloses roughly 2.0 km² before accounting for the actual coves and headlands. The ocean extends to a radius of 1,250 m.

In `mega_field.py`, low-frequency noise warps the coordinates used to weight the seven surface biomes. Both elevation and color blend across those weights, so a meadow can rise gradually into a mesa without a rectangular seam. The coastline radius varies with bearing. It pulls back sharply at Harbor Bay, pushes out at the lighthouse and eases from bluff to beach to a seabed at −12 m. A river channel cuts low terrain along a line from Whisperwood (−520, −450) toward the drydock (410, 385). The central plaza stays level enough for a turnaround.

## Ten regions at a glance

The field defines seven surface regions, a cavern underpass and the elevated citadel. The cloud islets make a tenth exploration destination. Radius is the authored region radius from `BIOME_CENTERS`; blended terrain can extend beyond it.

| Region | Center (X, Z) | Radius | What to look for |
|---|---:|---:|---|
| Sunport Mega-Downtown | (0, 0) | 240 m | Pale plaza paving marks the low center. Climb toward the rooftops for the lever-operated skybridge. |
| Whisperwood Forest | (−420, −340) | 260 m | Two long wooded rises shelter the glades. Follow the river upstream to approach the hills gradually, or take the World Tree updraft. |
| Magma Volcano | (430, −340) | 270 m | Ribbed slopes climb toward a hollow caldera. The cone itself is centered at (440, −360), a little northeast of the region marker. |
| Redrock Canyon & Frontier Boomtown | (−430, 340) | 270 m | The trestle spans a gulch between banded mesas. Boomtown occupies a broad valley around (−320, 290), a level approach to the roundhouse. |
| Grand Coastal Harbor | (420, 350) | 260 m | The crescent inlet opens southeast. Find the lighthouse on the bluff overlooking the water, then descend to the ferry and dock switch. |
| Frostpeak Glacier | (0, −540) | 220 m | The alpine ridge overlooks a skating basin centered at (0, −430). The ski jump and its thermal offer a faster descent than the gondolas. |
| Emerald Windmill Meadows | (0, 520) | 220 m | Twin grassy hills flank the southern approach. The windmill rotors mark local drafts and the barn provides a sheltered machine swap. |
| Crystal Subterranean Cavern | (0, −280) | 220 m | The underpass occupies the −16 to +12 m layer. Look below the northern approach for the Turbo Bunker, cavern lift and cathedral vault. |
| Floating Sky Citadel | (0, −90) | 140 m | At **Y = 165 m**, the hangar and rainbow bridge overlook downtown. The Citadel Comet Cannon sends riders southwest toward the mesas. |
| Cloud Islets | Orbit about (0, −35) | 22 m orbit | Three moving cloud stones circle at Y = 66 m. Watch the next stone's approach before leaving the one beneath you. |

## Nine themed garages

Approach an unlocked door and wait until it is at least 80% open. Move near a turntable until the garage button shows the parked ride. Open it with a tap or `G` and confirm **Trade rides** to leave your old machine there. **Back** keeps both rides in place. The table lists the starting lineup for each session. The green repair ring is inside. The last column identifies garages with a rooftop launch pad for a flying exit. Hangar Bay and Energy Field describe entrance themes; the table gives each door's actual simulation style and initial lock state.

| Garage and anchor ID | (X, Z) | Door | Turntable machine IDs | Roof launch |
|---|---:|---|---|---|
| Sunport Turntable Garage · `city_turntable_garage` | (125, 82) | Rolling Shutter | `comet_star`, `turbo_wedge`, `swerve_blade` | Yes |
| Root Vault · `forest_root_vault` | (−445, −370) | Root Curtain | `zephyr_wing`, `shadow_dart` | — |
| Forge Hangar · `volcano_forge_hangar` | (320, −255) | Blast Door, locked | `anvil_cruiser`, `turbo_wedge` | Yes |
| Dusty Roundhouse · `western_roundhouse` | (−330, 290) | Double Barn Doors | `anvil_cruiser`, `swerve_blade`, `comet_star` | — |
| Harbor Drydock · `harbor_drydock` | (370, 390) | Rolling Shutter | `jet_skimmer`, `zephyr_wing` | — |
| Ice Chalet · `glacier_ice_chalet` | (−45, −490) | Double Barn Doors | `swerve_blade`, `jet_skimmer` | Yes |
| Meadow Barn Hangar · `meadows_barn_hangar` | (55, 485) | Double Barn Doors | `comet_star`, `sky_chariot` | — |
| Turbo Bunker · `cavern_turbo_bunker` | (0, −280) | Blast Door, locked | `shadow_dart`, `turbo_wedge` | — |
| Sky Vault Hangar · `sky_vault_hangar` | (0, −155) | Vault Gate, locked | `sky_chariot`, `zephyr_wing`, `comet_star` | Yes |

## Traversal and discoveries

- **8 Star Launch Cannons.** Enter the launcher and let it charge. Each follows a preset ballistic arc. Downtown and Magma send riders to the citadel. The other six links run forest → glacier, western mesa → downtown spire, harbor → volcano, glacier → harbor, meadows → city and citadel → western mesa.
- **16 aerial Sky Boost Rings.** Cross the opening to gain speed and extend a Flight Combo. Brief ground contact leaves room to recover; sustained contact breaks the chain. The six lines follow the volcano updraft, glacier ski jump, citadel-to-mesa dive, mesa-to-spire run, spire-to-lighthouse glide and forest canopy.
- **8 breakable secret walls.** Hit cracked material with speed and repeat if it holds. Hidden stat-patch vaults and caches lie behind the city sewer, forest ruins, magma cave, gold mine shaft, harbor sea cave, glacier ice vault, meadow barn and crystal cathedral walls.
- **6 switch-controlled crossings.** Watch for a lever, pressure pad or ring near the approach. The harbor dock pad operates a drawbridge. Other switches control the rooftop skybridge, volcano lava crossing, forest vault gate, glacier ice bridge and citadel rainbow bridge. Wait for the span to deploy before committing to a timed or hard-light crossing.
- **12 lift and wind zones.** Harbor geysers pulse, the volcano super-thermal lifts through its chimney, and two canyon wind tunnels push across the mesas. Other zones serve the World Tree, both meadow windmills, glacier ski jump, cavern bunker and the two citadel approaches.
- **Moving platforms and express grind rails.** Two gondolas traverse Frostpeak, a ferry crosses the harbor and a lift serves the cavern. The giant meadow windmill blades sweep through the air while the cloud stones orbit overhead. In Redrock, follow the Gold Mine Grind Rails toward the shaft for a fast ground-level approach.
- **Navigation and browser performance.** Read the minimap for position, the compass for heading and radar for nearby landmarks. Check altitude when two markers overlap. The streaming coordinator partitions the horizontal plane into 64 m spatial-hash cells by default and uses distance-based levels of detail to limit nearby work. The WASM performance target is 60 fps; actual frame time depends on device and scene.

## Three signature circuits

1. **Canopy to coast.** Take the Zephyr Wing from the Root Vault and ride the Canopy Catapult to Frostpeak. Ski-jump through the glacier ring line, then regroup at the ice vault for a ground-level detour. Take the Frostbite Bombard to Harbor Bay and follow the river northwest through town to return to Whisperwood.
2. **Skyline to gold mine.** Start at the downtown cannon and launch to the citadel. Take the Citadel Comet Cannon toward Redrock, then line up the mesa rings on your next glide. Drop to the Gold Mine Grind Rails and break the shaft wall for the hidden cache. The Mesa Long Gun closes the loop at the downtown spire.
3. **Lighthouse to lava rim.** Pick up a Zephyr Wing at Harbor Drydock and visit the sea-cave vault before climbing to the Lighthouse Lobber. Its arc takes you to the volcano. Catch the chimney lift, cross the updraft rings and take the Magma Mortar to the citadel. Descend toward the downtown spire and follow the lighthouse ring line back to the coast.
