# fresh-web

**Acesso à web atual e com citações para o Claude Code. Sem chaves de API, sem contas, sem telemetria, nada para instalar com `pip install`.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Site:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/pt-BR/index.html) — todos os plugins Vobank para Claude Code em um só lugar

O fresh-web é um plugin do Claude Code e um servidor [MCP](https://modelcontextprotocol.io) via stdio, escrito apenas com a biblioteca padrão do Python (3.9+). Ele oferece ao modelo cinco ferramentas para pesquisar na web em tempo real, ler páginas e devolver trechos literais com citações numeradas e datas.

## Instalação

### Como plugin do Claude Code (recomendado)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

Requisito: Python 3.9+ no `PATH` (`python3` ou `python`; no Windows o launcher `py` também funciona).

### A partir de um clone, como servidor MCP simples

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

No Windows, use `C:\path\to\fresh-web\launcher\fresh-web.cmd`. As configurações são passadas com `-e`, por exemplo `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`.

### Outros clientes MCP

Qualquer cliente capaz de iniciar um servidor stdio funciona. Configuração genérica:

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

Verifique se tudo está funcionando (os backends de busca são obtidos por scraping e podem quebrar):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `web_search` | Pesquisa na web em tempo real (`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). Os resultados trazem datas ISO quando conhecidas. |
| `web_read` | Busca uma URL e devolve Markdown limpo de HTML, RSS/Atom, JSON, texto simples ou PDFs simples, com datas de publicação/modificação. Páginas longas são paginadas com `start`. |
| `web_research` | Uma única chamada: pesquisa, lê as principais fontes em paralelo e devolve os trechos **literais** mais relevantes com citações `[n]` e datas. Fontes fora do assunto são ignoradas e substituídas pelo próximo resultado. Sem resumo por IA: quem escreve a resposta é o Claude. |
| `web_verify` | Verifica uma única afirmação factual: pesquisa fontes a favor e contra, lê-as e devolve trechos com data. |
| `package_intel` | Verifica as dependências de um projeto (lockfiles de Python, npm, Rust, Go): vulnerabilidades conhecidas do OSV.dev com links datados para os avisos, versão mais recente, sinalizações deprecated / yanked. Envia apenas nomes e versões de pacotes. Veja [README.md](docs/guide.md#dependency-check) (em inglês). |

A linha de comando oferece os mesmos `search`, `read`, `research`, além de `doctor`, `clear-cache` e `--version`.

## Segurança: conteúdo não confiável

Tudo o que uma página web ou um mecanismo de busca controla (texto, título, autor, nome do site, destino de redirecionamento, títulos de resultados) é tratado como não confiável:

- é envolvido em envelopes `<untrusted-web-content>`;
- caracteres invisíveis são removidos e as URLs são exibidas com codificação percentual;
- linhas que parecem injeção de prompt são sinalizadas;
- endereços de rede privada são bloqueados, o `robots.txt` é respeitado (RFC 9309) e cada requisição tem um prazo máximo rígido.

## Configuração

Tudo é opcional e lido de variáveis de ambiente. Números fora do intervalo são ajustados ao intervalo indicado.

| Variável | Padrão | Significado |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | Prazo máximo por requisição (2-120 s, incluindo redirecionamentos). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | Máximo do corpo da resposta lido (e descompactado) por requisição. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | Redirecionamentos seguidos (0-20); cada salto é revalidado. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | Permite endereços localhost / privados / link-local. Desativado por padrão. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` ou `ignore`: respeitar o `robots.txt` ao ler páginas. |
| `FRESH_WEB_RENDER` | `auto` | `auto`: páginas cujo conteúdo só aparece com JavaScript (cascas de app vazias) são renderizadas pelo Chrome/Edge local em modo headless; todo o tráfego dele passa pelo filtro de endereços. `off` desativa. Caminho do navegador: `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | Ativa o cache em disco. |
| `FRESH_WEB_CACHE_DIR` | diretório de cache do usuário | Caminho do cache. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | Tamanho máximo do cache (1-100000; entradas antigas são removidas). |
| `FRESH_WEB_READ_TTL` | `3600` | Por quantos segundos uma página lida vem do cache (0-2592000; 0 desativa). |
| `FRESH_WEB_SEARCH_TTL` | `900` | Por quantos segundos os resultados de busca ficam em cache (0-604800; com `freshness=day` o limite é 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | Intervalo mínimo entre inícios de requisição ao mesmo host (0-30 s). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | User-Agent enviado nas requisições. |
| `FRESH_WEB_REGION` | `auto` (não definido) | Região de busca e `Accept-Language` (por exemplo `de-DE`). Não definido ou `auto`: cada busca usa a região do idioma da consulta quando ele é claro, senão `en-US`; um valor definido vale para todas as consultas. |
| `FRESH_WEB_WIKI_LANG` | parte do idioma da região | Edição da Wikipédia (por exemplo `de`). |
| `FRESH_WEB_BACKENDS` | vazio (todos) | Lista de backends permitidos, separados por vírgula. |
| `FRESH_WEB_DISABLE_BACKENDS` | vazio | Lista de backends bloqueados (por exemplo `google-news`). |
| `BRAVE_API_KEY` | vazio | Adiciona o Brave Search como backend extra. |
| `TAVILY_API_KEY` | vazio | Adiciona o Tavily como backend extra. |
| `FRESH_WEB_SEARXNG_URL` (ou `SEARXNG_URL`) | vazio | Adiciona sua instância do SearXNG (pode estar em endereço privado). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | Sinaliza linhas com aparência de instrução na saída. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Nível de log do Python; os logs vão para o stderr. |

## Privacidade

O fresh-web não tem telemetria nem contas. Ele só faz requisições em decorrência das suas chamadas de ferramenta: o texto da consulta é enviado aos mecanismos de busca, e, ao ler, são requisitadas as próprias páginas e o `/robots.txt` de cada origem. O cache local pode ser apagado com `python -m fresh_web clear-cache`.

---

Documentação completa: [README.md](README.md) (em inglês).
