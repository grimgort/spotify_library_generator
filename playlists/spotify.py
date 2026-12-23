"""Accès à Spotify, limité aux appels encore ouverts aux applications personnelles.

Depuis février 2026 : 10 albums par page, plus de lecture groupée, plus de
« top titres » d'un artiste ni de popularité. Voir
https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide
"""

import logging
import time

import requests
import spotipy
from spotipy.exceptions import SpotifyException, SpotifyOauthError
from spotipy.oauth2 import CacheFileHandler, SpotifyPKCE

log = logging.getLogger(__name__)

SCOPES = [
    "user-follow-read",
    "user-library-read",
    "user-top-read",
    "playlist-read-private",
    "playlist-modify-private",
    "playlist-modify-public",
]
ALBUMS_PER_PAGE = 10
ADD_PER_CALL = 100
LONGEST_WAIT = 120  # secondes ; au-delà on préfère s'arrêter et reprendre plus tard


class Unavailable(Exception):
    """Un album ou un artiste isolé ne peut pas être lu ; le reste, si."""


class QuotaReached(Exception):
    """Spotify demande d'attendre longtemps : il faut relancer plus tard."""


def connect(client_id, redirect_uri, token_path):
    token_path.parent.mkdir(parents=True, exist_ok=True)
    auth = SpotifyPKCE(
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope=SCOPES,
        cache_handler=CacheFileHandler(cache_path=str(token_path)),
    )
    try:
        auth.get_access_token()
    except SpotifyOauthError as error:
        # L'autorisation Spotify expire au bout de six mois : on la redemande.
        if error.error != "invalid_grant" or not token_path.exists():
            raise
        log.info("L'autorisation Spotify a expiré, il faut se reconnecter.")
        token_path.unlink()
        auth.get_access_token()
    # Session fournie par nous : sinon spotipy dort lui-même sur les erreurs 429,
    # parfois pendant des heures, sans rien dire.
    return Spotify(
        spotipy.Spotify(
            auth_manager=auth, requests_session=requests.Session(), requests_timeout=20
        )
    )


class Spotify:
    def __init__(self, client, sleep=time.sleep):
        self.client = client
        self.sleep = sleep

    def _call(self, method, *args, **kwargs):
        # Un ajout de titres rejoué après une erreur ambiguë ferait des doublons :
        # seules les lectures sont retentées dans ce cas.
        is_read = not method.startswith(("playlist_", "current_user_playlist_create"))
        attempt = 0
        while True:
            attempt += 1
            try:
                return getattr(self.client, method)(*args, **kwargs)
            except SpotifyException as error:
                if error.http_status == 429:
                    wait = int((error.headers or {}).get("Retry-After", 5))
                    if (
                        error.reason == "QUOTA_EXCEEDED"
                        or wait > LONGEST_WAIT
                        or attempt >= 6
                    ):
                        raise QuotaReached(wait) from error
                    log.info("Spotify demande une pause de %s s.", wait)
                    self.sleep(wait + 1)
                elif error.http_status >= 500 and is_read and attempt < 4:
                    self.sleep(2**attempt)
                elif is_read and (error.http_status == 404 or error.http_status >= 500):
                    raise Unavailable(str(error)) from error
                else:
                    raise  # 401, 403 : tout échouerait de la même façon
            except (requests.ConnectionError, requests.Timeout):
                if not is_read or attempt >= 4:
                    raise
                self.sleep(2**attempt)

    def _pages(self, method, *args, limit, **kwargs):
        offset = 0
        while True:
            page = self._call(method, *args, limit=limit, offset=offset, **kwargs)
            yield from (item for item in page["items"] if item)
            offset += limit
            if not page.get("next"):
                return

    # --- lecture ---

    def followed_artists(self):
        artists, after = {}, None
        while True:
            page = self._call("current_user_followed_artists", limit=50, after=after)[
                "artists"
            ]
            artists.update((a["id"], a["name"]) for a in page["items"])
            if not page.get("next") or not page["items"]:
                return artists
            after = page["items"][-1]["id"]

    def top_artists(self):
        artists = {}
        for period in ("long_term", "medium_term", "short_term"):
            page = self._call("current_user_top_artists", limit=50, time_range=period)
            artists.update((a["id"], a["name"]) for a in page["items"])
        return artists

    def liked_tracks(self):
        for item in self._pages("current_user_saved_tracks", limit=50):
            if item.get("track") and item["track"].get("id"):
                yield item["track"]

    def artist_albums(self, artist_id, groups):
        return list(
            self._pages(
                "artist_albums", artist_id, include_groups=groups, limit=ALBUMS_PER_PAGE
            )
        )

    def album_tracks(self, album_id):
        return [t for t in self._pages("album_tracks", album_id, limit=50) if t.get("id")]

    def my_playlist_ids(self):
        return {p["id"] for p in self._pages("current_user_playlists", limit=50)}

    # --- écriture ---

    def create_playlist(self, name, description, public):
        return self._call(
            "current_user_playlist_create", name, public=public, description=description
        )["id"]

    def describe_playlist(self, playlist_id, name, description):
        self._call(
            "playlist_change_details", playlist_id, name=name, description=description
        )

    def fill_playlist(self, playlist_id, track_ids):
        """Remplace tout le contenu de la playlist."""
        self._call("playlist_replace_items", playlist_id, track_ids[:ADD_PER_CALL])
        for start in range(ADD_PER_CALL, len(track_ids), ADD_PER_CALL):
            self._call(
                "playlist_add_items", playlist_id, track_ids[start : start + ADD_PER_CALL]
            )
