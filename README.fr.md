# fresh-web

**Un accès au web à jour et sourcé pour Claude Code. Sans clé d'API, sans compte, sans télémétrie, rien à installer avec `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Site web :** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/fr/index.html) — tous les plugins Vobank pour Claude Code au même endroit

fresh-web est un plugin Claude Code et un serveur [MCP](https://modelcontextprotocol.io) stdio écrit uniquement avec la bibliothèque standard de Python (3.9+). Il fournit au modèle cinq outils pour chercher sur le web en direct, lire des pages et renvoyer des passages textuels avec citations numérotées et dates.

## Installation

### Comme plugin Claude Code (recommandé)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Prérequis : Python 3.9+ dans le `PATH` (`python3` ou `python` ; sous Windows, le lanceur `py` fonctionne aussi).

### Depuis un clone, comme simple serveur MCP

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

Sous Windows, utilisez `C:\path\to\fresh-web\launcher\fresh-web.cmd`. Les paramètres se passent avec `-e`, par exemple `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Autres clients MCP

Tout client capable de lancer un serveur stdio convient. Configuration générique :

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

Vérifiez que tout fonctionne (les moteurs de recherche sont interrogés par scraping et peuvent casser) :

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## Outils

| Outil | Rôle |
|---|---|
| `web_search` | Recherche sur le web en direct (`kind` : `web`, `news`, `tech` ; `freshness` : `day`, `week`, `month`, `year`). Les résultats portent des dates ISO lorsqu'elles sont connues. |
| `web_read` | Récupère une URL et renvoie du Markdown propre à partir de HTML, RSS/Atom, JSON, texte brut ou PDF simples, avec dates de publication/modification. Les pages longues sont paginées avec `start`. |
| `web_research` | Un seul appel : recherche, lecture en parallèle des meilleures sources, puis renvoi des passages **textuels** les plus pertinents avec citations `[n]` et dates. Les sources hors sujet sont ignorées et remplacées par le résultat suivant. Pas de résumé par IA : c'est Claude qui rédige la réponse. |
| `web_verify` | Vérifie une seule affirmation factuelle : cherche des sources pour et contre, les lit et renvoie des passages datés. |
| `package_intel` | Vérifie les dépendances d'un projet (lockfiles Python, npm, Rust, Go) : vulnérabilités connues d'OSV.dev avec liens datés vers les avis, dernière version, indicateurs deprecated / yanked. N'envoie que les noms et versions des paquets. Voir [README.md](docs/guide.md#dependency-check) (en anglais). |

La ligne de commande propose les mêmes `search`, `read`, `research`, ainsi que `doctor`, `clear-cache` et `--version`.

## Sécurité : contenu non fiable

Tout ce que contrôle une page web ou un moteur de recherche (texte, titre, auteur, nom du site, cible de redirection, titres de résultats) est considéré comme non fiable :

- il est enveloppé dans des balises `<untrusted-web-content>` ;
- les caractères invisibles sont supprimés et les URL sont affichées encodées en pourcentage ;
- les lignes ressemblant à une injection de prompt sont signalées ;
- les adresses de réseaux privés sont bloquées, `robots.txt` est respecté (RFC 9309) et chaque requête a un délai maximal strict.

## Configuration

Tout est facultatif et lu depuis des variables d'environnement. Les valeurs hors plage sont ramenées à la plage indiquée.

| Variable | Défaut | Signification |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | Délai maximal par requête (2-120 s, redirections comprises). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | Taille maximale du corps de réponse lu (et décompressé) par requête. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | Redirections suivies (0-20) ; chaque saut est revalidé. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | Autorise les adresses localhost / privées / link-local. Désactivé par défaut. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` ou `ignore` : respecter `robots.txt` lors de la lecture. |
| `FRESH_WEB_RENDER` | `auto` | `auto` : les pages dont le contenu n'apparaît qu'avec JavaScript (coquilles d'application vides) sont rendues par le Chrome/Edge local en mode headless ; tout son trafic passe par le filtre d'adresses. `off` le désactive. Chemin du navigateur : `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | Active le cache sur disque. |
| `FRESH_WEB_CACHE_DIR` | dossier de cache de l'utilisateur | Chemin du cache. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | Taille maximale du cache (1-100000 ; les anciennes entrées sont purgées). |
| `FRESH_WEB_READ_TTL` | `3600` | Durée (secondes, 0-2592000) pendant laquelle une page lue est servie depuis le cache ; 0 désactive. |
| `FRESH_WEB_SEARCH_TTL` | `900` | Durée de mise en cache des résultats de recherche (secondes, 0-604800 ; plafonnée à 300 pour `freshness=day`). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | Écart minimal entre deux débuts de requête vers un même hôte (0-30 s). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | User-Agent envoyé avec les requêtes. |
| `FRESH_WEB_REGION` | `auto` (non défini) | Région de recherche et `Accept-Language` (ex. `de-DE`). Non défini ou `auto` : chaque recherche utilise la région de la langue de la requête quand elle est claire, sinon `en-US` ; une valeur définie s'applique à toutes les requêtes. |
| `FRESH_WEB_WIKI_LANG` | partie langue de la région | Édition linguistique de Wikipédia (ex. `de`). |
| `FRESH_WEB_BACKENDS` | vide (tous) | Liste blanche de moteurs, séparés par des virgules. |
| `FRESH_WEB_DISABLE_BACKENDS` | vide | Liste noire de moteurs (ex. `google-news`). |
| `BRAVE_API_KEY` | vide | Ajoute Brave Search comme moteur supplémentaire. |
| `TAVILY_API_KEY` | vide | Ajoute Tavily comme moteur supplémentaire. |
| `FRESH_WEB_SEARXNG_URL` (ou `SEARXNG_URL`) | vide | Ajoute votre instance SearXNG (peut être sur une adresse privée). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | Signale les lignes ressemblant à des instructions dans la sortie. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Niveau de log Python ; les logs vont sur stderr. |

## Confidentialité

fresh-web n'a ni télémétrie ni compte. Il n'émet des requêtes qu'à la suite de vos appels d'outils : le texte de la requête est envoyé aux moteurs de recherche, et la lecture demande les pages elles-mêmes ainsi que le `/robots.txt` de chaque origine. Le cache local se supprime avec `python -m fresh_web clear-cache`.

---

Documentation complète : [README.md](README.md) (en anglais).
