# Animation node binding map

The 15 GLBs contain 148 nodes. Each asset has one meshless scene root and one flat layer of mesh children. The tables give exact case-sensitive names from the binary JSON chunks. The root name is also the GLB filename stem. Roles follow the explicit classifiers in `character_profiles.rs` and `machine_profiles.rs`.

## Characters · 76 nodes

| Scene root | Nodes including root | Mesh role | Child nodes |
|---|---:|---|---|
| `blitz` | 13 | Body | `body`, `belly`, `eyes`, `eye_highlights` |
|  |  | FacialFlair | `muzzle`, `nose` |
|  |  | Feet | `feet` |
|  |  | Hands | `hands` |
|  |  | Headgear | `ears`, `ear_tips` |
|  |  | Trailing | `tail`, `tail_tip` |
| `bolder` | 8 | Body | `body`, `eyes` |
|  |  | FacialFlair | `brow`, `chest_gem` |
|  |  | Headgear | `crest` |
|  |  | Hands | `fists` |
|  |  | Feet | `feet` |
| `mr_flying_jelly_bean` | 11 | Body | `body`, `eye_highlights`, `eyes` |
|  |  | FacialFlair | `eyebrows`, `monocle`, `mustache` |
|  |  | Feet | `feet` |
|  |  | Hands | `hands` |
|  |  | Headgear | `top_hat` |
|  |  | Wings | `wings` |
| `nimba` | 10 | Body | `body`, `eyes`, `eye_highlights`, `scarf` |
|  |  | FacialFlair | `cloud_puffs` |
|  |  | Trailing | `tail_puff`, `scarf_tails` |
|  |  | Feet | `feet` |
|  |  | Hands | `hands` |
| `pip` | 12 | Body | `body`, `eyes`, `eye_highlights` |
|  |  | FacialFlair | `mouth` |
|  |  | Feet | `feet` |
|  |  | Hands | `hands` |
|  |  | Headgear | `goggle_strap`, `goggle_rims`, `goggle_lenses`, `antenna`, `antenna_star` |
| `tock` | 13 | Body | `body`, `head`, `eyes`, `belt`, `shoulders` |
|  |  | FacialFlair | `face_screen`, `chest_dial` |
|  |  | Headgear | `antenna`, `antenna_bulb` |
|  |  | SpinAccessory | `windup_key` |
|  |  | Hands | `hands` |
|  |  | Feet | `feet` |
| `vesper` | 9 | Body | `body`, `eyes`, `collar` |
|  |  | FacialFlair | `visor` |
|  |  | Headgear | `ears` |
|  |  | Feet | `feet` |
|  |  | Hands | `hands` |
|  |  | Trailing | `cape` |

## Machines · 72 nodes

| Scene root | Nodes including root | Mesh role | Child nodes |
|---|---:|---|---|
| `anvil_cruiser` | 9 | Rigid | `hull`, `armor_skirts`, `cabin`, `visor`, `exhaust` |
|  |  | RamOrShield | `ram_plate`, `horns` |
|  |  | ThrusterGlow | `exhaust_glow` |
| `comet_star` | 8 | Rigid | `board`, `star_inlay`, `seat`, `exhaust` |
|  |  | WingTip | `tip_lights` |
|  |  | ThrusterGlow | `exhaust_glow` |
|  |  | HoverRing | `hover_ring` |
| `jet_skimmer` | 13 | Rigid | `turbine`, `intake_ring`, `intake`, `exhaust`, `saddle`, `handlebar`, `skids`, `struts` |
|  |  | SpinnerOrWheel | `spinner` |
|  |  | ThrusterGlow | `exhaust_glow` |
|  |  | AeroWing | `stub_wings` |
|  |  | ActiveSpoiler | `tail_fin` |
| `shadow_dart` | 8 | Rigid | `fuselage`, `canopy`, `exhaust` |
|  |  | AeroWing | `wings` |
|  |  | ActiveSpoiler | `fins` |
|  |  | WingTip | `running_lights` |
|  |  | ThrusterGlow | `exhaust_glow` |
| `sky_chariot` | 10 | Rigid | `keel`, `floor` |
|  |  | RamOrShield | `shield`, `shield_rim` |
|  |  | WingTip | `prow_star` |
|  |  | SpinnerOrWheel | `hover_wheels`, `wheel_hubs` |
|  |  | AeroWing | `wings` |
|  |  | ThrusterGlow | `thruster_glow` |
| `swerve_blade` | 9 | AeroWing | `blade` |
|  |  | Rigid | `blade_inlay`, `pod`, `canopy`, `exhaust` |
|  |  | WingTip | `blade_tips` |
|  |  | ActiveSpoiler | `tail_fin` |
|  |  | ThrusterGlow | `exhaust_glow` |
| `turbo_wedge` | 7 | Rigid | `hull`, `canopy`, `exhaust` |
|  |  | AeroWing | `fins` |
|  |  | ActiveSpoiler | `spoiler` |
|  |  | ThrusterGlow | `exhaust_glow` |
| `zephyr_wing` | 8 | Rigid | `fuselage`, `nose`, `canopy` |
|  |  | AeroWing | `wings` |
|  |  | WingTip | `wing_tips` |
|  |  | ActiveSpoiler | `tail` |
|  |  | ThrusterGlow | `engine_glow` |

## Pivots and inheritance

Every root and mesh node has identity rest translation, rotation and scale. Mesh positions are baked into the vertices. The authored pivot of **every node is (0, 0, 0) in model space**. Rotating the imported `top_hat` node directly swings it about the rider origin. Rotating `hover_wheels` rotates the entire wheel set about the machine origin. Paired hands, wings and wheels each occupy a single node wherever the inventory lists a single name. Independent left/right hinges require additional geometry or deformation support.

A root delta moves every child, including rigid trim. A child delta moves only that mesh. For example, Blitz's `tail_tip` needs the same trailing transform as `tail` to follow its wag. `PartDelta::apply_to` adds translation in parent space, postmultiplies rest rotation by the Y-X-Z delta (yaw, pitch, roll), and multiplies rest scale componentwise. To introduce a runtime hinge at a chosen point **p**, apply **p + R S (v − p)** to a rest vertex **v**. The file supplies no anatomical hinge coordinates.

| Machine role | Local response from the machine profile |
|---|---|
| Rigid | Inherits the root pose. |
| AeroWing | Rolls about Z with flap, sags along −Y under charge, widens on X above nominal thrust. |
| WingTip | Same roll axis at 1.4× wing amplitude before clamping. Charge lowers it and charge/thrust change uniform scale. |
| ThrusterGlow | Thrust/charge widen X and Y. Excess thrust lengthens Z and offsets the plume along +Z. |
| SpinnerOrWheel | Jet Skimmer spins about Z. Sky Chariot wheels and hubs share the X angle. |
| HoverRing | Spins about Y, lowers under charge, expands in X/Z with charge and thrust. |
| ActiveSpoiler | Pitches about X with spoiler demand plus charge bias. |
| RamOrShield | Charge lowers Y, pushes toward −Z, pitches about −X and increases uniform scale. |

## State response matrix

Read each cell through the inventory for the selected model. Whole-rider and whole-machine motion carries all listed meshes. The last column identifies additional part channels produced by the procedural samples. A role absent from that model contributes no geometry. The matrix describes sampler outputs and their binding targets. All 15 assets are clip-free.

| State | Whole rider and machine | Additional sub-mesh response |
|---|---|---|
| Idle | Rider breathes and shifts with machine hover bob and pitch. | Hands poise, Trailing flutters, SpinAccessory and rotating machine parts turn slowly, ThrusterGlow pulses. |
| Cruise | Rider leans forward and banks with speed and steer. Machine pitches and banks. | Hands reach for the grip, Trailing flutters faster, spinner/wheel and ring spin rate follows speed, ThrusterGlow follows thrust. |
| Drift | Rider shifts across the seat as the machine carves and banks. | Hands counterbalance, Trailing whips, spin rate rises with speed and charge, ThrusterGlow responds to drift load. Charge also engages the profile responses above. |
| Charge Crouch | Rider braces low. Machine squats, pitches down and trembles near overcharge. | Hands brace, wings tuck, ThrusterGlow swells. AeroWing, WingTip, HoverRing, ActiveSpoiler and RamOrShield apply their charge deltas. |
| Boost Snap | Rider recoils as the machine pitches up and stretches lengthwise. | Hands fling outward/up, wings flare, ThrusterGlow lengthens. WingTip and HoverRing scale with thrust. |
| Ramp Takeoff | Machine pops up and stretches vertically. Rider hops off the seat. | Hands lift, Wings and machine flap surfaces open into the first downstroke, Trailing streams back. |
| Soar Flight | Machine rises on the power stroke and banks with steer. Rider leans into flight. | Hands reach forward, Wings and machine flap surfaces cycle wide, Trailing follows pitch and stroke. |
| Dive Tuck | Rider flattens low. Machine pitches down, lengthens and vibrates with speed. | Hands sweep back, wings narrow and tremble around a tucked angle, Trailing streams aft. |
| Stall Flutter | Rider and machine shudder as lift falls and the nose drops. | Hands wave, wings flutter about a drooped angle, Trailing oscillates. Stall flash is a separate intensity output. |
| Quick Spin | Machine hops and yaws through the spin. Rider sinks into the seat. | Hands spread, Feet tuck, wings widen, ThrusterGlow surges. |
| Rail Grind | Machine vibrates and banks. Rider turns sideways, crouches rhythmically and leans with steering. | Hands swing opposite the lean, Feet shift and compress, wings narrow, ThrusterGlow follows grind speed. |
| Perfect Landing | Machine compresses vertically, expands laterally and rebounds. Rider dips then springs up. | Hands dip and rise with the celebratory pop. The landing ring is a separate effect. |
| Signature Flourish | Character-specific rider pose over the underlying machine motion. | Body, Hands, Headgear and FacialFlair take the character deltas below where present. Jelly Bean also drives Wings. |

### Signature targets

| Rider | Distinguishing movement |
|---|---|
| Mr Flying Jelly Bean | Raises hands and doffs top hat forward. Wings burst and eyebrows, monocle and mustache share flair scaling. |
| Blitz | Body crouches and rolls, ears and ear tips snap up, hands shift and muzzle/nose pulse. Tail and tip share the separate Trailing role. |
| Bolder | Fists pump skyward, crest tilts and brow/chest gem swell. |
| Nimba | Body rises and yaws, hands float up and cloud puffs swell. The headgear channel has no bound mesh. |
| Pip | Body hops, hands lift and the goggles, antenna and star share the bouncing headgear pose. Mouth receives flair scale. |
| Tock | Body yaws through a full turn, antenna and bulb bob, hands shift, face screen and chest dial pulse. Windup key has its own SpinAccessory role. |
| Vesper | Body rocks back and snaps forward, ears pitch, hands shift and visor scales. Cape uses the separate Trailing role. |
