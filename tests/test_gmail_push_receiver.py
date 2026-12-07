"""Tests for gmail_push_receiver module."""

import base64
import io
import json
import threading
import traceback
from http.server import HTTPServer
from unittest.mock import Mock, patch

import pytest
import requests
import responses

from src import gmail_push_receiver
from src.gmail_notifier import GmailNotifier, LineNotifier
from src.gmail_push_receiver import PushHandler, get_notifiers, notify_unread_emails

LINE_URL = 'https://api.line.me/v2/bot/message/push'


def make_message(msg_id: str, subject: str = 'Subject', body: str | None = 'Body', snippet: str = '') -> dict:
	"""Build a Gmail message as returned by messages.get."""
	data = {'data': base64.urlsafe_b64encode(body.encode()).decode()} if body is not None else {}
	return {
		'id': msg_id,
		'snippet': snippet,
		'payload': {
			'headers': [{'name': 'Subject', 'value': subject}, {'name': 'From', 'value': 'sender@example.com'}],
			'body': data,
		},
	}


def make_gmail(messages: list[dict]) -> Mock:
	"""Build a Gmail client that returns the given unread emails and uses the real content extraction."""
	gmail = Mock(spec=GmailNotifier)
	gmail.service = Mock()
	gmail.get_unread_emails.return_value = messages
	gmail.extract_email_content.side_effect = GmailNotifier.__new__(GmailNotifier).extract_email_content
	return gmail


def read_ids(gmail: Mock) -> list[str]:
	"""Return the IDs of the emails that were marked as read, in order."""
	calls = gmail.service.users().messages().modify.call_args_list
	assert all(c.kwargs['body'] == {'removeLabelIds': ['UNREAD']} and c.kwargs['userId'] == 'me' for c in calls)
	return [c.kwargs['id'] for c in calls]


SECRET = 'refresh-token-value'


class LeakyError(Exception):
	"""An exception whose message contains a secret, like a RefreshError of google-auth can."""

	def __init__(self) -> None:
		super().__init__(f'invalid_grant: {{"refresh_token": "{SECRET}"}}')


class TestNotifyUnreadEmails:
	"""Tests for notify_unread_emails."""

	def test_no_unread_emails(self):
		"""Test that nothing is sent when there is no unread email."""
		gmail = make_gmail([])
		line = Mock(spec=LineNotifier)

		assert notify_unread_emails(gmail, line) == 0

		gmail.get_unread_emails.assert_called_once_with('Family/臨海セミナー入退室連絡')
		line.send_notification.assert_not_called()
		assert read_ids(gmail) == []

	def test_all_unread_emails_are_sent_and_marked_as_read(self):
		"""Test that one push sends every unread email, in order, and marks each as read."""
		gmail = make_gmail([make_message('m1', subject='入室'), make_message('m2', subject='退室')])
		line = Mock(spec=LineNotifier)

		assert notify_unread_emails(gmail, line) == 0

		assert [c.args[0]['subject'] for c in line.send_notification.call_args_list] == ['入室', '退室']
		assert all(c.kwargs == {'title': '臨海セミナー入退室連絡'} for c in line.send_notification.call_args_list)
		assert read_ids(gmail) == ['m1', 'm2']

	def test_failed_email_stays_unread_and_others_are_still_sent(self):
		"""Test that an email that LINE rejected is not marked as read, and the rest is processed."""
		gmail = make_gmail([make_message('m1'), make_message('m2'), make_message('m3')])
		line = Mock(spec=LineNotifier)
		line.send_notification.side_effect = [None, requests.HTTPError('500 Server Error'), None]

		assert notify_unread_emails(gmail, line) == 1

		assert line.send_notification.call_count == 3
		assert read_ids(gmail) == ['m1', 'm3']

	def test_plain_text_part_kept_as_attachment_is_sent_with_snippet(self):
		"""Test that a text/plain part without inline data does not stop the notification."""
		message = make_message('m1', subject='入室', snippet='要約')
		message['payload']['parts'] = [{'mimeType': 'text/plain', 'body': {'attachmentId': 'a'}}]
		gmail = make_gmail([message])
		line = Mock(spec=LineNotifier)

		assert notify_unread_emails(gmail, line) == 0

		content = line.send_notification.call_args.args[0]
		assert (content['subject'], content['from'], content['body']) == ('入室', 'sender@example.com', '要約')
		assert read_ids(gmail) == ['m1']

	def test_email_that_cannot_be_read_counts_as_failed(self):
		"""Test that an email with an unexpected layout is neither sent nor marked as read."""
		broken = {'id': 'm1'}
		gmail = make_gmail([broken, make_message('m2')])
		line = Mock(spec=LineNotifier)

		assert notify_unread_emails(gmail, line) == 1

		assert line.send_notification.call_count == 1
		assert read_ids(gmail) == ['m2']

	def test_snippet_is_sent_when_no_plain_text_body_is_found(self):
		"""Test that Gmail's summary replaces the body when the email has no plain text part."""
		gmail = make_gmail([make_message('m1', body=None, snippet='10:00 に入室しました &amp; 検温済み')])
		line = Mock(spec=LineNotifier)

		notify_unread_emails(gmail, line)

		assert line.send_notification.call_args.args[0]['body'] == '10:00 に入室しました & 検温済み'

	def test_body_is_kept_when_found(self):
		"""Test that the body is sent as it is when the email has one."""
		gmail = make_gmail([make_message('m1', body='本文', snippet='要約')])
		line = Mock(spec=LineNotifier)

		notify_unread_emails(gmail, line)

		assert line.send_notification.call_args.args[0]['body'] == '本文'

	def test_email_stays_sent_when_it_cannot_be_marked_as_read(self, capsys):
		"""Test that a failure to mark as read is logged and does not ask Pub/Sub to retry."""
		gmail = make_gmail([make_message('m1')])
		gmail.service.users().messages().modify().execute.side_effect = LeakyError()
		line = Mock(spec=LineNotifier)

		assert notify_unread_emails(gmail, line) == 0

		captured = capsys.readouterr()
		assert 'Failed to mark email m1 as read: stage=mark_read type=LeakyError' in captured.out
		assert SECRET not in captured.out + captured.err

	def test_exception_message_is_not_printed(self, capsys):
		"""Test that a failed email is logged with the stage and the type, without the message."""
		gmail = make_gmail([make_message('m1'), {'id': 'm2'}])
		line = Mock(spec=LineNotifier)
		line.send_notification.side_effect = LeakyError()

		assert notify_unread_emails(gmail, line) == 2

		captured = capsys.readouterr()
		assert 'Failed to notify email m1: stage=line_send type=LeakyError' in captured.out
		assert 'Failed to notify email m2: stage=read_email type=KeyError' in captured.out
		assert SECRET not in captured.out + captured.err

	def test_email_text_is_not_printed(self, capsys):
		"""Test that the subject and the body do not reach the logs."""
		gmail = make_gmail([make_message('m1', subject='secret-subject', body='secret-body')])
		line = Mock(spec=LineNotifier)
		line.send_notification.side_effect = requests.HTTPError('500 Server Error')

		notify_unread_emails(gmail, line)

		output = capsys.readouterr().out
		assert 'm1' in output
		assert 'secret-subject' not in output
		assert 'secret-body' not in output

	@responses.activate
	def test_line_message_uses_the_rinkai_title(self):
		"""Test the text that the real LineNotifier sends for this label."""
		responses.add(responses.POST, LINE_URL, json={}, status=200)
		gmail = make_gmail([make_message('m1', subject='入退室連絡', body='入室しました')])

		assert notify_unread_emails(gmail, LineNotifier('token', 'user')) == 0

		message = json.loads(responses.calls[0].request.body or '')['messages'][0]['text']
		assert message == (
			'📧 新着メール (臨海セミナー入退室連絡)\n\n'
			'件名: 入退室連絡\n差出人: sender@example.com\n\n本文:\n入室しました'
		)


@pytest.fixture
def push_url():
	"""Run the handler on a local port and return its URL."""
	server = HTTPServer(('127.0.0.1', 0), PushHandler)
	thread = threading.Thread(target=server.serve_forever)
	thread.start()
	yield f'http://127.0.0.1:{server.server_port}'
	server.shutdown()
	server.server_close()
	thread.join()


class TestPushHandler:
	"""Tests for the HTTP endpoint."""

	def post(self, url: str, failed: int | Exception) -> tuple[requests.Response, Mock]:
		"""Post a push while the notifiers and the processing are replaced."""
		with (
			patch('src.gmail_push_receiver.get_notifiers', return_value=('gmail', 'line')),
			patch('src.gmail_push_receiver.notify_unread_emails', side_effect=[failed]) as mock_notify,
		):
			response = requests.post(url, json={'message': {'data': 'e30=', 'messageId': '1'}}, timeout=5)
		return response, mock_notify

	def test_success_returns_2xx(self, push_url):
		"""Test that a processed push is acknowledged."""
		response, mock_notify = self.post(push_url, 0)

		assert response.status_code == 204
		mock_notify.assert_called_once_with('gmail', 'line')

	def test_failed_email_returns_500(self, push_url):
		"""Test that Pub/Sub is asked to retry when an email could not be sent."""
		response, _ = self.post(push_url, 1)

		assert response.status_code == 500

	def test_error_returns_500(self, push_url):
		"""Test that Pub/Sub is asked to retry when Gmail could not be read."""
		response, _ = self.post(push_url, RuntimeError('boom'))

		assert response.status_code == 500

	def test_other_path_returns_404(self, push_url):
		"""Test that only the root path triggers the processing."""
		response, mock_notify = self.post(f'{push_url}/other', 0)

		assert response.status_code == 404
		mock_notify.assert_not_called()

	def test_exception_message_is_not_printed(self, push_url, capsys):
		"""Test that an error of the Gmail search is logged with the stage and the type only."""
		gmail = make_gmail([])
		gmail.get_unread_emails.side_effect = LeakyError()
		with patch('src.gmail_push_receiver.get_notifiers', return_value=(gmail, Mock(spec=LineNotifier))):
			response = requests.post(push_url, json={}, timeout=5)

		assert response.status_code == 500
		captured = capsys.readouterr()
		assert 'Error handling push: stage=gmail_list type=LeakyError' in captured.out
		assert SECRET not in captured.out + captured.err

	def test_token_error_message_is_not_printed(self, push_url, capsys):
		"""Test that a failed token refresh at the first request does not print the error message."""
		with patch('src.gmail_push_receiver.get_notifiers', side_effect=LeakyError()):
			response = requests.post(push_url, json={}, timeout=5)

		assert response.status_code == 500
		captured = capsys.readouterr()
		assert 'Error handling push: stage=init type=LeakyError' in captured.out
		assert SECRET not in captured.out + captured.err

	def test_failed_response_is_not_chained_to_the_handled_exception(self, capsys):
		"""Test that an error while answering does not carry the handled exception, which would print its message."""
		handler = PushHandler.__new__(PushHandler)
		handler.path = '/'
		handler.headers = {}  # type: ignore[assignment]
		handler.rfile = io.BytesIO()

		with (
			patch('src.gmail_push_receiver.get_notifiers', side_effect=LeakyError()),
			patch.object(handler, '_respond', side_effect=BrokenPipeError()) as mock_respond,
			pytest.raises(BrokenPipeError) as error_info,
		):
			handler.do_POST()

		mock_respond.assert_called_once_with(500)
		assert error_info.value.__context__ is None
		assert SECRET not in ''.join(traceback.format_exception(error_info.value))
		assert SECRET not in capsys.readouterr().out

	def test_broken_secret_returns_500(self, push_url, monkeypatch):
		"""Test that a missing secret fails the request and does not stop the server."""
		monkeypatch.setattr(gmail_push_receiver, '_notifiers', None)
		monkeypatch.delenv('LINE_CHANNEL_ACCESS_TOKEN', raising=False)

		assert requests.post(push_url, json={}, timeout=5).status_code == 500
		assert requests.post(push_url, json={}, timeout=5).status_code == 500


class TestGetNotifiers:
	"""Tests for get_notifiers."""

	def test_clients_are_created_once_from_env(self, monkeypatch):
		"""Test that the clients use the production variables and are reused."""
		monkeypatch.setattr(gmail_push_receiver, '_notifiers', None)
		monkeypatch.setenv('GOOGLE_OAUTH_TOKEN', 'oauth-token')
		monkeypatch.setenv('LINE_CHANNEL_ACCESS_TOKEN', 'line-token')
		monkeypatch.setenv('LINE_USER_ID', 'line-user')

		with patch('src.gmail_push_receiver.GmailNotifier') as mock_gmail:
			gmail, line = get_notifiers()
			assert get_notifiers() == (gmail, line)

		mock_gmail.assert_called_once_with(oauth_token='oauth-token')
		assert (line.channel_access_token, line.user_id, line.timeout) == ('line-token', 'line-user', 30)
