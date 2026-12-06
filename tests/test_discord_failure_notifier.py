"""Tests for discord_failure_notifier module."""

import io
import os
import urllib.error
from typing import Any
from unittest.mock import patch

import pytest

from src import discord_failure_notifier as notifier

WEBHOOK_URL = 'https://discord.com/api/webhooks/123/secret-token'
RUN_URL = 'https://github.com/test-user/test-repo/actions/runs/987'
RUNS_PATH = '/repos/test-user/test-repo/actions/workflows/gmail-to-line-notification.yml/runs'
JOBS_PATH = '/repos/test-user/test-repo/actions/runs/987/attempts/1/jobs'

ENV = {
	'DISCORD_WEBHOOK_URL': WEBHOOK_URL,
	'GITHUB_TOKEN': 'gh-token',
	'GITHUB_REPOSITORY': 'test-user/test-repo',
	'GITHUB_RUN_ID': '987',
	'GITHUB_RUN_ATTEMPT': '1',
	'GITHUB_REF_NAME': 'main',
	'GITHUB_WORKFLOW_REF': 'test-user/test-repo/.github/workflows/gmail-to-line-notification.yml@refs/heads/main',
	'ERROR_SUMMARY': 'ValueError: Failed to refresh token',
}


class FakeApi:
	"""Stand-in for _request_json that serves GitHub responses and records Discord posts."""

	def __init__(self, previous_failures: int, last_success: str | None = '2026-12-01T03:00:00Z'):
		self.previous_failures = previous_failures
		self.last_success = last_success
		self.github_calls: list[str] = []
		self.discord_posts: list[dict[str, Any]] = []

	def __call__(self, url: str, headers: dict[str, str], payload: dict[str, Any] | None = None) -> Any:
		if url == WEBHOOK_URL:
			assert payload is not None
			self.discord_posts.append(payload)
			return None
		assert headers['Authorization'] == 'Bearer gh-token'
		self.github_calls.append(url)
		if JOBS_PATH in url:
			steps = [
				{'name': 'Checkout repository', 'conclusion': 'success'},
				{'name': 'Check Gmail and notify to LINE', 'conclusion': 'failure'},
			]
			return {'jobs': [{'steps': steps}]}
		assert RUNS_PATH in url
		if 'status=success' in url:
			runs = [{'created_at': self.last_success}] if self.last_success else []
			return {'total_count': len(runs), 'workflow_runs': runs}
		return {'total_count': self.previous_failures, 'workflow_runs': []}


def run_main(api: FakeApi, job_status: str, **env: str) -> None:
	"""Run main() with the fake API and a workflow-like environment."""
	with (
		patch.dict(os.environ, {**ENV, 'JOB_STATUS': job_status, **env}, clear=True),
		patch.object(notifier, '_request_json', api),
	):
		notifier.main()


class TestDecide:
	"""Tests for decide."""

	@pytest.mark.parametrize(
		('job_status', 'previous_failures', 'expected'),
		[
			# A single failure is not notified.
			('failure', 0, None),
			# The second consecutive failure is notified once.
			('failure', 1, 'failure'),
			# Then it stays silent while the failure continues...
			('failure', 2, None),
			('failure', 21, None),
			# ...except for a reminder every 21 runs.
			('failure', 22, 'failure'),
			('failure', 23, None),
			('failure', 43, 'failure'),
			# Unknown history must not hide a failure.
			('failure', None, 'failure'),
			# Recovery is notified only when the failure was notified.
			('success', 0, None),
			('success', 1, None),
			('success', 2, 'recovery'),
			('success', 950, 'recovery'),
			('success', None, None),
			('cancelled', 5, None),
		],
	)
	def test_decide(self, job_status: str, previous_failures: int | None, expected: str | None):
		"""Test which runs are notified."""
		assert notifier.decide(job_status, previous_failures) == expected


class TestCountPreviousFailures:
	"""Tests for count_previous_failures."""

	def test_counts_completed_runs_after_last_success(self):
		"""Test that only scheduled runs after the last success are counted."""
		api = FakeApi(previous_failures=3)
		with patch.object(notifier, '_request_json', api):
			count = notifier.count_previous_failures(
				'test-user/test-repo', 'gmail-to-line-notification.yml', 'main', 'gh-token'
			)

		assert count == 3
		assert len(api.github_calls) == 2
		for url in api.github_calls:
			assert 'branch=main' in url
			assert 'event=schedule' in url
		assert 'status=completed' in api.github_calls[1]
		assert 'created=%3E2026-12-01T03%3A00%3A00Z' in api.github_calls[1]

	def test_counts_all_completed_runs_without_success(self):
		"""Test that every completed run is counted when there is no successful run."""
		api = FakeApi(previous_failures=892, last_success=None)
		with patch.object(notifier, '_request_json', api):
			count = notifier.count_previous_failures(
				'test-user/test-repo', 'gmail-to-line-notification.yml', 'main', 'gh-token'
			)

		assert count == 892
		assert 'created=' not in api.github_calls[1]


class TestMessages:
	"""Tests for message building."""

	def test_failure_message(self):
		"""Test that the failure message has the streak, link, step and error."""
		message = notifier.build_failure_message(1, RUN_URL, 'Check Gmail and notify to LINE', 'ValueError: boom')
		assert '2 回連続で失敗' in message
		assert f'<{RUN_URL}>' in message
		assert '失敗したステップ: Check Gmail and notify to LINE' in message
		assert 'エラー: `ValueError: boom`' in message

	def test_failure_message_without_details(self):
		"""Test that unknown details are left out."""
		message = notifier.build_failure_message(None, RUN_URL, None, '')
		assert '連続回数は取得できませんでした' in message
		assert '失敗したステップ' not in message
		assert 'エラー:' not in message

	def test_summarize_error(self):
		"""Test that the error is made one line, has no backticks and is truncated."""
		assert notifier.summarize_error('a\n  b `c`') == "a b 'c'"
		summary = notifier.summarize_error('x' * 1000)
		assert len(summary) == notifier.MAX_ERROR_LENGTH + 1
		assert summary.endswith('…')

	def test_recovery_message(self):
		"""Test that the recovery message has the streak and link."""
		message = notifier.build_recovery_message(950, RUN_URL)
		assert '復旧しました' in message
		assert '950 回連続で失敗' in message
		assert f'<{RUN_URL}>' in message


class TestSendDiscordMessage:
	"""Tests for send_discord_message."""

	def test_success(self):
		"""Test the request sent to Discord."""
		with patch.object(notifier, '_request_json', return_value=None) as mock_request:
			assert notifier.send_discord_message(WEBHOOK_URL, 'hello @everyone', 'test-user/test-repo') is True

		url, headers, payload = mock_request.call_args.args
		assert url == WEBHOOK_URL
		assert headers['User-Agent'].startswith('DiscordBot (')
		assert payload == {'content': 'hello @everyone', 'allowed_mentions': {'parse': []}}

	@pytest.mark.parametrize(
		'error',
		[
			urllib.error.HTTPError(WEBHOOK_URL, 404, 'Not Found', {}, io.BytesIO(b'')),  # type: ignore[arg-type]
			urllib.error.URLError(f'cannot connect to {WEBHOOK_URL}'),
		],
	)
	def test_failure_does_not_raise_or_leak_url(self, error: Exception, capsys: pytest.CaptureFixture[str]):
		"""Test that a Discord error is only a warning and never prints the webhook URL."""
		with patch.object(notifier, '_request_json', side_effect=error):
			assert notifier.send_discord_message(WEBHOOK_URL, 'hello', 'test-user/test-repo') is False

		output = capsys.readouterr().out
		assert '::warning::Failed to send Discord notification' in output
		assert 'secret-token' not in output


class TestRequestJson:
	"""Tests for _request_json."""

	def test_rejects_non_https_url(self):
		"""Test that only https URLs are requested."""
		with pytest.raises(ValueError, match='https'):
			notifier._request_json('file:///etc/passwd', {})

	def test_posts_json_and_decodes_response(self):
		"""Test that the payload is sent as JSON and the response is decoded."""
		with patch('urllib.request.urlopen') as mock_urlopen:
			mock_urlopen.return_value.__enter__.return_value.read.return_value = b'{"ok": true}'
			result = notifier._request_json('https://example.com/api', {'X-Test': '1'}, {'a': 1})

		request = mock_urlopen.call_args.args[0]
		assert request.get_method() == 'POST'
		assert request.data == b'{"a": 1}'
		assert result == {'ok': True}

	def test_empty_response(self):
		"""Test that an empty response (Discord returns 204) is None."""
		with patch('urllib.request.urlopen') as mock_urlopen:
			mock_urlopen.return_value.__enter__.return_value.read.return_value = b''
			assert notifier._request_json('https://example.com/api', {}) is None


class TestMain:
	"""Tests for main."""

	def test_missing_webhook_only_warns(self, capsys: pytest.CaptureFixture[str]):
		"""Test that an empty secret is a warning and nothing is requested."""
		api = FakeApi(previous_failures=1)
		run_main(api, 'failure', DISCORD_WEBHOOK_URL='')

		assert '::warning::DISCORD_WEBHOOK_URL is not set' in capsys.readouterr().out
		assert api.github_calls == []
		assert api.discord_posts == []

	def test_first_failure_is_silent(self):
		"""Test that a single failure is not notified."""
		api = FakeApi(previous_failures=0)
		run_main(api, 'failure')
		assert api.discord_posts == []

	def test_second_failure_is_notified(self, capsys: pytest.CaptureFixture[str]):
		"""Test that the second consecutive failure is notified with details."""
		api = FakeApi(previous_failures=1)
		run_main(api, 'failure')

		assert len(api.discord_posts) == 1
		content = api.discord_posts[0]['content']
		assert '2 回連続で失敗' in content
		assert f'<{RUN_URL}>' in content
		assert 'Check Gmail and notify to LINE' in content
		assert 'ValueError: Failed to refresh token' in content
		assert 'secret-token' not in capsys.readouterr().out

	def test_continued_failure_is_silent(self):
		"""Test that it stays silent while the failure continues."""
		api = FakeApi(previous_failures=5)
		run_main(api, 'failure')
		assert api.discord_posts == []

	def test_recovery_is_notified(self):
		"""Test that a success after repeated failures is notified."""
		api = FakeApi(previous_failures=4)
		run_main(api, 'success')

		assert len(api.discord_posts) == 1
		assert '復旧しました' in api.discord_posts[0]['content']
		assert '4 回連続で失敗' in api.discord_posts[0]['content']

	def test_success_after_success_is_silent(self):
		"""Test that a normal success is not notified."""
		api = FakeApi(previous_failures=0)
		run_main(api, 'success')
		assert api.discord_posts == []

	def test_failure_is_notified_when_history_is_unavailable(self, capsys: pytest.CaptureFixture[str]):
		"""Test that a failure is notified when the GitHub API fails."""

		def broken_api(url: str, headers: dict[str, str], payload: dict[str, Any] | None = None) -> Any:
			if url == WEBHOOK_URL:
				posts.append(payload)
				return None
			raise urllib.error.HTTPError(url, 403, 'Forbidden', {}, io.BytesIO(b''))  # type: ignore[arg-type]

		posts: list[Any] = []
		with (
			patch.dict(os.environ, {**ENV, 'JOB_STATUS': 'failure'}, clear=True),
			patch.object(notifier, '_request_json', broken_api),
		):
			notifier.main()

		assert len(posts) == 1
		assert '連続回数は取得できませんでした' in posts[0]['content']
		assert '失敗したステップ' not in posts[0]['content']
		output = capsys.readouterr().out
		assert '::warning::Failed to get the workflow run history' in output
		assert '::warning::Failed to get the failed step' in output
