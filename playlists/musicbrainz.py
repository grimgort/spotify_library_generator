"""MusicBrainz : encyclopédie musicale libre, étiquetée par des bénévoles.

Elle sert à trouver des artistes par style sans passer par les
recommandations de Spotify, et donne souvent le lien exact vers leur page
Spotify, ce qui évite de confondre les homonymes.
"""

import re
import time

import requests

URL = "https://musicbrainz.org/ws/2/"
PAGE = 100
SPOTIFY_ARTIST = re.compile(r"open\.spotify\.com/(?:intl-\w+/)?artist/(\w+)")


class MusicBrainzError(Exception):
    pass


class MusicBrainz:
    def __init__(self, contact="", session=None, sleep=time.sleep, clock=time.monotonic):
        self.session = session or requests.Session()
        agent = "playlist-generator/2.0"
        self.headers = {"User-Agent": f"{agent} ( {contact} )" if contact else agent}
        self.sleep, self.clock = sleep, clock
        self.last_call = None

    def _get(self, path, **params):
        for attempt in range(1, 6):
            # Règle de MusicBrainz : une requête par seconde.
            if self.last_call is not None:
                self.sleep(max(0, self.last_call + 1.1 - self.clock()))
            self.last_call = self.clock()
            try:
                response = self.session.get(
                    URL + path,
                    params={**params, "fmt": "json"},
                    headers=self.headers,
                    timeout=20,
                )
            except requests.RequestException as error:
                problem = str(error)
            else:
                if response.status_code == 404:
                    return None
                if response.ok:
                    return response.json()
                problem = f"HTTP {response.status_code}"
                if response.status_code not in (429, 500, 502, 503, 504):
                    break
            self.sleep(2**attempt)
        raise MusicBrainzError(f"MusicBrainz ne répond pas ({problem})")

    def search_by_style(self, style, offset=0, limit=PAGE):
        """(nombre total, artistes) portant cette étiquette."""
        escaped = style.replace("\\", "\\\\").replace('"', '\\"')
        data = self._get("artist", query=f'tag:"{escaped}"', limit=limit, offset=offset)
        return (data["count"], data["artists"]) if data else (0, [])

    def spotify_artist_id(self, mbid):
        data = self._get(f"artist/{mbid}", inc="url-rels") or {}
        for relation in data.get("relations", []):
            match = SPOTIFY_ARTIST.search(relation.get("url", {}).get("resource", ""))
            if match and not relation.get("ended"):
                return match.group(1)
        return None
