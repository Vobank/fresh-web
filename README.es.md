# fresh-web

**Acceso web actual y con citas para Claude Code. Sin claves de API, sin cuentas, sin telemetría, nada que instalar con `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Sitio web:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/es/index.html) — todos los plugins de Vobank para Claude Code en un solo lugar

fresh-web es un plugin de Claude Code y un servidor [MCP](https://modelcontextprotocol.io) por stdio escrito solo con la biblioteca estándar de Python (3.9+). Da al modelo cinco herramientas para buscar en la web en vivo, leer páginas y devolver fragmentos textuales con citas numeradas y fechas.

## Instalación

### Como plugin de Claude Code (recomendado)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Requisito: Python 3.9+ en el `PATH` (`python3` o `python`; en Windows también sirve el lanzador `py`).

### Desde un clon, como servidor MCP normal

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

En Windows usa `C:\path\to\fresh-web\launcher\fresh-web.cmd`. Los ajustes se pasan con `-e`, por ejemplo `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Otros clientes MCP

Sirve cualquier cliente que pueda lanzar un servidor stdio. Configuración genérica:

```json
{
  "mcpServers": {
    "fresh-web": {
      "command": "/path/to/fresh-web/launcher/fresh-web",
      "env": { "FRESH_WEB_REGION": "auto" }
    }
  }
}
```

Comprueba que todo funciona (los backends de búsqueda se obtienen por scraping y pueden romperse):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## Herramientas

| Herramienta | Qué hace |
|---|---|
| `web_search` | Busca en la web en vivo (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Los resultados llevan fechas ISO cuando se conocen. |
| `web_read` | Descarga una URL y devuelve Markdown limpio de HTML, RSS/Atom, JSON, texto plano o PDF sencillos, con fechas de publicación/modificación. Las páginas largas se paginan con `start`. |
| `web_research` | Una sola llamada: busca, lee las mejores fuentes en paralelo y devuelve los pasajes **textuales** más relevantes con citas `[n]` y fechas. Las fuentes fuera de tema se omiten y se sustituyen por el siguiente resultado. Sin resúmenes de IA: la respuesta la redacta Claude. |
| `web_verify` | Verifica una sola afirmación fáctica: busca fuentes a favor y en contra, las lee y devuelve pasajes fechados. |
| `package_intel` | Revisa las dependencias de un proyecto (lockfiles de Python, npm, Rust, Go): vulnerabilidades conocidas de OSV.dev con enlaces fechados a los avisos, última versión, marcas deprecated / yanked. Solo envía nombres de paquetes y versiones. Ver [README.md](docs/guide.md#dependency-check) (en inglés). |

La línea de comandos ofrece los mismos `search`, `read`, `research`, además de `doctor`, `clear-cache` y `--version`.

## Seguridad: contenido no confiable

Todo lo que controla una página web o un buscador (texto, título, autor, nombre del sitio, destino de redirección, títulos de resultados) se considera no confiable:

- se envuelve en sobres `<untrusted-web-content>`;
- se eliminan los caracteres invisibles y las URL se imprimen codificadas con porcentajes;
- las líneas que parecen inyección de prompts se marcan;
- las direcciones de red privada se bloquean, se respeta `robots.txt` (RFC 9309) y cada descarga tiene un plazo máximo estricto.

## Configuración

Todo es opcional y se lee de variables de entorno. Los números fuera de rango se ajustan al rango indicado.

| Variable | Valor por defecto | Significado |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | Plazo máximo por descarga (2-120 s, incluidas las redirecciones). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | Máximo de cuerpo de respuesta leído (y descomprimido) por descarga. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | Saltos de redirección permitidos (0-20); cada salto se revalida. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | Permite direcciones localhost / privadas / link-local. Desactivado por defecto. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` o `ignore`: respetar `robots.txt` al leer páginas. |
| `FRESH_WEB_RENDER` | `auto` | `auto`: las páginas cuyo contenido solo aparece con JavaScript (carcasas de apps vacías) se renderizan con Chrome/Edge local en modo headless; todo su tráfico pasa por el filtro de direcciones. `off` lo desactiva. Ruta del navegador: `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | Activa la caché en disco. |
| `FRESH_WEB_CACHE_DIR` | directorio de caché del usuario | Ruta de la caché. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | Tamaño máximo de la caché (1-100000; se eliminan las entradas antiguas). |
| `FRESH_WEB_READ_TTL` | `3600` | Segundos que una página leída se sirve desde la caché (0-2592000; 0 la desactiva). |
| `FRESH_WEB_SEARCH_TTL` | `900` | Segundos de caché de resultados de búsqueda (0-604800; con `freshness=day` el máximo es 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | Intervalo mínimo entre inicios de petición al mismo host (0-30 s). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | User-Agent enviado en las peticiones. |
| `FRESH_WEB_REGION` | `auto` (sin definir) | Región de búsqueda y `Accept-Language` (p. ej. `de-DE`). Sin definir o `auto`: cada búsqueda usa la región del idioma de la consulta cuando está claro, si no `en-US`; un valor definido se usa en todas las consultas. |
| `FRESH_WEB_WIKI_LANG` | parte de idioma de la región | Edición de Wikipedia (p. ej. `de`). |
| `FRESH_WEB_BACKENDS` | vacío (todos) | Lista permitida de backends, separada por comas. |
| `FRESH_WEB_DISABLE_BACKENDS` | vacío | Lista de backends excluidos (p. ej. `google-news`). |
| `BRAVE_API_KEY` | vacío | Añade Brave Search como backend adicional. |
| `TAVILY_API_KEY` | vacío | Añade Tavily como backend adicional. |
| `FRESH_WEB_SEARXNG_URL` (o `SEARXNG_URL`) | vacío | Añade tu instancia de SearXNG (puede estar en una dirección privada). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | Marca las líneas con aspecto de instrucción en la salida. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Nivel de log de Python; los logs van a stderr. |

## Privacidad

fresh-web no tiene telemetría ni cuentas. Solo hace peticiones como resultado de tus llamadas a las herramientas: el texto de la consulta se envía a los buscadores, y al leer se piden las propias páginas y el `/robots.txt` de cada origen. La caché local se borra con `python -m fresh_web clear-cache`.

---

Documentación completa: [README.md](README.md) (en inglés).
