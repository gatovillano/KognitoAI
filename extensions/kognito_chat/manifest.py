from extensions.registry import ExtensionManifest

MANIFEST = ExtensionManifest(
    id="kognito_chat",
    name="KognitoChat",
    category="Communication / AI",
    description="Chat multiusuario en tiempo real entre miembros de la instancia con asistencia del agente @KAI.",
    icon="MessageSquare",
    href="/kognito-chat",
    aliases=("kognichat",),
    router_module="extensions.kognito_chat.backend.router",
    models_module="extensions.kognito_chat.backend.models",
    requires_db=True,
    core_integrated=True,
    mount_in_main=True,
    order=40,
)
