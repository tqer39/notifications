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

		expiration = renew_watch(service, TOPIC, 'Label_1')

		assert service.users().watch.call_args.kwargs == {
			'userId': 'me',
			'body': {'topicName': TOPIC, 'labelIds': ['Label_1'], 'labelFilterBehavior': 'include'},
		}
		assert expiration == datetime(2026, 1, 1, tzinfo=UTC)


SECRET = 'refresh-token-value'


class LeakyError(Exception):
	"""An exception whose message contains a secret, like a RefreshError of google-auth can."""

	def __init__(self) -> None:
		super().__init__(f'invalid_grant: {{"refresh_token": "{SECRET}"}}')


@pytest.fixture
def output_file(monkeypatch, tmp_path):
	"""Set the variables of a run and return the GITHUB_OUTPUT file."""
	path = tmp_path / 'github_output'
	monkeypatch.setenv('GMAIL_PUSH_TOPIC', TOPIC)
	monkeypatch.setenv('GOOGLE_OAUTH_TOKEN', 'oauth-token')
	monkeypatch.setenv('GITHUB_OUTPUT', str(path))
	return path


class TestMain:
	"""Tests for main."""

	def test_success(self, output_file, capsys):
		"""Test that the watch is renewed for the label, with the topic from the environment."""
		service = make_service()

		with patch('src.gmail_watch.GmailNotifier') as mock_gmail:
			mock_gmail.return_value.service = service
			main()

		mock_gmail.assert_called_once_with(oauth_token='oauth-token')
		assert service.users().watch.call_args.kwargs['body'] == {
			'topicName': TOPIC,
			'labelIds': ['Label_1'],
			'labelFilterBehavior': 'include',
		}
		assert '2026-01-01T00:00:00+00:00' in capsys.readouterr().out
		assert not output_file.exists()

	@pytest.mark.parametrize(
		('stage', 'break_it'),
		[
			('gmail_auth', lambda mock_gmail, service: setattr(mock_gmail, 'side_effect', LeakyError())),
			(
				'label_lookup',
				lambda mock_gmail, service: setattr(
					service.users().labels().list().execute, 'side_effect', LeakyError()
				),
			),
			(
				'watch_call',
				lambda mock_gmail, service: setattr(service.users().watch().execute, 'side_effect', LeakyError()),
			),
		],
	)
	def test_failure_reports_only_the_stage_and_the_type(self, output_file, capsys, stage, break_it):
		"""Test that the message of the exception reaches neither the log, the output nor a traceback."""
		service = make_service()

		with patch('src.gmail_watch.GmailNotifier') as mock_gmail:
			mock_gmail.return_value.service = service
			break_it(mock_gmail, service)
			# SystemExit prints no traceback, unlike raising the exception again.
			with pytest.raises(SystemExit) as exit_info:
				main()

		assert exit_info.value.code == 1
		captured = capsys.readouterr()
		assert captured.out == f'Error renewing Gmail watch: stage={stage} type=LeakyError\n'
		assert captured.err == ''
		assert output_file.read_text() == f'error=stage={stage} type=LeakyError\n'
		assert SECRET not in captured.out + captured.err + output_file.read_text()

	def test_broken_output_file_does_not_print_the_exception_message(self, monkeypatch, tmp_path, capsys):
		"""Test that a failure to write GITHUB_OUTPUT does not print the first exception in a chained traceback."""
		monkeypatch.setenv('GMAIL_PUSH_TOPIC', TOPIC)
		monkeypatch.setenv('GITHUB_OUTPUT', str(tmp_path / 'missing-directory' / 'github_output'))

		with patch('src.gmail_watch.GmailNotifier', side_effect=LeakyError()), pytest.raises(SystemExit) as exit_info:
			main()

		assert exit_info.value.code == 1
		captured = capsys.readouterr()
		assert captured.out == (
			'Error renewing Gmail watch: stage=gmail_auth type=LeakyError\n'
			'Error writing GITHUB_OUTPUT: type=FileNotFoundError\n'
		)
		assert captured.err == ''

	def test_missing_label_fails(self, output_file):
		"""Test that a label that does not exist fails the run, so that no unfiltered watch is started."""
		service = make_service(labels=[])

		with patch('src.gmail_watch.GmailNotifier') as mock_gmail, pytest.raises(SystemExit):
			mock_gmail.return_value.service = service
			main()

		service.users().watch.assert_called_once_with()  # only the call of make_service
		assert output_file.read_text() == 'error=stage=label_lookup type=ValueError\n'

	def test_missing_topic_fails_before_calling_gmail(self, output_file, monkeypatch):
		"""Test that the topic is required."""
		monkeypatch.delenv('GMAIL_PUSH_TOPIC')

		with patch('src.gmail_watch.GmailNotifier') as mock_gmail, pytest.raises(SystemExit):
			main()

		mock_gmail.assert_not_called()
		assert output_file.read_text() == 'error=stage=config type=ValueError\n'
