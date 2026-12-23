"""Tous les titres des artistes favoris."""

import hashlib
import logging
import re
import unicodedata
from collections import Counter

from .spotify import Unavailable

log = logging.getLogger(__name__)

SAME_LENGTH_MS = 4000
# Mentions qui ne changent pas l'enregistrement. « Live », « Remix », « Acoustic »…
# n'y sont pas : ce sont d'autres versions, donc d'autres titres.
REISSUE = re.compile(
    r"\s*(?:-|\(|\[)\s*(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?"
    r"(?:remaster(?:ed|isé|isée)?|mono|stereo|album version|version album)"
    r"(?:\s+(?:version|\d{4}))*\s*[)\]]?\s*$",
    re.IGNORECASE,
)


def favourite_artists(spotify, sources, min_likes):
    """{id: nom} selon les sources choisies : suivis, top, likes."""
    artists = {}
    if "suivis" in sources:
        artists.update(spotify.followed_artists())
    if "top" in sources:
        artists.update(spotify.top_artists())
    if "likes" in sources:
        names, counts = {}, Counter()
        for track in spotify.liked_tracks():
            main = track["artists"][0]
            names[main["id"]] = main["name"]
            counts[main["id"]] += 1
        artists.update((i, names[i]) for i, n in counts.items() if n >= min_likes)
    return artists


def sync(spotify, store, artists, groups, max_age_days):
    """Complète le catalogue local. Retourne le nombre de lectures ratées."""
    failures = 0
    for number, (artist_id, name) in enumerate(sorted(artists.items(), key=lambda a: a[1]), 1):
        try:
            if not store.artist_is_fresh(artist_id, groups, max_age_days):
                store.save_artist_albums(
                    artist_id, groups, spotify.artist_albums(artist_id, groups)
                )
        except Unavailable as error:
            log.warning("Artiste ignoré (%s) : %s", name, error)
            failures += 1
            continue
        albums = store.albums_to_read(artist_id)
        if albums:
            log.info("[%d/%d] %s : %d albums à lire", number, len(artists), name, len(albums))
        for album in albums:
            try:
                store.save_album_tracks(album["id"], spotify.album_tracks(album["id"]))
            except Unavailable as error:
                log.warning("Album ignoré (%s, %s) : %s", name, album["title"], error)
                failures += 1
    return failures


def normalise(title):
    title = REISSUE.sub("", title)
    title = unicodedata.normalize("NFKD", title).casefold()
    title = "".join(c for c in title if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", title)) or title.strip()


class Recordings:
    """Enregistrements déjà vus : même titre et même durée à quelques secondes près."""

    def __init__(self):
        self.durations = {}

    def add(self, title, duration_ms):
        """Faux si l'enregistrement était déjà là (réédition)."""
        durations = self.durations.setdefault(normalise(title), [])
        if any(abs(duration_ms - d) <= SAME_LENGTH_MS for d in durations):
            return False
        durations.append(duration_ms)
        return True


def unique_tracks(rows):
    seen = Recordings()
    return [r["id"] for r in rows if seen.add(r["title"], r["duration_ms"])]


def tracks_by_artist(store, artists):
    """{artiste: titres}. Un duo entre deux favoris n'est compté qu'une fois."""
    result, used = {}, set()
    for artist_id in sorted(artists, key=lambda i: (artists[i].casefold(), i)):
        tracks = [t for t in unique_tracks(store.artist_tracks(artist_id)) if t not in used]
        used.update(tracks)
        if tracks:
            result[artist_id] = tracks
    return result


def extra_liked(store, artists, liked):
    """Titres likés absents du catalogue des favoris, sans doublon de réédition."""
    seen, result = {}, []
    for track in liked:
        main = track["artists"][0]["id"]
        if main not in seen:
            seen[main] = Recordings()
            for row in store.artist_tracks(main) if main in artists else ():
                seen[main].add(row["title"], row["duration_ms"])
        # Un duo peut être au catalogue d'un favori crédité en second.
        in_catalogue = any(
            track["id"] == row["id"]
            for artist in track["artists"][1:]
            if artist["id"] in artists
            for row in store.artist_tracks(artist["id"])
        )
        if not in_catalogue and seen[main].add(track["name"], track.get("duration_ms") or 0):
            result.append(track["id"])
    return result


def mixed(track_ids):
    """Ordre mélangé mais identique d'une fois à l'autre.

    Sans nouveauté, la playlist n'a donc pas besoin d'être réécrite.
    """
    return sorted(track_ids, key=lambda t: hashlib.sha256(t.encode()).digest())


def split(items, size):
    return [items[i : i + size] for i in range(0, len(items), size)]
