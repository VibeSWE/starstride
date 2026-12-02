pub mod hud;
pub mod racer;
pub mod world;

use bevy::prelude::*;

pub struct StarstrideGamePlugin;

impl Plugin for StarstrideGamePlugin {
    fn build(&self, app: &mut App) {
        app.add_plugins((world::WorldPlugin, racer::RacerPlugin, hud::HudPlugin));
    }
}
