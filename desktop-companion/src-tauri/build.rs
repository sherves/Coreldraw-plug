fn main() {
    println!("cargo:rerun-if-env-changed=CDR_BOOTSTRAP_URL");
    let commands = tauri_build::AppManifest::new().commands(&[
        "get_status",
        "set_snap",
        "set_topmost",
        "set_collapsed",
        "connect_staff",
        "disconnect_staff",
        "inspect_frame",
        "generate_frame",
        "prepare_image",
        "place_image",
        "discard_image",
        "unlock_admin",
        "save_admin",
        "lock_admin",
    ]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(commands))
        .expect("failed to configure the Tauri application");
}
