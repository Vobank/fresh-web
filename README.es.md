# fresh-web

**Acceso web actual y con citas para Claude Code. Sin claves de API, sin cuentas, sin telemetría, nada que instalar con `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Sitio web:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/es/index.html) — todos los plugins de Vobank para Claude Code en un solo lugar

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## Qué hace

- Busca en la web en vivo (`web_search`) con filtros de noticias, tecnología y actualidad; los resultados incluyen fechas ISO.
- Lee cualquier URL como Markdown limpio (`web_read`): HTML, RSS/Atom, JSON, texto, PDF sencillos.
- Investiga en una sola llamada (`web_research`): pasajes literales con citas `[n]`, sin resumen de IA.
- Comprueba una afirmación (`web_verify`) y tus dependencias (`package_intel`, OSV.dev).
- Sin claves, sin telemetría, solo biblioteca estándar de Python; el contenido web se trata como no confiable.

## Instalación

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Requiere Python 3.9+ en el `PATH`. Claude Desktop (con un clic) y otros clientes MCP: [otras formas de instalar](docs/guide.md#other-ways-to-install) (en inglés).

## Herramientas

| Herramienta | Qué hace |
|---|---|
| `web_search` | Busca en la web en vivo por tipo y actualidad, con fechas. |
| `web_read` | Descarga una URL y devuelve Markdown limpio. |
| `web_research` | Busca, lee las mejores fuentes y devuelve pasajes literales citados. |
| `web_verify` | Encuentra pruebas a favor y en contra de una afirmación. |
| `package_intel` | Vulnerabilidades y versiones de tus dependencias. |

## Documentación

- [Guía completa](docs/guide.md) (en inglés): opciones de instalación, parámetros, configuración, limitaciones, solución de problemas, privacidad.
- [Ejemplos](docs/examples.md) y [configuración](docs/configuration.md) (en inglés)
- [Comparativa](docs/comparison.md) y [calidad de la investigación](docs/research-quality.md) (en inglés)
- [SECURITY.md](SECURITY.md): modelo de amenazas e informes privados
- [CHANGELOG.md](CHANGELOG.md): historial de versiones

## Licencia

[MIT](LICENSE)
