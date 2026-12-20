from extensions.registry import ExtensionManifest

MANIFEST = ExtensionManifest(
    id="fediverso",
    name="Fediverso",
    category="Social / AI",
    description="Cliente Mastodon y Fediverse con asistente de IA para redacción y lectura de feeds.",
    icon="Globe",
    href="/fediverso",
    router_module="extensions.fediverso.backend.router",
    models_module="extensions.fediverso.backend.models",
    requires_db=True,
    core_integrated=True,
    mount_in_main=True,
    order=30,
)
