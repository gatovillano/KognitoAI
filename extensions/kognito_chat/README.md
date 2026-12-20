# 💬 KognitoChat Extension for KognitoAI

**KognitoChat** es una extensión oficial para **KognitoAI** que habilita la mensajería en tiempo real entre todos los usuarios de la misma instancia, incorporando la capacidad de invocar al agente inteligente escribiendo `@KAI` en cualquier mensaje.

---

## ✨ Características

- 👥 **Chat entre Usuarios de la Instancia**: Conversaciones 1 a 1 y chats grupales entre usuarios registrados en la misma instancia de KognitoAI.
- ⚡ **Tiempo Real**: Sincronización instantánea mediante WebSockets.
- 🤖 **Integración con `@KAI`**: Mencionando `@KAI` en cualquier chat (ej. `@KAI resume esta conversación` o `@KAI ¿qué opinas de este tema?`), el agente inteligente analiza el contexto reciente y responde directamente en el chat.
- 🎨 **Interfaz Moderna**: Panel responsivo integrado en el Dashboard con soporte para Markdown y formato de código.

---

## 📦 Instalación

### Instalación Local

```bash
cd extensions/kognito_chat
chmod +x install.sh
./install.sh
```

### Desinstalación

```bash
cd extensions/kognito_chat
python3 install.py --uninstall
```

---

## 📐 Estructura de la Extensión

```
extensions/kognito_chat/
├── README.md           # Documentación y guía de uso
├── install.sh          # Script ejecutable de instalación
├── install.py          # Instalador Python y runner de migraciones DB
├── backend/            # Modelos SQLAlchemy, schemas Pydantic y router FastAPI
│   ├── __init__.py
│   ├── models.py
│   ├── schemas.py
│   └── router.py
└── frontend/           # Componentes Next.js / React
    ├── KognitoChatPanel.tsx
    └── page.tsx
```
