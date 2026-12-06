"""Tests for discord_failure_notifier module."""

import io
import os
import sys
import urllib.error
import urllib.parse
from typing import Any
from unittest.mock import Mock, patch

import pytest

from src import discord_failure_notifier as notifier

WEBHOOK_URL = 'https://discord.com/api/webhooks/123/secret-token'
RUN_URL = 'https://github.com/test-user/test-repo/actions/runs/987'
RUNS_PATH = '/repos/test-user/test-repo/actions/workflows/gmail-to-line-notification.yml/runs'
RUN_PATH = '/repos/test-user/test-repo/actions/runs/987'
CURRENT = 100

ENV = {
	'DISCORD_WEBHOOK_URL': WEBHOOK_URL,
	'GITHUB_TOKEN': 'gh-token',
	'GITHUB_REPOSITORY': 'test-user/test-repo',
	'GITHUB_RUN_ID': '987',
	'GITHUB_RUN_NUMBER': str(CURRENT),
	'GITHUB_RUN_ATTEMPT': '1',
	'GITHUB_REF_NAME': 'main',
	'GITHUB_WORKFLOW_REF': 'test-user/test-repo/.github/workflows/gmail-to-line-notification.yml@refs/heads/main',
	'ERROR_SUMMARY': 'ValueError: Failed to refresh token',
}


def history(*conclusions: str, start: int = CURRENT - 1) -> dict[int, str]:
	"""Build completed runs, newest first, with run numbers counting down from start."""
	return {start - i: conclusion for i, conclusion in enumerate(conclusions)}


class FakeApi:
	"""Stand-in for _request_json that serves GitHub responses and records Discord posts.

	Args:
		runs: Conclusion of each completed scheduled run by run number (the current run is added as in progress).
		attempts: Conclusion of each earlier attempt of the current run by attempt number.
	"""

	def __init__(self, runs: dict[int, str], attempts: dict[int, str] | None = None):
		self.runs: list[dict[str, Any]] = [
			{'run_number': n, 'status': 'completed', 'conclusion': c} for n, c in runs.items()
		]
		self.runs.append({'run_number': CURRENT, 'status': 'in_progress', 'conclusion': None})
		self.runs.sort(key=lambda run: run['run_number'], reverse=True)
		self.attempts = attempts or {}
		self.github_calls: list[str] = []
		self.discord_posts: list[dict[str, Any]] = []

	def __call__(self, url: str, headers: dict[str, str], payload: dict[str, Any] | None = None) -> Any:
		if url == WEBHOOK_URL:
			assert payload is not None
			self.discord_posts.append(payload)
			return None
		assert headers['Authorization'] == 'Bearer gh-token'
		self.github_calls.append(url)
		parsed = urllib.parse.urlparse(url)
		query = dict(urllib.parse.parse_qsl(parsed.query))
		if parsed.path.endswith('/jobs'):
			steps = [
				{'name': 'Checkout repository', 'conclusion': 'success'},
				{'name': 'Check Gmail and notify to LINE', 'conclusion': 'failure'},
			]
			return {'jobs': [{'steps': steps}]}
		if parsed.path.startswith(f'{RUN_PATH}/attempts/'):
			return {'conclusion': self.attempts[int(parsed.path.rsplit('/', 1)[-1])]}
		assert parsed.path == RUNS_PATH
		assert query['branch'] == 'main'
		assert query['event'] == 'schedule'
		per_page, page = int(query['per_page']), int(query['page'])
		return {'total_count': len(self.runs), 'workflow_runs': self.runs[(page - 1) * per_page : page * per_page]}

	@property
	def contents(self) -> list[str]:
		"""Return the text of the Discord posts."""
		return [post['content'] for post in self.discord_posts]


def run_main(api: FakeApi, result: str, **env: str) -> None:
	"""Run main() with the fake API and a workflow-like environment."""
	with (
		patch.dict(os.environ, {**ENV, 'JOB_RESULT': result, **env}, clear=True),
		patch.object(notifier, '_request_json', api),
	):
		notifier.main()


def run_cli(request_json: Any, *argv: str, **env: str) -> None:
	"""Run cli() with the given arguments, a stand-in for _request_json and a workflow-like environment."""
	with (
		patch.dict(os.environ, {**ENV, **env}, clear=True),
		patch.object(sys, 'argv', ['discord_failure_notifier', *argv]),
		patch.object(notifier, '_request_json', request_json),
	):
		notifier.cli()


class TestDecide:
	"""Tests for decide."""

	@pytest.mark.parametrize(
		('failed', 'previous_failures', 'previous_attempt_failed', 'expected'),
		[
			# A single failure is not notified.
			(True, 0, None, (None, 1)),
			# The second consecutive failure is notified once.
			(True, 1, None, ('failure', 2)),
			# Then it stays silent while the failure continues...
			(True, 2, None, (None, 3)),
			(True, 21, None, (None, 22)),
			# ...except for a reminder every 21 runs.
			(True, 22, None, ('failure', 23)),
			(True, 23, None, (None, 24)),
			(True, 43, None, ('failure', 44)),
			# Recovery is notified only when the failure was notified.
			(False, 0, None, (None, 0)),
			(False, 1, None, (None, 1)),
			(False, 2, None, ('recovery', 2)),
			(False, 950, None, ('recovery', 950)),
			# Re-run: the failed previous attempt of this run is part of the streak that ends.
			(False, 1, True, ('recovery', 2)),
			(False, 0, True, (None, 1)),
			# Re-run with the same result as the previous attempt: already judged.
			(True, 1, True, (None, 0)),
			(False, 2, False, (None, 0)),
			# Re-run of a successful run that now fails is judged like a new failure.
			(True, 1, False, ('failure', 2)),
		],
	)
	def test_decide(
		self,
		failed: bool,
		previous_failures: int,
		previous_attempt_failed: bool | None,
		expected: tuple[str | None, int],
	):
		"""Test which runs are notified."""
		assert notifier.decide(failed, previous_failures, previous_attempt_failed) == expected


class TestGetHistory:
	"""Tests for get_history."""

	def get(self, api: FakeApi, run_number: int = CURRENT) -> tuple[bool, int]:
		with patch.object(notifier, '_request_json', api):
			return notifier.get_history(
				'test-user/test-repo', 'gmail-to-line-notification.yml', 'main', run_number, 'gh-token'
			)

	def test_counts_failures_back_to_last_success(self):
		"""Test that older runs are counted back to the last success."""
		api = FakeApi(history('failure', 'failure', 'failure', 'success', 'failure'))
		assert self.get(api) == (True, 3)
		assert len(api.github_calls) == 1

	def test_cancelled_counts_as_failure(self):
		"""Test that a cancelled run (job timeout) is counted like a failure."""
		assert self.get(FakeApi(history('cancelled', 'failure', 'cancelled', 'success'))) == (True, 3)

	def test_follows_pages_without_success(self):
		"""Test that a long streak is counted across pages."""
		api = FakeApi(history(*['failure'] * 250, start=CURRENT - 1))
		assert self.get(api) == (True, 250)
		assert len(api.github_calls) == 3

	def test_newer_run_means_not_latest(self):
		"""Test that an old run sees that it is not the newest one."""
		api = FakeApi(history('failure', 'failure', 'success', start=CURRENT + 3))
		assert self.get(api) == (False, 0)

	def test_ignores_runs_newer_than_the_given_run(self):
		"""Test that only runs older than the given run are counted."""
		api = FakeApi(history('failure', 'failure', 'success', 'failure', start=CURRENT - 1))
		assert self.get(api, run_number=CURRENT - 2)[0] is False


class TestMessages:
	"""Tests for message building."""

	def test_failure_message(self):
		"""Test that the failure message has the streak, link, step and error."""
		message = notifier.build_failure_message(
			2, 'failure', RUN_URL, 'Check Gmail and notify to LINE', 'ValueError: boom'
		)
		assert '2 回連続で失敗' in message
		assert f'<{RUN_URL}>' in message
		assert '失敗したステップ: Check Gmail and notify to LINE' in message
		assert 'エラー: `ValueError: boom`' in message
		assert 'キャンセル' not in message

	def test_cancelled_message(self):
		"""Test that a cancelled run is described as such."""
		message = notifier.build_failure_message(2, 'cancelled', RUN_URL, None, '')
		assert '2 回連続で失敗' in message
		assert '今回の結果: キャンセル（タイムアウトを含む）' in message

	def test_failure_message_without_details(self):
		"""Test that unknown details are left out."""
		message = notifier.build_failure_message(None, 'failure', RUN_URL, None, '')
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
		with patch('urllib.request.build_opener') as mock_build_opener:
			mock_open = mock_build_opener.return_value.open
			mock_open.return_value.__enter__.return_value.read.return_value = b'{"ok": true}'
			result = notifier._request_json('https://example.com/api', {'X-Test': '1'}, {'a': 1})

		request = mock_open.call_args.args[0]
		assert request.get_method() == 'POST'
		assert request.data == b'{"a": 1}'
		assert result == {'ok': True}

	def test_empty_response(self):
		"""Test that an empty response (Discord returns 204) is None."""
		with patch('urllib.request.build_opener') as mock_build_opener:
			mock_build_opener.return_value.open.return_value.__enter__.return_value.read.return_value = b''
			assert notifier._request_json('https://example.com/api', {}) is None

	def test_redirects_are_refused(self):
		"""Test that a redirect is not followed, so credentials stay with the original host."""
		handler = notifier._NoRedirect()
		request = urllib.request.Request('https://example.com/api')
		assert handler.redirect_request(request, None, 302, 'Found', {}, 'http://other.example/') is None


class TestMain:
	"""Tests for main."""

	def test_missing_webhook_only_warns(self, capsys: pytest.CaptureFixture[str]):
		"""Test that an empty secret is a warning and nothing is requested."""
		api = FakeApi(history('failure'))
		run_main(api, 'failure', DISCORD_WEBHOOK_URL='')

		assert '::warning::DISCORD_WEBHOOK_URL is not set' in capsys.readouterr().out
		assert api.github_calls == []
		assert api.discord_posts == []

	def test_first_failure_is_silent(self):
		"""Test that a single failure is not notified."""
		api = FakeApi(history('success'))
		run_main(api, 'failure')
		assert api.discord_posts == []

	def test_second_failure_is_notified(self, capsys: pytest.CaptureFixture[str]):
		"""Test that the second consecutive failure is notified with details."""
		api = FakeApi(history('failure', 'success'))
		run_main(api, 'failure')

		assert len(api.contents) == 1
		assert '2 回連続で失敗' in api.contents[0]
		assert f'<{RUN_URL}>' in api.contents[0]
		assert 'Check Gmail and notify to LINE' in api.contents[0]
		assert 'ValueError: Failed to refresh token' in api.contents[0]
		assert 'secret-token' not in capsys.readouterr().out

	def test_continued_failure_is_silent(self):
		"""Test that it stays silent while the failure continues."""
		api = FakeApi(history(*['failure'] * 5, 'success'))
		run_main(api, 'failure')
		assert api.discord_posts == []

	def test_recovery_is_notified(self):
		"""Test that a success after repeated failures is notified."""
		api = FakeApi(history(*['failure'] * 4, 'success'))
		run_main(api, 'success')

		assert len(api.contents) == 1
		assert '復旧しました' in api.contents[0]
		assert '4 回連続で失敗' in api.contents[0]

	def test_success_after_success_is_silent(self):
		"""Test that a normal success is not notified."""
		api = FakeApi(history('success'))
		run_main(api, 'success')
		assert api.discord_posts == []

	def test_unexpected_result_only_warns(self, capsys: pytest.CaptureFixture[str]):
		"""Test that an unknown job result is not judged."""
		api = FakeApi(history('failure'))
		run_main(api, 'skipped')
		assert '::warning::Unexpected job result' in capsys.readouterr().out
		assert api.github_calls == []

	def test_failure_is_notified_when_history_is_unavailable(self, capsys: pytest.CaptureFixture[str]):
		"""Test that a failure is notified when the GitHub API fails."""

		def broken_api(url: str, headers: dict[str, str], payload: dict[str, Any] | None = None) -> Any:
			if url == WEBHOOK_URL:
				posts.append(payload)
				return None
			raise urllib.error.HTTPError(url, 403, 'Forbidden', {}, io.BytesIO(b''))  # type: ignore[arg-type]

		posts: list[Any] = []
		for result in ('failure', 'success'):
			with (
				patch.dict(os.environ, {**ENV, 'JOB_RESULT': result}, clear=True),
				patch.object(notifier, '_request_json', broken_api),
			):
				notifier.main()

		assert len(posts) == 1
		assert '連続回数は取得できませんでした' in posts[0]['content']
		assert '失敗したステップ' not in posts[0]['content']
		output = capsys.readouterr().out
		assert '::warning::Failed to get the workflow run history' in output
		assert '::warning::Failed to get the failed step' in output


class TestCancelledRuns:
	"""Cancelled runs (job timeout) are failures, in the history and for the current run alike."""

	def test_cancelled_runs_are_notified_like_failures(self):
		"""Test success -> cancelled -> cancelled: the second one is notified, then the recovery."""
		first = FakeApi(history('success'))
		run_main(first, 'cancelled')
		assert first.discord_posts == []

		second = FakeApi(history('cancelled', 'success'))
		run_main(second, 'cancelled')
		assert len(second.contents) == 1
		assert '2 回連続で失敗' in second.contents[0]
		assert '今回の結果: キャンセル' in second.contents[0]

		recovered = FakeApi(history('cancelled', 'cancelled', 'success'))
		run_main(recovered, 'success')
		assert len(recovered.contents) == 1
		assert '2 回連続で失敗した後に成功' in recovered.contents[0]

	def test_reminder_while_cancelled_runs_continue(self):
		"""Test that the weekly reminder also fires when only cancelled runs continue."""
		api = FakeApi(history(*['cancelled'] * 22, 'success'))
		run_main(api, 'cancelled')
		assert len(api.contents) == 1
		assert '23 回連続で失敗' in api.contents[0]


class TestReruns:
	"""Re-runs are judged with the previous attempt of the same run and with the run order."""

	def test_successful_rerun_of_notified_failure_is_a_recovery(self):
		"""Test A failed, B failed (notified), B re-run succeeds: the recovery is notified."""
		api = FakeApi(history('failure', 'success'), attempts={1: 'failure'})
		run_main(api, 'success', GITHUB_RUN_ATTEMPT='2')

		assert len(api.contents) == 1
		assert '2 回連続で失敗した後に成功' in api.contents[0]

	def test_failed_rerun_of_notified_failure_is_not_notified_again(self):
		"""Test A failed, B failed (notified), B re-run fails again: no second notification."""
		api = FakeApi(history('failure', 'success'), attempts={1: 'failure'})
		run_main(api, 'failure', GITHUB_RUN_ATTEMPT='2')
		assert api.discord_posts == []

	def test_successful_rerun_after_single_failure_is_silent(self):
		"""Test that a re-run that fixes a single, never notified failure is not a recovery."""
		api = FakeApi(history('success'), attempts={1: 'failure'})
		run_main(api, 'success', GITHUB_RUN_ATTEMPT='2')
		assert api.discord_posts == []

	def test_second_successful_rerun_does_not_repeat_recovery(self):
		"""Test that re-running an already successful attempt does not send the recovery again."""
		api = FakeApi(history('failure', 'failure', 'success'), attempts={1: 'failure', 2: 'success'})
		run_main(api, 'success', GITHUB_RUN_ATTEMPT='3')
		assert api.discord_posts == []

	def test_only_the_previous_attempt_is_compared(self):
		"""Test that attempt 3 is compared with attempt 2, not with attempt 1."""
		api = FakeApi(history('failure', 'success'), attempts={1: 'success', 2: 'failure'})
		run_main(api, 'success', GITHUB_RUN_ATTEMPT='3')
		assert len(api.contents) == 1
		assert any(url.endswith('/attempts/2') for url in api.github_calls)

	@pytest.mark.parametrize('result', ['success', 'failure', 'cancelled'])
	def test_rerun_of_old_run_is_not_judged(self, result: str):
		"""Test A, B succeeded, C failed, D failed, then old A is re-run: the newer runs decide, so it is silent."""
		runs = {CURRENT + 1: 'success', CURRENT + 2: 'failure', CURRENT + 3: 'failure', CURRENT - 1: 'failure'}
		api = FakeApi(runs, attempts={1: 'failure'})
		run_main(api, result, GITHUB_RUN_ATTEMPT='2')
		assert api.discord_posts == []

	def test_newer_run_in_progress_is_not_counted_as_history(self):
		"""Test that a run that is not completed is neither a failure nor a success."""
		api = FakeApi(history('failure', 'success'))
		api.runs.insert(1, {'run_number': CURRENT - 1, 'status': 'in_progress', 'conclusion': None})
		api.runs[2]['run_number'] = CURRENT - 2
		api.runs[3]['run_number'] = CURRENT - 3
		run_main(api, 'failure')
		assert '2 回連続で失敗' in api.contents[0]


class TestTestNotification:
	"""Tests for the manual test notification (--test)."""

	def test_sends_one_test_message_without_reading_runs(self, capsys: pytest.CaptureFixture[str]):
		"""Test that --test posts one message marked as a test and calls no GitHub API."""
		api = FakeApi(history('failure', 'failure'))
		run_cli(api, '--test')

		assert len(api.contents) == 1
		assert 'テスト通知' in api.contents[0]
		assert f'<{RUN_URL}>' in api.contents[0]
		assert api.discord_posts[0]['allowed_mentions'] == {'parse': []}
		assert api.github_calls == []
		assert 'secret-token' not in capsys.readouterr().out

	def test_missing_webhook_fails(self, capsys: pytest.CaptureFixture[str]):
		"""Test that an empty secret is a warning and a failed run."""
		api = FakeApi({})
		with pytest.raises(SystemExit) as exit_info:
			run_cli(api, '--test', DISCORD_WEBHOOK_URL='')

		assert exit_info.value.code == 1
		assert '::warning::DISCORD_WEBHOOK_URL is not set' in capsys.readouterr().out
		assert api.discord_posts == []

	def test_rejected_message_fails_without_leaking_url(self, capsys: pytest.CaptureFixture[str]):
		"""Test that a Discord error fails the run and never prints the webhook URL."""
		error = urllib.error.HTTPError(WEBHOOK_URL, 404, 'Not Found', {}, io.BytesIO(b''))  # type: ignore[arg-type]
		with pytest.raises(SystemExit) as exit_info:
			run_cli(Mock(side_effect=error), '--test')

		assert exit_info.value.code == 1
		output = capsys.readouterr().out
		assert '::warning::Failed to send Discord notification: HTTP 404' in output
		assert 'secret-token' not in output

	def test_without_argument_runs_the_scheduled_check(self):
		"""Test that cli() without --test judges the run as before."""
		api = FakeApi(history('failure', 'success'))
		run_cli(api, JOB_RESULT='failure')

		assert len(api.contents) == 1
		assert '2 回連続で失敗' in api.contents[0]

	def test_unknown_argument_is_rejected(self):
		"""Test that a mistyped argument fails instead of running the scheduled check."""
		api = FakeApi(history('failure', 'success'))
		with pytest.raises(SystemExit) as exit_info:
			run_cli(api, '--unknown', JOB_RESULT='failure')

		assert exit_info.value.code == 2
		assert api.github_calls == []
		assert api.discord_posts == []
