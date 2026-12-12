# Starstride playtest guide

**Browser (WASM)** — Open the game in a WebGL2-capable browser. Tap or click to unlock audio. Select **Fullscreen** where available. If your controller hasn’t registered, press a face button with the game focused.

**Native** — Run `cargo run` from the project root. Choose a machine and a mode. Your machine accelerates on its own.

## Phone playtest

On a production build, check the network panel during a cold visit. The phone should fetch one `starstride-touch-…_bg.wasm` file. The course preview requests start while that file downloads. A normal reload should reuse the cached engine. Repeat with `?touch=0` and check that only the desktop engine loads. See the [download measurements](PERF_AND_FRAME_PACING.md#browser-downloads) for the timing method.

Test the release build on both Android Chrome and iPhone Safari. Begin with a cold load and repeat with the cache warm. Record the device, OS, browser, orientation and graphics setting alongside any timing or capture. Desktop viewport tests can exercise layout and synthetic pointer input. Hardware checks cover real two-thumb handling, audio, GPU performance and operating-system gestures.

1. Open the base URL. Check for the touch menu, readable rider and machine names, and reachable sound and help buttons. On a hybrid device, reload with `?touch=1` or `?touch=0` to force either interface.
2. Start Sky Meadow. Hold the blue stick slightly left through the countdown. Steer with one thumb while the other holds **Charge**, then release only the gold button. The ring empties, speed rises and steering continues. Try **Spin**, **Special** and the item button after collecting a power-up.
3. Turn the phone while holding both controls. The stick should recenter without a boost. Background the browser, return and check that the game pauses. Resume and finish three laps. Try **Again** and **Menu**.
4. Start **Free Run** on a cold connection. The loading indicator should clear before the ride begins. Pause, choose **Warp**, select Frostpeak and try pulling down on the stick on the jump. Test **Respawn**. Open **Garage** from pause, preview a different ride and go back. You should still be paused with your original ride.
5. Start **City Trial**, then pause and pick **Stadium finale**. Check the score and time remain readable, finish the event and return to the menu.
6. Check both orientations with browser bars, camera cutouts and the home indicator visible. Verify the help and warp panels scroll on short screens. Switch **Graphics** from Auto to Battery and Sharp, then reload and confirm the last selection persists when browser storage is available.

## Try the garage

1. From the main menu, open **Garage**. Check that all eight thumbnails appear. Select Zephyr Wing, turn the phone and compare its glide with Comet Star. **Equip ride** returns to the menu without starting a race.
2. Start **Free Run** and tap the parked ride above the steering stick near the first pedestal. Choose **Trade rides**. The same spot should now offer Zephyr Wing. Ride past without confirming and check that the machine stays put.
3. Open the garage during a race. Try a few rides and check that your rivals wait. Return with **Back** to keep your machine, or choose **Equip ride** and check that position, upgrades and lap progress carry over. In City Trial, the round timer should also wait. Check that swaps are disabled during the Stadium Finale.
4. Restart Free Run and check that the pedestals have their original machines. A normal pause, warp or respawn keeps trades intact.

## Try the handling

1. Start Sky Meadow Circuit with Comet Star. Tap **Space** as you steer into the first bend, then release toward the blue boost pad. Brush the striped curb and steer away. A brief scrape throws sparks, and staying against the curb bleeds speed.
2. Aim for the middle of an orange ramp. Leave the controls centered for a short jump that follows the bend. On the next lap, hold **S** to extend the glide and steer across the curve yourself.
3. Back at the menu, press **F** for Free Run, then **6** for the Frostpeak ski jump. Ride straight down the chute toward the golden rings. Press **R** to try again from the local hub or **6** to return to the top.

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
| Open Garage | G | Right shoulder |
| Browse rides | Arrow keys | D-pad |
| Confirm / cancel | Enter / Esc | South / East |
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
