//! Run driving after this frame's map changes, resets and input sampling.
//! Bevy's main FixedUpdate runs before those Update systems.
use std::time::Duration;

use bevy::{ecs::schedule::ScheduleLabel, prelude::*};

use super::{app_state::AppState, schedule::StarstrideSet};

#[derive(ScheduleLabel, Clone, Debug, Hash, PartialEq, Eq)]
pub(super) struct DriveTick;

#[derive(Default)]
pub(super) struct Driving;

const STEP: Duration = Duration::from_millis(10);
// Bound work after a stall or a backgrounded browser tab.
const MAX_FRAME: Duration = Duration::from_millis(100);

pub(super) fn install(app: &mut App) {
    app.init_schedule(DriveTick)
        .init_resource::<Time<Driving>>()
        .add_systems(
            Update,
            (advance, present)
                .chain()
                .run_if(in_state(AppState::Playing))
                .in_set(StarstrideSet::Physics),
        )
        .init_resource::<Remainder>();
}

#[derive(Default, Resource)]
struct Remainder(Duration);

fn advance(world: &mut World) {
    let mut remaining =
        world.resource::<Remainder>().0 + world.resource::<Time>().delta().min(MAX_FRAME);
    while remaining >= STEP {
        remaining -= STEP;
        world.resource_mut::<Time<Driving>>().advance_by(STEP);
        world.run_schedule(DriveTick);
    }
    world.resource_mut::<Remainder>().0 = remaining;
}

/// Simulation systems write the current pose. Only presentation writes the
/// root Transform, so an interpolated pose can never feed back into physics.
#[derive(Component)]
pub(super) struct DrivePose {
    previous: Transform,
    pub current: Transform,
}

impl DrivePose {
    pub fn new(pose: Transform) -> Self {
        Self {
            previous: pose,
            current: pose,
        }
    }
}

pub(super) fn begin_tick(mut racers: Query<&mut DrivePose>) {
    for mut pose in &mut racers {
        pose.previous = pose.current;
    }
}

fn present(time: Res<Remainder>, mut racers: Query<(&DrivePose, &mut Transform)>) {
    let t = time.0.as_secs_f32() / STEP.as_secs_f32();
    for (pose, mut transform) in &mut racers {
        transform.translation = pose.previous.translation.lerp(pose.current.translation, t);
        transform.rotation = pose.previous.rotation.slerp(pose.current.rotation, t);
    }
}
