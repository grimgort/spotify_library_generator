import json
import time

import requests

from playlists import spotify


def test_expired_authorisation_is_asked_again(tmp_path, monkeypatch):
    token_path = tmp_path / "donnees" / "jeton.json"
    token_path.parent.mkdir()
    old = {"access_token": "vieux", "refresh_token": "r", "expires_at": 0,
           "scope": " ".join(sorted(spotify.SCOPES))}
    token_path.write_text(json.dumps(old))
    grants = []

    def token_endpoint(self, url, data=None, **kwargs):
        grants.append(data["grant_type"])
        response = requests.Response()
        response.url = url
        if data["grant_type"] == "refresh_token":
            response.status_code = 400
            response._content = b'{"error": "invalid_grant", "error_description": "expired"}'
        else:
            response.status_code = 200
            response._content = json.dumps(
                {**old, "access_token": "neuf", "expires_in": 3600}
            ).encode()
        return response

    monkeypatch.setattr(requests.Session, "post", token_endpoint)
    monkeypatch.setattr(
        spotify.SpotifyPKCE, "get_authorization_code", lambda self, response=None: "code"
    )
    spotify.connect("client", "http://127.0.0.1:9999/callback", token_path)
    assert grants == ["refresh_token", "authorization_code"]
    token = json.loads(token_path.read_text())
    assert token["access_token"] == "neuf"
    assert token["expires_at"] > time.time()
