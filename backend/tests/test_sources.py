import asyncio
from pathlib import Path
import pytest


def test_same_title_different_year_not_merged():
    from backend.app.sources import aggregate, SearchQuery, Source

    async def run():
        class Fake(Source):
            async def search(self, query):
                return [
                    {
                        "title": "Same (2000)",
                        "size": 10,
                        "source_id": self.id,
                        "reference": "one",
                    },
                    {
                        "title": "Same (2020)",
                        "size": 10,
                        "source_id": self.id,
                        "reference": "two",
                    },
                ]

        return await aggregate(SearchQuery("Same"), [Fake("a", {})])

    assert len(asyncio.run(run())["items"]) == 2


def test_xml_source_redacts_credentials_and_rejects_doctype():
    from backend.app.sources import parse_torznab

    result = parse_torznab(
        b'<rss><channel><item><title>Test</title><guid>x</guid><enclosure url="https://private/?apikey=secret" length="100" type="application/x-bittorrent"/></item></channel></rss>',
        "one",
    )
    assert "secret" not in str(
        [{k: v for k, v in r.items() if k != "_download_url"} for r in result]
    )
    assert result[0]["size"] == 100
    with pytest.raises(ValueError):
        parse_torznab(b"<!DOCTYPE x><rss/>", "one")


def test_local_source_cannot_follow_symlink_outside_root(tmp_path):
    from backend.app.sources import LocalSource, SearchQuery

    root = tmp_path / "library"
    root.mkdir()
    (root / "inside.mp4").write_bytes(b"video")
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"secret")
    (root / "escape.mp4").symlink_to(outside)
    items = asyncio.run(
        LocalSource("local", {"root": str(root)}).search(SearchQuery(""))
    )
    assert len(items) == 1 and items[0]["title"] == "inside"


def test_partial_failure_preserves_healthy_source_and_size_filter():
    from backend.app.sources import Source, SearchQuery, aggregate

    class Good(Source):
        async def search(self, q):
            return [
                {"title": "One", "size": 20, "source_id": self.id, "reference": "x"}
            ]

    class Bad(Source):
        async def search(self, q):
            raise TimeoutError("http://secret@private")

    result = asyncio.run(
        aggregate(SearchQuery("One", min_size=10), [Good("good", {}), Bad("bad", {})])
    )
    assert (
        len(result["items"]) == 1 and result["partial"] and "secret" not in str(result)
    )


def test_aggregated_pagination_never_repeats_first_page():
    from backend.app.sources import aggregate, SearchQuery, Source

    class Fake(Source):
        async def search(self, q):
            return [
                {"title": x, "source_id": self.id, "reference": x, "size": 1}
                for x in ("one", "two")
            ]

    result = asyncio.run(
        aggregate(SearchQuery("", page=2, page_size=1), [Fake("one", {})])
    )
    assert [x["title"] for x in result["items"]] == ["two"]
    assert result["next_cursor"] is None


def test_replaced_download_location_has_new_opaque_candidate_identity():
    from backend.app.sources import aggregate, SearchQuery, Source

    class Changing(Source):
        async def search(self, q):
            return [
                {
                    "title": "release",
                    "source_id": self.id,
                    "reference": "same-guid",
                    "size": 10,
                    "_download_url": self.config["download"],
                }
            ]

    first = asyncio.run(
        aggregate(
            SearchQuery("release"),
            [Changing("source", {"download": "https://source.test/old"})],
        )
    )
    second = asyncio.run(
        aggregate(
            SearchQuery("release"),
            [Changing("source", {"download": "https://source.test/new"})],
        )
    )
    assert first["items"][0]["candidate_id"] != second["items"][0]["candidate_id"]
    assert "https://" not in str(first)


def test_date_sort_normalizes_rss_rfc822_timestamps():
    from backend.app.sources import aggregate, SearchQuery, Source

    class Dates(Source):
        async def search(self, q):
            return [
                {
                    "title": title,
                    "source_id": self.id,
                    "reference": title,
                    "published_at": date,
                }
                for title, date in [
                    ("old", "Wed, 01 Jan 2020 00:00:00 GMT"),
                    ("new", "Tue, 01 Dec 2026 00:00:00 GMT"),
                ]
            ]

    result = asyncio.run(aggregate(SearchQuery("", sort="date"), [Dates("dates", {})]))
    assert [x["title"] for x in result["items"]] == ["new", "old"]


def test_cross_source_dedup_uses_proven_torrent_identity_and_preserves_attribution():
    from backend.app.sources import aggregate, SearchQuery, Source

    class Magnet(Source):
        async def search(self, q):
            return [
                {
                    "title": "same bytes",
                    "source_id": self.id,
                    "reference": "guid-" + self.id,
                    "protocol": "torrent",
                    "_download_url": "magnet:?xt=urn:btih:" + ("a" * 40),
                }
            ]

    result = asyncio.run(
        aggregate(SearchQuery("same"), [Magnet("one", {}), Magnet("two", {})])
    )
    assert len(result["items"]) == 1 and result["items"][0]["sources"] == ["one", "two"]


def test_xml_declarations_are_rejected_in_utf16_too():
    from backend.app.sources import parse_torznab

    value = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE rss [<!ENTITY a "secret">]><rss><channel><item><title>&a;</title></item></channel></rss>'
    with pytest.raises(ValueError):
        parse_torznab(value.encode("utf-16"), "source")
