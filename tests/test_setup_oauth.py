"""Tests for scripts/setup_oauth.py."""

import base64
import json
import pickle

import pytest

from scripts.setup_oauth import setup_oauth_credentials
from tests.conftest import OAUTH_CLIENT_CONFIG, OAUTH_SCOPES, assert_pkce_s256, make_credentials


@pytest.fixture
def client_json(tmp_path, monkeypatch):
	"""Write the OAuth client JSON and run in a temporary directory."""
	monkeypatch.chdir(tmp_path)
	path = tmp_path / 'credentials.json'
	path.write_text(json.dumps(OAUTH_CLIENT_CONFIG))
	return str(path)


class TestSetupOAuthCredentials:
	"""Tests for setup_oauth_credentials."""

	def test_uses_loopback_flow_with_offline_consent_and_pkce(self, client_json, fake_oauth_flow):
		"""Test that the loopback flow asks for offline access, consent and PKCE."""
		setup_oauth_credentials(client_json)

		assert fake_oauth_flow['calls'] == [{'port': 0, 'prompt': 'consent', 'access_type': 'offline'}]
		auth_url = fake_oauth_flow['auth_urls'][0]
		assert 'code_challenge_method=S256' in auth_url
		assert_pkce_s256(fake_oauth_flow)
		assert 'oob' not in auth_url

	def test_saved_token_restores_refresh_token_and_scopes(self, client_json, fake_oauth_flow, tmp_path):
		"""Test that both token.pickle and the base64 token restore the credentials."""
		encoded_token = setup_oauth_credentials(client_json)

		from_base64 = pickle.loads(base64.b64decode(encoded_token))
		from_file = pickle.loads((tmp_path / 'token.pickle').read_bytes())
		for creds in (from_base64, from_file):
			assert creds.refresh_token == 'test-refresh-token'
			assert creds.scopes == OAUTH_SCOPES

	def test_does_not_print_token(self, client_json, fake_oauth_flow, capsys):
		"""Test that the token is not printed and the secret update command is shown."""
		encoded_token = setup_oauth_credentials(client_json)

		output = capsys.readouterr().out
		assert encoded_token not in output
		assert 'test-refresh-token' not in output
		assert 'base64 -i token.pickle | gh secret set GOOGLE_OAUTH_TOKEN -R tqer39/notifications' in output

	def test_fails_without_refresh_token_and_keeps_existing_file(self, client_json, fake_oauth_flow, tmp_path, capsys):
		"""Test that missing refresh_token fails without overwriting token.pickle."""
		token_file = tmp_path / 'token.pickle'
		token_file.write_bytes(b'existing')
		fake_oauth_flow['credentials'] = make_credentials(refresh_token=None)

		with pytest.raises(ValueError, match='No refresh_token was returned'):
			setup_oauth_credentials(client_json)

		assert token_file.read_bytes() == b'existing'
		assert 'completed successfully' not in capsys.readouterr().out
