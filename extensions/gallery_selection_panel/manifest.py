from extensions.registry import ExtensionManifest

MANIFEST = ExtensionManifest(
    id="gallery_selection_panel",
    name="KogniPhotos",
    category="UI / Media",
    description="Panel de selección colaborativa de fotos al estilo Google Photos.",
    icon="ImageIcon",
    href="/galleries",
    router_module="api.gallery_selection_panel.router",
    models_module="extensions.gallery_selection_panel.backend.models",
    fallback_models_module="api.gallery_selection_panel.models",
    requires_db=True,
    core_integrated=True,
    mount_in_main=False,  # Ya montado explícitamente en api/main.py
    order=10,
    pre_create_sql=("ALTER TABLE albums ADD COLUMN IF NOT EXISTS workspace_id UUID;",),
)
