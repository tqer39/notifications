"""Tests for gmail_notifier module."""

import base64
import json
import pickle
from unittest.mock import Mock, patch

import pytest
import responses
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials

from src.gmail_notifier import GmailNotifier, LineNotifier, SlackNotifier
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


class TestSlackNotifier:
	"""Tests for SlackNotifier class."""

	def test_init(self):
		"""Test SlackNotifier initialization."""
		notifier = SlackNotifier('test_token', 'test_channel')
		assert notifier.bot_token == 'test_token'
		assert notifier.channel_id == 'test_channel'

	@responses.activate
	def test_send_error_notification_success(self):
		"""Test send_error_notification with successful response."""
		responses.add(responses.POST, 'https://slack.com/api/chat.postMessage', json={'ok': True}, status=200)

		notifier = SlackNotifier('test_token', 'test_channel')
		notifier.send_error_notification('Test error message')

		assert len(responses.calls) == 1
		request = responses.calls[0].request
		assert request.headers['Authorization'] == 'Bearer test_token'

		body_str = request.body.decode('utf-8') if isinstance(request.body, bytes) else request.body
		body = json.loads(body_str) if body_str else {}
		assert body['channel'] == 'test_channel'
		assert 'Test error message' in body['text']
		assert body['mrkdwn'] is True

	@responses.activate
	def test_send_error_notification_failure(self):
		"""Test send_error_notification with failed response."""
		responses.add(
			responses.POST,
			'https://slack.com/api/chat.postMessage',
			json={'ok': False, 'error': 'invalid_auth'},
			status=200,
		)

		notifier = SlackNotifier('test_token', 'test_channel')
		notifier.send_error_notification('Test error message')

		assert len(responses.calls) == 1
