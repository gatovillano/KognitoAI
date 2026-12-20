from extensions.registry import ExtensionManifest

MANIFEST = ExtensionManifest(
    id="kogniboard",
    name="KogniBoard",
    category="AI / Communication",
    description="Equipos de asistentes IA con roles especializados, videollamada WebRTC full-duplex y actas/tareas automáticas.",
    icon="Building2",
    href="/boardroom",
    router_module="extensions.kogniboard.backend.router",
    models_module="extensions.kogniboard.backend.models",
    requires_db=True,
    core_integrated=True,
    mount_in_main=True,
    order=70,
)
