# spotify_library_generator

Crée et tient à jour sur ton compte Spotify :

- **Mes artistes** : tous les titres de tous tes artistes favoris (albums, singles et EP) et tes titres likés, mélangés dans autant de volumes que nécessaire, ou une playlist par artiste.
- **Découverte** : une playlist par style, avec des artistes tirés au sort que tu ne connais pas encore.

## Installation

Il faut Python 3.10 ou plus récent, et un compte Spotify **Premium** (Spotify l'exige pour utiliser son API).

1. Sur le [tableau de bord Spotify](https://developer.spotify.com/dashboard), crée une application avec « Web API ». Comme *Redirect URI*, mets exactement `http://127.0.0.1:9999/callback` (`localhost` n'est plus accepté).
2. Copie son *Client ID*. Le *Client Secret* ne sert pas.
3. Installe les dépendances :

```
pip install -r requirements.txt
```

## Utilisation

```
python -m playlists favoris --client-id TON_CLIENT_ID
python -m playlists decouverte --client-id TON_CLIENT_ID
python -m playlists tout --client-id TON_CLIENT_ID
```

Au premier lancement, le navigateur s'ouvre pour autoriser l'accès. Spotify redemande cette autorisation tous les six mois. Pour ne pas répéter le Client ID, mets-le dans la variable `SPOTIPY_CLIENT_ID`.

Ajoute `--simulation` pour voir le résultat sans rien écrire sur Spotify.

### Favoris

| Option | Effet |
|---|---|
| `--sources suivis,top,likes` | Qui compte comme favori : artistes suivis (par défaut), les plus écoutés, ceux dont tu as liké des titres |
| `--min-likes 3` | Nombre de titres likés nécessaires pour `likes` |
| `--par-artiste` | Une playlist par artiste |
| `--sans-likes` | N'ajoute pas tes titres likés (ils ne vont que dans les volumes mélangés, pas avec `--par-artiste`) |
| `--taille 5000` | Titres maximum par playlist |
| `--sans-singles` | Albums seulement |

Les rééditions du même enregistrement (« Remastered 2011 »…) ne sont gardées qu'une fois. Les versions live, remix ou acoustiques restent. Les compilations et les apparitions sur les disques d'autres artistes ne sont pas parcourues.

Le premier lancement est long si tu suis beaucoup d'artistes : il faut un appel par album, et Spotify limite le nombre d'appels. Si la limite est atteinte, le programme s'arrête ; relance la même commande plus tard, elle reprend où elle en était.

### Découverte

| Option | Effet |
|---|---|
| `--styles "dub,bossa nova,krautrock"` | Les styles voulus, en anglais |
| `--titres 30` | Titres par playlist |

Le choix ne passe pas par les recommandations de Spotify. Pour chaque style :

1. des artistes sont tirés au sort dans [MusicBrainz](https://musicbrainz.org), une encyclopédie musicale libre, parmi ceux dont c'est un style principal ;
2. ceux que tu suis, écoutes beaucoup, as likés ou as déjà reçus en découverte sont écartés ;
3. un même pays ne dépasse pas 30 % de la playlist, sauf si le style ne permet pas de la remplir autrement ;
4. un titre est pris au hasard dans un album au hasard de chaque artiste, sans regarder sa popularité.

Chaque lancement remplace le contenu de ces playlists. MusicBrainz n'accepte qu'une requête par seconde : compte plusieurs minutes. Tu peux lui indiquer une adresse de contact, comme il le recommande, avec la variable `MUSICBRAINZ_CONTACT`.

## Ce que le programme touche

Il ne modifie que les playlists qu'il a créées, retrouvées par leur identifiant, et n'en supprime aucune. Sa mémoire et ton autorisation Spotify sont dans le dossier `donnees/`, à ne pas partager. Sans ce dossier, il créera de nouvelles playlists.

## Tests

```
pip install pytest
python -m pytest
```

Ils tournent contre un faux Spotify, sans compte ni réseau.
