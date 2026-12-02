# Starstride playtest guide

**Browser (WASM)** — Open the game in a WebGL2-capable browser and click the canvas to unlock audio. Select **Fullscreen** for a larger view. If your controller hasn’t registered, press a face button with the game focused.

**Native** — Run `cargo run` from the project root. Choose a machine and a mode. Your machine accelerates on its own.

## Controls

Gamepad directions refer to face-button positions. South is the bottom button.

| Action | Keyboard | Gamepad |
| --- | --- | --- |
| Steer | A / D | Left stick left / right |
| Charge, drift, boost | Hold Space or J, steer, then release to boost | Hold South, steer, then release |
| Fast-drop and auto-level in mid-air | Hold Space or J | Hold South |
| Pitch while gliding | W / S | Left stick up / down |
| Toggle inverted pitch | P | — |
| Quick Spin | E or a quick left-right steering wiggle | West or wiggle the left stick |
| Signature ability | Shift | North |
| Copy ability | Q or F | East |
| Swap machines at a garage | Hold G | Hold RT |
| Cycle to the next machine anywhere in Free Run | Tab or M | — |
| Warp to a biome hub in Free Run | 1–9 | — |
| Pause | Esc | — |
| Mute or unmute audio | V | — |
| Jump to the Stadium Finale during City Trial | F9 | — |
| Toggle performance HUD | F3 | — |
| Respawn in Free Run / quick restart in other modes | R | — |

## Pick a mode

**Air Ride** — Pick one of four circuits. When the **3-2-1-GO!** countdown ends, race three AI rivals over three laps. Check the live **1st–4th** standings to see who’s ahead, then see where you finish on the podium.

**City Trial** — Explore the 1,600 m Mega Island across ten regions. Swap machines at garages, launch from cannons, break through walls, and ride moving platforms to reach the island’s 16 Sky Boost Rings. Random events can change your route. Stay for a playable Stadium Finale, or press **F9** to jump straight to it.

**Grand Island Free Run** gives you unlimited time on the same island. Ride straight ahead from spawn to the Central Showroom Plaza. All eight machines are parked on pedestals around the plaza. Try a machine there, or press **Tab** or **M** anywhere to cycle to the next one. Press **1–9** to warp to a biome hub and **R** to respawn.

To tour the nine interconnected biomes, start in Sunport Downtown. Take the promenade rail toward Grand Harbor, then follow the coastal rail north toward Magma Volcano. Across the island, the canopy rail connects Whisperwood Forest with Frostpeak Glacier, and the canyon rail connects Redrock Canyon with Windmill Meadows. Dive into Crystal Cavern or launch from the downtown cannon to reach the Floating Sky Citadel.

## Mastering the Kirby Air Ride feel

- **Drift by feel.** All eight machines can drift. Hold Space into a bend and watch the slip angle between the nose and your direction of travel. Release when your path lines up with the exit so the boost carries you out of the turn.
- **Skim walls and chain rails.** Approach a wall at a shallow angle to carry speed through a glancing scrape. On a magnetic rail, sight the next rail before you leave the first and aim along it to chain the ride.
- **Recover from a stall.** If your nose drops during a slow glide, let the machine dive to regain speed before easing back toward level flight.
- **Stick a Perfect Flat Landing.** Hold Space in mid-air to fast-drop and auto-level. Watch the alignment halo (`align_halo`) as you descend. Touch down flat with alignment locked for a **+12% boost**.
