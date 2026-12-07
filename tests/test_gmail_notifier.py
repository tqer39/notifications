"""Tests for gmail_notifier module."""

import base64
import json
import pickle
from unittest.mock import Mock, call, patch

import pytest
import requests
import responses
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials

from src.gmail_notifier import GmailNotifier, LineNotifier, main
from tests.conftest import OAUTH_CLIENT_CONFIG, OAUTH_SCOPES, assert_pkce_s256, make_credentials


def encode_credentials(creds: Credentials) -> str:
	"""Encode credentials the same way as GOOGLE_OAUTH_TOKEN."""
	return base64.b64encode(pickle.dumps(creds)).decode('utf-8')


@patch('src.gmail_notifier.build')
class TestGmailNotifierOAuth:
	"""Tests for GmailNotifier OAuth handling."""

	def test_valid_token_is_used_without_refresh(self, mock_build, fake_oauth_flow):
		"""Test that a valid token is used as is."""
		with patch.object(Credentials, 'refresh') as mock_refresh:
			notifier = GmailNotifier(oauth_token=encode_credentials(make_credentials()))

		mock_refresh.assert_not_called()
		assert notifier.credentials.refresh_token == 'test-refresh-token'
		assert notifier.credentials.scopes == OAUTH_SCOPES
		assert fake_oauth_flow['calls'] == []

	def test_expired_token_is_refreshed(self, mock_build, fake_oauth_flow):
		"""Test that an expired token is refreshed."""
		with patch.object(Credentials, 'refresh') as mock_refresh:
			GmailNotifier(oauth_token=encode_credentials(make_credentials(expired=True)))

		mock_refresh.assert_called_once()
		assert fake_oauth_flow['calls'] == []

	def test_invalid_grant_fails_without_interactive_flow(self, mock_build, fake_oauth_flow):
		"""Test that invalid_grant fails and never falls back to the browser flow."""
		error = RefreshError('invalid_grant: Bad Request', {'error': 'invalid_grant'})

		with (
			patch.object(Credentials, 'refresh', side_effect=error),
			patch('builtins.input') as mock_input,
			pytest.raises(ValueError, match='invalid_grant.*Please regenerate GOOGLE_OAUTH_TOKEN'),
		):
			GmailNotifier(
				oauth_credentials_json=json.dumps(OAUTH_CLIENT_CONFIG),
				oauth_token=encode_credentials(make_credentials(expired=True)),
			)

		mock_input.assert_not_called()
		assert fake_oauth_flow['calls'] == []
		mock_build.assert_not_called()

	def test_expired_token_without_refresh_token_fails(self, mock_build, fake_oauth_flow):
		"""Test that an expired token without refresh_token fails."""
		token = encode_credentials(make_credentials(refresh_token=None, expired=True))

		with pytest.raises(ValueError, match='No refresh_token available'):
			GmailNotifier(oauth_token=token)

		assert fake_oauth_flow['calls'] == []

	def test_missing_token_does_not_start_interactive_flow(self, mock_build, fake_oauth_flow, tmp_path):
		"""Test that CI without GOOGLE_OAUTH_TOKEN fails before any interactive API."""
		with (
			patch('builtins.input') as mock_input,
			pytest.raises(ValueError, match='oauth_credentials_json is required'),
		):
			GmailNotifier(oauth_credentials_json=None, token_file=str(tmp_path / 'token.pickle'), oauth_token=None)

		mock_input.assert_not_called()
		assert fake_oauth_flow['calls'] == []

	def test_local_flow_uses_loopback_with_offline_consent_and_pkce(self, mock_build, fake_oauth_flow, tmp_path):
		"""Test that the local flow asks for offline access, consent and PKCE, then saves the token."""
		token_file = tmp_path / 'token.pickle'

		GmailNotifier(oauth_credentials_json=json.dumps(OAUTH_CLIENT_CONFIG), token_file=str(token_file))

		assert fake_oauth_flow['calls'] == [{'port': 0, 'prompt': 'consent', 'access_type': 'offline'}]
		auth_url = fake_oauth_flow['auth_urls'][0]
		assert 'code_challenge_method=S256' in auth_url
		assert_pkce_s256(fake_oauth_flow)
		assert 'oob' not in auth_url
		saved = pickle.loads(token_file.read_bytes())
		assert saved.refresh_token == 'test-refresh-token'
		assert saved.scopes == OAUTH_SCOPES

	def test_local_flow_fails_without_refresh_token_and_keeps_existing_file(
		self, mock_build, fake_oauth_flow, tmp_path
	):
		"""Test that missing refresh_token fails without overwriting the token file."""
		token_file = tmp_path / 'token.pickle'
		existing = pickle.dumps(make_credentials(refresh_token=None, expired=True))
		token_file.write_bytes(existing)
		fake_oauth_flow['credentials'] = make_credentials(refresh_token=None)

		with pytest.raises(ValueError, match='No refresh_token was returned'):
			GmailNotifier(oauth_credentials_json=json.dumps(OAUTH_CLIENT_CONFIG), token_file=str(token_file))

		assert token_file.read_bytes() == existing
		mock_build.assert_not_called()


class TestGmailNotifier:
	"""Tests for GmailNotifier class."""

	@patch('src.gmail_notifier.build')
	@patch('src.gmail_notifier.pickle')
	def test_init_with_oauth_token(self, mock_pickle, mock_build):
		"""Test GmailNotifier initialization with OAuth token."""
		# Mock OAuth token
		mock_creds = Mock()
		mock_pickle.loads.return_value = mock_creds

		oauth_token = base64.b64encode(b'test_token').decode('utf-8')
		GmailNotifier(oauth_token=oauth_token)

		mock_pickle.loads.assert_called_once()
		mock_build.assert_called_once_with('gmail', 'v1', credentials=mock_creds)

	@patch('src.gmail_notifier.build')
	@patch('src.gmail_notifier.pickle')
	def test_get_unread_family_package_emails_no_messages(self, mock_pickle, mock_build):
		"""Test get_unread_family_package_emails when no messages found."""
		mock_service = Mock()
		mock_build.return_value = mock_service
		mock_service.users().messages().list().execute.return_value = {'messages': []}

		mock_creds = Mock()
		mock_pickle.loads.return_value = mock_creds
		oauth_token = base64.b64encode(b'test_token').decode('utf-8')
		notifier = GmailNotifier(oauth_token=oauth_token)

		result = notifier.get_unread_family_package_emails()

		assert result is None
		# Check that list was called with correct parameters
		calls = mock_service.users().messages().list.call_args_list
		assert len(calls) > 0
		expected_query = 'label:"Family/お荷物滞留お知らせメール" is:unread'
		assert calls[-1] == ((), {'userId': 'me', 'q': expected_query, 'maxResults': 1})

	@patch('src.gmail_notifier.build')
	@patch('src.gmail_notifier.pickle')
	def test_get_unread_family_package_emails_with_message(self, mock_pickle, mock_build):
		"""Test get_unread_family_package_emails when message is found."""
		mock_service = Mock()
		mock_build.return_value = mock_service

		# Mock list response
		mock_service.users().messages().list().execute.return_value = {'messages': [{'id': 'test_id'}]}

		# Mock get response
		expected_message = {'id': 'test_id', 'payload': {'headers': []}}
		mock_service.users().messages().get().execute.return_value = expected_message

		mock_creds = Mock()
		mock_pickle.loads.return_value = mock_creds
		oauth_token = base64.b64encode(b'test_token').decode('utf-8')
		notifier = GmailNotifier(oauth_token=oauth_token)

		result = notifier.get_unread_family_package_emails()

		assert result == expected_message
		# Check that get was called with correct parameters
		calls = mock_service.users().messages().get.call_args_list
		assert len(calls) > 0
		assert calls[-1] == ((), {'userId': 'me', 'id': 'test_id'})

	@patch('src.gmail_notifier.build')
	@patch('src.gmail_notifier.pickle')
	def test_get_unread_emails_returns_all_pages_oldest_first(self, mock_pickle, mock_build):
		"""Test that get_unread_emails follows the pages and returns the oldest email first."""
		mock_service = Mock()
		mock_build.return_value = mock_service
		mock_service.users().messages().list().execute.side_effect = [
			{'messages': [{'id': 'newest'}, {'id': 'middle'}], 'nextPageToken': 'page2'},
			{'messages': [{'id': 'oldest'}]},
		]
		mock_service.users().messages().get.side_effect = lambda userId, id: Mock(  # noqa: N803
			execute=Mock(return_value={'id': id})
		)
		notifier = GmailNotifier(oauth_token=base64.b64encode(b'test_token').decode('utf-8'))

		result = notifier.get_unread_emails('Family/臨海セミナー入退室連絡')

		assert [m['id'] for m in result] == ['oldest', 'middle', 'newest']
		query = 'label:"Family/臨海セミナー入退室連絡" is:unread'
		assert mock_service.users().messages().list.call_args_list[-2:] == [
			call(userId='me', q=query, pageToken=None),
			call(userId='me', q=query, pageToken='page2'),
		]

	@patch('src.gmail_notifier.build')
	@patch('src.gmail_notifier.pickle')
	def test_get_unread_emails_without_messages(self, mock_pickle, mock_build):
		"""Test that get_unread_emails returns an empty list when nothing is unread."""
		mock_service = Mock()
		mock_build.return_value = mock_service
		mock_service.users().messages().list().execute.return_value = {'resultSizeEstimate': 0}
		notifier = GmailNotifier(oauth_token=base64.b64encode(b'test_token').decode('utf-8'))

		assert notifier.get_unread_emails('label') == []

	def test_extract_email_content(self):
		"""Test extract_email_content method."""
		message = {
			'id': 'test_id',
			'payload': {
				'headers': [
					{'name': 'Subject', 'value': 'Test Subject'},
					{'name': 'From', 'value': 'test@example.com'},
				],
				'body': {'data': base64.urlsafe_b64encode(b'Test body content').decode()},
			},
		}

		notifier = GmailNotifier.__new__(GmailNotifier)
		result = notifier.extract_email_content(message)

		assert result['id'] == 'test_id'
		assert result['subject'] == 'Test Subject'
		assert result['from'] == 'test@example.com'
		assert result['body'] == 'Test body content'

	def test_extract_body_with_parts(self):
		"""Test _extract_body with multipart message."""
		payload = {
			'parts': [
				{'mimeType': 'text/plain', 'body': {'data': base64.urlsafe_b64encode(b'Part 1').decode()}},
				{'mimeType': 'text/html', 'body': {'data': base64.urlsafe_b64encode(b'<html>Part 2</html>').decode()}},
				{'mimeType': 'text/plain', 'body': {'data': base64.urlsafe_b64encode(b' Part 3').decode()}},
			]
		}

		notifier = GmailNotifier.__new__(GmailNotifier)
		result = notifier._extract_body(payload)

		assert result == 'Part 1 Part 3'

	@patch('src.gmail_notifier.build')
	@patch('src.gmail_notifier.pickle')
	def test_mark_as_read(self, mock_pickle, mock_build):
		"""Test mark_as_read method."""
		mock_service = Mock()
		mock_build.return_value = mock_service

		mock_creds = Mock()
		mock_pickle.loads.return_value = mock_creds
		oauth_token = base64.b64encode(b'test_token').decode('utf-8')
		notifier = GmailNotifier(oauth_token=oauth_token)

		notifier.mark_as_read('test_id')

		# Check that modify was called with correct parameters
		calls = mock_service.users().messages().modify.call_args_list
		assert len(calls) > 0
		assert calls[-1] == ((), {'userId': 'me', 'id': 'test_id', 'body': {'removeLabelIds': ['UNREAD']}})


class TestLineNotifier:
	"""Tests for LineNotifier class."""

	def test_init(self):
		"""Test LineNotifier initialization."""
		notifier = LineNotifier('test_token', 'test_user_id')
		assert notifier.channel_access_token == 'test_token'
		assert notifier.user_id == 'test_user_id'

	@responses.activate
	def test_send_notification(self):
		"""Test send_notification method."""
		responses.add(responses.POST, 'https://api.line.me/v2/bot/message/push', json={'message': 'ok'}, status=200)

		notifier = LineNotifier('test_token', 'test_user_id')
		email_content = {'id': 'test_id', 'subject': 'Test Subject', 'from': 'test@example.com', 'body': 'Test body'}

		notifier.send_notification(email_content)

		assert len(responses.calls) == 1
		request = responses.calls[0].request
		assert request.headers['Authorization'] == 'Bearer test_token'
		assert request.headers['Content-Type'] == 'application/json'

		body_str = request.body.decode('utf-8') if isinstance(request.body, bytes) else request.body
		body = json.loads(body_str) if body_str else {}
		assert body['to'] == 'test_user_id'
		assert len(body['messages']) == 1
		assert body['messages'][0]['type'] == 'text'
		assert 'Test Subject' in body['messages'][0]['text']
		assert 'test@example.com' in body['messages'][0]['text']
		assert 'Test body' in body['messages'][0]['text']

	@responses.activate
	def test_send_notification_default_message_is_unchanged(self):
		"""Test the exact text of the scheduled notification, which must not change."""
		responses.add(responses.POST, 'https://api.line.me/v2/bot/message/push', json={}, status=200)
		email_content = {'id': 'test_id', 'subject': 'Test Subject', 'from': 'test@example.com', 'body': 'Test body'}

		with patch('src.gmail_notifier.requests.post', wraps=requests.post) as mock_post:
			LineNotifier('test_token', 'test_user_id').send_notification(email_content)

		assert json.loads(responses.calls[0].request.body or '')['messages'][0]['text'] == (
			'📧 新着メール (お荷物滞留お知らせ)\n\n件名: Test Subject\n差出人: test@example.com\n\n本文:\nTest body'
		)
		# The scheduled run sets no timeout, as before.
		assert mock_post.call_args.kwargs['timeout'] is None

	@responses.activate
	def test_send_notification_with_title_and_timeout(self):
		"""Test that the title and the timeout can be set for other kinds of emails."""
		responses.add(responses.POST, 'https://api.line.me/v2/bot/message/push', json={}, status=200)
		email_content = {'id': 'test_id', 'subject': 'S', 'from': 'F', 'body': 'B'}

		with patch('src.gmail_notifier.requests.post', wraps=requests.post) as mock_post:
			LineNotifier('test_token', 'test_user_id', timeout=30).send_notification(email_content, title='別の種類')

		assert json.loads(responses.calls[0].request.body or '')['messages'][0]['text'].startswith(
			'📧 新着メール (別の種類)\n\n'
		)
		assert mock_post.call_args.kwargs['timeout'] == 30


class TestMainErrorOutput:
	"""Tests for the error output of main."""

	def test_failure_writes_one_line_error_output(self, tmp_path):
		"""Test that a failure writes its summary as a single-line step output."""
		output_file = tmp_path / 'github_output'
		error = RuntimeError('first line\nstatus=success')
		with (
			patch.dict('os.environ', {'GITHUB_OUTPUT': str(output_file)}, clear=True),
			patch('src.gmail_notifier.AppConfig.from_env', side_effect=error),
			pytest.raises(RuntimeError),
		):
			main()

		assert output_file.read_text().splitlines() == [
			'status=failed',
			'error=RuntimeError: first line status=success',
		]
