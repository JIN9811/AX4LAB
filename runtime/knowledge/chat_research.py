"""Public text research for Chat. No model-chosen hosts, redirects or tool dispatch."""
from __future__ import annotations

import asyncio
import html
from html.parser import HTMLParser
import ipaddress
import json
import os
import re
import time
from urllib.parse import quote, urlsplit
import xml.etree.ElementTree as ET

import httpx

from knowledge.credential_guard import admit_credential_free_text

PUBLIC = ("web", "papers", "doi", "read_paper")
DOI = re.compile(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", re.I)
ARXIV = re.compile(r"\d{4}\.\d{4,5}(?:v\d+)?")
PRIVATE = re.compile(
    r"시료|측정|결과|연구실|사번|전화|이메일|고객|실측|기밀|개인|실험\s*(?:값|데이터)|"
    r"\b(sample|specimen|run|result|cycle|measurement|dataset|customer|project|employee|patient|"
    r"email|phone|address|confidential|measured|tested|proprietary|prototype)s?\b|"
    r"\d\s*(?:gpa|mpa|kpa|pa|mm|cm|kg|kn|hz|°|%)|\b\w*\d+\.\d+|"
    r"우리|내가|내\s|저희|내부|미공개|비공개|장비|로그|기록|세션|시편|사내|파일|암호|비번|"
    r"\b(our|my|we|me|I|local|internal|confidential|unpublished|private|lab|operator|session|"
    r"printer|device|artifacts?|memory|logs?|file|ax4lab|endpoint|credential|password|token|secret)\b|"
    r"run[_# -]?\d|런|사이클|프로젝트|실험값|실험결과|비교해|_|\d{6,}|[a-f0-9]{12,}", re.I)
SENSITIVE = re.compile(
    r"[@\\:=?#%]|(?:\d{1,3}\.){3}\d{1,3}|(?:\+?\d[- .]?){9,}|"
    r"(?:sk-|ghp_|bearer |api[ _-]?key|password|secret|비밀번호)|\b[\w-]+\.(?!\d)\w{2,}\b", re.I)
EXTERNAL = re.compile(
    r"논문|문헌|웹|인터넷|온라인|최신|동향|출처|레퍼런스|학술|검색|조사|찾아|최근|"
    r"\b(papers?|literature|publications?|studies|sources?|references?|citations?|search|"
    r"latest|recent|web|online|internet|doi|arxiv|look up)\b", re.I)
NO_SEARCH = re.compile(r"(검색|찾지|웹|인터넷|search|browse|web).{0,6}(말|마|없이|금지)|"
                       r"\b(don['’]?t|do not|no|without|never)\b.{0,18}(search|browse|web|internet|external|look up|find)", re.I)
THANKS = re.compile(r"감사|고마|고맙|ㄳ|\b(thank|thanks|thx|cheers|great|got it)\b", re.I)


def valid_query(kind, query):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 180 or not query.isprintable():
        return False
    try:
        admit_credential_free_text(query)
    except ValueError:
        return False
    if kind == "doi":
        return bool(DOI.fullmatch(query)) and ".." not in query
    if kind == "read_paper":
        return bool(ARXIV.fullmatch(query))
    return (kind in ("web", "papers") and not SENSITIVE.search(query) and "/" not in query
            and bool(re.fullmatch(r"[\w +.,()'’\-]+", query)))


TRANSLATIONS = {"자이로이드":"gyroid", "격자":"lattice", "폴리머":"polymer", "허니콤":"honeycomb",
                "압축":"compression", "전단":"shear", "스피노도이드":"spinodoid", "에어리스 타이어":"airless tire"}
PAPERS = re.compile(r"논문|학술|문헌|\b(papers?|studies|literature|publications?)\b", re.I)


def compare_run(message):
    return (re.search(r"우리|현재\s*런|\b(our|current|my)\b", message, re.I)
            and re.search(r"런|실험|측정|\b(runs?|measurements?|results?|experiments?)\b", message, re.I)
            and re.search(r"비교|대조|\b(compare|against|versus|vs)\b", message, re.I)
            and not NO_SEARCH.search(message))


def public_terms(message, kind, query):
    if kind != "papers":
        return query
    # Prefer an explicit subject over a model's guess at an acronym expansion.
    match = re.search(r"\b(?:papers?|literature|studies|publications?) (?:on|about|for) ([^.,?!;\n]+)", message, re.I)
    if not match:
        subject = re.split(r"(?:이랑|과|와|랑)\s+", message)[-1] if compare_run(message) else message
        match = re.search(r"(?:^|[.?!]\s*)([\w+ -]{1,80}?)\s*(?:최신\s*)?논문", subject)
    if match:
        topic = match[1].strip(" .")
        if topic and not re.search(r"고마|감사|\b(and|with|against)\b", topic, re.I) and not PRIVATE.search(topic) and valid_query(kind, topic):
            return TRANSLATIONS.get(topic, topic)
    return query


def search_policy(message, kind, query):
    """The model may suggest terms. It cannot authorize disclosure of context."""
    if NO_SEARCH.search(message) or THANKS.search(message):
        return "deny"
    explicit = EXTERNAL.search(message)
    identifier = kind in ("doi", "read_paper") and valid_query(kind, query) and query in message
    if not explicit and not identifier:
        if PRIVATE.search(message) or not re.search(r"[?？]|알려|뭐야|무엇|어떻|얼마", message):
            return "deny"
    stripped = message.replace(query, "") if identifier else message
    if (PRIVATE.search(stripped) or SENSITIVE.search(stripped.rstrip("?"))
            or re.search(r"[/;\n]|[.?!,]\s*\S", stripped) or compare_run(message) or len(message) > 180):
        return "review" if explicit or identifier else "deny"
    if not valid_query(kind, query):
        return "review"
    # Disallow even a plausible expansion from the conversation, Wiki or memory.
    words = re.findall(r"[\w]+", message.casefold())
    for source, translation in TRANSLATIONS.items():
        if source in message:
            words.extend(translation.split())
    terms = re.findall(r"[\w]+", query.casefold())
    if not identifier and (not terms or any(t not in words for t in terms) or PRIVATE.search(query)):
        return "review"
    return "auto"


def client():
    return httpx.AsyncClient(timeout=4, trust_env=False, follow_redirects=False)


async def _fetch(url, *, params=None, body=None, headers=None, raw=False):
    async with client() as http:
        async with http.stream("POST" if body else "GET", url, params=params, json=body,
                               headers=headers, follow_redirects=False) as response:
            response.raise_for_status()
            data = bytearray()
            async for part in response.aiter_bytes(chunk_size=32768):
                data.extend(part)
                if len(data) > 2_000_000:
                    raise ValueError("Source exceeds reading limit")
    return data.decode("utf-8") if raw else json.loads(data)


def clean(text, count=650):
    if not isinstance(text, str):
        return ""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", text[:8000])).split())[:count]


def _link(url):
    if not isinstance(url, str) or len(url) > 1250 or "\\" in url:
        return ""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not host or parts.username or "." not in host or host.endswith(".local"):
        return ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return url
    return ""


def _source(provider, title, url, snippet="", year="", doi="", **extra):
    return {"provider": provider, "title": clean(title, 220), "url": _link(url),
            "snippet": clean(snippet), "year": str(year or "")[:4], "doi": doi,
            "level": "abstract" if snippet else "metadata", **extra}


async def _web(query):
    tavily, serper = os.getenv("TAVILY_API_KEY"), os.getenv("SERPER_API_KEY")
    if tavily:
        data = await _fetch("https://api.tavily.com/search", headers={"Authorization":"Bearer " + tavily},
                            body={"query": query, "max_results": 5, "search_depth":"basic"})
        return [_source("Tavily", it.get("title"), it.get("url"), it.get("content"), level="snippet")
                for it in data["results"][:5]]
    if serper:
        data = await _fetch("https://google.serper.dev/search", headers={"X-API-KEY":serper},
                            body={"q": query, "num": 5})
        return [_source("Serper", it.get("title"), it.get("link"), it.get("snippet"), level="snippet")
                for it in data["organic"][:5]]
    raise ValueError("Web provider not configured")


async def _crossref(query, exact=False):
    base = "https://api.crossref.org/works"
    if exact:
        data = await _fetch(base + "/" + quote(query, safe="/"))
        records = [data["message"]]
    else:
        data = await _fetch(base, params={"query.bibliographic": query, "rows": 5})
        records = data["message"]["items"]
    result = []
    for row in records[:5]:
        doi = row.get("DOI", "").lower()
        if not DOI.fullmatch(doi) or (exact and doi != query.lower()):
            continue
        year = row.get("issued", {}).get("date-parts", [[""]])[0][0]
        result.append(_source("Crossref", (row.get("title") or [""])[0], "https://doi.org/" + doi,
                              row.get("abstract"), year, doi))
    return result


async def _openalex(query):
    params = {"search":query, "per_page":5}
    if key := os.getenv("OPENALEX_API_KEY"):
        params["api_key"] = key
    data = await _fetch("https://api.openalex.org/works", params=params)
    results = []
    for row in data["results"][:5]:
        doi = (row.get("doi") or "").lower().removeprefix("https://doi.org/")
        doi = doi if DOI.fullmatch(doi) else ""
        url = "https://doi.org/" + doi if doi else row.get("id")
        results.append(_source("OpenAlex", row.get("display_name"), url, year=row.get("publication_year"), doi=doi))
    return results


_next_arxiv = 0.0


async def _arxiv(query):
    global _next_arxiv
    if time.monotonic() < _next_arxiv:
        raise ValueError("arXiv request interval")
    _next_arxiv = time.monotonic() + 3.1
    data = await _fetch("https://export.arxiv.org/api/query",
                        params={"search_query":"all:" + query, "max_results":5}, raw=True)
    if "<!" in data.upper():
        raise ValueError("Unsupported feed")
    rows = []
    for entry in ET.fromstring(data).findall("{*}entry")[:5]:
        ref = entry.findtext("{*}id", "").split("/")[-1]
        if ARXIV.fullmatch(ref):
            rows.append(_source("arXiv", entry.findtext("{*}title"), "https://arxiv.org/abs/" + ref,
                                entry.findtext("{*}summary"), entry.findtext("{*}published"), arxiv=ref))
    return rows


class _Paper(HTMLParser):
    def __init__(self):
        super().__init__()
        self.field = ""
        self.parts = {"title": [], "p": []}
        self.hidden = 0
        self.article = False
        self.identifiers = set()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "article":
            self.article = "ltx_document" in (attributes.get("class") or "").split()
        if not self.article and tag in ("a", "link"):
            href = attributes.get("href") or ""
            path = href.removeprefix("https://arxiv.org")
            if path.startswith(("/abs/", "/html/")) and ARXIV.fullmatch(path.split("/")[-1]):
                self.identifiers.add(path.split("/")[-1])
        if tag == "meta" and attributes.get("name") == "citation_arxiv_id":
            self.identifiers.add(attributes.get("content") or "")
        if tag in ("script", "style", "nav"):
            self.hidden += 1
        if tag in self.parts:
            self.field = tag

    def handle_endtag(self, tag):
        if tag == "article":
            self.article = False
        if tag in ("script", "style", "nav"):
            self.hidden = max(0, self.hidden - 1)
        if tag == self.field:
            self.field = ""

    def handle_data(self, data):
        if self.field and not self.hidden and (self.article or self.field == "title"):
            self.parts[self.field].append(data.strip())


async def _paper(ref):
    url = "https://arxiv.org/html/" + ref
    parser = _Paper()
    parser.feed(await _fetch(url, raw=True))
    excerpt = " ".join(parser.parts["p"]).strip()
    if not excerpt or not parser.parts["title"] or not parser.identifiers:
        return []
    if any(ref != found and ("v" in ref or found.split("v")[0] != ref) for found in parser.identifiers):
        return []
    row = _source("arXiv", " ".join(parser.parts["title"]) or ref, url, level="excerpt")
    row["snippet"] = clean(excerpt, 3600)
    return [row]


async def search_public(kind: str, query: str) -> dict:
    result = {"status":"unavailable", "kind":kind, "query":query, "items":[]}
    if not valid_query(kind, query):
        return {**result, "status":"blocked", "query":""}
    if kind == "papers":
        sources = [_crossref(query), _openalex(query)]
        if "arxiv" in query.lower():
            sources.append(_arxiv(query))
    elif kind == "doi":
        sources = [_crossref(query, exact=True)]
    else:
        sources = [_paper(query) if kind == "read_paper" else _web(query)]

    async def read(source):
        try:
            return await asyncio.wait_for(source, timeout=5)
        except (httpx.HTTPError, ValueError, IndexError, TypeError, KeyError, AttributeError,
                TimeoutError, ET.ParseError, RecursionError):
            return None

    groups = await asyncio.gather(*(read(src) for src in sources))
    if kind == "papers" and not any(groups) and "arxiv" not in query.lower():
        groups.append(await read(_arxiv(query)))
    seen = set()
    for group in groups:
        if group is None:
            continue
        for row in group:
            key = row["doi"] or row["url"]
            if row["title"] and row["url"] and key not in seen:
                seen.add(key)
                result["items"].append(row)
    if result["items"]:
        result["status"] = "ok"
        result["items"] = result["items"][:6]
    elif any(g is not None for g in groups):
        result["status"] = "empty"
    return result
