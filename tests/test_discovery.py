import random
from collections import Counter

import pytest

from playlists import cli
from playlists.discovery import belongs_to, discover
from playlists.publish import Publisher

MIN = 60_000


@pytest.fixture
def dub(server, mb_server):
    """400 artistes de dub, dont 7 sur 8 du même pays."""
    for n in range(400):
        country = "FR" if n % 8 == 0 else "US"
        mb_server.artists.append(
            {"id": f"mb{n}", "name": f"Groupe {n}", "country": country,
             "tags": [{"name": "dub", "count": 2}]}
        )
        mb_server.links[f"mb{n}"] = f"sp{n}"
        server.add_album(f"sp{n}", "Disque", [("Intro", 5_000), ("A", 3 * MIN), ("B", 4 * MIN)])


def artist_of(server, track_id):
    return next(
        t["artists"][0]["id"] for album in server.tracks.values() for t in album
        if t["id"] == track_id
    )


def test_varied_and_unknown_artists(dub, server, spotify, musicbrainz, store):
    known = {f"sp{n}" for n in range(0, 400, 2)}
    picks = discover(spotify, musicbrainz, store, "dub", 20, known, random.Random(1))
    artists = {p.artist_id for p in picks}
    assert len(picks) == len(artists) == 20
    assert not artists & known
    assert all(artist_of(server, p.track_id) == p.artist_id for p in picks)
    assert "Intro" not in {p.title for p in picks}


def test_countries_are_balanced_when_possible(dub, spotify, musicbrainz, store):
    picks = discover(spotify, musicbrainz, store, "dub", 10, set(), random.Random(1))
    assert Counter(p.country for p in picks)["FR"] == 3  # contre 1 sur 8 au hasard


def test_artists_without_exact_link_are_skipped(dub, mb_server, spotify, musicbrainz, store):
    mb_server.links = {"mb1": "sp1", "mb2": "sp2"}
    picks = discover(spotify, musicbrainz, store, "dub", 10, set(), random.Random(1))
    assert {p.artist_id for p in picks} <= {"sp1", "sp2"}


def test_unknown_style(spotify, musicbrainz, store):
    assert discover(spotify, musicbrainz, store, "zzz", 10, set()) == []


@pytest.mark.parametrize(
    "tags, expected",
    [
        ([("dub", 3), ("reggae", 5)], True),
        ([("dub", 1), ("rock", 9)], False),
        ([("dub", 0)], False),
        ([("dub techno", 4)], False),
    ],
)
def test_belongs_to(tags, expected):
    artist = {"tags": [{"name": n, "count": c} for n, c in tags]}
    assert belongs_to("Dub", artist) is expected


def test_each_run_renews_the_same_playlist(dub, server, spotify, musicbrainz, store, monkeypatch):
    monkeypatch.setattr(cli, "MusicBrainz", lambda contact: musicbrainz)
    server.followed = {"sp0": "Groupe 0"}
    server.liked = [{"id": "x", "artists": [{"id": "sp1", "name": "Groupe 1"}]}]
    args = cli.build_parser().parse_args(
        ["decouverte", "--client-id", "x", "--styles", "dub", "--titres", "30"]
    )
    seen = []
    for _ in range(3):
        cli.run_discovery(args, spotify, store, Publisher(spotify, store))
        (playlist,) = server.playlists.values()
        assert playlist["name"] == "Découverte : dub"
        seen += [artist_of(server, t) for t in playlist["ids"]]
    assert len(seen) == len(set(seen)) == 90
    assert not {"sp0", "sp1"} & set(seen)
