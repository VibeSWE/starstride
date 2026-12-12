//! Register the components copied from our static glTF scenes. Registering every
//! reflected engine type also keeps its reflection code in the browser download.
use bevy::{
    camera::primitives::Aabb,
    gltf::{GltfMaterialName, GltfMeshName, GltfSceneExtras, GltfSceneName},
    prelude::*,
    transform::components::TransformTreeChanged,
};

pub(super) fn register(app: &mut App) {
    app.register_type::<Name>()
        .register_type::<ChildOf>()
        .register_type::<Children>()
        .register_type::<Transform>()
        .register_type::<GlobalTransform>()
        .register_type::<TransformTreeChanged>()
        .register_type::<Visibility>()
        .register_type::<InheritedVisibility>()
        .register_type::<ViewVisibility>()
        .register_type::<Aabb>()
        .register_type::<Mesh3d>()
        .register_type::<MeshMaterial3d<StandardMaterial>>()
        .register_type::<GltfMeshName>()
        .register_type::<GltfMaterialName>()
        .register_type::<GltfSceneName>()
        .register_type::<GltfExtras>()
        .register_type::<GltfSceneExtras>();
}

#[cfg(all(test, not(target_arch = "wasm32")))]
#[test]
fn shipped_scenes_spawn_with_only_the_browser_registry() {
    use bevy::{asset::LoadState, gltf::GltfPlugin, mesh::MeshPlugin};
    use std::time::{Duration, Instant};

    let mut app = App::new();
    app.add_plugins((
        MinimalPlugins,
        AssetPlugin::default(),
        MeshPlugin,
        GltfPlugin::default(),
    ))
    .init_asset::<Image>()
    .init_asset::<WorldAsset>();
    app.finish();
    app.cleanup();

    // Discard the native auto-registrations, including any made by plugins.
    app.insert_resource(AppTypeRegistry::default());
    register(&mut app);

    let server = app.world().resource::<AssetServer>().clone();
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("assets");
    let mut dirs = vec![root.join("models")];
    let mut models = Vec::new();
    while let Some(dir) = dirs.pop() {
        for entry in std::fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                dirs.push(path);
            } else if path.extension().is_some_and(|ext| ext == "glb") {
                let file = path.strip_prefix(&root).unwrap().to_owned();
                models.push(server.load::<Gltf>(file));
            }
        }
    }
    assert!(!models.is_empty());
    let start = Instant::now();
    while models
        .iter()
        .any(|m| !server.is_loaded_with_dependencies(m.id()))
    {
        app.update();
        for model in &models {
            if let LoadState::Failed(error) = server.load_state(model.id()) {
                panic!("Could not load {:?}: {error}", model.path());
            }
        }
        assert!(
            start.elapsed() < Duration::from_secs(30),
            "Timed out loading models"
        );
        std::thread::yield_now();
    }

    let registry = app.world().resource::<AppTypeRegistry>();
    let scenes = app.world().resource::<Assets<WorldAsset>>();
    assert!(!scenes.is_empty());
    for (id, scene) in scenes.iter() {
        scene.clone_with(registry).unwrap_or_else(|error| {
            panic!(
                "Missing web registration for {:?}: {error}",
                server.get_path(id)
            );
        });
    }
    // The real PBR plugin adds a material to each primitive during loading.
    let mut world = World::new();
    world.spawn(MeshMaterial3d::<StandardMaterial>::default());
    WorldAsset::new(world).clone_with(registry).unwrap();
}
