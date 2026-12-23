"""Mémoire locale (SQLite).

Tout ce qui est lu est enregistré au fur et à mesure : une exécution coupée
reprend là où elle s'est arrêtée, et les suivantes ne relisent que le nouveau.
"""

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS artist (
    id TEXT PRIMARY KEY, groups TEXT NOT NULL, synced_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS album (
    id TEXT PRIMARY KEY, title TEXT, type TEXT, date TEXT,
    tracks_done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS artist_album (
    artist_id TEXT, album_id TEXT, PRIMARY KEY (artist_id, album_id));
CREATE TABLE IF NOT EXISTS track (
    id TEXT, album_id TEXT, title TEXT, duration_ms INTEGER,
    artist_ids TEXT, playable INTEGER, position INTEGER,
    PRIMARY KEY (id, album_id));
CREATE INDEX IF NOT EXISTS track_by_album ON track (album_id);
CREATE TABLE IF NOT EXISTS playlist (
    key TEXT PRIMARY KEY, spotify_id TEXT NOT NULL, fingerprint TEXT);
CREATE TABLE IF NOT EXISTS mb_link (
    mbid TEXT PRIMARY KEY, spotify_id TEXT);
CREATE TABLE IF NOT EXISTS proposed (
    artist_id TEXT PRIMARY KEY, track_id TEXT, style TEXT, proposed_at REAL);
"""


class Store:
    def __init__(self, path):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    # --- catalogue des artistes favoris ---

    def artist_is_fresh(self, artist_id, groups, max_age_days):
        row = self.db.execute(
            "SELECT groups, synced_at FROM artist WHERE id = ?", (artist_id,)
        ).fetchone()
        return bool(
            row
            and row["groups"] == groups
            and time.time() - row["synced_at"] < max_age_days * 86400
        )

    def save_artist_albums(self, artist_id, groups, albums):
        with self.db:
            self.db.execute(
                "DELETE FROM artist_album WHERE artist_id = ?", (artist_id,)
            )
            for album in albums:
                self.db.execute(
                    "INSERT OR IGNORE INTO album (id, title, type, date) VALUES (?, ?, ?, ?)",
                    (
                        album["id"],
                        album["name"],
                        album.get("album_type"),
                        album.get("release_date"),
                    ),
                )
                self.db.execute(
                    "INSERT OR IGNORE INTO artist_album VALUES (?, ?)",
                    (artist_id, album["id"]),
                )
            self.db.execute(
                "INSERT OR REPLACE INTO artist VALUES (?, ?, ?)",
                (artist_id, groups, time.time()),
            )

    def albums_to_read(self, artist_id):
        return self.db.execute(
            "SELECT a.id, a.title FROM album a JOIN artist_album l ON l.album_id = a.id"
            " WHERE l.artist_id = ? AND a.tracks_done = 0",
            (artist_id,),
        ).fetchall()

    def save_album_tracks(self, album_id, tracks):
        with self.db:
            for position, track in enumerate(tracks):
                self.db.execute(
                    "INSERT OR REPLACE INTO track VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        track["id"],
                        album_id,
                        track["name"],
                        track.get("duration_ms") or 0,
                        json.dumps([a["id"] for a in track["artists"]]),
                        track.get("is_playable") is not False,
                        position,
                    ),
                )
            self.db.execute(
                "UPDATE album SET tracks_done = 1 WHERE id = ?", (album_id,)
            )

    def artist_tracks(self, artist_id):
        """Titres où l'artiste est crédité, albums d'abord, du plus ancien au plus récent."""
        rows = self.db.execute(
            "SELECT t.* FROM track t"
            " JOIN artist_album l ON l.album_id = t.album_id"
            " JOIN album a ON a.id = t.album_id"
            " WHERE l.artist_id = ? AND t.playable = 1"
            " ORDER BY a.type != 'album', a.date, a.id, t.position",
            (artist_id,),
        )
        return [r for r in rows if artist_id in json.loads(r["artist_ids"])]

    # --- playlists créées par le programme ---

    def playlist(self, key):
        return self.db.execute(
            "SELECT * FROM playlist WHERE key = ?", (key,)
        ).fetchone()

    def playlist_keys(self, prefix):
        rows = self.db.execute("SELECT key FROM playlist").fetchall()
        return [r["key"] for r in rows if r["key"].startswith(prefix)]

    def save_playlist(self, key, spotify_id, fingerprint):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO playlist VALUES (?, ?, ?)",
                (key, spotify_id, fingerprint),
            )

    # --- découverte ---

    def mb_link(self, mbid):
        """(connu, id Spotify ou None)."""
        row = self.db.execute(
            "SELECT spotify_id FROM mb_link WHERE mbid = ?", (mbid,)
        ).fetchone()
        return (True, row["spotify_id"]) if row else (False, None)

    def save_mb_link(self, mbid, spotify_id):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO mb_link VALUES (?, ?)", (mbid, spotify_id)
            )

    def proposed_artists(self):
        return {r["artist_id"] for r in self.db.execute("SELECT artist_id FROM proposed")}

    def save_proposed(self, style, picks):
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO proposed VALUES (?, ?, ?, ?)",
                [(p.artist_id, p.track_id, style, time.time()) for p in picks],
            )
