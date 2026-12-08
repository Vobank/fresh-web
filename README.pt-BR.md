# fresh-web

**Acesso à web atual e com citações para o Claude Code. Sem chaves de API, sem contas, sem telemetria, nada para instalar com `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Site:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/pt-BR/index.html) — todos os plugins Vobank para Claude Code em um só lugar

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## O que faz

- Pesquisa na web ao vivo (`web_search`) com filtros de notícias, tecnologia e atualidade; os resultados trazem datas ISO.
- Lê qualquer URL como Markdown limpo (`web_read`): HTML, RSS/Atom, JSON, texto, PDFs simples.
- Pesquisa em uma única chamada (`web_research`): trechos literais com citações `[n]`, sem resumo de IA.
- Verifica uma afirmação (`web_verify`) e suas dependências (`package_intel`, OSV.dev).
- Sem chaves, sem telemetria, apenas a biblioteca padrão do Python; o conteúdo da web é tratado como não confiável.

## Instalação

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Requer Python 3.9+ no `PATH`. Claude Desktop (com um clique) e outros clientes MCP: [outras formas de instalar](docs/guide.md#other-ways-to-install) (em inglês).

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `web_search` | Pesquisa na web ao vivo por tipo e atualidade, com datas. |
| `web_read` | Busca uma URL e devolve Markdown limpo. |
| `web_research` | Pesquisa, lê as principais fontes e devolve trechos literais citados. |
| `web_verify` | Encontra evidências a favor e contra uma afirmação. |
| `package_intel` | Vulnerabilidades e versões das suas dependências. |

## Documentação

- [Guia completo](docs/guide.md) (em inglês): opções de instalação, parâmetros, configuração, limitações, solução de problemas, privacidade.
- [Exemplos](docs/examples.md) e [configuração](docs/configuration.md) (em inglês)
- [Comparação](docs/comparison.md) e [qualidade da pesquisa](docs/research-quality.md) (em inglês)
- [SECURITY.md](SECURITY.md): modelo de ameaças e relatos privados
- [CHANGELOG.md](CHANGELOG.md): histórico de versões

## Licença

[MIT](LICENSE)
