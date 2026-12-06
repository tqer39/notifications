"""Discord notification for repeated failures and recovery of the Gmail to LINE workflow.

Runs in its own job after every scheduled run, also when that run was cancelled or timed out.
It stays silent unless the workflow has just started failing repeatedly, has kept failing for
another week, or has just recovered.

A run that did not succeed is a failure, both in the history and for the current run. This
includes 'cancelled', because a run that hits the job timeout ends as 'cancelled'.

Only the standard library is used so that the notification still works when the
failure is in dependency installation.

With the argument --test it only sends one test message, to check that the webhook works.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

GITHUB_API_URL = 'https://api.github.com'
WORKFLOW_NAME = 'Gmail to LINE Notification'

# A single failure is often transient, so the first notification waits for the second one.
NOTIFY_AT = 2
# 3 scheduled runs a day: remind about once a week while the failure continues,
# so that one lost notification does not hide the failure forever.
REMIND_EVERY = 21

MAX_ERROR_LENGTH = 300
PER_PAGE = 100
# The GitHub API returns at most 1000 runs for one search.
MAX_PAGES = 10


class _NoRedirect(urllib.request.HTTPRedirectHandler):
	"""Refuse redirects, so that the GitHub token and the webhook URL are never sent to another host."""

	def redirect_request(self, *args: Any, **kwargs: Any) -> urllib.request.Request | None:
		return None


def _request_json(url: str, headers: dict[str, str], payload: dict[str, Any] | None = None) -> Any:
	"""Send a JSON request (POST when payload is given) and return the decoded response body."""
	if not url.startswith('https://'):
		raise ValueError('URL must start with https://')
	data = json.dumps(payload).encode('utf-8') if payload is not None else None
	request = urllib.request.Request(url, data=data, headers=headers)
	with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as response:
		body = response.read()
	return json.loads(body) if body else None


def _github_get(path: str, params: dict[str, str], token: str) -> Any:
	"""Call the GitHub REST API."""
	query = f'?{urllib.parse.urlencode(params)}' if params else ''
	headers = {
		'Accept': 'application/vnd.github+json',
		'Authorization': f'Bearer {token}',
		'X-GitHub-Api-Version': '2022-11-28',
	}
	return _request_json(f'{GITHUB_API_URL}{path}{query}', headers)


def get_history(repo: str, workflow_file: str, branch: str, run_number: int, token: str) -> tuple[bool, int]:
	"""Look at the scheduled runs around the current run.

	Runs are compared by run number, which follows the order of creation and does not change
	when a run is re-run. Only runs older than the current run are counted, so a re-run of an
	old run never sees runs that were created after it.

	Returns:
		Whether the current run is the newest scheduled run, and the number of consecutive
		older runs that completed without success (counted back to the last successful run).
	"""
	path = f'/repos/{repo}/actions/workflows/{workflow_file}/runs'
	failures = 0
	for page in range(1, MAX_PAGES + 1):
		params = {'branch': branch, 'event': 'schedule', 'per_page': str(PER_PAGE), 'page': str(page)}
		runs = _github_get(path, params, token)['workflow_runs']
		for run in runs:
			if run['run_number'] > run_number:
				return False, 0
			if run['run_number'] == run_number or run['status'] != 'completed':
				continue
			if run['conclusion'] == 'success':
				return True, failures
			failures += 1
		if len(runs) < PER_PAGE:
			break
	return True, failures


def previous_attempt_failed(repo: str, run_id: str, run_attempt: int, token: str) -> bool | None:
	"""Return whether the previous attempt of the current run failed. None on the first attempt."""
	if run_attempt <= 1:
		return None
	attempt = _github_get(f'/repos/{repo}/actions/runs/{run_id}/attempts/{run_attempt - 1}', {}, token)
	return bool(attempt['conclusion'] != 'success')


def find_failed_step(repo: str, run_id: str, run_attempt: int, token: str) -> str | None:
	"""Return the name of the step of the current run that failed (or was cancelled), if any."""
	path = f'/repos/{repo}/actions/runs/{run_id}/attempts/{run_attempt}/jobs'
	steps = [step for job in _github_get(path, {}, token)['jobs'] for step in job.get('steps', [])]
	for conclusion in ('failure', 'cancelled'):
		for step in steps:
			if step.get('conclusion') == conclusion:
				return str(step['name'])
	return None


def decide(failed: bool, previous_failures: int, previous_attempt_failed: bool | None) -> tuple[str | None, int]:
	"""Decide what to notify.

	Args:
		failed: Whether the current attempt ended without success.
		previous_failures: Consecutive failures of the runs older than the current run.
		previous_attempt_failed: Result of the previous attempt of the current run. None on the first attempt.

	Returns:
		'failure', 'recovery' or None (stay silent), and the number of consecutive failures to report.
	"""
	# A re-run that ends like the previous attempt changes nothing, and that attempt was already judged.
	if previous_attempt_failed is not None and previous_attempt_failed == failed:
		return None, 0
	if failed:
		streak = previous_failures + 1
		if streak >= NOTIFY_AT and (streak - NOTIFY_AT) % REMIND_EVERY == 0:
			return 'failure', streak
		return None, streak
	# The failure of the previous attempt of this run belongs to the streak that ends now.
	streak = previous_failures + (1 if previous_attempt_failed else 0)
	# A single failure was never notified, so its recovery is not notified either.
	if streak >= NOTIFY_AT:
		return 'recovery', streak
	return None, streak


def summarize_error(error: str) -> str:
	"""Make an error message safe and short enough for one line in Discord."""
	summary = ' '.join(error.replace('`', "'").split())
	if len(summary) > MAX_ERROR_LENGTH:
		summary = summary[:MAX_ERROR_LENGTH] + '…'
	return summary


def build_failure_message(streak: int | None, result: str, run_url: str, failed_step: str | None, error: str) -> str:
	"""Build the Discord message for repeated failures.

	Args:
		streak: Consecutive failures including the current run. None when unknown.
		result: Result of the current run ('failure' or 'cancelled').
		run_url: Link to the current run.
		failed_step: Name of the failed step, if known.
		error: Error message of the current run, if known.
	"""
	if streak is None:
		headline = f'⚠️ {WORKFLOW_NAME} が失敗しました（連続回数は取得できませんでした）'
	else:
		headline = f'⚠️ {WORKFLOW_NAME} が {streak} 回連続で失敗しています'
	lines = [headline, f'失敗した実行: <{run_url}>']
	if result == 'cancelled':
		lines.append('今回の結果: キャンセル（タイムアウトを含む）')
	if failed_step:
		lines.append(f'失敗したステップ: {failed_step}')
	summary = summarize_error(error)
	if summary:
		lines.append(f'エラー: `{summary}`')
	lines.append(f'失敗が続く間は、{REMIND_EVERY} 回（約 1 週間）ごとにだけ再通知します。')
	return '\n'.join(lines)


def build_recovery_message(streak: int, run_url: str) -> str:
	"""Build the Discord message for recovery."""
	return f'✅ {WORKFLOW_NAME} が復旧しました（{streak} 回連続で失敗した後に成功）\n成功した実行: <{run_url}>'


def build_test_message(run_url: str) -> str:
	"""Build the Discord message for a manual test of the webhook."""
	return (
		f'🧪 {WORKFLOW_NAME} のテスト通知です（手動実行）\n'
		f'失敗と復旧の通知は、このチャンネルに届きます。\n実行: <{run_url}>'
	)


def send_discord_message(webhook_url: str, content: str, repo: str) -> bool:
	"""Post a message to the Discord webhook. Never prints the webhook URL.

	Returns:
		True when Discord accepted the message.
	"""
	headers = {
		'Content-Type': 'application/json',
		# Discord rejects the default urllib User-Agent.
		'User-Agent': f'DiscordBot (https://github.com/{repo}, 1.0)',
	}
	# The error text comes from outside, so it must not be able to mention anyone.
	payload = {'content': content, 'allowed_mentions': {'parse': []}}
	try:
		_request_json(webhook_url, headers, payload)
	except urllib.error.HTTPError as e:
		print(f'::warning::Failed to send Discord notification: HTTP {e.code}')
		return False
	except Exception as e:
		# The exception message may contain the webhook URL, so only the type is printed.
		print(f'::warning::Failed to send Discord notification: {type(e).__name__}')
		return False
	print('Discord notification sent successfully')
	return True


def send_test_notification() -> bool:
	"""Send one test message to Discord, without looking at any run.

	Returns:
		True when Discord accepted the message. An empty webhook URL is a failure here,
		because the test exists to find out that notifications would not arrive.
	"""
	webhook_url = os.environ.get('DISCORD_WEBHOOK_URL', '')
	if not webhook_url:
		print('::warning::DISCORD_WEBHOOK_URL is not set. The test notification was not sent.')
		return False
	repo = os.environ.get('GITHUB_REPOSITORY', '')
	run_url = f'https://github.com/{repo}/actions/runs/{os.environ.get("GITHUB_RUN_ID", "")}'
	return send_discord_message(webhook_url, build_test_message(run_url), repo)


def main() -> None:
	"""Notify Discord when the scheduled workflow keeps failing or has recovered."""
	webhook_url = os.environ.get('DISCORD_WEBHOOK_URL', '')
	if not webhook_url:
		print('::warning::DISCORD_WEBHOOK_URL is not set. Failure notifications are disabled.')
		return

	result = os.environ.get('JOB_RESULT', '')
	if result not in ('success', 'failure', 'cancelled'):
		print(f'::warning::Unexpected job result: {result}')
		return
	failed = result != 'success'

	token = os.environ.get('GITHUB_TOKEN', '')
	repo = os.environ.get('GITHUB_REPOSITORY', '')
	run_id = os.environ.get('GITHUB_RUN_ID', '')
	run_number = int(os.environ.get('GITHUB_RUN_NUMBER', '0'))
	run_attempt = int(os.environ.get('GITHUB_RUN_ATTEMPT', '1'))
	run_url = f'https://github.com/{repo}/actions/runs/{run_id}'
	error = os.environ.get('ERROR_SUMMARY', '')
	# GITHUB_WORKFLOW_REF looks like 'owner/repo/.github/workflows/file.yml@refs/heads/main'.
	workflow_file = os.environ.get('GITHUB_WORKFLOW_REF', '').split('@')[0].rsplit('/', 1)[-1]

	def failed_step() -> str | None:
		try:
			return find_failed_step(repo, run_id, run_attempt, token)
		except Exception as e:
			print(f'::warning::Failed to get the failed step: {type(e).__name__}: {e}')
			return None

	try:
		is_latest, previous_failures = get_history(
			repo, workflow_file, os.environ.get('GITHUB_REF_NAME', ''), run_number, token
		)
		previous_failed = previous_attempt_failed(repo, run_id, run_attempt, token)
	except Exception as e:
		print(f'::warning::Failed to get the workflow run history: {type(e).__name__}: {e}')
		# Without the history we cannot tell, and silence is the worse mistake.
		if failed:
			send_discord_message(webhook_url, build_failure_message(None, result, run_url, failed_step(), error), repo)
		return

	if not is_latest:
		# A re-run of an old run says nothing about the current state: the newer runs decide it.
		print(f'result={result}: a newer scheduled run exists, so this run is not judged')
		return

	action, streak = decide(failed, previous_failures, previous_failed)
	print(
		f'result={result} attempt={run_attempt} previous_failures={previous_failures} '
		f'previous_attempt_failed={previous_failed} action={action}'
	)

	if action == 'failure':
		send_discord_message(webhook_url, build_failure_message(streak, result, run_url, failed_step(), error), repo)
	elif action == 'recovery':
		send_discord_message(webhook_url, build_recovery_message(streak, run_url), repo)


def cli() -> None:
	"""Run the notifier. With the argument --test, send a test message and exit with 1 when it was not sent."""
	# argparse rejects unknown arguments, so a mistyped --test never falls back to the scheduled check.
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument('--test', action='store_true', help='only send one test message to Discord')
	if parser.parse_args().test:
		if not send_test_notification():
			sys.exit(1)
		return
	main()


if __name__ == '__main__':
	cli()
