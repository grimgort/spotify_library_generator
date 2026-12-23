"""Ligne de commande."""

import argparse
import logging
import os
from pathlib import Path

import requests
from spotipy.exceptions import SpotifyBaseException, SpotifyException

from . import discovery, library
from .musicbrainz import MusicBrainz, MusicBrainzError
from .publish import Publisher
from .spotify import QuotaReached, Unavailable, connect
from .store import Store

log = logging.getLogger("playlists")

REDIRECT_URI = "http://127.0.0.1:9999/callback"
SOURCES = ("suivis", "top", "likes")
MAX_PLAYLIST = 10_000  # limite de Spotify


def comma_list(text):
    return [part.strip() for part in text.split(",") if part.strip()]


def source_list(text):
    sources = comma_list(text)
    if not sources or set(sources) - set(SOURCES):
        raise argparse.ArgumentTypeError(f"choix possibles : {', '.join(SOURCES)}")
    return sources


def bounded(low, high):
    def parse(text):
        value = int(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"doit être entre {low} et {high}")
        return value

    return parse


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--client-id", default=os.environ.get("SPOTIPY_CLIENT_ID"),
        help="identifiant de l'application Spotify (ou variable SPOTIPY_CLIENT_ID)",
    )
    common.add_argument("--donnees", type=Path, default=Path("donnees"),
                        help="dossier de la mémoire locale (défaut : donnees)")
    common.add_argument("--public", action="store_true",
                        help="crée des playlists publiques (privées par défaut)")
    common.add_argument("--simulation", action="store_true",
                        help="montre le résultat sans rien écrire sur Spotify")
    common.add_argument(
        "--sources", type=source_list, default=["suivis"],
        help="qui compte comme favori : suivis, top, likes, séparés par des virgules"
        " (défaut : suivis)",
    )
    common.add_argument("--min-likes", type=bounded(1, 1000), default=3,
                        help="titres likés nécessaires pour la source likes (défaut : 3)")

    favourites = argparse.ArgumentParser(add_help=False)
    favourites.add_argument("--par-artiste", action="store_true",
                            help="une playlist par artiste au lieu de volumes mélangés")
    favourites.add_argument("--sans-likes", action="store_true",
                            help="n'ajoute pas les titres likés aux volumes mélangés")
    favourites.add_argument("--taille", type=bounded(1, MAX_PLAYLIST), default=5000,
                            help="titres maximum par playlist (défaut : 5000)")
    favourites.add_argument("--sans-singles", action="store_true",
                            help="albums seulement, sans singles ni EP")
    favourites.add_argument("--fraicheur", type=bounded(0, 365), default=6,
                            help="jours avant de rechercher les nouveautés d'un artiste"
                            " (défaut : 6)")

    styles = argparse.ArgumentParser(add_help=False)
    styles.add_argument("--styles", type=comma_list, default=discovery.DEFAULT_STYLES,
                        help='styles en anglais, ex. "dub,bossa nova,krautrock"')
    styles.add_argument("--titres", type=bounded(1, 100), default=30,
                        help="titres par playlist de découverte (défaut : 30)")

    parser = argparse.ArgumentParser(prog="python -m playlists", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("favoris", parents=[common, favourites],
                        help="tous les titres des artistes favoris")
    commands.add_parser("decouverte", parents=[common, styles],
                        help="une playlist de découverte par style")
    commands.add_parser("tout", parents=[common, favourites, styles],
                        help="les deux")
    return parser


def run_favourites(args, spotify, store, publisher):
    artists = library.favourite_artists(spotify, args.sources, args.min_likes)
    log.info("%d artistes favoris", len(artists))
    with_liked = not (args.sans_likes or args.par_artiste)
    liked = list(spotify.liked_tracks()) if with_liked else []
    if not artists and not liked:
        log.warning("Aucun artiste favori : suis des artistes ou essaie --sources suivis,top,likes")
        return
    groups = "album" if args.sans_singles else "album,single"
    failures = library.sync(spotify, store, artists, groups, args.fraicheur)
    tracks = library.tracks_by_artist(store, artists)
    extra = library.extra_liked(store, artists, liked)
    log.info("%d titres de ces artistes, plus %d autres titres likés",
             sum(map(len, tracks.values())), len(extra))

    keys = set()
    if args.par_artiste:
        prefix = "artiste:"
        for artist_id, ids in tracks.items():
            for number, part in enumerate(library.split(ids, args.taille), 1):
                key = f"{prefix}{artist_id}:{number}"
                suffix = f" ({number})" if number > 1 else ""
                publisher.publish(key, f"Tout {artists[artist_id]}{suffix}",
                                  "Tous les titres de l'artiste.", part)
                keys.add(key)
    else:
        prefix = "favoris:"
        everything = library.mixed([t for ids in tracks.values() for t in ids] + extra)
        for number, part in enumerate(library.split(everything, args.taille), 1):
            key = f"{prefix}{number}"
            publisher.publish(key, f"Mes artistes, volume {number}",
                              "Tous les titres de mes artistes favoris et mes titres likés, mélangés.", part)
            keys.add(key)
    if failures:
        log.warning("%d lectures ont échoué : relance pour compléter.", failures)
    else:
        publisher.empty_others(prefix, keys)


def run_discovery(args, spotify, store, publisher):
    # Tout ce que l'on connaît déjà : favoris, artistes les plus écoutés, likes.
    known = set(library.favourite_artists(spotify, SOURCES, 1)) | store.proposed_artists()
    musicbrainz = MusicBrainz(os.environ.get("MUSICBRAINZ_CONTACT", ""))
    for style in args.styles:
        log.info("Recherche : %s…", style)
        picks = discovery.discover(spotify, musicbrainz, store, style, args.titres, known)
        if not picks:
            log.warning("Rien trouvé pour « %s » (le nom doit être en anglais).", style)
            continue
        for pick in picks:
            log.info("  %s, %s%s", pick.artist, pick.title,
                     f" ({pick.country})" if pick.country else "")
        known.update(p.artist_id for p in picks)
        publisher.publish(f"decouverte:{style.casefold()}", f"Découverte : {style}",
                          "Artistes tirés au sort par style, renouvelés à chaque lancement.",
                          [p.track_id for p in picks])
        if not args.simulation:
            store.save_proposed(style, picks)


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("spotipy").setLevel(logging.CRITICAL)
    if not args.client_id:
        parser.error("il manque --client-id (voir README.md)")
    store = Store(args.donnees / "memoire.sqlite")
    try:
        spotify = connect(
            args.client_id,
            os.environ.get("SPOTIPY_REDIRECT_URI", REDIRECT_URI),
            args.donnees / "jeton.json",
        )
        publisher = Publisher(spotify, store, args.public, args.simulation)
        if args.command in ("favoris", "tout"):
            run_favourites(args, spotify, store, publisher)
        if args.command in ("decouverte", "tout"):
            run_discovery(args, spotify, store, publisher)
    except QuotaReached:
        log.error("Quota Spotify atteint. Ce qui est lu est gardé : relance plus tard"
                  " la même commande, elle reprendra où elle en était.")
        return 2
    except KeyboardInterrupt:
        log.error("Arrêté. La même commande reprendra où elle en était.")
        return 130
    except SpotifyException as error:
        log.error("Spotify a refusé la demande : %s", error)
        if error.http_status == 403:
            log.error("Vérifie que le propriétaire de l'application a un compte Premium"
                      " et que ton compte y est autorisé (voir README.md).")
        return 1
    except (SpotifyBaseException, Unavailable, MusicBrainzError, requests.RequestException) as error:
        log.error("Échec : %s", error)
        return 1
    finally:
        store.close()
    return 0
