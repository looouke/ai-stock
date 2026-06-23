from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote_plus

from app.models.schemas import SearchLink, SearchLinksResponse


@dataclass(frozen=True)
class SearchEngine:
    engine_id: str
    engine_name: str
    region: str
    url_template: str


class OpenClawSearchService:
    """Local adapter for the OpenClaw multi-search-engine skill.

    The skill generates deterministic search URLs and does not fetch SERP
    content. We use it as an auditable search-entry source alongside APIs
    such as Tavily and Baidu AI Search.
    """

    def __init__(self) -> None:
        self.engines = {
            "baidu": SearchEngine("baidu", "Baidu", "cn", "https://www.baidu.com/s?wd={query}"),
            "sogou": SearchEngine("sogou", "Sogou", "cn", "https://www.sogou.com/web?query={query}"),
            "360": SearchEngine("360", "360 Search", "cn", "https://www.so.com/s?q={query}"),
            "wechat": SearchEngine("wechat", "WeChat Search", "cn", "https://weixin.sogou.com/weixin?type=2&query={query}"),
            "toutiao": SearchEngine("toutiao", "Toutiao", "cn", "https://so.toutiao.com/search?keyword={query}"),
            "jisilu": SearchEngine("jisilu", "Jisilu", "cn", "https://www.jisilu.cn/explore/?keyword={query}"),
            "bing-cn": SearchEngine("bing-cn", "Bing CN", "cn", "https://cn.bing.com/search?q={query}&ensearch=0"),
            "bing-int": SearchEngine("bing-int", "Bing INT", "global", "https://cn.bing.com/search?q={query}&ensearch=1"),
            "google": SearchEngine("google", "Google", "global", "https://www.google.com/search?q={query}"),
            "duckduckgo": SearchEngine("duckduckgo", "DuckDuckGo", "global", "https://duckduckgo.com/html/?q={query}"),
            "brave": SearchEngine("brave", "Brave Search", "global", "https://search.brave.com/search?q={query}"),
            "wolframalpha": SearchEngine("wolframalpha", "WolframAlpha", "global", "https://www.wolframalpha.com/input?i={query}"),
        }
        self.aliases = {
            "bd": "baidu",
            "sg": "sogou",
            "so": "360",
            "wx": "wechat",
            "weixin": "wechat",
            "tt": "toutiao",
            "jsl": "jisilu",
            "bing": "bing-int",
            "bingcn": "bing-cn",
            "g": "google",
            "ddg": "duckduckgo",
            "br": "brave",
            "wa": "wolframalpha",
            "wolf": "wolframalpha",
        }

    def build_links(
        self,
        query: str,
        engines: str = "baidu,sogou,toutiao,wechat,bing-cn",
        site: str | None = None,
        exact: str | None = None,
        filetype: str | None = None,
    ) -> SearchLinksResponse:
        composed_query = self._compose_query(query, site=site, exact=exact, filetype=filetype)
        selected = self._normalize_engines(engines)
        encoded_query = quote_plus(composed_query)
        links = [
            SearchLink(
                engine_id=engine.engine_id,
                engine_name=engine.engine_name,
                region=engine.region,
                query=composed_query,
                url=engine.url_template.replace("{query}", encoded_query),
            )
            for engine in selected
        ]
        return SearchLinksResponse(query=composed_query, count=len(links), links=links)

    def _normalize_engines(self, value: str) -> list[SearchEngine]:
        ids = [item.strip().lower() for item in value.split(",") if item.strip()]
        selected: list[SearchEngine] = []
        seen: set[str] = set()
        for engine_id in ids:
            normalized = self.aliases.get(engine_id, engine_id)
            engine = self.engines.get(normalized)
            if not engine or normalized in seen:
                continue
            selected.append(engine)
            seen.add(normalized)
        return selected or [self.engines["baidu"]]

    def _compose_query(
        self,
        query: str,
        site: str | None = None,
        exact: str | None = None,
        filetype: str | None = None,
    ) -> str:
        parts: list[str] = []
        if site:
            parts.append(f"site:{site.strip()}")
        if filetype:
            parts.append(f"filetype:{filetype.strip()}")
        if exact:
            parts.append(f'"{exact.strip()}"')
        parts.append(query.strip())
        return " ".join(part for part in parts if part).strip()
