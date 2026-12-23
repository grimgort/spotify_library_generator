"""Faux Spotify et faux MusicBrainz, au niveau HTTP.

Le vrai client spotipy tourne par-dessus. Le faux Spotify applique les
limites en vigueur depuis février 2026 et refuse les adresses supprimées.
"""

import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
import spotipy

sys.path.insert(0, str(Path(__file__).parent.parent))

from playlists.musicbrainz import MusicBrainz  # noqa: E402
from playlists.spotify import Spotify  # noqa: E402
from playlists.store import Store  # noqa: E402


class Adapter(requests.adapters.BaseAdapter):
    def __init__(self, handler):
        super().__init__()
        self.handler = handler

    def send(self, request, **kwargs):
        url = urlsplit(request.url)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = json.loads(request.body) if request.body else None
        status, data, headers = self.handler(request.method, url.path, query, body)
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(data).encode()
        response.headers.update(headers)
        response.url, response.request = request.url, request
        return response

    def close(self):
        pass


def session_for(handler):
    session = requests.Session()
    session.mount("https://", Adapter(handler))
    return session


class FakeSpotify:
    def __init__(self):
        self.followed = {}
        self.liked = []
        self.albums = {}  # artiste -> [album]
        self.tracks = {}  # album -> [titre]
        self.playlists = {}
        self.calls = []
        self.failures = []  # réponses à servir avant les vraies

    def add_album(self, artist, title, songs, kind="album", date="2000", credits=None):
        album_id = f"alb{len(self.tracks)}"
        self.albums.setdefault(artist, []).append(
            {"id": album_id, "name": title, "album_type": kind, "release_date": date}
        )
        self.tracks[album_id] = [
            {
                "id": f"{album_id}t{n}",
                "name": name,
                "duration_ms": ms,
                "artists": [{"id": a, "name": a} for a in (credits or [artist])],
            }
            for n, (name, ms) in enumerate(songs)
        ]
        return album_id

    def __call__(self, method, path, query, body):
        path = path.removeprefix("/v1/").rstrip("/")
        self.calls.append((method, path))
        if self.failures:
            return self.failures.pop(0)
        limit, offset = int(query.get("limit", 20)), int(query.get("offset", 0))

        def page(items, maximum):
            if limit > maximum:
                return 400, {"error": {"message": "Invalid limit"}}, {}
            more = offset + limit < len(items)
            return 200, {
                "items": items[offset : offset + limit], "next": "x" if more else None
            }, {}

        if (method, path) == ("GET", "me/following"):
            ids = list(self.followed)
            start = ids.index(query["after"]) + 1 if "after" in query else 0
            items = [{"id": i, "name": self.followed[i]} for i in ids[start : start + limit]]
            more = start + limit < len(ids)
            return 200, {"artists": {"items": items, "next": "x" if more else None}}, {}
        if (method, path) == ("GET", "me/top/artists"):
            return page([], 50)
        if (method, path) == ("GET", "me/tracks"):
            return page([{"track": t} for t in self.liked], 50)
        if (method, path) == ("GET", "me/playlists"):
            return page([{"id": i} for i in self.playlists], 50)
        if (method, path) == ("POST", "me/playlists"):
            new = f"pl{len(self.playlists)}"
            self.playlists[new] = {"name": body["name"], "public": body["public"], "ids": []}
            return 201, {"id": new}, {}
        if match := re.fullmatch(r"artists/(\w+)/albums", path):
            return page(self.albums.get(match[1], []), 10)
        if match := re.fullmatch(r"albums/(\w+)/tracks", path):
            return page(self.tracks[match[1]], 50)
        if match := re.fullmatch(r"playlists/(\w+)/items", path):
            uris = body["uris"] if method == "PUT" else body
            if len(uris) > 100:
                return 400, {"error": {"message": "Too many"}}, {}
            ids = [u.split(":")[-1] for u in uris]
            playlist = self.playlists[match[1]]
            playlist["ids"] = ids if method == "PUT" else playlist["ids"] + ids
            return 200, {"snapshot_id": "s"}, {}
        if method == "PUT" and (match := re.fullmatch(r"playlists/(\w+)", path)):
            self.playlists[match[1]]["name"] = body["name"]
            return 200, {}, {}
        return 403, {"error": {"message": f"supprimé : {method} {path}"}}, {}


class FakeMusicBrainz:
    def __init__(self):
        self.artists = []
        self.links = {}

    def __call__(self, method, path, query, body):
        if path.endswith("/artist"):
            offset, limit = int(query["offset"]), int(query["limit"])
            style = re.fullmatch(r'tag:"(.*)"', query["query"])[1]
            found = [a for a in self.artists if style in [t["name"] for t in a["tags"]]]
            return 200, {"count": len(found), "artists": found[offset : offset + limit]}, {}
        spotify_id = self.links.get(path.rsplit("/", 1)[1])
        relations = [{"type": "official homepage", "url": {"resource": "https://ex.org"}}]
        if spotify_id:
            url = f"https://open.spotify.com/artist/{spotify_id}"
            relations.append({"type": "free streaming", "ended": False, "url": {"resource": url}})
        return 200, {"relations": relations}, {}


@pytest.fixture
def server():
    return FakeSpotify()


@pytest.fixture
def pauses():
    return []


@pytest.fixture
def spotify(server, pauses):
    client = spotipy.Spotify(auth="x", requests_session=session_for(server))
    return Spotify(client, sleep=pauses.append)


@pytest.fixture
def mb_server():
    return FakeMusicBrainz()


@pytest.fixture
def musicbrainz(mb_server):
    return MusicBrainz(session=session_for(mb_server), sleep=lambda s: None)


@pytest.fixture
def store():
    store = Store(":memory:")
    yield store
    store.close()
