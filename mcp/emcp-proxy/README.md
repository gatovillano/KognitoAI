# emcp-proxy (copia local parcheada)

Copia local de `@msrbuilds/emcp-proxy@1.9.1` usada por el servidor MCP
`empc-tools`.

## Por qué está vendorizado

El proxy original no envía la cabecera `MCP-Protocol-Version` en las peticiones
HTTP posteriores al `initialize`. El endpoint de WordPress (MCP Adapter) negocia
la sesión con protocolo `2025-11-25` y la exige, por lo que `tools/list`
fallaba con:

```
Invalid Request: MCP-Protocol-Version header is required for a 2025-11-25 session
```

## Parche aplicado

1. Se guarda la versión negociada que devuelve el servidor en el `initialize`.
2. Se añade `MCP-Protocol-Version: <versión negociada>` a cada petición
   posterior (incluido el `initialize` transparente al cambiar de sitio).

Cuando el upstream (`@msrbuilds/emcp-proxy`) publique una versión que envíe la
cabecera, se puede volver a usar `npx` y eliminar esta copia.

Actualizar con:

```bash
npm pack @msrbuilds/emcp-proxy@latest
# reaplicar el parche sobre mcp-proxy.mjs
```
