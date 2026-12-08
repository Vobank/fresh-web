# fresh-web

**Aktueller Webzugriff mit Quellenangaben für Claude Code. Keine API-Schlüssel, keine Konten, keine Telemetrie, nichts per `pip install` nachzuinstallieren.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Website:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/de/index.html) — alle Vobank-Plugins für Claude Code an einem Ort

fresh-web ist ein Claude-Code-Plugin und ein stdio-[MCP](https://modelcontextprotocol.io)-Server, geschrieben ausschließlich mit der Python-Standardbibliothek (3.9+). Es gibt dem Modell fünf Werkzeuge, um das Live-Web zu durchsuchen, Seiten zu lesen und wörtliche Textpassagen mit nummerierten Quellenangaben und Datum zurückzugeben.

## Installation

### Als Claude-Code-Plugin (empfohlen)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Voraussetzung: Python 3.9+ im `PATH` (`python3` oder `python`; unter Windows funktioniert auch der `py`-Launcher).

### Aus einem Klon, als einfacher MCP-Server

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

Unter Windows verwendest du `C:\path\to\fresh-web\launcher\fresh-web.cmd`. Einstellungen übergibst du mit `-e`, zum Beispiel `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Andere MCP-Clients

Jeder Client, der einen stdio-Server starten kann, funktioniert. Allgemeine Konfiguration:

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

Prüfen, ob alles funktioniert (die Such-Backends werden gescrapt und können ausfallen):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## Werkzeuge

| Werkzeug | Funktion |
|---|---|
| `web_search` | Durchsucht das Live-Web (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Ergebnisse tragen ISO-Datumsangaben, sofern bekannt. |
| `web_read` | Ruft eine URL ab und liefert sauberes Markdown aus HTML, RSS/Atom, JSON, Klartext oder einfachen PDFs, mit Veröffentlichungs-/Änderungsdatum. Lange Seiten werden über `start` paginiert. |
| `web_research` | Ein Aufruf: suchen, die besten Quellen parallel lesen und die relevantesten **wörtlichen** Passagen mit `[n]`-Quellenangaben und Datum zurückgeben. Themenfremde Quellen werden übersprungen und durch das nächste Ergebnis ersetzt. Keine KI-Zusammenfassung: Die Antwort schreibt Claude. |
| `web_verify` | Prüft eine einzelne Tatsachenbehauptung anhand von Belegen und Gegenbelegen aus den Quellen, mit Datum. |
| `package_intel` | Prüft die Abhängigkeiten eines Projekts (Lockfiles von Python, npm, Rust, Go): bekannte Schwachstellen aus OSV.dev mit datierten Links zu den Advisories, neueste Version, Kennzeichen „deprecated“ / „yanked“. Sendet nur Paketnamen und Versionen. Siehe [README.md](docs/guide.md#dependency-check) (Englisch). |

Dieselben Befehle gibt es auf der Kommandozeile: `search`, `read`, `research`, dazu `doctor`, `clear-cache` und `--version`.

## Sicherheit: nicht vertrauenswürdige Inhalte

Alles, was eine Webseite oder Suchmaschine kontrolliert (Text, Titel, Autor, Seitenname, Weiterleitungsziel, Ergebnistitel), gilt als nicht vertrauenswürdig:

- Es wird in `<untrusted-web-content>`-Umschläge verpackt.
- Unsichtbare Zeichen werden entfernt, URLs werden prozentkodiert ausgegeben.
- Zeilen, die wie Prompt-Injection aussehen, werden markiert.
- Adressen privater Netze werden blockiert, `robots.txt` wird beachtet (RFC 9309), und jeder Abruf hat eine harte Zeitgrenze.

## Konfiguration

Alles ist optional und wird aus Umgebungsvariablen gelesen. Werte außerhalb des Bereichs werden auf den angegebenen Bereich begrenzt.

| Variable | Standard | Bedeutung |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | Harte Zeitgrenze pro Abruf (2-120 s, inkl. Weiterleitungen). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | Maximal gelesener (und entpackter) Antwortkörper pro Abruf. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | Gefolgte Weiterleitungen (0-20); jeder Sprung wird neu geprüft. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | Erlaubt localhost-, private und Link-Local-Adressen. Standardmäßig aus. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` oder `ignore`: `robots.txt` beim Lesen beachten. |
| `FRESH_WEB_RENDER` | `auto` | `auto`: Seiten, deren Inhalt erst JavaScript erzeugt (leere App-Hüllen), rendert ein lokal installiertes Chrome/Edge headless; sein gesamter Verkehr läuft durch den Adressfilter. `off` schaltet das ab. Browserpfad: `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | Aktiviert den Festplatten-Cache. |
| `FRESH_WEB_CACHE_DIR` | Cache-Verzeichnis des Benutzers | Pfad des Caches. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | Maximale Cache-Größe (1-100000; alte Einträge werden entfernt). |
| `FRESH_WEB_READ_TTL` | `3600` | Wie lange (Sekunden, 0-2592000) eine gelesene Seite aus dem Cache kommt; 0 deaktiviert. |
| `FRESH_WEB_SEARCH_TTL` | `900` | Cache-Dauer der Suchergebnisse (Sekunden, 0-604800; bei `freshness=day` höchstens 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | Mindestabstand zwischen Anfragebeginnen an denselben Host (0-30 s). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | Mit Anfragen gesendeter User-Agent. |
| `FRESH_WEB_REGION` | `auto` (nicht gesetzt) | Suchregion und `Accept-Language` (z. B. `de-DE`). Nicht gesetzt oder `auto`: jede Suche in der Region der Sprache der Anfrage, wenn diese eindeutig ist, sonst `en-US`; ein gesetzter Wert gilt für jede Anfrage. |
| `FRESH_WEB_WIKI_LANG` | Sprachteil der Region | Sprachausgabe von Wikipedia (z. B. `de`). |
| `FRESH_WEB_BACKENDS` | leer (alle) | Positivliste der Backend-Namen, kommagetrennt. |
| `FRESH_WEB_DISABLE_BACKENDS` | leer | Sperrliste der Backend-Namen (z. B. `google-news`). |
| `BRAVE_API_KEY` | leer | Fügt Brave Search als zusätzliches Backend hinzu. |
| `TAVILY_API_KEY` | leer | Fügt Tavily als zusätzliches Backend hinzu. |
| `FRESH_WEB_SEARXNG_URL` (oder `SEARXNG_URL`) | leer | Fügt deine SearXNG-Instanz hinzu (darf auf einer privaten Adresse liegen). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | Markiert anweisungsähnliche Zeilen in der Ausgabe. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Python-Log-Level; Logs gehen nach stderr. |

## Datenschutz

fresh-web hat weder Telemetrie noch Konten. Es sendet Anfragen nur im Auftrag deiner Werkzeugaufrufe: Der Suchtext geht an die Suchmaschinen, beim Lesen werden die Seiten selbst sowie die `/robots.txt` des jeweiligen Ursprungs abgerufen. Den lokalen Cache löschst du mit `python -m fresh_web clear-cache`.

---

Vollständige Dokumentation: [README.md](README.md) (Englisch).
