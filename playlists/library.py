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


def unique_tracks(rows):
    """Retire les rééditions : même titre et même durée à quelques secondes près."""
    kept, seen = [], {}
    for row in rows:
        durations = seen.setdefault(normalise(row["title"]), [])
        if any(abs(row["duration_ms"] - d) <= SAME_LENGTH_MS for d in durations):
            continue
        durations.append(row["duration_ms"])
        kept.append(row["id"])
    return kept


def tracks_by_artist(store, artists):
    """{artiste: titres}. Un duo entre deux favoris n'est compté qu'une fois."""
    result, used = {}, set()
    for artist_id in sorted(artists, key=lambda i: (artists[i].casefold(), i)):
        tracks = [t for t in unique_tracks(store.artist_tracks(artist_id)) if t not in used]
        used.update(tracks)
        if tracks:
            result[artist_id] = tracks
    return result


def mixed(track_ids):
    """Ordre mélangé mais identique d'une fois à l'autre.

    Sans nouveauté, la playlist n'a donc pas besoin d'être réécrite.
    """
    return sorted(track_ids, key=lambda t: hashlib.sha256(t.encode()).digest())


def split(items, size):
    return [items[i : i + size] for i in range(0, len(items), size)]
