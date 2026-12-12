//! Quick-Spin attack, City Trial box smashing, and rider-vs-rider bump combat.
//!
//! Everything here is pure, deterministic math over plain values so it runs identically
//! on native and `wasm32-unknown-unknown` and can be covered headlessly by `cargo test`.

use bevy::prelude::*;

use crate::config::MachineSpec;
use crate::items::CollectedPatches;
use crate::physics::HoverKinematics;

// ---------------------------------------------------------------------------
// Tuning constants
// ---------------------------------------------------------------------------

/// How long a Quick Spin stays active (seconds).
pub const QUICK_SPIN_DURATION: f32 = 0.45;
/// Lockout after a spin finishes before another can trigger (seconds).
pub const QUICK_SPIN_COOLDOWN: f32 = 0.35;
/// Window in which the steering wiggle reversals must happen (seconds).
pub const WIGGLE_WINDOW: f32 = 0.38;
/// Steering magnitude that counts as a committed left/right flick.
pub const WIGGLE_STEER_THRESHOLD: f32 = 0.55;
/// Number of left<->right reversals inside [`WIGGLE_WINDOW`] that trigger a spin.
pub const WIGGLE_REVERSALS_REQUIRED: usize = 2;
/// Radius of the spin hitbox around the rider (metres).
pub const QUICK_SPIN_ATTACK_RADIUS: f32 = 3.2;
/// Total visual yaw rotation over one spin (two full turns = 720°).
pub const QUICK_SPIN_TOTAL_ANGLE: f32 = std::f32::consts::TAU * 2.0;

/// Base hit points for a weight-1.0 machine with no patches.
pub const BASE_MAX_HP: f32 = 100.0;
/// Shield points granted per collected defense patch.
pub const SHIELD_PER_DEFENSE: f32 = 5.0;
/// Shield cap so stacking defense never makes a rider untouchable.
pub const MAX_SHIELD_HP: f32 = 50.0;
/// Invulnerability window after taking a hit (seconds).
pub const DAMAGE_IFRAMES: f32 = 0.5;
/// Exponential decay rate of residual knockback velocity (1/s).
pub const KNOCKBACK_DAMPING: f32 = 4.0;

/// Speed at or above which a racer smashes a box outright (before offense bonuses).
pub const BOX_SMASH_SPEED: f32 = 48.0;
/// Lowest smash threshold reachable via offense patches.
pub const BOX_SMASH_SPEED_FLOOR: f32 = 28.0;
/// Below this speed a non-spinning racer does not damage boxes at all.
pub const BOX_MIN_GRAZE_SPEED: f32 = 0.5;

/// Minimum knockback for any bump so contact always feels punchy.
pub const MIN_BUMP_IMPULSE: f32 = 6.0;
/// Hard cap on knockback speed to keep collisions readable.
pub const MAX_KNOCKBACK: f32 = 40.0;
/// Flat bonus damage dealt by a Quick-Spin hit.
pub const SPIN_BONUS_DAMAGE: f32 = 12.0;

fn finite_or(value: f32, fallback: f32) -> f32 {
    if value.is_finite() { value } else { fallback }
}

fn sanitize_dt(dt: f32) -> f32 {
    if dt.is_finite() { dt.max(0.0) } else { 0.0 }
}

// ---------------------------------------------------------------------------
// Quick Spin
// ---------------------------------------------------------------------------

/// Quick-Spin detector and state for a rider.
///
/// Triggers either from a rapid left<->right steering wiggle or from the dedicated
/// spin button (`E` / Gamepad West), passed in as `spin_pressed`.
#[derive(Component, Debug, Clone, Default)]
pub struct QuickSpinState {
    /// Remaining active spin time (seconds); `> 0` while spinning.
    pub active_timer: f32,
    /// Remaining lockout after a spin ends (seconds).
    pub cooldown: f32,
    /// Visual yaw offset in radians, easing from `0` to [`QUICK_SPIN_TOTAL_ANGLE`].
    pub spin_angle: f32,
    /// Hitbox radius around the rider while spinning (metres).
    pub attack_radius: f32,
    /// Timestamps (on the internal clock) of recent steering reversals.
    pub wiggle_history: Vec<f32>,
    /// Last committed steering direction: `-1`, `0` (none yet) or `1`.
    last_steer_dir: i8,
    /// Previous frame's button state, used for edge detection.
    prev_spin_pressed: bool,
    /// Monotonic local clock for the wiggle window.
    clock: f32,
}

impl QuickSpinState {
    pub fn is_spinning(&self) -> bool {
        self.active_timer > 0.0
    }

    /// True when a new spin may trigger (not spinning and cooldown elapsed).
    pub fn is_ready(&self) -> bool {
        !self.is_spinning() && self.cooldown <= 0.0
    }

    /// Normalized spin progress in `[0, 1]` (0 when idle).
    pub fn progress(&self) -> f32 {
        if self.is_spinning() {
            (1.0 - self.active_timer / QUICK_SPIN_DURATION).clamp(0.0, 1.0)
        } else {
            0.0
        }
    }

    /// Hitbox radius currently in effect (0 when not spinning).
    pub fn current_attack_radius(&self) -> f32 {
        if self.is_spinning() {
            self.attack_radius
        } else {
            0.0
        }
    }

    /// Advances the detector by `dt`. Returns `true` on the frame a Quick Spin triggers.
    pub fn step_quick_spin(&mut self, steer: f32, spin_pressed: bool, dt: f32) -> bool {
        let dt = sanitize_dt(dt);
        let steer = finite_or(steer, 0.0).clamp(-1.0, 1.0);
        self.clock += dt;

        // Tick timers: cooldown only begins once the active spin has finished.
        if self.active_timer > 0.0 {
            self.active_timer = (self.active_timer - dt).max(0.0);
            if self.active_timer <= 0.0 {
                self.cooldown = QUICK_SPIN_COOLDOWN;
                self.attack_radius = 0.0;
            }
        } else if self.cooldown > 0.0 {
            self.cooldown = (self.cooldown - dt).max(0.0);
        }

        // Wiggle detection: record committed direction reversals.
        if steer.abs() >= WIGGLE_STEER_THRESHOLD {
            let dir: i8 = if steer > 0.0 { 1 } else { -1 };
            if self.last_steer_dir != 0 && dir != self.last_steer_dir {
                self.wiggle_history.push(self.clock);
            }
            self.last_steer_dir = dir;
        }
        let window_start = self.clock - WIGGLE_WINDOW;
        self.wiggle_history.retain(|&t| t >= window_start);

        let button_edge = spin_pressed && !self.prev_spin_pressed;
        self.prev_spin_pressed = spin_pressed;
        let wiggled = self.wiggle_history.len() >= WIGGLE_REVERSALS_REQUIRED;

        let triggered = self.is_ready() && (button_edge || wiggled);
        if triggered {
            self.active_timer = QUICK_SPIN_DURATION;
            self.cooldown = 0.0;
            self.attack_radius = QUICK_SPIN_ATTACK_RADIUS;
            self.wiggle_history.clear();
        }

        self.spin_angle = if self.is_spinning() {
            // Ease-out cubic: snappy start, smooth settle at 720°.
            let t = self.progress();
            let eased = 1.0 - (1.0 - t).powi(3);
            eased * QUICK_SPIN_TOTAL_ANGLE
        } else {
            0.0
        };

        triggered
    }
}

// ---------------------------------------------------------------------------
// Health
// ---------------------------------------------------------------------------

/// Rider health and combat stats.
#[derive(Component, Debug, Clone)]
pub struct CombatHealth {
    pub max_hp: f32,
    pub current_hp: f32,
    pub invulnerable_timer: f32,
    pub shield_hp: f32,
    /// Residual knockback velocity, added on top of normal hover motion and damped over time.
    pub knockback_vel: Vec3,
    /// Effective weight (machine + weight patches).
    pub weight: f32,
    /// Offense bonus from patches.
    pub offense: f32,
    /// Defense bonus from patches.
    pub defense: f32,
}

impl Default for CombatHealth {
    fn default() -> Self {
        Self::from_stats(1.0, &CollectedPatches::default())
    }
}

impl CombatHealth {
    /// Builds combat stats from a machine and the rider's collected patches.
    pub fn from_machine(spec: &MachineSpec, patches: &CollectedPatches) -> Self {
        Self::from_stats(spec.weight, patches)
    }

    /// Builds combat stats from a raw base weight and collected patches.
    pub fn from_stats(base_weight: f32, patches: &CollectedPatches) -> Self {
        let weight = finite_or(base_weight + patches.weight, 1.0).clamp(0.3, 4.0);
        let offense = finite_or(patches.offense, 0.0).max(0.0);
        let defense = finite_or(patches.defense, 0.0).max(0.0);
        // Heavier frames are tankier: 0.75x HP at weight 0, 1.0x at weight 1.
        let max_hp = (BASE_MAX_HP * (0.75 + 0.25 * weight) + finite_or(patches.max_hp, 0.0))
            .clamp(1.0, 999.0);
        let shield_hp = (defense * SHIELD_PER_DEFENSE).clamp(0.0, MAX_SHIELD_HP);
        Self {
            max_hp,
            current_hp: max_hp,
            invulnerable_timer: 0.0,
            shield_hp,
            knockback_vel: Vec3::ZERO,
            weight,
            offense,
            defense,
        }
    }

    pub fn is_knocked_out(&self) -> bool {
        self.current_hp <= 0.0
    }

    pub fn is_invulnerable(&self) -> bool {
        self.invulnerable_timer > 0.0
    }

    pub fn hp_fraction(&self) -> f32 {
        (self.current_hp / self.max_hp).clamp(0.0, 1.0)
    }

    /// Ticks i-frames and damps residual knockback.
    pub fn tick(&mut self, dt: f32) {
        let dt = sanitize_dt(dt);
        self.invulnerable_timer = (self.invulnerable_timer - dt).max(0.0);
        self.knockback_vel *= (-KNOCKBACK_DAMPING * dt).exp();
        if self.knockback_vel.length_squared() < 1e-4 {
            self.knockback_vel = Vec3::ZERO;
        }
    }

    /// Adds a knockback impulse (clamped to [`MAX_KNOCKBACK`]).
    pub fn add_knockback(&mut self, impulse: Vec3) {
        if impulse.is_finite() {
            self.knockback_vel = (self.knockback_vel + impulse).clamp_length_max(MAX_KNOCKBACK);
        }
    }

    /// Restores full HP and clears knockback (e.g. respawn after a KO).
    pub fn revive(&mut self) {
        self.current_hp = self.max_hp;
        self.knockback_vel = Vec3::ZERO;
        self.invulnerable_timer = DAMAGE_IFRAMES * 3.0;
    }
}

/// Result of [`apply_damage`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum DamageOutcome {
    /// Hit ignored due to invulnerability frames.
    Invulnerable,
    /// Rider survives. `absorbed` went into the shield, `dealt` into HP.
    Alive { absorbed: f32, dealt: f32 },
    /// Rider's HP reached zero.
    KnockedOut { absorbed: f32, dealt: f32 },
}

/// Applies damage: shield absorbs first, i-frames block hits, reports survival.
pub fn apply_damage(health: &mut CombatHealth, amount: f32) -> DamageOutcome {
    if health.is_knocked_out() {
        return DamageOutcome::KnockedOut {
            absorbed: 0.0,
            dealt: 0.0,
        };
    }
    let amount = finite_or(amount, 0.0);
    if amount <= 0.0 {
        return DamageOutcome::Alive {
            absorbed: 0.0,
            dealt: 0.0,
        };
    }
    if health.is_invulnerable() {
        return DamageOutcome::Invulnerable;
    }

    let absorbed = amount.min(health.shield_hp.max(0.0));
    health.shield_hp -= absorbed;
    let dealt = (amount - absorbed).min(health.current_hp);
    health.current_hp = (health.current_hp - dealt).max(0.0);
    health.invulnerable_timer = DAMAGE_IFRAMES;

    if health.is_knocked_out() {
        DamageOutcome::KnockedOut { absorbed, dealt }
    } else {
        DamageOutcome::Alive { absorbed, dealt }
    }
}

// ---------------------------------------------------------------------------
// Box strikes
// ---------------------------------------------------------------------------

/// Damage dealt to a breakable City Trial box.
///
/// Quick-spinning or high-speed (boosting) racers smash the box outright; slower
/// grazes chip a speed-scaled amount boosted by offense.
pub fn resolve_box_strike(
    racer_speed: f32,
    is_spinning: bool,
    offense_bonus: f32,
    box_hp: f32,
) -> f32 {
    let box_hp = finite_or(box_hp, 0.0);
    if box_hp <= 0.0 {
        return 0.0;
    }
    let speed = finite_or(racer_speed, 0.0).abs();
    let offense = finite_or(offense_bonus, 0.0).max(0.0);

    if is_spinning {
        return box_hp;
    }
    let smash_speed = (BOX_SMASH_SPEED - offense * 2.0).max(BOX_SMASH_SPEED_FLOOR);
    if speed >= smash_speed {
        return box_hp;
    }
    if speed < BOX_MIN_GRAZE_SPEED {
        return 0.0;
    }
    let chip = (2.0 + speed * 0.25) * (1.0 + offense * 0.15);
    chip.min(box_hp)
}

// ---------------------------------------------------------------------------
// Rider vs rider collisions
// ---------------------------------------------------------------------------

/// Snapshot of one rider at the moment of contact.
#[derive(Debug, Clone, Copy)]
pub struct CollisionParticipant {
    pub position: Vec3,
    pub velocity: Vec3,
    pub weight: f32,
    pub offense: f32,
    pub defense: f32,
    pub is_spinning: bool,
}

impl CollisionParticipant {
    /// Builds a snapshot from live ECS components.
    pub fn from_components(
        kinematics: &HoverKinematics,
        health: &CombatHealth,
        spin: &QuickSpinState,
    ) -> Self {
        let velocity = kinematics.forward_xz() * kinematics.forward_speed
            + Vec3::Y * kinematics.vertical_velocity
            + health.knockback_vel;
        Self {
            position: kinematics.position,
            velocity,
            weight: health.weight,
            offense: health.offense,
            defense: health.defense,
            is_spinning: spin.is_spinning(),
        }
    }
}

/// Knockback velocities and damage for both riders of a collision.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct CollisionImpulse {
    pub knockback_a: Vec3,
    pub knockback_b: Vec3,
    pub damage_to_a: f32,
    pub damage_to_b: f32,
}

fn hit_damage(
    closing: f32,
    attacker: &CollisionParticipant,
    defender: &CollisionParticipant,
    attacker_w: f32,
    defender_w: f32,
) -> f32 {
    let weight_factor = (attacker_w / defender_w).sqrt().clamp(0.6, 1.6);
    let mut dmg = (2.0 + closing * 0.35) * weight_factor;
    dmg *= 1.0 + attacker.offense.max(0.0) * 0.15;
    if attacker.is_spinning {
        dmg = dmg * 1.5 + SPIN_BONUS_DAMAGE;
    }
    if defender.is_spinning && !attacker.is_spinning {
        // A spinning defender deflects most of a plain bump.
        dmg *= 0.25;
    }
    dmg / (1.0 + defender.defense.max(0.0) * 0.15)
}

/// Horizontal contact for two hover hulls. A rider flying over another
/// gradually clears it rather than receiving a full side hit at the apex.
#[derive(Debug, Clone, Copy)]
pub struct HullContact {
    pub normal: Vec3,
    pub depth: f32,
    pub share_a: f32,
}

impl HullContact {
    pub fn between(
        a: &CollisionParticipant,
        b: &CollisionParticipant,
        diameter: f32,
    ) -> Option<Self> {
        let delta = b.position - a.position;
        let planar = Vec3::new(delta.x, 0., delta.z);
        if !diameter.is_finite()
            || !delta.is_finite()
            || delta.length_squared() >= diameter * diameter
            || diameter <= 0.
        {
            return None;
        }
        let rel = a.velocity - b.velocity;
        let normal = planar
            .try_normalize()
            .or_else(|| Vec3::new(rel.x, 0., rel.z).try_normalize())
            .unwrap_or(Vec3::X);
        let wa = finite_or(a.weight, 1.).max(0.1);
        let wb = finite_or(b.weight, 1.).max(0.1);
        Some(Self {
            normal,
            depth: ((diameter * diameter - delta.y * delta.y).sqrt() - planar.length()).max(0.),
            share_a: wb / (wa + wb),
        })
    }
}

/// Computes symmetric, arcade-punchy knockback and damage for two colliding riders.
///
/// Heavier riders push lighter ones further; a Quick Spin amplifies outgoing knockback
/// and damage while shrugging off most of the incoming bump.
pub fn resolve_racer_collision(
    a: &CollisionParticipant,
    b: &CollisionParticipant,
) -> CollisionImpulse {
    let wa = finite_or(a.weight, 1.0).max(0.1);
    let wb = finite_or(b.weight, 1.0).max(0.1);
    let va = if a.velocity.is_finite() {
        a.velocity
    } else {
        Vec3::ZERO
    };
    let vb = if b.velocity.is_finite() {
        b.velocity
    } else {
        Vec3::ZERO
    };
    let rel = va - vb;

    // Contact normal from a -> b on the ground plane, with robust fallbacks.
    let delta = b.position - a.position;
    let normal = Vec3::new(delta.x, 0.0, delta.z)
        .try_normalize()
        .or_else(|| Vec3::new(rel.x, 0.0, rel.z).try_normalize())
        .unwrap_or(Vec3::X);

    let closing = rel.dot(normal).max(0.0);
    let impact = MIN_BUMP_IMPULSE + closing * 0.5;
    let total = wa + wb;
    let mut push_b = impact * (2.0 * wa / total);
    let mut push_a = impact * (2.0 * wb / total);

    match (a.is_spinning, b.is_spinning) {
        (true, false) => {
            push_b *= 1.6;
            push_a *= 0.35;
        }
        (false, true) => {
            push_a *= 1.6;
            push_b *= 0.35;
        }
        _ => {}
    }

    let pop = Vec3::Y * 0.25;
    let knockback_b = ((normal + pop) * push_b).clamp_length_max(MAX_KNOCKBACK);
    let knockback_a = ((-normal + pop) * push_a).clamp_length_max(MAX_KNOCKBACK);

    CollisionImpulse {
        knockback_a,
        knockback_b,
        damage_to_a: hit_damage(closing, b, a, wb, wa),
        damage_to_b: hit_damage(closing, a, b, wa, wb),
    }
}

/// True when `target` is inside an active Quick Spin's hitbox centred at `attacker`.
pub fn spin_hits(spin: &QuickSpinState, attacker: Vec3, target: Vec3) -> bool {
    let r = spin.current_attack_radius();
    r > 0.0 && attacker.distance_squared(target) <= r * r
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    const DT: f32 = 1.0 / 60.0;

    fn rider(x: f32, vx: f32, weight: f32) -> CollisionParticipant {
        CollisionParticipant {
            position: Vec3::new(x, 0.0, 0.0),
            velocity: Vec3::new(vx, 0.0, 0.0),
            weight,
            offense: 0.0,
            defense: 0.0,
            is_spinning: false,
        }
    }

    #[test]
    fn left_right_wiggle_triggers_spin() {
        let mut s = QuickSpinState::default();
        assert!(!s.step_quick_spin(-1.0, false, 0.05));
        assert!(!s.step_quick_spin(1.0, false, 0.05)); // reversal 1
        assert!(s.step_quick_spin(-1.0, false, 0.05)); // reversal 2 -> spin
        assert!(s.is_spinning());
        assert!((s.attack_radius - QUICK_SPIN_ATTACK_RADIUS).abs() < 1e-6);
    }

    #[test]
    fn slow_wiggle_outside_window_does_not_trigger() {
        let mut s = QuickSpinState::default();
        s.step_quick_spin(-1.0, false, DT);
        s.step_quick_spin(1.0, false, 0.45);
        assert!(!s.step_quick_spin(-1.0, false, 0.45));
        assert!(!s.is_spinning());
    }

    #[test]
    fn small_steer_jitter_is_ignored() {
        let mut s = QuickSpinState::default();
        for i in 0..20 {
            let steer = if i % 2 == 0 { 0.4 } else { -0.4 };
            assert!(!s.step_quick_spin(steer, false, DT));
        }
    }

    #[test]
    fn button_triggers_on_edge_and_respects_cooldown() {
        let mut s = QuickSpinState::default();
        assert!(s.step_quick_spin(0.0, true, DT));
        // Holding the button does not retrigger.
        assert!(!s.step_quick_spin(0.0, true, DT));
        // Re-press mid-spin is ignored.
        s.step_quick_spin(0.0, false, DT);
        assert!(!s.step_quick_spin(0.0, true, DT));
        // Run out the spin.
        let mut t = 0.0;
        while s.is_spinning() {
            s.step_quick_spin(0.0, false, DT);
            t += DT;
            assert!(t < 1.0);
        }
        assert!(s.cooldown > 0.0);
        assert!(!s.step_quick_spin(0.0, true, DT)); // still cooling down
        s.step_quick_spin(0.0, false, QUICK_SPIN_COOLDOWN);
        assert!(s.is_ready());
        assert!(s.step_quick_spin(0.0, true, DT));
    }

    #[test]
    fn spin_angle_progresses_monotonically_to_720() {
        let mut s = QuickSpinState::default();
        s.step_quick_spin(0.0, true, 0.0);
        let mut last = s.spin_angle;
        assert!(last.abs() < 1e-6);
        let mut max_angle = 0.0_f32;
        for _ in 0..30 {
            s.step_quick_spin(0.0, false, DT);
            if s.is_spinning() {
                assert!(s.spin_angle >= last);
                last = s.spin_angle;
                max_angle = max_angle.max(s.spin_angle);
            }
        }
        assert!(max_angle > std::f32::consts::TAU * 1.9);
        assert!(max_angle <= QUICK_SPIN_TOTAL_ANGLE + 1e-4);
        assert_eq!(s.spin_angle, 0.0);
        assert_eq!(s.current_attack_radius(), 0.0);
    }

    #[test]
    fn spin_hitbox_radius() {
        let mut s = QuickSpinState::default();
        assert!(!spin_hits(&s, Vec3::ZERO, Vec3::X));
        s.step_quick_spin(0.0, true, DT);
        assert!(spin_hits(&s, Vec3::ZERO, Vec3::new(3.0, 0.0, 0.0)));
        assert!(!spin_hits(&s, Vec3::ZERO, Vec3::new(3.5, 0.0, 0.0)));
    }

    #[test]
    fn spinning_or_boosting_smashes_box() {
        assert_eq!(resolve_box_strike(5.0, true, 0.0, 30.0), 30.0);
        assert_eq!(
            resolve_box_strike(BOX_SMASH_SPEED + 1.0, false, 0.0, 30.0),
            30.0
        );
    }

    #[test]
    fn slow_graze_chips_box() {
        let chip = resolve_box_strike(10.0, false, 0.0, 30.0);
        assert!(chip > 0.0 && chip < 30.0);
        let stronger = resolve_box_strike(10.0, false, 3.0, 30.0);
        assert!(stronger > chip);
        assert_eq!(resolve_box_strike(0.0, false, 0.0, 30.0), 0.0);
        assert_eq!(resolve_box_strike(10.0, true, 0.0, 0.0), 0.0);
        assert_eq!(resolve_box_strike(f32::NAN, false, 0.0, 30.0), 0.0);
    }

    #[test]
    fn offense_lowers_smash_threshold() {
        let speed = BOX_SMASH_SPEED - 5.0;
        assert!(resolve_box_strike(speed, false, 0.0, 30.0) < 30.0);
        assert_eq!(resolve_box_strike(speed, false, 3.0, 30.0), 30.0);
    }

    #[test]
    fn heavy_rider_knocks_light_rider_further() {
        let heavy = rider(0.0, 30.0, 1.6);
        let light = rider(2.0, 0.0, 0.75);
        let hit = resolve_racer_collision(&heavy, &light);
        assert!(hit.knockback_b.length() > hit.knockback_a.length());
        assert!(hit.knockback_b.x > 0.0 && hit.knockback_a.x < 0.0);
        assert!(hit.damage_to_b > hit.damage_to_a);
    }

    #[test]
    fn hulls_separate_by_weight_and_can_clear_one_another_in_flight() {
        let a = rider(0., 8., 2.);
        let mut b = rider(1., -8., 1.);
        let flat = HullContact::between(&a, &b, 2.4).unwrap();
        assert_eq!(flat.normal, Vec3::X);
        assert!((flat.share_a - 1. / 3.).abs() < 1e-5);
        assert!((flat.depth - 1.4).abs() < 1e-5);
        b.position.y = 1.8;
        let glancing = HullContact::between(&a, &b, 2.4).unwrap();
        assert!(glancing.depth < flat.depth && glancing.depth > 0.);
        b.position.y = 2.5;
        assert!(HullContact::between(&a, &b, 2.4).is_none());
        b.position = a.position;
        let coincident = HullContact::between(&a, &b, 2.4).unwrap();
        assert_eq!(coincident.normal, Vec3::X);
        assert_eq!(coincident.depth, 2.4);
    }

    #[test]
    fn equal_collision_is_symmetric() {
        let a = rider(0.0, 20.0, 1.0);
        let b = rider(2.0, -20.0, 1.0);
        let hit = resolve_racer_collision(&a, &b);
        assert!((hit.knockback_a.length() - hit.knockback_b.length()).abs() < 1e-4);
        assert!((hit.damage_to_a - hit.damage_to_b).abs() < 1e-4);
        let swapped = resolve_racer_collision(&b, &a);
        assert!((swapped.damage_to_a - hit.damage_to_b).abs() < 1e-4);
    }

    #[test]
    fn spinner_wins_the_clash() {
        let mut a = rider(0.0, 10.0, 1.0);
        a.is_spinning = true;
        let b = rider(2.0, 0.0, 1.0);
        let hit = resolve_racer_collision(&a, &b);
        assert!(hit.knockback_b.length() > hit.knockback_a.length() * 3.0);
        assert!(hit.damage_to_b > SPIN_BONUS_DAMAGE);
        assert!(hit.damage_to_a < hit.damage_to_b * 0.2);
    }

    #[test]
    fn defense_reduces_collision_damage() {
        let a = rider(0.0, 25.0, 1.0);
        let b = rider(2.0, 0.0, 1.0);
        let mut armored = b;
        armored.defense = 4.0;
        let plain = resolve_racer_collision(&a, &b);
        let tough = resolve_racer_collision(&a, &armored);
        assert!(tough.damage_to_b < plain.damage_to_b);
    }

    #[test]
    fn overlapping_riders_still_get_finite_knockback() {
        let a = rider(0.0, 0.0, 1.0);
        let b = rider(0.0, 0.0, 1.0);
        let hit = resolve_racer_collision(&a, &b);
        assert!(hit.knockback_a.is_finite() && hit.knockback_b.is_finite());
        assert!(hit.knockback_b.length() >= MIN_BUMP_IMPULSE * 0.9);
    }

    #[test]
    fn health_derives_from_weight_and_patches() {
        let light = CombatHealth::from_stats(0.75, &CollectedPatches::default());
        let heavy = CombatHealth::from_stats(1.6, &CollectedPatches::default());
        assert!(heavy.max_hp > light.max_hp);
        let patches = CollectedPatches {
            max_hp: 10.0,
            defense: 2.0,
            offense: 1.0,
            ..Default::default()
        };
        let buffed = CombatHealth::from_stats(1.0, &patches);
        assert!((buffed.max_hp - (BASE_MAX_HP + 10.0)).abs() < 1e-4);
        assert!((buffed.shield_hp - 2.0 * SHIELD_PER_DEFENSE).abs() < 1e-4);
        assert_eq!(buffed.current_hp, buffed.max_hp);
        assert_eq!(buffed.offense, 1.0);
    }

    #[test]
    fn shield_absorbs_before_hp() {
        let mut h = CombatHealth::from_stats(1.0, &CollectedPatches::default());
        h.shield_hp = 10.0;
        let out = apply_damage(&mut h, 15.0);
        assert_eq!(
            out,
            DamageOutcome::Alive {
                absorbed: 10.0,
                dealt: 5.0
            }
        );
        assert_eq!(h.shield_hp, 0.0);
        assert!((h.current_hp - (h.max_hp - 5.0)).abs() < 1e-4);
    }

    #[test]
    fn iframes_block_followup_hits() {
        let mut h = CombatHealth::default();
        apply_damage(&mut h, 10.0);
        let hp = h.current_hp;
        assert_eq!(apply_damage(&mut h, 10.0), DamageOutcome::Invulnerable);
        assert_eq!(h.current_hp, hp);
        h.tick(DAMAGE_IFRAMES + 0.01);
        assert!(matches!(
            apply_damage(&mut h, 10.0),
            DamageOutcome::Alive { .. }
        ));
    }

    #[test]
    fn lethal_damage_knocks_out() {
        let mut h = CombatHealth::default();
        let out = apply_damage(&mut h, 10_000.0);
        assert!(matches!(out, DamageOutcome::KnockedOut { .. }));
        assert!(h.is_knocked_out());
        assert_eq!(h.current_hp, 0.0);
        h.revive();
        assert_eq!(h.current_hp, h.max_hp);
    }

    #[test]
    fn knockback_decays_over_time() {
        let mut h = CombatHealth::default();
        h.add_knockback(Vec3::new(100.0, 0.0, 0.0));
        assert!((h.knockback_vel.length() - MAX_KNOCKBACK).abs() < 1e-3);
        for _ in 0..240 {
            h.tick(DT);
        }
        assert_eq!(h.knockback_vel, Vec3::ZERO);
    }
}
