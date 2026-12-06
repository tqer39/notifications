"""Discord notification for repeated failures and recovery of the Gmail to LINE workflow.

Runs at the end of every scheduled run. It stays silent unless the workflow has just
started failing repeatedly, has kept failing for another week, or has just recovered.

Only the standard library is used so that the notification still works when the
failure is in dependency installation.
"""

import json
import os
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


def _request_json(url: str, headers: dict[str, str], payload: dict[str, Any] | None = None) -> Any:
	"""Send a JSON request (POST when payload is given) and return the decoded response body."""
	if not url.startswith('https://'):
		raise ValueError('URL must start with https://')
	data = json.dumps(payload).encode('utf-8') if payload is not None else None
	request = urllib.request.Request(url, data=data, headers=headers)
	with urllib.request.urlopen(request, timeout=30) as response:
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


def count_previous_failures(repo: str, workflow_file: str, branch: str, token: str) -> int:
	"""Count scheduled runs that completed without success since the last successful one.

	The current run is still in progress, so it is not included.
	Cancelled runs are counted on purpose: a run that hits the job timeout ends as 'cancelled'.
	"""
	path = f'/repos/{repo}/actions/workflows/{workflow_file}/runs'
	base = {'branch': branch, 'event': 'schedule', 'per_page': '1'}

	last_success = _github_get(path, {**base, 'status': 'success'}, token)['workflow_runs']
	params = {**base, 'status': 'completed'}
	if last_success:
		params['created'] = f'>{last_success[0]["created_at"]}'
	return int(_github_get(path, params, token)['total_count'])


def find_failed_step(repo: str, run_id: str, run_attempt: str, token: str) -> str | None:
	"""Return the name of the first failed step of the current run, if any."""
	path = f'/repos/{repo}/actions/runs/{run_id}/attempts/{run_attempt}/jobs'
	for job in _github_get(path, {}, token)['jobs']:
		for step in job.get('steps', []):
			if step.get('conclusion') == 'failure':
				return str(step['name'])
	return None


def decide(job_status: str, previous_failures: int | None) -> str | None:
	"""Decide what to notify: 'failure', 'recovery' or None (stay silent).

	Args:
		job_status: Status of the current job ('success', 'failure' or 'cancelled').
		previous_failures: Consecutive failures before the current run. None when unknown.
	"""
	if job_status == 'failure':
		if previous_failures is None:
			# Without the history we cannot tell, and silence is the worse mistake.
			return 'failure'
		streak = previous_failures + 1
		if streak >= NOTIFY_AT and (streak - NOTIFY_AT) % REMIND_EVERY == 0:
			return 'failure'
		return None
	# A single failure was never notified, so its recovery is not notified either.
	if job_status == 'success' and previous_failures is not None and previous_failures >= NOTIFY_AT:
		return 'recovery'
	return None


def summarize_error(error: str) -> str:
	"""Make an error message safe and short enough for one line in Discord."""
	summary = ' '.join(error.replace('`', "'").split())
	if len(summary) > MAX_ERROR_LENGTH:
		summary = summary[:MAX_ERROR_LENGTH] + '…'
	return summary


def build_failure_message(previous_failures: int | None, run_url: str, failed_step: str | None, error: str) -> str:
	"""Build the Discord message for repeated failures."""
	if previous_failures is None:
		headline = f'⚠️ {WORKFLOW_NAME} が失敗しました（連続回数は取得できませんでした）'
	else:
		headline = f'⚠️ {WORKFLOW_NAME} が {previous_failures + 1} 回連続で失敗しています'
	lines = [headline, f'失敗した実行: <{run_url}>']
	if failed_step:
		lines.append(f'失敗したステップ: {failed_step}')
	summary = summarize_error(error)
	if summary:
		lines.append(f'エラー: `{summary}`')
	lines.append(f'失敗が続く間は、{REMIND_EVERY} 回（約 1 週間）ごとにだけ再通知します。')
	return '\n'.join(lines)


def build_recovery_message(previous_failures: int, run_url: str) -> str:
	"""Build the Discord message for recovery."""
	return (
		f'✅ {WORKFLOW_NAME} が復旧しました（{previous_failures} 回連続で失敗した後に成功）\n成功した実行: <{run_url}>'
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


def main() -> None:
	"""Notify Discord when the scheduled workflow keeps failing or has recovered."""
	webhook_url = os.environ.get('DISCORD_WEBHOOK_URL', '')
	if not webhook_url:
		print('::warning::DISCORD_WEBHOOK_URL is not set. Failure notifications are disabled.')
		return

	job_status = os.environ.get('JOB_STATUS', '')
	token = os.environ.get('GITHUB_TOKEN', '')
	repo = os.environ.get('GITHUB_REPOSITORY', '')
	run_id = os.environ.get('GITHUB_RUN_ID', '')
	run_url = f'https://github.com/{repo}/actions/runs/{run_id}'
	# GITHUB_WORKFLOW_REF looks like 'owner/repo/.github/workflows/file.yml@refs/heads/main'.
	workflow_file = os.environ.get('GITHUB_WORKFLOW_REF', '').split('@')[0].rsplit('/', 1)[-1]

	previous_failures: int | None
	try:
		previous_failures = count_previous_failures(repo, workflow_file, os.environ.get('GITHUB_REF_NAME', ''), token)
	except Exception as e:
		print(f'::warning::Failed to get the workflow run history: {type(e).__name__}: {e}')
		previous_failures = None

	action = decide(job_status, previous_failures)
	print(f'job_status={job_status} previous_failures={previous_failures} action={action}')

	if action == 'failure':
		failed_step: str | None
		try:
			failed_step = find_failed_step(repo, run_id, os.environ.get('GITHUB_RUN_ATTEMPT', '1'), token)
		except Exception as e:
			print(f'::warning::Failed to get the failed step: {type(e).__name__}: {e}')
			failed_step = None
		message = build_failure_message(previous_failures, run_url, failed_step, os.environ.get('ERROR_SUMMARY', ''))
		send_discord_message(webhook_url, message, repo)
	elif action == 'recovery' and previous_failures is not None:
		send_discord_message(webhook_url, build_recovery_message(previous_failures, run_url), repo)


if __name__ == '__main__':
	main()
