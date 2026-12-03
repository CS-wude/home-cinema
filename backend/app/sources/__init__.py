"""Configured, bounded source aggregation. Public results never contain credentialed URLs."""

from ..rules import candidate_matches, policy_digest
import asyncio
import hashlib
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit, urljoin, unquote
import httpx


@dataclass(frozen=True)
class SearchQuery:
    text: str
    page: int = 1
    page_size: int = 50
    min_size: int | None = None
    max_size: int | None = None
    language: str | None = None
    resolution: str | None = None
    sort: str = "relevance"
    policy_id: str | None = None

    def __post_init__(self):
        if (
            len(self.text) > 150
            or not 1 <= self.page <= 10000
            or not 1 <= self.page_size <= 100
        ):
            raise ValueError("Search bounds invalid")
        if self.sort not in ("relevance", "size", "seeders", "date"):
            raise ValueError("Search sort invalid")
        if (self.min_size is not None and self.min_size < 0) or (
            self.max_size is not None and self.max_size < 0
        ):
            raise ValueError("Search size invalid")
        if (
            self.min_size is not None
            and self.max_size is not None
            and self.min_size > self.max_size
        ):
            raise ValueError("Size interval invalid")


class Source:
    paged = False

    def __init__(self, id, config):
        self.id, self.config = id, config

    async def search(self, query):
        raise NotImplementedError

    async def fetch(self, url, *, params=None, method="GET", headers=None):
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            raise ValueError("Configured source URL invalid")
        auth = (
            (self.config["username"], self.config.get("password", ""))
            if self.config.get("username")
            else None
        )
        async with httpx.AsyncClient(
            timeout=8, follow_redirects=False, auth=auth
        ) as client:
            async with client.stream(
                method, url, params=params, headers=headers
            ) as response:
                response.raise_for_status()
                if response.status_code in (301, 302, 303, 307, 308):
                    raise ValueError(
                        "Source redirects require administrator configuration"
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 5 * 1024 * 1024:
                        raise ValueError("Source response too large")
                return bytes(body)


def safe_xml(body):
    from xml.parsers import expat

    parser = expat.ParserCreate()
    depth = 0
    nodes = 0

    def forbidden(*args):
        raise ValueError("Unsafe XML declaration")

    def begin(*args):
        nonlocal depth, nodes
        depth += 1
        nodes += 1
        if depth > 64 or nodes > 50000:
            raise ValueError("XML complexity limit exceeded")

    def end(*args):
        nonlocal depth
        depth -= 1

    parser.StartDoctypeDeclHandler = forbidden
    parser.EntityDeclHandler = forbidden
    parser.ExternalEntityRefHandler = forbidden
    parser.StartElementHandler = begin
    parser.EndElementHandler = end
    try:
        parser.Parse(body, True)
    except expat.ExpatError as exc:
        raise ValueError("Invalid XML") from exc
    return ET.fromstring(body)


def parse_torznab(body, source_id):
    if b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        raise ValueError("Unsafe XML")
    root = safe_xml(body)
    if root.tag.split("}")[-1] == "error":
        raise ValueError("Indexer rejected query")
    items = []
    for node in root.findall(".//item"):
        attrs = {
            x.attrib.get("name"): x.attrib.get("value")
            for x in node
            if x.tag.split("}")[-1] == "attr"
        }
        language_attrs = {"language": [], "subtitles": []}
        for child in node:
            name = child.get("name")
            if (
                child.tag.split("}")[-1] == "attr"
                and name in language_attrs
                and child.get("value")
            ):
                language_attrs[name].append(child.get("value"))
        enclosure = node.find("enclosure")
        download = (
            enclosure.attrib.get("url")
            if enclosure is not None
            else node.findtext("link")
        )
        size = attrs.get("size") or (
            enclosure.attrib.get("length") if enclosure is not None else None
        )
        protocol = (
            "usenet"
            if enclosure is not None and "nzb" in enclosure.attrib.get("type", "")
            else "torrent"
        )
        items.append(
            {
                "title": node.findtext("title") or "",
                "source_id": source_id,
                "reference": node.findtext("guid") or download or "",
                "size": int(size) if size is not None else None,
                "languages": language_attrs["language"],
                "subtitle_languages": language_attrs["subtitles"],
                "resolution": attrs.get("resolution"),
                "seeders": int(attrs.get("seeders") or 0),
                "protocol": protocol,
                "published_at": node.findtext("pubDate"),
                "_download_url": download,
            }
        )
    return items


class TorznabSource(Source):
    paged = True

    async def search(self, q):
        body = await self.fetch(
            self.config["url"],
            params={
                "t": "search",
                "q": q.text,
                "offset": (q.page - 1) * q.page_size,
                "limit": q.page_size,
                **(
                    {"apikey": self.config["api_key"]}
                    if self.config.get("api_key")
                    else {}
                ),
            },
        )
        return parse_torznab(body, self.id)


class ProwlarrSource(Source):
    async def search(self, q):
        import json

        body = await self.fetch(
            self.config["url"].rstrip("/") + "/api/v1/search",
            params={"query": q.text, "type": "search"},
            headers={"X-Api-Key": self.config.get("api_key", "")},
        )
        data = json.loads(body)
        if not isinstance(data, list):
            raise ValueError("Source response invalid")
        return [
            {
                "title": x.get("title", ""),
                "source_id": self.id,
                "reference": str(
                    x.get("guid") or x.get("downloadUrl") or x.get("magnetUrl") or ""
                ),
                "size": x.get("size"),
                "languages": x.get("languages"),
                "resolution": x.get("resolution"),
                "subtitle_languages": x.get("subtitleLanguages"),
                "seeders": x.get("seeders") or 0,
                "protocol": (
                    "usenet" if x.get("protocol") in (1, "usenet") else "torrent"
                ),
                "_download_url": x.get("downloadUrl") or x.get("magnetUrl"),
                "published_at": x.get("publishDate"),
            }
            for x in data[:1000]
        ]


class LocalSource(Source):
    async def search(self, q):
        root = Path(self.config["root"]).resolve(strict=True)

        def scan():
            items = []
            for index, p in enumerate(root.rglob("*")):
                if index >= 10000:
                    break
                try:
                    resolved = p.resolve(strict=True)
                    if (
                        not resolved.is_relative_to(root)
                        or not resolved.is_file()
                        or resolved.suffix.lower()
                        not in (".mp4", ".mkv", ".avi", ".webm", ".m4v")
                    ):
                        continue
                    if q.text.casefold() not in p.name.casefold():
                        continue
                    items.append(
                        {
                            "title": p.stem,
                            "source_id": self.id,
                            "reference": str(p.relative_to(root)),
                            "size": resolved.stat().st_size,
                            "protocol": "local",
                            "_local_path": str(resolved),
                        }
                    )
                except OSError:
                    continue
            return items

        return await asyncio.to_thread(scan)


class WebDavSource(Source):
    async def search(self, q):
        body = await self.fetch(
            self.config["url"], method="PROPFIND", headers={"Depth": "1"}
        )
        if b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
            raise ValueError("Unsafe XML")
        root = safe_xml(body)
        items = []
        base = urlsplit(self.config["url"])
        for node in root.findall("{DAV:}response"):
            href = node.findtext("{DAV:}href")
            if not href:
                continue
            target = urljoin(self.config["url"], href)
            parsed = urlsplit(target)
            if (parsed.scheme, parsed.netloc) != (base.scheme, base.netloc):
                continue
            path = unquote(parsed.path)
            if ".." in path.split("/") or not path.startswith(
                unquote(base.path).rstrip("/") + "/"
            ):
                continue
            prop = node.find(".//{DAV:}prop")
            if prop is None or prop.find(".//{DAV:}collection") is not None:
                continue
            name = Path(path).name
            if Path(name).suffix.lower() not in (".mp4", ".mkv", ".webm", ".avi"):
                continue
            if q.text.casefold() not in name.casefold():
                continue
            items.append(
                {
                    "title": Path(name).stem,
                    "source_id": self.id,
                    "reference": parsed.path,
                    "size": (
                        int(prop.findtext("{DAV:}getcontentlength"))
                        if prop.findtext("{DAV:}getcontentlength")
                        else None
                    ),
                    "protocol": "webdav",
                    "_download_url": target,
                }
            )
        return items


def configured_url(base, url):
    if not isinstance(base, str) or not isinstance(url, str):
        raise ValueError("Invalid download location")
    a, b = urlsplit(base), urlsplit(url)
    path = unquote(b.path)
    if (
        a.scheme not in ("http", "https")
        or not a.hostname
        or (a.scheme, a.hostname, a.port) != (b.scheme, b.hostname, b.port)
        or a.username is not None
        or b.username is not None
        or b.fragment
        or "\\" in path
        or "%" in path
        or any(ord(c) < 32 for c in url + path)
        or any(part in (".", "..") for part in path.split("/"))
        or not (path == a.path or path.startswith(a.path.rstrip("/") + "/"))
    ):
        raise ValueError("Unconfigured download location")
    return url


class ManualSource(Source):
    def __init__(self, id, config):
        super().__init__(id, config)
        links = config.get("links")
        if not isinstance(links, list) or not 1 <= len(links) <= 500:
            raise ValueError("Invalid manual source links")
        for link in links:
            if not isinstance(link, dict) or set(link) != {"title", "protocol", "url"}:
                raise ValueError("Invalid manual link")
            url = link["url"]
            if (
                not isinstance(link["title"], str)
                or not link["title"].strip()
                or not isinstance(url, str)
                or link["protocol"] not in ("torrent", "http", "usenet")
            ):
                raise ValueError("Invalid manual link")
            if url.startswith("magnet:?") and link["protocol"] == "torrent":
                from ..engines.qbittorrent import QBittorrent
                from ..engines.base import UnsupportedEngineOperation

                try:
                    QBittorrent.infohash(url)
                except UnsupportedEngineOperation as exc:
                    raise ValueError("Invalid magnet") from exc
            else:
                configured_url(config.get("url"), url)

    async def search(self, query):
        return [
            {
                "source_id": self.id,
                "title": link["title"],
                "protocol": link["protocol"],
                "reference": link["url"],
                "_download_url": link["url"],
            }
            for link in self.config["links"]
            if query.text.casefold() in link["title"].casefold()
        ]


def make_source(id, config):
    cls = {
        "prowlarr": ProwlarrSource,
        "jackett": TorznabSource,
        "torznab": TorznabSource,
        "newznab": TorznabSource,
        "local": LocalSource,
        "webdav": WebDavSource,
        "manual": ManualSource,
    }.get(config.get("type"))
    if cls is None:
        raise ValueError("Unsupported source")
    return cls(id, config)


async def aggregate(query, sources, *, include_private=False, policy=None):
    semaphore = asyncio.Semaphore(4)

    async def one(source):
        async with semaphore:
            values = []
            started = asyncio.get_running_loop().time()
            pages = range(1, 11) if source.paged else range(1, 2)
            for page in pages:
                try:
                    remaining = 10 - (asyncio.get_running_loop().time() - started)
                    if remaining <= 0:
                        raise TimeoutError()
                    batch = await asyncio.wait_for(
                        source.search(replace(query, page=page, page_size=100)),
                        timeout=remaining,
                    )
                    values.extend(batch)
                    if not source.paged or len(batch) < 100:
                        return values, None
                except (
                    TimeoutError,
                    httpx.HTTPError,
                    ValueError,
                    TypeError,
                    KeyError,
                    OSError,
                    ET.ParseError,
                ):
                    return values, {
                        "source_id": source.id,
                        "code": "source_unavailable",
                        "message": "来源部分不可用或响应不兼容",
                    }
            return values, {
                "source_id": source.id,
                "code": "source_truncated",
                "message": "来源结果超过本次查询上限，请缩小关键词",
            }

    results = await asyncio.gather(*(one(s) for s in sources))
    errors = []
    items = []
    seen = set()
    torrent_candidates = {}
    for values, error in results:
        if error:
            errors.append(error)
        for value in values:
            try:
                size = int(value.get("size") or 0)
                seeders = int(value.get("seeders") or 0)
            except (ValueError, TypeError):
                continue
            value = dict(value)
            if value.get("published_at"):
                from datetime import datetime, timezone
                from email.utils import parsedate_to_datetime

                try:
                    raw = value["published_at"]
                    try:
                        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    except ValueError:
                        stamp = parsedate_to_datetime(raw)
                    value["published_at"] = (
                        stamp.astimezone(timezone.utc).isoformat()
                        if stamp.tzinfo
                        else None
                    )
                except (ValueError, TypeError, AttributeError, OverflowError):
                    value["published_at"] = None
            title = value.get("title")
            if not isinstance(title, str) or size < 0:
                continue
            if query.min_size is not None and size < query.min_size:
                continue
            if query.max_size is not None and size > query.max_size:
                continue
            if query.language and query.language.casefold() not in title.casefold():
                continue
            if query.resolution and query.resolution.casefold() not in title.casefold():
                continue
            if policy and not candidate_matches(policy, value):
                continue
            private_identity = hashlib.sha256(
                repr(
                    sorted((k, v) for k, v in value.items() if k.startswith("_"))
                ).encode()
            ).hexdigest()
            key = (
                value.get("source_id"),
                value.get("reference"),
                title,
                size,
                private_identity,
            )
            if policy:
                key += (policy_digest(policy),)
            if key in seen:
                continue
            seen.add(key)
            candidate = hashlib.sha256(repr(key).encode()).hexdigest()
            public = {
                k: v
                for k, v in value.items()
                if not k.startswith("_") and k != "reference"
            }
            public.update(candidate_id=candidate, size=size, seeders=seeders)
            if policy:
                public.update(policy_id=policy["id"], policy_digest=key[-1])
            if include_private:
                public["_private"] = {
                    k: v for k, v in value.items() if k.startswith("_")
                }
            for metadata in ("languages", "subtitle_languages"):
                if metadata in public and (
                    not isinstance(public[metadata], list)
                    or any(not isinstance(x, str) for x in public[metadata])
                ):
                    public.pop(metadata)
            if "resolution" in public and not isinstance(public["resolution"], str):
                public.pop("resolution")
            digest = None
            if value.get("protocol") == "torrent" and str(
                value.get("_download_url", "")
            ).startswith("magnet:"):
                from ..engines.qbittorrent import QBittorrent
                from ..engines.base import UnsupportedEngineOperation

                try:
                    digest = QBittorrent.infohash(value["_download_url"])
                except (ValueError, UnsupportedEngineOperation):
                    pass
            if digest:
                if digest in torrent_candidates:
                    prior = torrent_candidates[digest]
                    prior["sources"] = list(
                        dict.fromkeys(prior["sources"] + [public["source_id"]])
                    )
                    continue
                public["sources"] = [public["source_id"]]
                torrent_candidates[digest] = public
            items.append(public)
    if query.sort == "size":
        items.sort(key=lambda x: x.get("size") or 0, reverse=True)
    if query.sort == "seeders":
        items.sort(key=lambda x: x.get("seeders") or 0, reverse=True)
    if query.sort == "date":
        items.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    offset = (query.page - 1) * query.page_size
    end = offset + query.page_size
    return {
        "items": items[offset:end],
        "source_errors": errors,
        "partial": bool(errors),
        "next_cursor": str(query.page + 1) if len(items) > end else None,
    }
