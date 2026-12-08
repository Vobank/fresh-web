# fresh-web

**Claude Code için güncel ve kaynak gösteren web erişimi. API anahtarı yok, hesap yok, telemetri yok, `pip install` ile kurulacak bir şey yok.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Web sitesi:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/tr/index.html) — Claude Code için tüm Vobank eklentileri tek yerde

fresh-web, yalnızca Python standart kütüphanesiyle (3.9+) yazılmış bir Claude Code eklentisi ve stdio üzerinden çalışan bir [MCP](https://modelcontextprotocol.io) sunucusudur. Modele beş araç sunar: canlı web'de arama yapmak, sayfaları okumak ve numaralı alıntılar ile tarihlerle birlikte birebir metin parçaları döndürmek.

## Kurulum

### Claude Code eklentisi olarak (önerilir)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Gereksinim: `PATH` içinde Python 3.9+ (`python3` veya `python`; Windows'ta `py` başlatıcısı da çalışır).

### Klondan, sade bir MCP sunucusu olarak

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

Windows'ta `C:\path\to\fresh-web\launcher\fresh-web.cmd` kullanın. Ayarları `-e` ile iletebilirsiniz, örneğin `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Diğer MCP istemcileri

stdio sunucusu başlatabilen her istemci çalışır. Genel yapılandırma:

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

Her şeyin çalıştığını kontrol edin (arama arka uçları kazıma yoluyla çalışır ve bozulabilir):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## Araçlar

| Araç | Ne yapar |
|---|---|
| `web_search` | Canlı web'de arar (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Tarih biliniyorsa sonuçlar ISO tarihi taşır. |
| `web_read` | Bir URL'yi getirir ve HTML, RSS/Atom, JSON, düz metin veya basit PDF içeriğini yayın/değişiklik tarihleriyle birlikte temiz Markdown olarak döndürür. Uzun sayfalar `start` ile sayfalanır. |
| `web_research` | Tek çağrıda: arar, en iyi kaynakları paralel okur ve en ilgili **birebir** pasajları `[n]` alıntıları ve tarihlerle döndürür. Konu dışı kaynaklar atlanır, yerine sıradaki sonuç alınır. Yapay zeka özeti yoktur: yanıtı Claude yazar. |
| `web_verify` | Tek bir olgusal iddiayı doğrular: iddiayı destekleyen ve çelişen kaynakları arar, okur ve tarihli pasajlar döndürür. |
| `package_intel` | Bir projenin bağımlılıklarını denetler (Python, npm, Rust, Go kilit dosyaları): OSV.dev'deki bilinen güvenlik açıkları ve tarihli bülten bağlantıları, en son sürüm, deprecated / yanked işaretleri. Yalnızca paket adlarını ve sürümlerini gönderir. Bkz. [README.md](docs/guide.md#dependency-check) (İngilizce). |

Komut satırında da aynı `search`, `read`, `research` komutları ile `doctor`, `clear-cache` ve `--version` bulunur.

## Güvenlik: güvenilmeyen içerik

Bir web sayfasının veya arama motorunun denetlediği her şey (metin, başlık, yazar, site adı, yönlendirme hedefi, sonuç başlıkları) güvenilmez kabul edilir:

- `<untrusted-web-content>` zarflarına sarılır.
- Görünmez karakterler temizlenir, URL'ler yüzde kodlamalı olarak yazdırılır.
- Prompt injection'a benzeyen satırlar işaretlenir.
- Özel ağ adresleri engellenir, `robots.txt` (RFC 9309) dikkate alınır ve her getirme işleminin katı bir zaman sınırı vardır.

## Yapılandırma

Her şey isteğe bağlıdır ve ortam değişkenlerinden okunur. Aralık dışındaki sayılar belirtilen aralığa çekilir.

| Değişken | Varsayılan | Anlamı |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | Tek bir getirme için katı zaman sınırı (2-120 sn, yönlendirmeler dahil). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | Getirme başına okunan (ve açılan) en büyük yanıt gövdesi. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | İzlenen yönlendirme sayısı (0-20); her adım yeniden doğrulanır. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | localhost / özel / link-local adreslere izin verir. Varsayılan olarak kapalı. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` veya `ignore`: sayfa okurken `robots.txt`'e uyulup uyulmayacağı. |
| `FRESH_WEB_RENDER` | `auto` | `auto`: içeriği yalnızca JavaScript ile oluşan sayfaları (boş uygulama kabukları) yerel Chrome/Edge headless modda işler; tüm trafiği adres filtresinden geçer. `off` kapatır. Tarayıcı yolu: `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | Disk önbelleğini etkinleştirir. |
| `FRESH_WEB_CACHE_DIR` | kullanıcıya özel önbellek dizini | Önbellek yolu. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | Önbellek boyutu sınırı (1-100000; eski girdiler temizlenir). |
| `FRESH_WEB_READ_TTL` | `3600` | Okunan sayfanın önbellekten sunulma süresi (sn, 0-2592000; 0 devre dışı bırakır). |
| `FRESH_WEB_SEARCH_TTL` | `900` | Arama sonuçlarının önbellekte kalma süresi (sn, 0-604800; `freshness=day` için en çok 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | Aynı ana makineye istek başlangıçları arasındaki en kısa süre (0-30 sn). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | İsteklerle gönderilen User-Agent. |
| `FRESH_WEB_REGION` | `auto` (ayarlanmamış) | Arama bölgesi ve `Accept-Language` (örn. `de-DE`). Ayarlanmamış veya `auto`: sorgunun dili açıksa her arama o dilin bölgesinde, değilse `en-US` ile yapılır; ayarlanan değer her sorguda kullanılır. |
| `FRESH_WEB_WIKI_LANG` | bölgenin dil kısmı | Wikipedia dil sürümü (örn. `de`). |
| `FRESH_WEB_BACKENDS` | boş (hepsi) | Arka uç adları için izin listesi (virgülle ayrılmış). |
| `FRESH_WEB_DISABLE_BACKENDS` | boş | Arka uç adları için engel listesi (örn. `google-news`). |
| `BRAVE_API_KEY` | boş | Brave Search'ü ek arka uç olarak ekler. |
| `TAVILY_API_KEY` | boş | Tavily'yi ek arka uç olarak ekler. |
| `FRESH_WEB_SEARXNG_URL` (veya `SEARXNG_URL`) | boş | Kendi SearXNG örneğinizi ekler (özel bir adreste olabilir). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | Çıktıdaki talimat benzeri satırları işaretler. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Python günlük düzeyi; günlükler stderr'e yazılır. |

## Gizlilik

fresh-web'de telemetri ve hesap yoktur. Yalnızca araç çağrılarınız doğrultusunda istek yapar: sorgu metni arama motorlarına gönderilir; okurken sayfaların kendisi ve her kaynağın `/robots.txt` dosyası istenir. Yerel önbellek `python -m fresh_web clear-cache` ile silinir.

---

Tam dokümantasyon: [README.md](README.md) (İngilizce).
