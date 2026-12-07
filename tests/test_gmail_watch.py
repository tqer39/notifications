"""Tests for gmail_watch module."""

from datetime import UTC, datetime
from unittest.mock import Mock, patch

import pytest

from src.gmail_watch import find_label_id, main, renew_watch

TOPIC = 'projects/test-project/topics/test-topic'
LABEL = 'Family/臨海セミナー入退室連絡'


def make_service(labels: list[dict] | None = None) -> Mock:
	"""Build a Gmail API service with the given labels."""
	service = Mock()
	if labels is None:
		labels = [{'id': 'INBOX', 'name': 'INBOX'}, {'id': 'Label_1', 'name': LABEL}]
	service.users().labels().list().execute.return_value = {'labels': labels}
	service.users().watch().execute.return_value = {'historyId': '1', 'expiration': '1767225600000'}
	return service


class TestFindLabelId:
	"""Tests for find_label_id."""

	def test_returns_the_id_of_the_label(self):
		"""Test that the label name is resolved to its ID."""
		assert find_label_id(make_service(), LABEL) == 'Label_1'

	def test_missing_label_fails(self):
		"""Test that a label that does not exist is an error, so that no unfiltered watch is started."""
		with pytest.raises(ValueError, match='Gmail label not found'):
			find_label_id(make_service(labels=[{'id': 'INBOX', 'name': 'INBOX'}]), LABEL)


class TestRenewWatch:
	"""Tests for renew_watch."""

	def test_watch_is_limited_to_the_label(self):
		"""Test the request sent to users.watch and the returned expiration."""
		service = make_service()

		expiration = renew_watch(service, TOPIC, LABEL)

		assert service.users().watch.call_args.kwargs == {
			'userId': 'me',
			'body': {'topicName': TOPIC, 'labelIds': ['Label_1'], 'labelFilterBehavior': 'include'},
		}
		assert expiration == datetime(2026, 1, 1, tzinfo=UTC)


class TestMain:
	"""Tests for main."""

	def test_success(self, monkeypatch, tmp_path, capsys):
		"""Test that the watch is renewed with the topic from the environment."""
		output_file = tmp_path / 'github_output'
		monkeypatch.setenv('GMAIL_PUSH_TOPIC', TOPIC)
		monkeypatch.setenv('GOOGLE_OAUTH_TOKEN', 'oauth-token')
		monkeypatch.setenv('GITHUB_OUTPUT', str(output_file))
		service = make_service()

		with patch('src.gmail_watch.GmailNotifier') as mock_gmail:
			mock_gmail.return_value.service = service
			main()

		mock_gmail.assert_called_once_with(oauth_token='oauth-token')
		assert service.users().watch.call_args.kwargs['body']['topicName'] == TOPIC
		assert '2026-01-01T00:00:00+00:00' in capsys.readouterr().out
		assert not output_file.exists()

	def test_failure_writes_one_line_error_output(self, monkeypatch, tmp_path):
		"""Test that a failure is passed to the Discord notification as one line and fails the run."""
		output_file = tmp_path / 'github_output'
		monkeypatch.setenv('GMAIL_PUSH_TOPIC', TOPIC)
		monkeypatch.setenv('GITHUB_OUTPUT', str(output_file))

		with (
			patch('src.gmail_watch.GmailNotifier', side_effect=ValueError('first line\nstatus=success')),
			pytest.raises(ValueError),
		):
			main()

		assert output_file.read_text() == 'error=ValueError: first line status=success\n'

	def test_missing_topic_fails_before_calling_gmail(self, monkeypatch, tmp_path):
		"""Test that the topic is required."""
		monkeypatch.delenv('GMAIL_PUSH_TOPIC', raising=False)
		monkeypatch.setenv('GITHUB_OUTPUT', str(tmp_path / 'github_output'))

		with (
			patch('src.gmail_watch.GmailNotifier') as mock_gmail,
			pytest.raises(ValueError, match='GMAIL_PUSH_TOPIC is required'),
		):
			main()

		mock_gmail.assert_not_called()
