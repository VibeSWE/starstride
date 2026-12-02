# Starstride animation direction

At chase-camera distance the rider's shoulders, the deck edge and the daylight between them tell the player what their hands just did. Stage those three shapes first. A player following another racer should be able to call the release of a boost with the sound off.

## What Kirby Air Ride teaches

Kirby Air Ride gives the A button several jobs. Pushing the machine down brakes and stores charge, steering during the push carves a drift, and release converts preparation into speed. That makes the duration of a pose informative. From behind, the inside lean tells us which way the racer is carving while the low silhouette tells us the button is still held. For Starstride, deepen the crouch as energy builds, let a small vibration creep into the extremities at full charge, then spend that entire compressed silhouette in one explosive forward stretch. [Nintendo's machine controls](https://www.nintendo.co.jp/ngc/gkyj/what2/index.html)

In flight, Nintendo describes a trade between nose-up reach and nose-down speed. Its quick spin turns a rapid left-right stick gesture into a visible rotation. Its successful landing aligns the deck parallel to the ground, preserves speed and earns both a light ring and a glance from Kirby. The glance matters because it comes *after* contact. The player sees the cause before the congratulation. [Nintendo's advanced techniques](https://www.nintendo.co.jp/ngc/gkyj/tech/index.html)

Our staging builds on those reads. Open a wedge of sky under the rider's chin during a glide and close it into a narrow tuck on a nosedive. As lift runs low, flash the wing edges gently and let the tips flutter so the warning survives in monochrome. Trace a full 720° quick spin with one conspicuous shoulder or fin passing the camera twice. On a rail, hold the chassis on one line while the rider reaches across it for balance. At touchdown let a parallel deck kiss the slope along its length. A nose-bonk instead catches one end first and pitches the rider over that contact point. These angles, counts and accents are Starstride choreography.

## Fifteen playable silhouettes

Times below are proposed art timings in 60 Hz ticks. Attach anticipation and recovery to visual children of the simulation body. Input, contact, launch direction and control recovery always follow gameplay time.

| State | Entry and first readable pose | Movement, secondary accents and exit |
|---|---|---|
| IdleHover | At rest, sit tall enough to leave a window between elbows and waist. | Lift the hover ring through one shallow breath over 90 ticks. The rider's weight follows the deck a beat later. Fade the breath as speed rises. |
| CruiseGlide | In ordinary ground travel, slide the chest forward with hips planted. | Keep the deck nearly level. Stream scarf and ears aft in proportion to airspeed. A small shoulder tilt previews ordinary steering. |
| DriftCarve | On a sustained drift, drop the inside shoulder and plant the outside foot. | Show the outside edge of the deck to the camera. The tail swings wide while the rider looks toward the exit. Layer charge compression down the same leaning axis. |
| ChargeCrouch | During a held push, draw knees up and elbows in. | Close the gap above the deck in proportion to stored charge. At saturation, shiver the hat brim or key through a tiny arc while holding the torso low until release. |
| BoostSnap | On boost impulse, throw the chest through the low pose in two ticks. | Stretch along travel with feet anchored. The spoiler kicks and trailing fabric catches up over eight ticks. Scale the stretch to the actual impulse. |
| RampTakeoff | At ramp separation, let the nose continue along the ramp tangent. | Unfold knees over four ticks. Wing roots spread ahead of the tips and the tail hangs briefly below the deck. Hand pitch to the flight pose at clearance. |
| SoarFlight | In supported flight, open the chest, raise the chin and expose the underside of the nose. | Hold long wing lines. Bank gently with steering and let the scarf float at shoulder height. Vary extension with available lift. |
| DiveTuck | On committed nose-down flight, draw head and elbows behind the nose. | Sweep wings inward and tail straight back. Keep the rear edge visible above the head. Reopen from the shoulders as pitch recovers. |
| LowLiftFlutter | On the low-lift warning, preserve heading and bend the outer wing panels. | Give two shallow tip beats followed by a longer rest. Pulse edge brightness once per second. A wingless model repeats the rhythm with elbows. Stop immediately on recovered lift or touchdown. |
| StallWobble | On confirmed stall, let one shoulder fall and the opposite hand reach out. | Rock the whole span once to either side while the nose drops. Keep the broad, slow roll distinct from the local tip tremor of low lift. Recenter as control returns. |
| QuickSpinTwirl | On spin start, gather elbows and bring the bright outside hand into view. | Traverse an unwrapped yaw from 0° to 720° over the spin window. Extend the hand at each side-on pass. Finish square to current heading with one short fabric overshoot. |
| RailGrindSurf | On rail capture, align the keel to the rail tangent and stand sideways. | Separate the hands across the rail. Hips make small corrections toward the inside of each bend while the scarf streams along the track. Release the planted stance at rail exit. |
| LandingImpact | At first contact, establish deck angle against the local slope. | A clean landing compresses both knees together. A front-edge catch folds the chest first, then rocks the rear down. Recover with the simulation's outgoing speed. |
| CannonBallistic | At cannon release, point the entire assembly down the launch tangent and brace both arms. | Pin ears, wings and spoiler close through forced travel. Follow the trajectory with a compact outline even past the apex. Open into the applicable pose when steering returns. |
| SignatureFlourish | After a confirmed perfect contact, keep the feet settled and clear space beside the head. | Play the rider's short acknowledgment below while the chassis continues to steer. Yield immediately to a charge, warning, launch or impact. |

When cues coincide, show the constrained trajectory of cannon or rail first. Apply touchdown on the contact edge once. Preserve any active drift lean beneath the charge pose and replace crouch with snap on the release tick. In free flight, stall owns the torso and low lift owns the tips. A spin uses a dedicated visual yaw pivot so steering can continue underneath it. Cross-fade sustained poses over four to six ticks, keeping contact and impulse accents sharp.

## Follow-through at 60 Hz

The Disney principles of overlapping action and follow-through give the player a way to feel material and weight. Apply them with Nintendo-style economy of gesture. When a rider brakes, the chest stops, the goggles slide on their strap, then the antenna describes the last little arc. Three stops at different times make one braking action legible. The following springs are a proposed implementation for Starstride.

Give a hat hinge one scalar angle and angular velocity. Give a scarf tip a local displacement and velocity with three components. Each fixed tick of duration h = 1/60 second, evaluate acceleration as ω²(target − position) − 2ζω velocity, update velocity by acceleration × h, then position by the new velocity × h. Use radians for hinges and ω = 2πf for frequency f in Hz. Apply the vector equation per component in the moving attachment's local frame. Drive targets with the parent’s measured acceleration and airflow so the lag changes sign naturally on braking.

| Attachment | Starting frequency and damping ratio | Direction and constraint |
|---|---|---|
| Hat and monocle | 4 Hz, 0.80 | Pitch the brim up to 10°. Let the monocle swivel a few degrees around its rim mount, always clear of the eye. |
| Cape and scarf | 2.5 Hz, 0.65 | Drive a shoulder pivot and one distal tip. Lock the collar, limit reach to fabric length and keep the tip behind the torso in cruise. |
| Tail and ears | 3 Hz, 0.70 | Bias the tail opposite lateral acceleration. Pivot each ear at its base with a smaller range so the fox keeps its profile. |
| Antenna and crest | 3.5 Hz, 0.75 | Bend Pip's antenna from its base. Bolder's rigid crest follows head rotation with its light pulse carrying the softer accent. |

Compose each offset from its authored rest transform after the main pose. Clamp travel at its limit and remove outward velocity there. Reset offsets on respawn, teleport or browser-tab resume. Run the same fixed update on native and WASM, interpolate previous and current offsets for display and bound catch-up work after a hitch. A spinner or winding key uses continuous angular phase. A few pivots and reusable spring values can animate either authored mesh parts or procedural shapes, without a baked clip per rider, machine and state combination.

## Perfect landing and rider signatures

Judge alignment against the contact plane, including bank on a side slope. The simulation supplies the landing grade and the resulting velocity. On a perfect result, flatten the deck to the tangent, compress at contact, send a thin expanding ring along the surface and settle by tick six. Begin the signature on tick seven and finish within roughly half a second. On a nose-bonk, center the initial recoil at the front edge, sweep the rider's hands forward and settle heelward in two diminishing rocks. Preserve a quieter, symmetrical knee bend for an ordinary landing.

| Rider | Perfect-landing performance |
|---|---|
| Pip | **Star salute.** Oversized goggles slip one notch on impact. Pip pushes them home with one palm, then looks up as the star antenna springs past vertical and back. |
| Nimba | **Cloud curtsy.** The puff sinks in a sleepy bow while the scarf continues floating. On the rise, the long end rolls over one shoulder in a soft wave. |
| Blitz | **Hot-paw flick.** Plant one paw, snap the other outward and cock one ear toward the racers behind. The tail sweeps once across the rear outline as the ears stream back into cruise. |
| Bolder | **Crystal knuckle tap.** Heavy hands rise slowly and touch once in front of the crest. A mint pulse climbs the crystal as the hands settle separately onto the controls. |
| Vesper | **Twilight curtain.** Draw the cape across one shoulder, turn just enough to reveal the bright lining, then let the hem peel away last as the head faces forward. |
| Tock | **Clockwork bow.** Hinge the torso forward in two precise increments. The windup key turns an extra half rotation and clicks into its detent just after the torso straightens. |
| Mr. Flying Jelly Bean | **Monocle Tip & Rainbow Wing Flutter.** Lift one wingtip to tip the monocle, cant the top hat in acknowledgment and hold the mustache impeccably level. Open both rainbow wings for two broad, symmetrical beats, then fold them under the brim's silhouette. The symmetry and upright posture distinguish this salute from a low-lift flutter. |

## Eight machine personalities

Machine motion lives below the seat. Preserve each rider's gesture on every chassis, including pairings outside their favorites.

| Machine | Defining action at chase distance |
|---|---|
| Comet Star | The balanced board teaches timing. Its two rear points dip together under charge, the hover ring contracts evenly and the whole star opens flat on release. |
| Zephyr Wing | High lift and long airtime deserve a sustained gull silhouette. Flex at the wing roots on takeoff, then allow one ripple to reach the tips before holding the span fully extended. |
| Turbo Wedge | The strong drift and boost read in the spoiler. It stands up like an air brake through the carve, then slaps flat as the nose lunges through release. |
| Anvil Cruiser | Give the armored chassis shallow travel and a deliberate recovery. On its brief flights the rider lifts visibly above a nearly rigid deck. At touchdown the low hover ring spreads wide under the weight. |
| Shadow Dart | At top speed the twin fins form one narrow needle. Give them a small differential cant at turn entry and hold the long outside edge through its wide arc. |
| Jet Skimmer | The turbine spinner catches speed almost immediately. Stage its broad blades with an asymmetric hub mark so the rotation reads at cruise. Give the pod a short kick on release. |
| Swerve Blade | Let its crescent announce a hairpin. The inside blade dips, the outside blade lifts and the rider's hips cross center smartly on a reverse carve. |
| Sky Chariot | Carry its weight high and steady. Golden wing roots open like carriage doors, tips arriving a beat later. Hold the deck composed on approach so the rider's finer gestures remain visible. |

Review a downhill perfect landing, a low-lift turn and a charge-to-boost exit from the actual chase camera with trails and color disabled. Repeat with the smallest rider on the widest machine. At 30, 60 and 120 rendered frames per second the contact tick, two spin revolutions and order of spring recovery should agree. Those checks expose a hidden deck edge or a missing pose beat before surface detail disguises it.
