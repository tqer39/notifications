"""pytestの共通設定とフィクスチャ"""

import base64
import hashlib
import os
import tempfile
from datetime import datetime
from unittest.mock import PropertyMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from tests.fixtures.mock_data import get_mock_env_vars


@pytest.fixture
def mock_env_vars():
	"""テスト用環境変数をセットアップ"""
	test_env = get_mock_env_vars()
	with patch.dict(os.environ, test_env):
		yield test_env


@pytest.fixture
def temp_github_output():
	"""一時的なGITHUB_OUTPUTファイルを作成"""
	with tempfile.NamedTemporaryFile(mode='w+', delete=False) as f:
		original_output = os.environ.get('GITHUB_OUTPUT')
		os.environ['GITHUB_OUTPUT'] = f.name
		yield f.name

		# クリーンアップ
		if original_output:
			os.environ['GITHUB_OUTPUT'] = original_output
		elif 'GITHUB_OUTPUT' in os.environ:
			del os.environ['GITHUB_OUTPUT']

		from contextlib import suppress

		with suppress(FileNotFoundError):
			os.unlink(f.name)


@pytest.fixture
def mock_gmail_service():
	"""Gmail APIサービスのモック"""
	with patch('src.gmail_notifier.pickle'), patch('src.gmail_notifier.build') as mock_build:
		yield mock_build


@pytest.fixture
def mock_requests():
	"""requestsモジュールのモック"""
	with patch('requests.post') as mock_post:
		yield mock_post


OAUTH_SCOPES = ['https://www.googleapis.com/auth/gmail.modify']
OAUTH_CLIENT_CONFIG = {
	'installed': {
		'client_id': 'test-client-id.apps.googleusercontent.com',
		'client_secret': 'test-client-secret',
		'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
		'token_uri': 'https://oauth2.googleapis.com/token',
		'redirect_uris': ['http://localhost'],
	}
}


def make_credentials(refresh_token: str | None = 'test-refresh-token', expired: bool = False) -> Credentials:
	"""テスト用の Credentials を作成"""
	return Credentials(
		token='test-access-token',
		refresh_token=refresh_token,
		token_uri=OAUTH_CLIENT_CONFIG['installed']['token_uri'],
		client_id=OAUTH_CLIENT_CONFIG['installed']['client_id'],
		client_secret=OAUTH_CLIENT_CONFIG['installed']['client_secret'],
		scopes=OAUTH_SCOPES,
		expiry=datetime(2000, 1, 1) if expired else None,
	)


@pytest.fixture
def fake_oauth_flow():
	"""ブラウザと Google への通信を行わない InstalledAppFlow

	run_local_server の引数と、実ライブラリが生成した認可 URL を記録する。
	"""
	state: dict = {'calls': [], 'auth_urls': [], 'code_verifiers': [], 'credentials': make_credentials()}

	def fake_run_local_server(self, **kwargs):
		port = kwargs.pop('port')
		state['calls'].append({'port': port, **kwargs})
		self.redirect_uri = f'http://localhost:{port}/'
		auth_url, _ = self.authorization_url(**kwargs)
		state['auth_urls'].append(auth_url)
		# fetch_token sends this verifier in the token request
		state['code_verifiers'].append(self.code_verifier)
		return state['credentials']

	with (
		patch.object(InstalledAppFlow, 'run_local_server', fake_run_local_server),
		patch.object(InstalledAppFlow, 'credentials', new_callable=PropertyMock) as mock_credentials,
	):
		mock_credentials.side_effect = lambda: state['credentials']
		yield state


def assert_pkce_s256(state: dict) -> None:
	"""認可 URL の code_challenge が、トークン取得時に送られる code_verifier の S256 であることを確認"""
	query = parse_qs(urlparse(state['auth_urls'][0]).query)
	verifier = state['code_verifiers'][0]
	expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
	assert query['code_challenge_method'] == ['S256']
	assert query['code_challenge'] == [expected]
