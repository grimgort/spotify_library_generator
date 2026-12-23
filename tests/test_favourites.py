import pytest
from spotipy.exceptions import SpotifyException

from playlists import cli, library
from playlists.publish import Publisher
from playlists.spotify import QuotaReached

MIN = 60_000


def run(spotify, store, *options):
    args = cli.build_parser().parse_args(["favoris", "--client-id", "x", *options])
    cli.run_favourites(args, spotify, store, Publisher(spotify, store, args.public, args.simulation))


def test_every_track_of_every_followed_artist(server, spotify, store):
    # Plus de 50 artistes, 10 albums et 100 titres : toutes les paginations servent.
    server.followed = {f"a{n}": f"Artiste {n}" for n in range(55)}
    for n in range(55):
        server.add_album(f"a{n}", "Un", [("Seul", 3 * MIN)])
    for n in range(25):
        server.add_album("a0", f"Disque {n}", [(f"Titre {n}-{i}", 3 * MIN) for i in range(60)])
    run(spotify, store)
    (playlist,) = server.playlists.values()
    expected = {t["id"] for album in server.tracks.values() for t in album}
    assert len(expected) == 55 + 25 * 60
    assert len(playlist["ids"]) == len(expected)
    assert set(playlist["ids"]) == expected
    assert playlist["public"] is False


def test_second_run_reads_and_writes_nothing_new(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [("X", 3 * MIN)])
    run(spotify, store)
    server.calls.clear()
    run(spotify, store)
    assert server.calls == [
        ("GET", "me/following"), ("GET", "me/tracks"), ("GET", "me/playlists")
    ]


def test_new_album_updates_the_same_playlist(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [("X", 3 * MIN)])
    run(spotify, store)
    server.add_album("a", "Deux", [("Y", 3 * MIN)])
    server.calls.clear()
    run(spotify, store, "--fraicheur", "0")
    assert len(server.playlists) == 1
    assert len(server.playlists["pl0"]["ids"]) == 2
    assert ("GET", "albums/alb0/tracks") not in server.calls


def test_deleted_playlist_is_recreated(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [("X", 3 * MIN)])
    run(spotify, store)
    del server.playlists["pl0"]
    server.playlists["perso"] = {"name": "Mes artistes, volume 1", "ids": ["z"]}
    run(spotify, store)
    assert server.playlists["perso"]["ids"] == ["z"]
    assert len(server.playlists) == 2


def test_volumes_and_unused_volume_is_emptied(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [(f"T{n}", 3 * MIN) for n in range(25)])
    run(spotify, store, "--taille", "10")
    assert [len(p["ids"]) for p in server.playlists.values()] == [10, 10, 5]
    run(spotify, store, "--taille", "20")
    assert [len(p["ids"]) for p in server.playlists.values()] == [20, 5, 0]


def test_one_playlist_per_artist(server, spotify, store):
    server.followed = {"a": "A", "b": "B"}
    server.add_album("a", "Un", [("X", 3 * MIN)])
    server.add_album("b", "Un", [("Y", 3 * MIN)])
    run(spotify, store, "--par-artiste")
    assert {p["name"] for p in server.playlists.values()} == {"Tout A", "Tout B"}


def test_simulation_writes_nothing(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [("X", 3 * MIN)])
    run(spotify, store, "--simulation")
    assert server.playlists == {}
    assert {method for method, _ in server.calls} == {"GET"}


def test_duplicates(server, spotify, store):
    server.followed = {"a": "A"}
    original = server.add_album("a", "Un", [("Été", 200_000), ("Intro", 60_000)], date="1990")
    server.add_album("a", "Un (2011)", [("Ete - 2011 Remaster", 201_000)], date="2011")
    live = server.add_album("a", "Live", [("Été - Live", 200_000), ("Intro", 90_000)], date="1995")
    server.add_album("a", "Été", [("Été", 200_000)], kind="single", date="1989")
    run(spotify, store)
    assert set(server.playlists["pl0"]["ids"]) == {
        f"{original}t0", f"{original}t1", f"{live}t0", f"{live}t1"
    }


def test_tracks_by_other_artists_are_left_out(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Mix", [("X", 3 * MIN)], credits=["autre"])
    run(spotify, store)
    assert server.playlists == {}


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Song - Remastered 2009", "song"),
        ("Song (2009 Remaster)", "song"),
        ("Song - 2015 Remastered Version", "song"),
        ("Song - Mono", "song"),
        ("Stereo", "stereo"),
        ("Song (Remix)", "song remix"),
        ("Песня", "песня"),
        ("???", "???"),
    ],
)
def test_normalise(title, expected):
    assert library.normalise(title) == expected


def test_liked_artists_need_enough_likes(server, spotify):
    def like(artist):
        return {"id": "t", "artists": [{"id": artist, "name": artist}]}

    server.liked = [like("a")] * 3 + [like("b")] * 2
    assert library.favourite_artists(spotify, ["likes"], 3) == {"a": "a"}


def test_short_pause_then_retry(server, spotify, pauses):
    server.followed = {"a": "A"}
    server.failures = [(429, {"error": {}}, {"Retry-After": "7"})]
    assert spotify.followed_artists() == {"a": "A"}
    assert pauses == [8]


@pytest.mark.parametrize(
    "error, headers",
    [({"reason": "QUOTA_EXCEEDED"}, {}), ({}, {"Retry-After": "80000"})],
)
def test_quota_stops_without_waiting(server, spotify, pauses, error, headers):
    server.failures = [(429, {"error": error}, headers)]
    with pytest.raises(QuotaReached):
        spotify.followed_artists()
    assert pauses == []


def test_resumes_after_quota(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [("X", 3 * MIN)])
    server.add_album("a", "Deux", [("Y", 3 * MIN)])
    real = spotify.album_tracks

    def limited(album_id):
        if album_id == "alb1":
            raise QuotaReached(80000)
        return real(album_id)

    spotify.album_tracks = limited
    with pytest.raises(QuotaReached):
        run(spotify, store)
    assert server.playlists == {}
    spotify.album_tracks = real
    server.calls.clear()
    run(spotify, store)
    assert ("GET", "albums/alb0/tracks") not in server.calls
    assert len(server.playlists["pl0"]["ids"]) == 2


def test_interrupted_write_is_redone(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [(f"T{n}", 3 * MIN) for n in range(150)])
    fill = spotify.fill_playlist

    def cut(playlist_id, ids):
        fill(playlist_id, ids[:100])
        raise QuotaReached(80000)

    spotify.fill_playlist = cut
    with pytest.raises(QuotaReached):
        run(spotify, store)
    spotify.fill_playlist = fill
    run(spotify, store)
    assert len(server.playlists) == 1
    assert len(server.playlists["pl0"]["ids"]) == 150


def test_missing_album_is_skipped_and_retried_next_time(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [("X", 3 * MIN)])
    ok, missing = (200, {"artists": {"items": [{"id": "a", "name": "A"}]}}, {}), (404, {}, {})
    albums = (200, {"items": server.albums["a"]}, {})
    server.failures = [ok, albums, missing]
    run(spotify, store)
    assert server.playlists == {}
    run(spotify, store)
    assert len(server.playlists["pl0"]["ids"]) == 1


def test_refused_access_stops_everything(server, spotify, store):
    server.followed = {"a": "A"}
    server.failures = [(403, {"error": {"message": "Premium required"}}, {})]
    with pytest.raises(SpotifyException):
        run(spotify, store)


def liked(track_id, name, ms, *artists):
    return {"id": track_id, "name": name, "duration_ms": ms,
            "artists": [{"id": a, "name": a} for a in artists]}


def test_liked_tracks_are_added_once(server, spotify, store):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [("X", 200_000)])
    server.add_album("a", "Duo", [("Y", 200_000)], credits=["z", "a"])
    server.liked = [
        liked("alb0t0", "X", 200_000, "a"),  # déjà au catalogue
        liked("autre", "X - Remastered 2011", 201_000, "a"),  # réédition
        liked("alb1t0", "Y", 200_000, "z", "a"),  # duo déjà au catalogue
        liked("l1", "X", 200_000, "b"),  # même titre, autre artiste
        *(liked(f"m{n}", f"M{n}", 200_000, "c") for n in range(60)),
    ]
    run(spotify, store)
    ids = server.playlists["pl0"]["ids"]
    assert len(ids) == 63
    assert set(ids) == {"alb0t0", "alb1t0", "l1", *(f"m{n}" for n in range(60))}


def test_liked_tracks_without_followed_artists(server, spotify, store):
    server.liked = [liked("l1", "X", 200_000, "b")]
    run(spotify, store)
    assert server.playlists["pl0"]["ids"] == ["l1"]


@pytest.mark.parametrize("option", ["--sans-likes", "--par-artiste"])
def test_liked_tracks_left_out(server, spotify, store, option):
    server.followed = {"a": "A"}
    server.add_album("a", "Un", [("X", 200_000)])
    server.liked = [liked("l1", "X", 200_000, "b")]
    run(spotify, store, option)
    assert server.playlists["pl0"]["ids"] == ["alb0t0"]
