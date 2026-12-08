# fresh-web

**Accesso al web aggiornato e con fonti citate per Claude Code. Nessuna chiave API, nessun account, nessuna telemetria, nulla da installare con `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [**Italiano**](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Sito web:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/it/index.html) — tutti i plugin Vobank per Claude Code in un unico posto

fresh-web è un plugin per Claude Code e un server [MCP](https://modelcontextprotocol.io) stdio, scritto esclusivamente con la libreria standard di Python (3.9+). Offre al modello cinque strumenti per cercare nel web in tempo reale, leggere pagine e restituire passaggi testuali letterali con fonti numerate e data.

## Installazione

### Come plugin di Claude Code (consigliato)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Requisito: Python 3.9+ nel `PATH` (`python3` o `python`; su Windows funziona anche il launcher `py`).

### Da un clone, come semplice server MCP

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

Su Windows usa `C:\path\to\fresh-web\launcher\fresh-web.cmd`. Le impostazioni si passano con `-e`, per esempio `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Altri client MCP

Funziona qualsiasi client in grado di avviare un server stdio. Configurazione generica:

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

Verifica che tutto funzioni (i backend di ricerca vengono sottoposti a scraping e possono smettere di funzionare):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## Strumenti

| Strumento | Funzione |
|---|---|
| `web_search` | Cerca nel web in tempo reale (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). I risultati riportano date ISO, se note. |
| `web_read` | Recupera un URL e restituisce Markdown pulito da HTML, RSS/Atom, JSON, testo semplice o PDF semplici, con data di pubblicazione/modifica. Le pagine lunghe vengono paginate con `start`. |
| `web_research` | Una sola chiamata: cerca, legge in parallelo le fonti migliori e restituisce i passaggi **letterali** più pertinenti con citazioni `[n]` e data. Le fonti fuori tema vengono saltate e sostituite dal risultato successivo. Nessun riassunto con IA: la risposta la scrive Claude. |
| `web_verify` | Verifica una singola affermazione fattuale con prove a favore e prove contrarie tratte dalle fonti, con data. |
| `package_intel` | Controlla le dipendenze di un progetto (lockfile di Python, npm, Rust, Go): vulnerabilità note da OSV.dev con link datati agli advisory, ultima versione, indicatori «deprecated» / «yanked». Invia solo nomi e versioni dei pacchetti. Vedi [README.md](docs/guide.md#dependency-check) (in inglese). |

Gli stessi comandi sono disponibili da riga di comando: `search`, `read`, `research`, oltre a `doctor`, `clear-cache` e `--version`.

## Sicurezza: contenuti non attendibili

Tutto ciò che una pagina web o un motore di ricerca controlla (testo, titolo, autore, nome del sito, destinazione del reindirizzamento, titoli dei risultati) è considerato non attendibile:

- Viene racchiuso in involucri `<untrusted-web-content>`.
- I caratteri invisibili vengono rimossi e gli URL vengono emessi con la codifica percentuale.
- Le righe che sembrano prompt injection vengono segnalate.
- Gli indirizzi di reti private sono bloccati, `robots.txt` viene rispettato (RFC 9309) e ogni richiesta ha un limite di tempo rigido.

## Configurazione

Tutto è facoltativo e viene letto dalle variabili d'ambiente. I valori fuori intervallo vengono riportati all'intervallo indicato.

| Variabile | Predefinito | Significato |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | Limite di tempo rigido per richiesta (2-120 s, reindirizzamenti inclusi). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | Corpo massimo della risposta letto (e decompresso) per richiesta. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | Reindirizzamenti seguiti (0-20); ogni passaggio viene ricontrollato. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | Consente indirizzi localhost, privati e link-local. Disattivato per impostazione predefinita. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` o `ignore`: rispettare `robots.txt` durante la lettura. |
| `FRESH_WEB_RENDER` | `auto` | `auto`: le pagine il cui contenuto è generato solo da JavaScript (gusci di app vuoti) vengono renderizzate in headless da un Chrome/Edge installato in locale; tutto il suo traffico passa attraverso il filtro degli indirizzi. `off` lo disattiva. Percorso del browser: `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | Attiva la cache su disco. |
| `FRESH_WEB_CACHE_DIR` | Cartella della cache dell'utente | Percorso della cache. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | Dimensione massima della cache (1-100000; le voci vecchie vengono eliminate). |
| `FRESH_WEB_READ_TTL` | `3600` | Per quanto tempo (secondi, 0-2592000) una pagina letta viene servita dalla cache; 0 disattiva. |
| `FRESH_WEB_SEARCH_TTL` | `900` | Durata della cache dei risultati di ricerca (secondi, 0-604800; con `freshness=day` al massimo 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | Intervallo minimo tra l'inizio di due richieste allo stesso host (0-30 s). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | User-Agent inviato con le richieste. |
| `FRESH_WEB_REGION` | `auto` (non impostata) | Regione di ricerca e `Accept-Language` (per esempio `de-DE`). Non impostata o `auto`: ogni ricerca usa la regione della lingua della domanda, se è univoca, altrimenti `en-US`; un valore impostato vale per ogni domanda. |
| `FRESH_WEB_WIKI_LANG` | Parte linguistica della regione | Edizione linguistica di Wikipedia (per esempio `de`). |
| `FRESH_WEB_BACKENDS` | vuoto (tutti) | Lista consentita dei nomi dei backend, separati da virgola. |
| `FRESH_WEB_DISABLE_BACKENDS` | vuoto | Lista bloccata dei nomi dei backend (per esempio `google-news`). |
| `BRAVE_API_KEY` | vuoto | Aggiunge Brave Search come backend aggiuntivo. |
| `TAVILY_API_KEY` | vuoto | Aggiunge Tavily come backend aggiuntivo. |
| `FRESH_WEB_SEARXNG_URL` (o `SEARXNG_URL`) | vuoto | Aggiunge la tua istanza SearXNG (può trovarsi a un indirizzo privato). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | Segnala nell'output le righe simili a istruzioni. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Livello di log di Python; i log vanno su stderr. |

## Privacy

fresh-web non ha né telemetria né account. Invia richieste solo per conto delle tue chiamate agli strumenti: il testo della ricerca va ai motori di ricerca, durante la lettura vengono recuperate le pagine stesse e il `/robots.txt` della rispettiva origine. La cache locale si cancella con `python -m fresh_web clear-cache`.

---

Documentazione completa: [README.md](README.md) (in inglese).
