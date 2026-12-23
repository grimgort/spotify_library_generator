"""Découverte par style, sans l'algorithme de Spotify.

Pour chaque style on tire au sort des artistes dans MusicBrainz, puis un
album au hasard, puis un titre au hasard. Ni la popularité ni les écoutes
passées n'orientent le choix ; elles servent seulement à écarter ce qui est
déjà connu.
"""

import logging
import random
from collections import Counter
from dataclasses import dataclass

from .musicbrainz import PAGE
from .spotify import Unavailable

log = logging.getLogger(__name__)

DEFAULT_STYLES = [
    "jazz", "soul", "funk", "hip hop", "electronic", "ambient",
    "rock", "metal", "folk", "reggae", "afrobeat", "classical",
]
PAGES_PER_STYLE = 3
MAX_COUNTRY_SHARE = 0.3
MIN_MS, MAX_MS = 60_000, 15 * 60_000  # ni interludes ni albums en une piste
NOT_A_PERSON = {"Various Artists", "[unknown]", "[no artist]", "[traditional]"}


@dataclass(frozen=True)
class Pick:
    artist_id: str
    track_id: str
    artist: str
    title: str
    country: str


def belongs_to(style, artist):
    """Vrai si le style est une étiquette principale, pas un vote isolé."""
    votes = {t["name"].casefold(): t.get("count", 0) for t in artist.get("tags", [])}
    mine = votes.get(style.casefold(), 0)
    return mine > 0 and mine * 2 >= max(votes.values())


def draw_candidates(musicbrainz, style, rng):
    """Artistes pris sur des pages au hasard, pas seulement les plus connus."""
    total, first = musicbrainz.search_by_style(style)
    pages = range((total + PAGE - 1) // PAGE)
    artists = {}
    for page in rng.sample(pages, min(PAGES_PER_STYLE, len(pages))):
        found = first if page == 0 else musicbrainz.search_by_style(style, page * PAGE)[1]
        artists.update((a["id"], a) for a in found)
    candidates = [
        a for a in artists.values()
        if a["name"] not in NOT_A_PERSON and belongs_to(style, a)
    ]
    rng.shuffle(candidates)
    return candidates


def random_track(spotify, artist_id, rng):
    albums = spotify.artist_albums(artist_id, "album,single")
    rng.shuffle(albums)
    for album in albums[:3]:
        tracks = [
            t for t in spotify.album_tracks(album["id"])
            if t.get("is_playable") is not False
            and MIN_MS <= (t.get("duration_ms") or 0) <= MAX_MS
            and artist_id in [a["id"] for a in t["artists"]]
        ]
        if tracks:
            return rng.choice(tracks)
    return None


def discover(spotify, musicbrainz, store, style, size, known, rng=random):
    """Jusqu'à `size` titres, un par artiste, aucun artiste de `known`."""
    picks, countries, reserve = [], Counter(), []
    excluded = set(known)
    country_limit = max(1, int(size * MAX_COUNTRY_SHARE))

    def try_artist(artist):
        cached, spotify_id = store.mb_link(artist["id"])
        if not cached:
            spotify_id = musicbrainz.spotify_artist_id(artist["id"])
            store.save_mb_link(artist["id"], spotify_id)
        if not spotify_id or spotify_id in excluded:
            return
        excluded.add(spotify_id)
        try:
            track = random_track(spotify, spotify_id, rng)
        except Unavailable as error:
            log.warning("Artiste ignoré (%s) : %s", artist["name"], error)
            return
        if track:
            country = artist.get("country") or ""
            picks.append(
                Pick(spotify_id, track["id"], artist["name"], track["name"], country)
            )
            countries[country] += 1

    for artist in draw_candidates(musicbrainz, style, rng):
        if len(picks) >= size:
            break
        country = artist.get("country")
        if country and countries[country] >= country_limit:
            reserve.append(artist)
        else:
            try_artist(artist)
    # Un style très lié à un pays ne remplirait pas la playlist sans ce complément.
    for artist in reserve:
        if len(picks) >= size:
            break
        try_artist(artist)
    return picks
