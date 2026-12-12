//! Enhanced grind-rail feel layered on top of [`crate::mechanics::rails`].
//!
//! Adds a magnetic approach funnel, rail-to-rail combo chains, charge-on-rail
//! boost exits, a coyote-time jump after launching off a rail endpoint, and an
//! O(1) uniform XZ grid ([`RailSpatialIndex`]) so rail lookups never scan every
//! segment of every rail each frame.
//!
//! Pure, deterministic and WASM-safe: no rendering, threads, or OS APIs.

use std::collections::HashMap;

use bevy::prelude::*;

use crate::config::MachineSpec;
use crate::mechanics::rails::{
    ActiveGrind, HARD_STEER_THRESHOLD, MIN_GRIND_SPEED, RAIL_ACCELERATION, RAIL_RIDE_HEIGHT,
    RAIL_SLOPE_FACTOR, RAIL_SPEED_CAP_MULT, RailGrindState, RailNetwork, RailStepOutcome,
    step_rail_grind,
};
use crate::physics::{HoverKinematics, RiderInput};

/// Spatial grid cell edge length (metres, XZ plane).
pub const RAIL_GRID_CELL_SIZE: f32 = 32.0;
/// Segments whose XZ bounds cover more cells than this go to an always-scanned list.
const MAX_CELLS_PER_SEGMENT: i64 = 1024;
/// Queries covering more cells than this fall back to scanning every segment.
const MAX_QUERY_CELLS: i64 = 256;
/// Upward pop granted by a coyote-grace jump after a rail endpoint launch.
pub const COYOTE_POP_VELOCITY: f32 = 8.0;
/// Vertical velocity below which the racer counts as "descending" onto a rail.
pub const DESCENDING_VELOCITY_THRESHOLD: f32 = 2.0;
/// Magnet strength multiplier while climbing (not descending).
const CLIMBING_MAGNET_SCALE: f32 = 0.35;
/// How much faster the chain window drains while the racer is grounded.
const GROUNDED_CHAIN_DECAY_MULT: f32 = 4.0;
/// Hard ceiling on forward speed after rail exit boosts (× machine `max_speed`).
const EXIT_SPEED_CAP_MULT: f32 = 1.6;
/// Tight snap radius (metres) for driving onto low rails while grounded (no magnet pull).
pub const GROUNDED_SNAP_RADIUS: f32 = 1.85;
/// Seconds detached before re-landing on the *same* rail may extend a combo.
pub const SAME_RAIL_RECHAIN_SECS: f32 = 0.35;
/// Seconds `|steer| >= HARD_STEER_THRESHOLD` must be held before a steer-off eject.
pub const HARD_STEER_EJECT_HOLD_SECS: f32 = 0.14;
/// Extra grind-speed cap (× `max_speed`) per chain link beyond the first rail.
pub const CHAIN_RAIL_CAP_BONUS_PER_LINK: f32 = 0.06;
/// Absolute grind-speed cap (× `max_speed`) with chain headroom.
pub const CHAIN_RAIL_CAP_MAX_MULT: f32 = 1.42;

/// Tunables for rail magnetism, chains, charge exits and coyote time.
#[derive(Debug, Clone, Copy, PartialEq, serde::Deserialize)]
pub struct RailFeelConfig {
    /// Time for the rider to settle onto the centerline after a catch.
    pub capture_secs: f32,
    /// Snap radius used while climbing / level.
    pub base_snap_radius: f32,
    /// Extra snap radius while descending onto a rail.
    pub descending_snap_bonus: f32,
    /// Radius inside which the magnet funnel nudges the racer toward a rail.
    pub magnet_pull_radius: f32,
    /// Horizontal pull rate (1/s) toward the rail centreline at full alpha.
    pub magnet_pull_strength: f32,
    /// Seconds after leaving a rail in which landing on another one chains.
    pub chain_window_secs: f32,
    /// Speed multiplier bonus per chain link beyond the first rail.
    pub chain_speed_bonus_per_link: f32,
    /// Cap on the total chain speed bonus.
    pub max_chain_bonus: f32,
    /// Grace window after an endpoint launch during which a release still jumps.
    pub coyote_exit_secs: f32,
    /// Rail charge gained per second while holding the action button.
    pub rail_charge_rate: f32,
    /// Forward burst (units/s) of a fully charged rail jump.
    pub rail_jump_boost_impulse: f32,
}

impl Default for RailFeelConfig {
    fn default() -> Self {
        #[derive(serde::Deserialize)]
        struct Tuning {
            rail_feel: RailFeelConfig,
        }
        static CONFIG: std::sync::OnceLock<RailFeelConfig> = std::sync::OnceLock::new();
        *CONFIG.get_or_init(|| {
            serde_json::from_str::<Tuning>(include_str!("../../assets/data/drift_and_rails.json"))
                .expect("valid rail handling")
                .rail_feel
        })
    }
}

/// Per-racer rail feel state (pairs with [`RailGrindState`]).
#[derive(Component, Debug, Clone, Default)]
pub struct RailFeelState {
    /// Rails grinded in the current chain (`0` = no chain, `1` = first rail).
    pub combo_chain: u32,
    /// Remaining seconds in which a new attach extends the chain.
    pub chain_timer_secs: f32,
    /// Remaining coyote grace after an endpoint launch.
    pub coyote_timer_secs: f32,
    /// `0..=1` charge built while grinding with the action button held.
    pub rail_charge: f32,
    /// `0..=1` current magnet funnel strength (for VFX/HUD).
    pub magnet_pull_alpha: f32,
    /// Rail most recently grinded.
    pub last_rail_index: Option<usize>,
    /// Whether the racer was grinding at the end of the previous step.
    pub was_grinding: bool,
    /// Seconds spent on the current rail.
    pub grind_time_secs: f32,
    /// Seconds `|steer| >= HARD_STEER_THRESHOLD` has been held while grinding.
    pub hard_steer_hold_secs: f32,
    /// Seconds since the racer last left a rail (anti same-rail combo farming).
    pub detached_secs: f32,
}

impl RailFeelState {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    /// Speed multiplier from the current combo chain (`1.0` with no chain).
    pub fn speed_multiplier(&self, cfg: &RailFeelConfig) -> f32 {
        let links = self.combo_chain.saturating_sub(1) as f32;
        let per_link = finite_or(cfg.chain_speed_bonus_per_link, 0.0).max(0.0);
        let cap = finite_or(cfg.max_chain_bonus, 0.0).max(0.0);
        1.0 + (links * per_link).min(cap)
    }

    fn sanitize(&mut self) {
        self.chain_timer_secs = finite_or(self.chain_timer_secs, 0.0).max(0.0);
        self.coyote_timer_secs = finite_or(self.coyote_timer_secs, 0.0).max(0.0);
        self.rail_charge = finite_or(self.rail_charge, 0.0).clamp(0.0, 1.0);
        self.magnet_pull_alpha = finite_or(self.magnet_pull_alpha, 0.0).clamp(0.0, 1.0);
        self.grind_time_secs = finite_or(self.grind_time_secs, 0.0).max(0.0);
        self.hard_steer_hold_secs = finite_or(self.hard_steer_hold_secs, 0.0).max(0.0);
        self.detached_secs = finite_or(self.detached_secs, 0.0).max(0.0);
    }

    /// Grind speed cap multiplier (× `max_speed`): the base rail cap, plus chain
    /// headroom of `+6%` per link while `combo_chain >= 2`, up to `1.42×`.
    pub fn rail_cap_multiplier(&self) -> f32 {
        if self.combo_chain >= 2 {
            let links = (self.combo_chain - 1) as f32;
            (RAIL_SPEED_CAP_MULT + CHAIN_RAIL_CAP_BONUS_PER_LINK * links)
                .clamp(RAIL_SPEED_CAP_MULT, CHAIN_RAIL_CAP_MAX_MULT)
        } else {
            RAIL_SPEED_CAP_MULT
        }
    }
}

/// Per-step feedback for VFX, audio and HUD.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct RailFeelOutcome {
    pub just_attached: bool,
    pub just_chained: bool,
    pub combo_chain: u32,
    /// `0..=1` spark strength (grinding, attach flash, chain flash).
    pub spark_intensity: f32,
    pub just_exited_with_boost: bool,
    pub magnet_pull_alpha: f32,
    /// Forward burst (units/s) applied this step by a rail/coyote boost exit.
    pub exit_boost_strength: f32,
}

/// Uniform XZ grid over rail segments for constant-time nearest-rail queries.
#[derive(Resource, Debug, Clone, Default)]
pub struct RailSpatialIndex {
    cell_size: f32,
    /// Cell → `(rail_index, segment_index)` entries overlapping it.
    cells: HashMap<(i32, i32), Vec<(u32, u32)>>,
    /// Segments too large to rasterize; always scanned.
    oversized: Vec<(u32, u32)>,
    /// Rail count the index was built from (stale-index guard).
    rail_count: usize,
    /// Total indexed segments (stale-index guard).
    segment_count: usize,
}

fn cell_coord(v: f32, cell_size: f32) -> i32 {
    let c = (v / cell_size).floor();
    if c.is_finite() {
        c.clamp(-1.0e6, 1.0e6) as i32
    } else {
        0
    }
}

/// Distance from `point` to segment `seg` of `rail`, matching
/// `GrindRail::closest_point` math exactly: `(distance_along, world_distance)`.
fn segment_distance(
    network: &RailNetwork,
    rail_index: usize,
    seg: usize,
    point: Vec3,
) -> Option<(f32, f32)> {
    let rail = network.rails.get(rail_index)?;
    let a = *rail.points.get(seg)?;
    let tangent = *rail.tangents.get(seg)?;
    let seg_len = *rail.segment_lengths.get(seg)?;
    let t = (point - a).dot(tangent).clamp(0.0, seg_len);
    let proj = a + tangent * t;
    Some((rail.cumulative[seg] + t, proj.distance(point)))
}

impl RailSpatialIndex {
    pub fn from_network(network: &RailNetwork) -> Self {
        let cell_size = RAIL_GRID_CELL_SIZE;
        let mut index = Self {
            cell_size,
            rail_count: network.rails.len(),
            ..default()
        };
        for (ri, rail) in network.rails.iter().enumerate() {
            if !rail.is_valid() {
                continue;
            }
            for si in 0..rail.tangents.len() {
                let a = rail.points[si];
                let b = rail.points[si + 1];
                let (x0, x1) = (
                    cell_coord(a.x.min(b.x), cell_size),
                    cell_coord(a.x.max(b.x), cell_size),
                );
                let (z0, z1) = (
                    cell_coord(a.z.min(b.z), cell_size),
                    cell_coord(a.z.max(b.z), cell_size),
                );
                let entry = (ri as u32, si as u32);
                index.segment_count += 1;
                let span =
                    (i64::from(x1) - i64::from(x0) + 1) * (i64::from(z1) - i64::from(z0) + 1);
                if span > MAX_CELLS_PER_SEGMENT {
                    index.oversized.push(entry);
                    continue;
                }
                for cx in x0..=x1 {
                    for cz in z0..=z1 {
                        index.cells.entry((cx, cz)).or_default().push(entry);
                    }
                }
            }
        }
        index
    }

    /// True when the index no longer matches `network`'s shape.
    pub fn is_stale(&self, network: &RailNetwork) -> bool {
        let segments: usize = network
            .rails
            .iter()
            .filter(|r| r.is_valid())
            .map(|r| r.tangents.len())
            .sum();
        self.rail_count != network.rails.len() || self.segment_count != segments
    }

    /// Nearest grindable rail point within `max_radius` of `probe`:
    /// `(rail_index, distance_along, world_distance)`.
    ///
    /// Results match [`RailNetwork::nearest`] (including tie-breaking) whenever
    /// that nearest point lies within `max_radius`.
    pub fn nearest_in_range(
        &self,
        network: &RailNetwork,
        probe: Vec3,
        max_radius: f32,
    ) -> Option<(usize, f32, f32)> {
        if !probe.is_finite() || max_radius.is_nan() || max_radius < 0.0 {
            return None;
        }
        let mut best: Option<(usize, usize, f32, f32)> = None;
        let mut consider = |ri: usize, si: usize| {
            let Some((along, dist)) = segment_distance(network, ri, si, probe) else {
                return;
            };
            if dist > max_radius {
                return;
            }
            let better = match best {
                None => true,
                Some((bri, bsi, _, bd)) => dist < bd || (dist == bd && (ri, si) < (bri, bsi)),
            };
            if better {
                best = Some((ri, si, along, dist));
            }
        };

        let cell_size = if self.cell_size > 0.0 {
            self.cell_size
        } else {
            RAIL_GRID_CELL_SIZE
        };
        let radius = max_radius.min(1.0e7);
        let (x0, x1) = (
            cell_coord(probe.x - radius, cell_size),
            cell_coord(probe.x + radius, cell_size),
        );
        let (z0, z1) = (
            cell_coord(probe.z - radius, cell_size),
            cell_coord(probe.z + radius, cell_size),
        );
        let span = (i64::from(x1) - i64::from(x0) + 1) * (i64::from(z1) - i64::from(z0) + 1);

        if self.is_stale(network) || span > MAX_QUERY_CELLS {
            for (ri, rail) in network.rails.iter().enumerate() {
                if rail.is_valid() {
                    for si in 0..rail.tangents.len() {
                        consider(ri, si);
                    }
                }
            }
        } else {
            for cx in x0..=x1 {
                for cz in z0..=z1 {
                    if let Some(entries) = self.cells.get(&(cx, cz)) {
                        for &(ri, si) in entries {
                            consider(ri as usize, si as usize);
                        }
                    }
                }
            }
            for &(ri, si) in &self.oversized {
                consider(ri as usize, si as usize);
            }
        }
        best.map(|(ri, _, along, dist)| (ri, along, dist))
    }
}

fn finite_or(v: f32, fallback: f32) -> f32 {
    if v.is_finite() { v } else { fallback }
}

fn sanitize_kin(kin: &mut HoverKinematics) {
    if !kin.position.is_finite() {
        kin.position = Vec3::new(
            finite_or(kin.position.x, 0.0),
            finite_or(kin.position.y, 0.0),
            finite_or(kin.position.z, 0.0),
        );
    }
    kin.yaw = finite_or(kin.yaw, 0.0);
    kin.pitch = finite_or(kin.pitch, 0.0);
    kin.roll = finite_or(kin.roll, 0.0);
    kin.forward_speed = finite_or(kin.forward_speed, 0.0);
    kin.vertical_velocity = finite_or(kin.vertical_velocity, 0.0);
    kin.charge = finite_or(kin.charge, 0.0).clamp(0.0, 1.0);
    kin.boost_flash = finite_or(kin.boost_flash, 0.0).max(0.0);
}

fn heading(kin: &HoverKinematics) -> Vec3 {
    let (sy, cy) = kin.yaw.sin_cos();
    let (sp, cp) = kin.pitch.sin_cos();
    Vec3::new(-sy * cp, sp, -cy * cp)
}

fn rail_speed_cap(spec: &MachineSpec) -> f32 {
    (spec.max_speed * RAIL_SPEED_CAP_MULT).max(MIN_GRIND_SPEED)
}

fn chain_rail_speed_cap(spec: &MachineSpec, feel: &RailFeelState) -> f32 {
    (spec.max_speed * feel.rail_cap_multiplier()).max(MIN_GRIND_SPEED)
}

fn exit_speed_cap(spec: &MachineSpec) -> f32 {
    (spec.max_speed * EXIT_SPEED_CAP_MULT).max(MIN_GRIND_SPEED)
}

/// Applies a forward burst + flash; returns the burst actually requested.
fn apply_exit_boost(
    kin: &mut HoverKinematics,
    spec: &MachineSpec,
    cfg: &RailFeelConfig,
    charge: f32,
) -> f32 {
    let charge = charge.clamp(0.0, 1.0);
    let burst = finite_or(cfg.rail_jump_boost_impulse, 0.0).max(0.0) * (0.4 + 0.6 * charge);
    let cap = exit_speed_cap(spec).max(kin.forward_speed);
    kin.forward_speed = (kin.forward_speed + burst).min(cap);
    kin.boost_flash = kin.boost_flash.max(0.6 + 0.4 * charge);
    burst
}

/// One frame of enhanced rail feel. Call instead of [`step_rail_grind`]
/// (it is wrapped internally); skip the regular hover step while the returned
/// [`RailStepOutcome`] is `Grinding`.
#[allow(clippy::too_many_arguments)]
pub fn step_enhanced_rail_feel(
    kin: &mut HoverKinematics,
    rail_state: &mut RailGrindState,
    feel: &mut RailFeelState,
    network: &RailNetwork,
    spatial: &RailSpatialIndex,
    input: RiderInput,
    spec: &MachineSpec,
    cfg: &RailFeelConfig,
    dt: f32,
) -> (RailStepOutcome, RailFeelOutcome) {
    let dt = if dt.is_finite() {
        dt.clamp(0.0, 0.05)
    } else {
        0.0
    };
    sanitize_kin(kin);
    feel.sanitize();
    rail_state.reattach_cooldown = finite_or(rail_state.reattach_cooldown, 0.0).max(0.0);
    if let Some(g) = rail_state.active_rail.as_mut() {
        g.distance = finite_or(g.distance, 0.0);
        g.speed = finite_or(g.speed, MIN_GRIND_SPEED);
        g.direction = if g.direction < 0.0 { -1.0 } else { 1.0 };
        g.spark_intensity = finite_or(g.spark_intensity, 0.0);
    }

    let mut out = RailFeelOutcome::default();
    let step_outcome;

    if let Some(grind) = rail_state.active_rail {
        // ---- Grinding: charge without braking, crisp boosted jump-off. ----
        let rail_index = grind.rail_index;
        if input.action_held {
            let rate = finite_or(cfg.rail_charge_rate, 0.0).max(0.0);
            feel.rail_charge = (feel.rail_charge + rate * dt).min(1.0);
        }
        let charge = feel.rail_charge;
        feel.magnet_pull_alpha = 0.0;

        // Keyboard lean-vs-eject: a hard steer only ejects once held long
        // enough; brief taps are softened to a lean below the eject threshold.
        let steer = finite_or(input.steer, 0.0).clamp(-1.0, 1.0);
        let mut grind_input = input;
        grind_input.steer = steer;
        if steer.abs() >= HARD_STEER_THRESHOLD {
            feel.hard_steer_hold_secs += dt;
            if feel.hard_steer_hold_secs < HARD_STEER_EJECT_HOLD_SECS {
                grind_input.steer = steer.signum() * (HARD_STEER_THRESHOLD - 0.01);
            }
        } else {
            feel.hard_steer_hold_secs = 0.0;
        }

        let pre_speed = grind.speed;
        let (center, tangent) = network.sample_point_and_tangent(rail_index, grind.distance);
        let slope = tangent.y * grind.direction;
        // Advance along the rail immediately, closing the remaining lateral
        // and vertical gap over the capture window instead of teleporting
        // up to a full snap radius through a rider in a single tick.
        let remaining = cfg.capture_secs - feel.grind_time_secs;
        let offset = if remaining > dt {
            (kin.position - center - Vec3::Y * RAIL_RIDE_HEIGHT) * (1. - dt / remaining)
        } else {
            Vec3::ZERO
        };
        step_outcome = step_rail_grind(kin, rail_state, network, grind_input, spec, dt);

        // Chain headroom: let grind speed climb past the base rail cap.
        let accel = RAIL_ACCELERATION - slope * spec.gravity * RAIL_SLOPE_FACTOR;
        let chain_speed =
            (pre_speed + accel * dt).clamp(MIN_GRIND_SPEED, chain_rail_speed_cap(spec, feel));
        match step_outcome {
            RailStepOutcome::Grinding { .. } if feel.combo_chain >= 2 => {
                if let Some(g) = rail_state.active_rail.as_mut()
                    && chain_speed > g.speed
                    && let Some(rail) = network.rails.get(rail_index)
                {
                    let extra = (chain_speed - g.speed) * dt * g.direction;
                    let max_d = (rail.length - 1.0e-3).max(0.0);
                    g.distance = (g.distance + extra).clamp(1.0e-3_f32.min(max_d), max_d);
                    g.speed = chain_speed;
                    let (pos, _) = rail.sample(g.distance);
                    kin.position = pos + Vec3::Y * RAIL_RIDE_HEIGHT;
                    kin.forward_speed = chain_speed;
                }
            }
            RailStepOutcome::ExitedEnd if feel.combo_chain >= 2 => {
                let base_speed =
                    (pre_speed + accel * dt).clamp(MIN_GRIND_SPEED, rail_speed_cap(spec));
                if chain_speed > base_speed && base_speed > 0.0 {
                    kin.forward_speed *= chain_speed / base_speed;
                }
            }
            _ => {}
        }
        if matches!(
            step_outcome,
            RailStepOutcome::Grinding { .. } | RailStepOutcome::ExitedEnd
        ) {
            kin.position += offset;
        }
        match step_outcome {
            RailStepOutcome::Grinding { spark_intensity } => {
                feel.grind_time_secs += dt;
                kin.charge = feel.rail_charge;
                out.spark_intensity = (spark_intensity + 0.25 * charge).clamp(0.0, 1.0);
            }
            RailStepOutcome::JumpedOff => {
                kin.forward_speed *= feel.speed_multiplier(cfg);
                if input.action_just_released {
                    out.exit_boost_strength = apply_exit_boost(kin, spec, cfg, charge);
                    out.just_exited_with_boost = true;
                }
                feel.rail_charge = 0.0;
                kin.charge = 0.0;
                feel.chain_timer_secs = cfg.chain_window_secs.max(0.0);
                feel.coyote_timer_secs = 0.0;
                feel.last_rail_index = Some(rail_index);
                feel.grind_time_secs = 0.0;
                feel.hard_steer_hold_secs = 0.0;
                feel.detached_secs = 0.0;
            }
            RailStepOutcome::ExitedEnd => {
                kin.forward_speed *= feel.speed_multiplier(cfg);
                kin.forward_speed = kin.forward_speed.min(exit_speed_cap(spec).max(0.0));
                kin.charge = 0.0;
                // Keep rail_charge for the coyote window.
                feel.chain_timer_secs = cfg.chain_window_secs.max(0.0);
                feel.coyote_timer_secs = finite_or(cfg.coyote_exit_secs, 0.0).max(0.0);
                feel.last_rail_index = Some(rail_index);
                feel.grind_time_secs = 0.0;
                feel.hard_steer_hold_secs = 0.0;
                feel.detached_secs = 0.0;
                out.spark_intensity = 1.0;
            }
            RailStepOutcome::NotGrinding => {}
        }
    } else {
        // ---- Airborne / grounded: coyote jump, chain decay, magnet funnel. ----
        feel.hard_steer_hold_secs = 0.0;
        feel.detached_secs = (feel.detached_secs + dt).min(60.0);
        if feel.coyote_timer_secs > 0.0 && input.action_just_released {
            kin.vertical_velocity = kin.vertical_velocity.max(0.0) + COYOTE_POP_VELOCITY;
            kin.grounded = false;
            out.exit_boost_strength = apply_exit_boost(kin, spec, cfg, feel.rail_charge);
            out.just_exited_with_boost = true;
            feel.coyote_timer_secs = 0.0;
            feel.rail_charge = 0.0;
        } else {
            feel.coyote_timer_secs = (feel.coyote_timer_secs - dt).max(0.0);
            if feel.coyote_timer_secs <= 0.0 {
                feel.rail_charge = 0.0;
            }
        }

        let decay = if kin.grounded {
            GROUNDED_CHAIN_DECAY_MULT
        } else {
            1.0
        };
        feel.chain_timer_secs = (feel.chain_timer_secs - dt * decay).max(0.0);
        if feel.chain_timer_secs <= 0.0 {
            feel.combo_chain = 0;
        }

        // Ticks the re-attach cooldown.
        step_outcome = step_rail_grind(kin, rail_state, network, input, spec, dt);

        feel.magnet_pull_alpha = 0.0;
        if rail_state.reattach_cooldown <= 0.0 && kin.grounded {
            // Grounded: tight snap so driving onto low rails just works; no magnet.
            let probe = kin.position - Vec3::Y * RAIL_RIDE_HEIGHT;
            if let Some((ri, along, dist)) =
                spatial.nearest_in_range(network, probe, GROUNDED_SNAP_RADIUS)
                && dist <= GROUNDED_SNAP_RADIUS
            {
                attach(
                    kin, rail_state, feel, network, spec, cfg, ri, along, &mut out,
                );
            }
        } else if rail_state.reattach_cooldown <= 0.0 {
            let descending = kin.vertical_velocity < DESCENDING_VELOCITY_THRESHOLD;
            let base = finite_or(cfg.base_snap_radius, 0.0).max(0.0);
            let snap_radius = if descending {
                base + finite_or(cfg.descending_snap_bonus, 0.0).max(0.0)
            } else {
                base
            };
            let magnet_radius = finite_or(cfg.magnet_pull_radius, 0.0).max(0.0);
            let probe = kin.position - Vec3::Y * RAIL_RIDE_HEIGHT;
            let query_radius = snap_radius.max(magnet_radius);

            if let Some((ri, along, dist)) = spatial.nearest_in_range(network, probe, query_radius)
            {
                if dist <= snap_radius && snap_radius > 0.0 {
                    attach(
                        kin, rail_state, feel, network, spec, cfg, ri, along, &mut out,
                    );
                } else if magnet_radius > 0.0 {
                    // Smooth funnel: stronger the closer we are, weaker while climbing.
                    let proximity = (1.0 - dist / magnet_radius).clamp(0.0, 1.0);
                    let smooth = proximity * proximity * (3.0 - 2.0 * proximity);
                    let alpha = if descending {
                        smooth
                    } else {
                        smooth * CLIMBING_MAGNET_SCALE
                    };
                    let (rail_pos, _) = network.sample_point_and_tangent(ri, along);
                    let target = rail_pos + Vec3::Y * RAIL_RIDE_HEIGHT;
                    let strength = finite_or(cfg.magnet_pull_strength, 0.0).max(0.0);
                    let k = (alpha * strength * dt).clamp(0.0, 1.0);
                    let delta =
                        Vec3::new(target.x - kin.position.x, 0.0, target.z - kin.position.z);
                    kin.position += delta * k;
                    feel.magnet_pull_alpha = alpha.clamp(0.0, 1.0);
                }
            }
        }
    }

    out.magnet_pull_alpha = feel.magnet_pull_alpha;
    out.combo_chain = feel.combo_chain;
    out.spark_intensity = finite_or(out.spark_intensity, 0.0).clamp(0.0, 1.0);
    out.exit_boost_strength = finite_or(out.exit_boost_strength, 0.0);
    feel.was_grinding = rail_state.is_grinding();
    sanitize_kin(kin);
    (step_outcome, out)
}

#[allow(clippy::too_many_arguments)]
fn attach(
    kin: &mut HoverKinematics,
    rail_state: &mut RailGrindState,
    feel: &mut RailFeelState,
    network: &RailNetwork,
    spec: &MachineSpec,
    cfg: &RailFeelConfig,
    rail_index: usize,
    distance: f32,
    out: &mut RailFeelOutcome,
) {
    let (_, tangent) = network.sample_point_and_tangent(rail_index, distance);
    let direction = if tangent.dot(heading(kin)) >= 0.0 {
        1.0
    } else {
        -1.0
    };

    // Same-rail hops only chain after a clean detach of SAME_RAIL_RECHAIN_SECS.
    let fresh_rail =
        feel.last_rail_index != Some(rail_index) || feel.detached_secs >= SAME_RAIL_RECHAIN_SECS;
    let in_window = feel.chain_timer_secs > 0.0 && feel.combo_chain > 0;
    let chained = in_window && fresh_rail;
    if chained {
        feel.combo_chain = feel.combo_chain.saturating_add(1);
    } else if !in_window {
        feel.combo_chain = 1;
    }
    // (In-window same-rail farming hops keep the current combo without growing it.)
    let entry = kin.forward_speed.abs().max(MIN_GRIND_SPEED) * feel.speed_multiplier(cfg);
    let speed = entry
        .min(chain_rail_speed_cap(spec, feel).max(kin.forward_speed.abs()))
        .max(MIN_GRIND_SPEED);

    let spark = if chained {
        (0.75 + 0.1 * feel.combo_chain as f32).min(1.0)
    } else {
        0.75
    };
    rail_state.active_rail = Some(ActiveGrind {
        rail_index,
        distance,
        direction,
        speed,
        spark_intensity: spark,
    });

    feel.chain_timer_secs = 0.0;
    feel.coyote_timer_secs = 0.0;
    feel.rail_charge = 0.0;
    feel.grind_time_secs = 0.0;
    feel.hard_steer_hold_secs = 0.0;
    feel.detached_secs = 0.0;
    feel.magnet_pull_alpha = 0.0;
    feel.last_rail_index = Some(rail_index);

    out.just_attached = true;
    out.just_chained = chained;
    out.spark_intensity = spark;
    if chained {
        kin.boost_flash = kin.boost_flash.max(0.35);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{GameData, RailSpec};
    use crate::mechanics::rails::{REATTACH_COOLDOWN, try_attach_rail};

    const DT: f32 = 1.0 / 60.0;

    fn spec() -> MachineSpec {
        GameData::load_embedded().active_machine().clone()
    }

    fn rail(id: &str, pts: &[[f32; 3]]) -> RailSpec {
        RailSpec {
            id: id.into(),
            points: pts.to_vec(),
        }
    }

    /// Two parallel flat rails toward -Z, 10 m apart, plus a far diagonal rail.
    fn network() -> RailNetwork {
        RailNetwork::from_specs(&[
            rail(
                "a",
                &[[0.0, 2.0, 0.0], [0.0, 2.0, -20.0], [0.0, 2.0, -40.0]],
            ),
            rail("b", &[[10.0, 2.0, -45.0], [10.0, 2.0, -90.0]]),
            rail(
                "diag",
                &[[100.0, 5.0, 100.0], [180.0, 9.0, 20.0], [260.0, 3.0, 60.0]],
            ),
        ])
    }

    fn kin_at(pos: Vec3, speed: f32) -> HoverKinematics {
        let mut kin = HoverKinematics::at_spawn(pos, 0.0);
        kin.forward_speed = speed;
        kin.grounded = false;
        kin
    }

    struct Rig {
        net: RailNetwork,
        idx: RailSpatialIndex,
        spec: MachineSpec,
        cfg: RailFeelConfig,
        rs: RailGrindState,
        feel: RailFeelState,
    }

    impl Rig {
        fn new() -> Self {
            let net = network();
            let idx = RailSpatialIndex::from_network(&net);
            Self {
                net,
                idx,
                spec: spec(),
                cfg: RailFeelConfig::default(),
                rs: RailGrindState::default(),
                feel: RailFeelState::default(),
            }
        }

        fn step(
            &mut self,
            kin: &mut HoverKinematics,
            input: RiderInput,
        ) -> (RailStepOutcome, RailFeelOutcome) {
            step_enhanced_rail_feel(
                kin,
                &mut self.rs,
                &mut self.feel,
                &self.net,
                &self.idx,
                input,
                &self.spec,
                &self.cfg,
                DT,
            )
        }
    }

    fn release() -> RiderInput {
        RiderInput {
            action_just_released: true,
            ..default()
        }
    }

    fn held() -> RiderInput {
        RiderInput {
            action_held: true,
            ..default()
        }
    }

    #[test]
    fn spatial_index_matches_brute_force_nearest() {
        let net = network();
        let idx = RailSpatialIndex::from_network(&net);
        let mut seed = 12345u32;
        let mut rnd = || {
            seed = seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            (seed >> 8) as f32 / (1u32 << 24) as f32
        };
        let mut hits = 0;
        for _ in 0..2000 {
            let p = Vec3::new(
                rnd() * 320.0 - 40.0,
                rnd() * 20.0 - 5.0,
                rnd() * 240.0 - 120.0,
            );
            let radius = 1.0 + rnd() * 30.0;
            let brute = net.nearest(p).filter(|n| n.2 <= radius);
            let fast = idx.nearest_in_range(&net, p, radius);
            match (brute, fast) {
                (None, None) => {}
                (Some(b), Some(f)) => {
                    hits += 1;
                    assert_eq!(b.0, f.0);
                    assert!((b.1 - f.1).abs() < 1e-4 && (b.2 - f.2).abs() < 1e-5);
                }
                other => panic!("mismatch at {p:?} r={radius}: {other:?}"),
            }
        }
        assert!(hits > 50, "test exercised real hits ({hits})");
    }

    #[test]
    fn spatial_index_uses_grid_cells() {
        let net = network();
        let idx = RailSpatialIndex::from_network(&net);
        assert!(!idx.cells.is_empty());
        assert!(idx.oversized.is_empty());
        assert!(!idx.is_stale(&net));
        assert_eq!(idx.segment_count, 5);
    }

    #[test]
    fn stale_or_empty_index_falls_back_safely() {
        let net = network();
        let empty = RailSpatialIndex::default();
        let p = Vec3::new(0.5, 2.0, -5.0);
        assert!(empty.is_stale(&net));
        assert_eq!(empty.nearest_in_range(&net, p, 3.0), net.nearest(p));
        let idx = RailSpatialIndex::from_network(&net);
        assert!(
            idx.nearest_in_range(&RailNetwork::default(), p, 3.0)
                .is_none()
        );
    }

    #[test]
    fn spatial_index_rejects_bad_queries() {
        let net = network();
        let idx = RailSpatialIndex::from_network(&net);
        assert!(idx.nearest_in_range(&net, Vec3::NAN, 5.0).is_none());
        assert!(idx.nearest_in_range(&net, Vec3::ZERO, f32::NAN).is_none());
        assert!(idx.nearest_in_range(&net, Vec3::ZERO, -1.0).is_none());
        // Infinite radius → full scan fallback, still exact.
        let p = Vec3::new(500.0, 0.0, 500.0);
        assert_eq!(idx.nearest_in_range(&net, p, f32::INFINITY), net.nearest(p));
    }

    #[test]
    fn descending_catch_closes_the_gap_without_a_single_frame_jump() {
        let mut rig = Rig::new();
        let mut k = kin_at(Vec3::new(3.5, 2. + RAIL_RIDE_HEIGHT, -10.), 30.);
        k.vertical_velocity = -5.;
        assert!(rig.step(&mut k, RiderInput::default()).1.just_attached);
        for _ in 0..10 {
            let start = k.position;
            rig.step(&mut k, RiderInput::default());
            assert!(k.position.x <= start.x && k.position.x >= 0.);
            assert!(start.distance(k.position) < 1.);
        }
        assert!(k.position.x.abs() < 0.001);
        assert!(rig.rs.is_grinding());
    }

    #[test]
    fn descending_funnel_attaches_wider_than_climbing() {
        // 3.5 m sideways from rail a: outside base 2.5, inside 2.5 + 1.75.
        let pos = Vec3::new(3.5, 2.0 + RAIL_RIDE_HEIGHT, -10.0);

        let mut rig = Rig::new();
        let mut falling = kin_at(pos, 30.0);
        falling.vertical_velocity = -4.0;
        let (o, f) = rig.step(&mut falling, RiderInput::default());
        assert!(f.just_attached && rig.rs.is_grinding());
        assert_eq!(o, RailStepOutcome::NotGrinding);

        let mut rig = Rig::new();
        let mut climbing = kin_at(pos, 30.0);
        climbing.vertical_velocity = 6.0;
        let (_, f) = rig.step(&mut climbing, RiderInput::default());
        assert!(!f.just_attached && !rig.rs.is_grinding());
        assert!(f.magnet_pull_alpha > 0.0 && f.magnet_pull_alpha < 0.5);
    }

    #[test]
    fn magnet_pulls_toward_rail_and_is_stronger_when_descending() {
        let pos = Vec3::new(5.5, 2.0 + RAIL_RIDE_HEIGHT, -10.0);
        let mut rig = Rig::new();
        let mut falling = kin_at(pos, 30.0);
        falling.vertical_velocity = -1.0;
        let (_, fall_out) = rig.step(&mut falling, RiderInput::default());
        assert!(fall_out.magnet_pull_alpha > 0.0);
        assert!(falling.position.x < 5.5);

        let mut rig = Rig::new();
        let mut climbing = kin_at(pos, 30.0);
        climbing.vertical_velocity = 8.0;
        let (_, climb_out) = rig.step(&mut climbing, RiderInput::default());
        assert!(climb_out.magnet_pull_alpha < fall_out.magnet_pull_alpha);
        assert!(climbing.position.x > falling.position.x);
    }

    #[test]
    fn grounded_rail_entry_uses_tight_snap_without_magnet() {
        // Driving onto a low rail: 1.0 m off the centreline snaps on while grounded.
        let pos = Vec3::new(1.0, 2.0 + RAIL_RIDE_HEIGHT, -10.0);
        let mut rig = Rig::new();
        let mut kin = kin_at(pos, 30.0);
        kin.grounded = true;
        let (_, f) = rig.step(&mut kin, RiderInput::default());
        assert!(f.just_attached && rig.rs.is_grinding());
        assert_eq!(f.magnet_pull_alpha, 0.0);

        // Outside the 1.85 m grounded radius: no attach and no magnet pull.
        let pos = Vec3::new(3.0, 2.0 + RAIL_RIDE_HEIGHT, -10.0);
        let mut rig = Rig::new();
        let mut kin = kin_at(pos, 30.0);
        kin.grounded = true;
        let (_, f) = rig.step(&mut kin, RiderInput::default());
        assert!(!f.just_attached && f.magnet_pull_alpha == 0.0);
        assert_eq!(kin.position.x, 3.0);
    }

    #[test]
    fn no_attach_in_cooldown_even_when_grounded() {
        let pos = Vec3::new(1.0, 2.0 + RAIL_RIDE_HEIGHT, -10.0);
        for grounded in [false, true] {
            let mut rig = Rig::new();
            rig.rs.reattach_cooldown = 0.3;
            let mut kin = kin_at(pos, 30.0);
            kin.grounded = grounded;
            let (_, f) = rig.step(&mut kin, RiderInput::default());
            assert!(!f.just_attached && f.magnet_pull_alpha == 0.0);
        }
    }

    fn steer(v: f32) -> RiderInput {
        RiderInput {
            steer: v,
            ..default()
        }
    }

    #[test]
    fn keyboard_steer_tap_leans_but_sustained_hold_ejects() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -1.0), 26.0);
        rig.step(&mut kin, RiderInput::default());
        assert!(rig.rs.is_grinding());

        // Quick taps (0.1 s) on full steer never eject.
        for _ in 0..2 {
            for _ in 0..6 {
                let (o, _) = rig.step(&mut kin, steer(1.0));
                assert!(matches!(o, RailStepOutcome::Grinding { .. }));
            }
            rig.step(&mut kin, RiderInput::default());
            assert_eq!(rig.feel.hard_steer_hold_secs, 0.0);
        }
        assert!(kin.roll < 0.0, "tap still leans the rider");

        // Sustained hard steer ejects once held >= 0.14 s.
        let mut frames = 0;
        loop {
            frames += 1;
            let (o, _) = rig.step(&mut kin, steer(-1.0));
            if o == RailStepOutcome::JumpedOff {
                break;
            }
            assert!(frames < 12, "sustained steer never ejected");
        }
        let held = frames as f32 * DT;
        assert!((HARD_STEER_EJECT_HOLD_SECS - 1e-4..0.14 + 2.0 * DT).contains(&held));
        assert!(!rig.rs.is_grinding());
    }

    #[test]
    fn release_jumps_off_instantly_even_mid_steer_hold() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -1.0), 26.0);
        rig.step(&mut kin, RiderInput::default());
        rig.step(&mut kin, steer(1.0));
        let input = RiderInput {
            steer: 1.0,
            action_just_released: true,
            ..default()
        };
        let (o, f) = rig.step(&mut kin, input);
        assert_eq!(o, RailStepOutcome::JumpedOff);
        assert!(f.just_exited_with_boost);
    }

    #[test]
    fn same_rail_hops_do_not_farm_combo() {
        let mut rig = Rig::new();
        let on_rail = Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -5.0);
        let mut kin = kin_at(on_rail, 26.0);
        rig.step(&mut kin, RiderInput::default());
        assert_eq!(rig.feel.combo_chain, 1);

        // Rapid hop straight back onto the same rail: no combo growth.
        for _ in 0..5 {
            rig.step(&mut kin, release());
            rig.rs.reattach_cooldown = 0.0;
            kin.position = on_rail;
            kin.vertical_velocity = -2.0;
            let (_, f) = rig.step(&mut kin, RiderInput::default());
            assert!(f.just_attached && !f.just_chained);
            assert_eq!(f.combo_chain, 1);
        }

        // A clean detach of >= 0.35 s re-enables chaining on the same rail.
        rig.step(&mut kin, release());
        kin.position = Vec3::new(500.0, 50.0, 500.0);
        for _ in 0..24 {
            rig.step(&mut kin, RiderInput::default());
        }
        assert!(rig.feel.detached_secs >= SAME_RAIL_RECHAIN_SECS);
        assert!(rig.feel.chain_timer_secs > 0.0);
        rig.rs.reattach_cooldown = 0.0;
        kin.position = on_rail;
        kin.vertical_velocity = -2.0;
        let (_, f) = rig.step(&mut kin, RiderInput::default());
        assert!(f.just_attached && f.just_chained);
        assert_eq!(f.combo_chain, 2);
    }

    #[test]
    fn rail_to_rail_chain_increments_combo_and_speed_bonus() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -5.0), 26.0);
        let (_, first) = rig.step(&mut kin, RiderInput::default());
        assert!(first.just_attached && !first.just_chained);
        assert_eq!(first.combo_chain, 1);
        assert_eq!(rig.feel.speed_multiplier(&rig.cfg), 1.0);

        // Jump off, then land on rail b within the chain window.
        rig.step(&mut kin, release());
        assert!(rig.feel.chain_timer_secs > 0.0);
        assert_eq!(rig.feel.last_rail_index, Some(0));
        rig.rs.reattach_cooldown = 0.0;
        kin.position = Vec3::new(10.0, 2.0 + RAIL_RIDE_HEIGHT, -60.0);
        kin.vertical_velocity = -3.0;
        kin.forward_speed = 26.0;
        let (_, second) = rig.step(&mut kin, RiderInput::default());
        assert!(second.just_attached && second.just_chained);
        assert_eq!(second.combo_chain, 2);
        assert!(second.spark_intensity > first.spark_intensity);
        let mult = rig.feel.speed_multiplier(&rig.cfg);
        assert!((mult - (1.0 + rig.cfg.chain_speed_bonus_per_link)).abs() < 1e-6);
        let g = rig.rs.active_rail.unwrap();
        assert_eq!(g.rail_index, 1);
        assert!(g.speed > 26.0);
    }

    #[test]
    fn chain_bonus_is_capped() {
        let cfg = RailFeelConfig::default();
        let feel = RailFeelState {
            combo_chain: 100,
            ..default()
        };
        assert!((feel.speed_multiplier(&cfg) - (1.0 + cfg.max_chain_bonus)).abs() < 1e-6);
    }

    #[test]
    fn chain_cap_headroom_grows_per_link_and_is_capped() {
        let mut feel = RailFeelState::default();
        assert_eq!(feel.rail_cap_multiplier(), RAIL_SPEED_CAP_MULT);
        feel.combo_chain = 1;
        assert_eq!(feel.rail_cap_multiplier(), RAIL_SPEED_CAP_MULT);
        feel.combo_chain = 2;
        assert!((feel.rail_cap_multiplier() - 1.26).abs() < 1e-5);
        feel.combo_chain = 3;
        assert!((feel.rail_cap_multiplier() - 1.32).abs() < 1e-5);
        feel.combo_chain = 50;
        assert!((feel.rail_cap_multiplier() - CHAIN_RAIL_CAP_MAX_MULT).abs() < 1e-6);
    }

    #[test]
    fn chained_grind_exceeds_base_rail_cap() {
        let base_cap =
            |spec: &MachineSpec| (spec.max_speed * RAIL_SPEED_CAP_MULT).max(MIN_GRIND_SPEED);
        let start = Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -1.0);

        // No chain: grind speed never passes the base 1.20× cap.
        let mut rig = Rig::new();
        let mut kin = kin_at(start, 500.0);
        rig.step(&mut kin, RiderInput::default());
        for _ in 0..10 {
            rig.step(&mut kin, RiderInput::default());
        }
        let cap = base_cap(&rig.spec);
        assert!(rig.rs.active_rail.unwrap().speed <= cap + 1e-4);

        // Third rail in a chain: headroom up to 1.32× max_speed.
        let mut rig = Rig::new();
        rig.feel.combo_chain = 2;
        rig.feel.chain_timer_secs = 1.0;
        rig.feel.last_rail_index = Some(1);
        let mut kin = kin_at(start, cap);
        let (_, f) = rig.step(&mut kin, RiderInput::default());
        assert!(f.just_chained && f.combo_chain == 3);
        let chain_cap = (rig.spec.max_speed * 1.32).max(MIN_GRIND_SPEED);
        for _ in 0..10 {
            let (o, _) = rig.step(&mut kin, RiderInput::default());
            assert!(matches!(o, RailStepOutcome::Grinding { .. }));
            let g = rig.rs.active_rail.unwrap();
            assert!(
                g.speed > cap + 1e-3,
                "chain speed {} <= base cap {cap}",
                g.speed
            );
            assert!(g.speed <= chain_cap + 1e-3);
            assert!((kin.forward_speed - g.speed).abs() < 1e-4);
        }
    }

    #[test]
    fn chain_timer_decays_faster_when_grounded_and_resets_combo() {
        let mut rig = Rig::new();
        rig.feel.combo_chain = 3;
        rig.feel.chain_timer_secs = 0.2;
        let mut kin = kin_at(Vec3::new(500.0, 0.0, 500.0), 20.0);
        rig.step(&mut kin, RiderInput::default());
        let airborne_left = rig.feel.chain_timer_secs;
        assert!((airborne_left - (0.2 - DT)).abs() < 1e-5);

        kin.grounded = true;
        rig.step(&mut kin, RiderInput::default());
        assert!((airborne_left - rig.feel.chain_timer_secs - DT * 4.0).abs() < 1e-5);
        for _ in 0..30 {
            rig.step(&mut kin, RiderInput::default());
        }
        assert_eq!(rig.feel.chain_timer_secs, 0.0);
        assert_eq!(rig.feel.combo_chain, 0);
    }

    #[test]
    fn charge_on_rail_builds_without_braking() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -1.0), 30.0);
        rig.step(&mut kin, RiderInput::default());
        let start = rig.rs.active_rail.unwrap().speed;
        for _ in 0..30 {
            let (o, _) = rig.step(&mut kin, held());
            assert!(matches!(o, RailStepOutcome::Grinding { .. }));
        }
        assert!(rig.feel.rail_charge > 0.7);
        assert!(
            rig.rs.active_rail.unwrap().speed >= start,
            "no braking on rail"
        );
        assert!((kin.charge - rig.feel.rail_charge).abs() < 1e-6);
    }

    #[test]
    fn release_fires_charged_jump_boost() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -1.0), 30.0);
        rig.step(&mut kin, RiderInput::default());
        for _ in 0..60 {
            rig.step(&mut kin, held());
        }
        assert_eq!(rig.feel.rail_charge, 1.0);
        let grind_speed = rig.rs.active_rail.unwrap().speed;
        let (o, f) = rig.step(&mut kin, release());
        assert_eq!(o, RailStepOutcome::JumpedOff);
        assert!(f.just_exited_with_boost);
        assert!((f.exit_boost_strength - rig.cfg.rail_jump_boost_impulse).abs() < 1e-4);
        assert!(kin.forward_speed > grind_speed);
        assert!(kin.boost_flash >= 0.99 && kin.vertical_velocity > 0.0);
        assert_eq!(rig.feel.rail_charge, 0.0);
        assert!(!rig.rs.is_grinding());
    }

    #[test]
    fn uncharged_release_still_gives_minimum_burst() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -1.0), 30.0);
        rig.step(&mut kin, RiderInput::default());
        let (_, f) = rig.step(&mut kin, release());
        assert!((f.exit_boost_strength - 0.4 * rig.cfg.rail_jump_boost_impulse).abs() < 1e-4);
    }

    fn ride_to_end(rig: &mut Rig, kin: &mut HoverKinematics) {
        rig.step(kin, RiderInput::default());
        assert!(rig.rs.is_grinding());
        for _ in 0..240 {
            let (o, _) = rig.step(kin, held());
            if o == RailStepOutcome::ExitedEnd {
                return;
            }
        }
        panic!("never reached rail end");
    }

    #[test]
    fn coyote_exit_grace_grants_pop_and_boost() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -30.0), 30.0);
        ride_to_end(&mut rig, &mut kin);
        assert!(rig.feel.coyote_timer_secs > 0.0);
        let vv_before = kin.vertical_velocity;
        let speed_before = kin.forward_speed;
        let (_, f) = rig.step(&mut kin, release());
        assert!(f.just_exited_with_boost && f.exit_boost_strength > 0.0);
        assert!(kin.vertical_velocity >= vv_before + COYOTE_POP_VELOCITY - 1e-4);
        assert!(kin.forward_speed > speed_before);
        assert!(kin.boost_flash > 0.5);
        assert_eq!(rig.feel.coyote_timer_secs, 0.0);
    }

    #[test]
    fn coyote_window_expires() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -30.0), 30.0);
        ride_to_end(&mut rig, &mut kin);
        let frames = (rig.cfg.coyote_exit_secs / DT).ceil() as usize + 1;
        for _ in 0..frames {
            rig.step(&mut kin, RiderInput::default());
        }
        assert_eq!(rig.feel.coyote_timer_secs, 0.0);
        let vv = kin.vertical_velocity;
        let (_, f) = rig.step(&mut kin, release());
        assert!(!f.just_exited_with_boost);
        assert_eq!(kin.vertical_velocity, vv);
    }

    #[test]
    fn exit_end_sets_cooldown_and_chain_window() {
        let mut rig = Rig::new();
        let mut kin = kin_at(Vec3::new(0.0, 2.0 + RAIL_RIDE_HEIGHT, -30.0), 30.0);
        ride_to_end(&mut rig, &mut kin);
        assert!((rig.rs.reattach_cooldown - REATTACH_COOLDOWN).abs() < 1e-6);
        assert!(rig.feel.chain_timer_secs > 0.0);
        assert!(!rig.feel.was_grinding);
    }

    #[test]
    fn matches_base_attach_semantics_on_direct_hit() {
        let rig = Rig::new();
        let kin = kin_at(Vec3::new(0.5, 2.4, -5.0), 10.0);
        let mut base = RailGrindState::default();
        assert!(try_attach_rail(&kin, &mut base, &rig.net, 2.5));
        let mut rig = rig;
        let mut k2 = kin.clone();
        rig.step(&mut k2, RiderInput::default());
        let a = base.active_rail.unwrap();
        let b = rig.rs.active_rail.unwrap();
        assert_eq!(a.rail_index, b.rail_index);
        assert_eq!(a.direction, b.direction);
        assert!((a.distance - b.distance).abs() < 1e-5);
        assert!((a.speed - b.speed).abs() < 1e-5);
    }

    #[test]
    fn nan_inputs_are_sanitized() {
        let mut rig = Rig::new();
        rig.cfg.magnet_pull_strength = f32::NAN;
        rig.cfg.rail_jump_boost_impulse = f32::INFINITY;
        rig.feel.chain_timer_secs = f32::NAN;
        rig.feel.rail_charge = f32::NAN;
        let mut kin = kin_at(Vec3::new(f32::NAN, 2.0 + RAIL_RIDE_HEIGHT, -5.0), f32::NAN);
        kin.vertical_velocity = f32::INFINITY;
        kin.yaw = f32::NAN;
        let input = RiderInput {
            steer: f32::NAN,
            pitch: f32::NAN,
            action_held: true,
            action_just_released: false,
        };
        for _ in 0..20 {
            let (_, f) = step_enhanced_rail_feel(
                &mut kin,
                &mut rig.rs,
                &mut rig.feel,
                &rig.net,
                &rig.idx,
                input,
                &rig.spec,
                &rig.cfg,
                f32::NAN,
            );
            assert!(f.spark_intensity.is_finite() && f.magnet_pull_alpha.is_finite());
            assert!(f.exit_boost_strength.is_finite());
        }
        let (_, f) = rig.step(&mut kin, release());
        assert!(f.exit_boost_strength.is_finite());
        assert!(kin.position.is_finite());
        assert!(kin.forward_speed.is_finite() && kin.vertical_velocity.is_finite());
        assert!(kin.yaw.is_finite() && kin.pitch.is_finite() && kin.roll.is_finite());
        assert!(rig.feel.rail_charge.is_finite() && rig.feel.chain_timer_secs.is_finite());
    }

    #[test]
    fn reset_clears_state() {
        let mut feel = RailFeelState {
            combo_chain: 4,
            chain_timer_secs: 1.0,
            coyote_timer_secs: 0.1,
            rail_charge: 0.5,
            magnet_pull_alpha: 0.3,
            last_rail_index: Some(2),
            was_grinding: true,
            grind_time_secs: 3.0,
            hard_steer_hold_secs: 0.1,
            detached_secs: 0.2,
        };
        feel.reset();
        assert_eq!(feel.combo_chain, 0);
        assert_eq!(feel.last_rail_index, None);
        assert!(!feel.was_grinding);
    }
}
