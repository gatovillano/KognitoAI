from extensions.registry import ExtensionManifest

MANIFEST = ExtensionManifest(
    id="jitsi_meet",
    name="Jitsi Meet",
    category="Integration",
    description="Videoconferencias integradas, gestión de salas y enlaces de reunión.",
    icon="Video",
    href="/meet",
    router_module="extensions.jitsi_meet.backend.router",
    models_module="extensions.jitsi_meet.backend.models",
    requires_db=True,
    core_integrated=True,
    mount_in_main=False,  # Ya montado explícitamente en api/main.py
    order=20,
    post_create_sql=("ALTER TABLE jitsi_rooms ALTER COLUMN album_id DROP NOT NULL;",),
)
