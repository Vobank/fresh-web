# fresh-web

**Un accès au web à jour et sourcé pour Claude Code. Sans clé d'API, sans compte, sans télémétrie, rien à installer avec `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Site web :** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/fr/index.html) — tous les plugins Vobank pour Claude Code au même endroit

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## Ce que ça fait

- Recherche sur le web en direct (`web_search`) avec des filtres actualité, technique et fraîcheur ; les résultats portent des dates ISO.
- Lit n'importe quelle URL en Markdown propre (`web_read`) : HTML, RSS/Atom, JSON, texte, PDF simples.
- Fait une recherche en un seul appel (`web_research`) : passages textuels avec citations `[n]`, sans résumé par IA.
- Vérifie une affirmation (`web_verify`) et vos dépendances (`package_intel`, OSV.dev).
- Sans clé, sans télémétrie, bibliothèque standard Python pure ; le contenu du web est considéré comme non fiable.

## Installation

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Nécessite Python 3.9+ dans le `PATH`. Claude Desktop (en un clic) et autres clients MCP : [autres méthodes d'installation](docs/guide.md#other-ways-to-install) (en anglais).

## Outils

| Outil | Ce qu'il fait |
|---|---|
| `web_search` | Recherche sur le web en direct par type et fraîcheur, avec les dates. |
| `web_read` | Récupère une URL et renvoie du Markdown propre. |
| `web_research` | Cherche, lit les meilleures sources et renvoie des passages textuels cités. |
| `web_verify` | Trouve des preuves pour et contre une affirmation. |
| `package_intel` | Vulnérabilités et versions de vos dépendances. |

## Documentation

- [Guide complet](docs/guide.md) (en anglais) : options d'installation, paramètres, configuration, limites, dépannage, confidentialité.
- [Exemples](docs/examples.md) et [configuration](docs/configuration.md) (en anglais)
- [Comparaison](docs/comparison.md) et [qualité de la recherche](docs/research-quality.md) (en anglais)
- [SECURITY.md](SECURITY.md) : modèle de menaces et signalements privés
- [CHANGELOG.md](CHANGELOG.md) : historique des versions

## Licence

[MIT](LICENSE)
