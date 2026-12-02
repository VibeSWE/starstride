//! Deterministic frame ordering and allocation-free frame-pacing diagnostics.
//!
//! Every gameplay system belongs to one [`StarstrideSet`], and the sets run in a
//! fixed chain inside `Update` so data produced earlier in the frame (input,
//! physics) is consumed later in the *same* frame (animation, camera, UI) with
//! zero frames of lag. [`FramePerfTracker`] keeps a fixed-size rolling window of
//! frame times on the stack, so recording a frame never touches the heap.

use bevy::prelude::*;

/// Ordered stages of a Starstride frame. They always run in declaration order.
#[derive(SystemSet, Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum StarstrideSet {
    /// World streaming, asset fallback resolution, spawn/despawn bookkeeping.
    WorldSync,
    /// Keyboard/gamepad sampling into intent components.
    Input,
    /// Movement, charge/boost, glide and collision response.
    Physics,
    /// Audio/VFX triggered by this frame's physics results.
    Feedback,
    /// Rig and machine animation driven by the final physics state.
    Animation,
    /// Camera follow using the final transforms of the frame.
    Camera,
    /// HUD readouts reflecting everything above.
    Ui,
}

/// Number of frames in the rolling diagnostics window (one second at 60 Hz).
pub const PERF_WINDOW_FRAMES: usize = 60;

/// A single frame longer than this (below 30 FPS) counts as a hitch.
pub const HITCH_THRESHOLD_MS: f32 = 33.3;

/// Frame times are clamped to this ceiling so a backgrounded browser tab or a
/// debugger pause cannot poison the rolling average.
pub const MAX_FRAME_MS: f32 = 250.0;

/// Installs the [`StarstrideSet`] chain and the frame-pacing tracker.
pub struct StarstrideSchedulePlugin;

impl Plugin for StarstrideSchedulePlugin {
    fn build(&self, app: &mut App) {
        app.insert_resource(FramePerfTracker::default())
            .configure_sets(
                Update,
                (
                    StarstrideSet::WorldSync,
                    StarstrideSet::Input,
                    StarstrideSet::Physics,
                    StarstrideSet::Feedback,
                    StarstrideSet::Animation,
                    StarstrideSet::Camera,
                    StarstrideSet::Ui,
                )
                    .chain(),
            )
            .add_systems(Update, track_frame_pacing.after(StarstrideSet::Ui));
    }
}

fn track_frame_pacing(time: Res<Time>, mut tracker: ResMut<FramePerfTracker>) {
    tracker.record_dt(time.delta_secs());
}

/// Rolling frame-time statistics over the last [`PERF_WINDOW_FRAMES`] frames.
#[derive(Resource, Debug, Clone)]
pub struct FramePerfTracker {
    samples_ms: [f32; PERF_WINDOW_FRAMES],
    cursor: usize,
    count: usize,
    pub avg_frame_ms: f32,
    pub p95_frame_ms: f32,
    pub fps: f32,
    pub hitch_count: u32,
}

impl Default for FramePerfTracker {
    fn default() -> Self {
        Self {
            samples_ms: [0.0; PERF_WINDOW_FRAMES],
            cursor: 0,
            count: 0,
            avg_frame_ms: 0.0,
            p95_frame_ms: 0.0,
            fps: 0.0,
            hitch_count: 0,
        }
    }
}

impl FramePerfTracker {
    /// Records one frame's delta time in seconds.
    ///
    /// Non-finite, negative and zero deltas carry no timing information (Bevy
    /// reports zero on the first frame) and are ignored. Outliers are clamped
    /// to [`MAX_FRAME_MS`]. Never allocates.
    pub fn record_dt(&mut self, dt_secs: f32) {
        if !dt_secs.is_finite() || dt_secs <= 0.0 {
            return;
        }
        let ms = (dt_secs * 1000.0).min(MAX_FRAME_MS);

        self.samples_ms[self.cursor] = ms;
        self.cursor = (self.cursor + 1) % PERF_WINDOW_FRAMES;
        self.count = (self.count + 1).min(PERF_WINDOW_FRAMES);

        if ms > HITCH_THRESHOLD_MS {
            self.hitch_count = self.hitch_count.saturating_add(1);
        }

        // Ring order is irrelevant for mean/percentile, so the first `count`
        // slots are exactly the live window both before and after wrapping.
        let window = &self.samples_ms[..self.count];
        let sum: f32 = window.iter().sum();
        self.avg_frame_ms = sum / self.count as f32;
        self.fps = if self.avg_frame_ms > 0.0 {
            1000.0 / self.avg_frame_ms
        } else {
            0.0
        };

        let mut sorted = [0.0_f32; PERF_WINDOW_FRAMES];
        let sorted = &mut sorted[..self.count];
        sorted.copy_from_slice(window);
        sorted.sort_unstable_by(f32::total_cmp);
        // Nearest-rank percentile: smallest sample >= 95% of the window.
        let rank = (self.count * 95).div_ceil(100).max(1);
        self.p95_frame_ms = sorted[rank - 1];
    }

    /// Clears all samples and statistics, including the hitch counter.
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    /// Number of valid samples currently in the window (at most [`PERF_WINDOW_FRAMES`]).
    pub fn sample_count(&self) -> usize {
        self.count
    }

    /// Whether the window is comfortably holding 60 FPS without spikes.
    pub fn is_smooth_60(&self) -> bool {
        self.count > 0 && self.avg_frame_ms <= 18.5 && self.p95_frame_ms <= 24.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const DT_60: f32 = 1.0 / 60.0;

    fn approx(a: f32, b: f32, eps: f32) -> bool {
        (a - b).abs() <= eps
    }

    #[test]
    fn default_is_empty() {
        let t = FramePerfTracker::default();
        assert_eq!(t.sample_count(), 0);
        assert_eq!(t.hitch_count, 0);
        assert_eq!(t.avg_frame_ms, 0.0);
        assert!(!t.is_smooth_60());
    }

    #[test]
    fn steady_60hz_is_smooth() {
        let mut t = FramePerfTracker::default();
        for _ in 0..PERF_WINDOW_FRAMES {
            t.record_dt(DT_60);
        }
        assert!(approx(t.avg_frame_ms, 16.667, 0.01), "{}", t.avg_frame_ms);
        assert!(approx(t.p95_frame_ms, 16.667, 0.01));
        assert!(approx(t.fps, 60.0, 0.05), "{}", t.fps);
        assert_eq!(t.hitch_count, 0);
        assert!(t.is_smooth_60());
    }

    #[test]
    fn spikes_register_in_p95_and_hitches() {
        let mut t = FramePerfTracker::default();
        for i in 0..PERF_WINDOW_FRAMES {
            // 4 of 60 frames (6.7%) spike to 50 ms: above the 95th percentile cut.
            t.record_dt(if i % 15 == 0 { 0.05 } else { DT_60 });
        }
        assert_eq!(t.hitch_count, 4);
        assert!(approx(t.p95_frame_ms, 50.0, 0.01), "{}", t.p95_frame_ms);
        assert!(!t.is_smooth_60());
    }

    #[test]
    fn single_spike_counts_hitch_but_stays_below_p95() {
        let mut t = FramePerfTracker::default();
        t.record_dt(0.04);
        for _ in 1..PERF_WINDOW_FRAMES {
            t.record_dt(DT_60);
        }
        assert_eq!(t.hitch_count, 1);
        assert!(approx(t.p95_frame_ms, 16.667, 0.01));
    }

    #[test]
    fn hitch_threshold_boundary() {
        let mut t = FramePerfTracker::default();
        t.record_dt(0.033);
        assert_eq!(t.hitch_count, 0);
        t.record_dt(0.034);
        assert_eq!(t.hitch_count, 1);
    }

    #[test]
    fn ring_buffer_wraps_and_evicts_old_samples() {
        let mut t = FramePerfTracker::default();
        for _ in 0..PERF_WINDOW_FRAMES {
            t.record_dt(0.1);
        }
        assert!(approx(t.avg_frame_ms, 100.0, 0.01));
        for _ in 0..PERF_WINDOW_FRAMES + 7 {
            t.record_dt(DT_60);
        }
        assert_eq!(t.sample_count(), PERF_WINDOW_FRAMES);
        assert!(approx(t.avg_frame_ms, 16.667, 0.01));
        assert!(t.is_smooth_60());
        // Hitches are cumulative, not windowed.
        assert_eq!(t.hitch_count, PERF_WINDOW_FRAMES as u32);
    }

    #[test]
    fn partial_window_wraps_mid_buffer() {
        let mut t = FramePerfTracker::default();
        for i in 0..(PERF_WINDOW_FRAMES * 2 + 13) {
            t.record_dt(if i < PERF_WINDOW_FRAMES + 13 {
                0.02
            } else {
                0.01
            });
        }
        assert_eq!(t.sample_count(), PERF_WINDOW_FRAMES);
        assert!(approx(t.avg_frame_ms, 10.0, 0.01));
    }

    #[test]
    fn invalid_dt_is_ignored() {
        let mut t = FramePerfTracker::default();
        for dt in [
            f32::NAN,
            f32::INFINITY,
            f32::NEG_INFINITY,
            -0.016,
            0.0,
            -0.0,
        ] {
            t.record_dt(dt);
        }
        assert_eq!(t.sample_count(), 0);
        assert_eq!(t.hitch_count, 0);
        t.record_dt(DT_60);
        t.record_dt(f32::NAN);
        assert_eq!(t.sample_count(), 1);
        assert!(t.avg_frame_ms.is_finite() && t.p95_frame_ms.is_finite());
        assert!(t.fps.is_finite());
    }

    #[test]
    fn outliers_are_clamped() {
        let mut t = FramePerfTracker::default();
        t.record_dt(30.0);
        assert_eq!(t.avg_frame_ms, MAX_FRAME_MS);
        assert_eq!(t.p95_frame_ms, MAX_FRAME_MS);
        assert_eq!(t.hitch_count, 1);
        assert!(approx(t.fps, 4.0, 0.001));
    }

    #[test]
    fn reset_clears_everything() {
        let mut t = FramePerfTracker::default();
        for _ in 0..10 {
            t.record_dt(0.05);
        }
        t.reset();
        assert_eq!(t.sample_count(), 0);
        assert_eq!(t.hitch_count, 0);
        assert_eq!(t.avg_frame_ms, 0.0);
        assert_eq!(t.p95_frame_ms, 0.0);
        assert_eq!(t.fps, 0.0);
    }

    #[derive(Resource, Default)]
    struct Trace(Vec<StarstrideSet>);

    fn mark(set: StarstrideSet) -> impl FnMut(ResMut<Trace>) {
        move |mut trace: ResMut<Trace>| trace.0.push(set)
    }

    #[test]
    fn plugin_runs_sets_in_strict_order_in_one_tick() {
        use StarstrideSet::*;
        let mut app = App::new();
        app.add_plugins((MinimalPlugins, StarstrideSchedulePlugin))
            .init_resource::<Trace>();
        // Register in reverse so only the configured chain can produce the order.
        for set in [Ui, Camera, Animation, Feedback, Physics, Input, WorldSync] {
            app.add_systems(Update, mark(set).in_set(set));
        }
        app.update();
        assert_eq!(
            app.world().resource::<Trace>().0,
            vec![WorldSync, Input, Physics, Feedback, Animation, Camera, Ui]
        );
        assert!(app.world().contains_resource::<FramePerfTracker>());
    }

    #[test]
    fn plugin_tracker_survives_multiple_ticks() {
        let mut app = App::new();
        app.add_plugins((MinimalPlugins, StarstrideSchedulePlugin));
        for _ in 0..3 {
            app.update();
        }
        let t = app.world().resource::<FramePerfTracker>();
        assert!(t.sample_count() <= 3);
        assert!(t.avg_frame_ms.is_finite() && t.p95_frame_ms.is_finite());
    }
}
