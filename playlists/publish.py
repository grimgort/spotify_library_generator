"""Écriture des playlists.

Le programme ne touche qu'aux playlists qu'il a créées (retrouvées par leur
identifiant, jamais par leur nom) et n'en supprime aucune.
"""

import hashlib
import logging

log = logging.getLogger(__name__)


class Publisher:
    def __init__(self, spotify, store, public=False, dry_run=False):
        self.spotify = spotify
        self.store = store
        self.public = public
        self.dry_run = dry_run
        self._mine = None

    def _still_exists(self, playlist_id):
        if self._mine is None:
            self._mine = self.spotify.my_playlist_ids()
        return playlist_id in self._mine

    def publish(self, key, name, description, track_ids):
        if self.dry_run:
            log.info("[simulation] %s : %d titres", name, len(track_ids))
            return
        fingerprint = hashlib.sha256(
            "\n".join([name, description, *track_ids]).encode()
        ).hexdigest()
        known = self.store.playlist(key)
        if known and self._still_exists(known["spotify_id"]):
            playlist_id = known["spotify_id"]
            if known["fingerprint"] == fingerprint:
                log.info("%s : déjà à jour", name)
                return
            # Empreinte effacée d'abord : si l'écriture est coupée au milieu,
            # la prochaine exécution la recommence.
            self.store.save_playlist(key, playlist_id, None)
            self.spotify.describe_playlist(playlist_id, name, description)
        else:
            playlist_id = self.spotify.create_playlist(name, description, self.public)
            self.store.save_playlist(key, playlist_id, None)
            if self._mine is not None:
                self._mine.add(playlist_id)
        self.spotify.fill_playlist(playlist_id, track_ids)
        self.store.save_playlist(key, playlist_id, fingerprint)
        log.info("%s : %d titres", name, len(track_ids))

    def empty_others(self, prefix, keep):
        """Vide les volumes devenus inutiles (moins de titres qu'avant)."""
        for key in self.store.playlist_keys(prefix):
            known = self.store.playlist(key)
            if key in keep or known["fingerprint"] == "vide":
                continue
            if self.dry_run:
                log.info("[simulation] %s serait vidée", key)
                continue
            if self._still_exists(known["spotify_id"]):
                self.spotify.fill_playlist(known["spotify_id"], [])
            self.store.save_playlist(key, known["spotify_id"], "vide")
