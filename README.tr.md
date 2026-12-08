# fresh-web

**Claude Code için güncel ve kaynak gösteren web erişimi. API anahtarı yok, hesap yok, telemetri yok, `pip install` ile kurulacak bir şey yok.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Web sitesi:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/tr/index.html) — Claude Code için tüm Vobank eklentileri tek yerde

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## Ne yapar

- Canlı web'de arama yapar (`web_search`); haber, teknoloji ve güncellik filtreleri vardır, sonuçlar ISO tarihleri taşır.
- Herhangi bir URL'yi temiz Markdown olarak okur (`web_read`): HTML, RSS/Atom, JSON, metin, basit PDF'ler.
- Tek çağrıda araştırma yapar (`web_research`): `[n]` atıflı birebir alıntılar, yapay zekâ özeti yok.
- Bir iddiayı (`web_verify`) ve bağımlılıklarınızı (`package_intel`, OSV.dev) denetler.
- Anahtarsız, telemetrisiz, saf Python standart kütüphanesi; web içeriği güvenilmez kabul edilir.

## Kurulum

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

`PATH` içinde Python 3.9+ gerekir. Claude Desktop (tek tıkla) ve diğer MCP istemcileri: [diğer kurulum yolları](docs/guide.md#other-ways-to-install) (İngilizce).

## Araçlar

| Araç | Ne yapar |
|---|---|
| `web_search` | Canlı web'de türe ve güncelliğe göre arama yapar, tarihleri gösterir. |
| `web_read` | Bir URL'yi getirir ve temiz Markdown döndürür. |
| `web_research` | Arar, en iyi kaynakları okur ve atıflı birebir alıntılar döndürür. |
| `web_verify` | Bir iddia lehine ve aleyhine kanıt bulur. |
| `package_intel` | Bağımlılıklarınızın güvenlik açıkları ve sürümleri. |

## Belgeler

- [Tam kılavuz](docs/guide.md) (İngilizce): kurulum seçenekleri, parametreler, yapılandırma, sınırlamalar, sorun giderme, gizlilik.
- [Örnekler](docs/examples.md) ve [yapılandırma](docs/configuration.md) (İngilizce)
- [Karşılaştırma](docs/comparison.md) ve [araştırma kalitesi](docs/research-quality.md) (İngilizce)
- [SECURITY.md](SECURITY.md): tehdit modeli ve özel bildirimler
- [CHANGELOG.md](CHANGELOG.md): sürüm geçmişi

## Lisans

[MIT](LICENSE)
