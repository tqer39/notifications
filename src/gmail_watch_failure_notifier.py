"""Discord notification for a failed renewal of the Gmail watch.

Unlike the scheduled Gmail check, every failed run is notified: the renewal runs only once
a day and the watch expires after 7 days, so waiting for repeated failures would waste the
time left to fix it.

Only the standard library is used so that the notification still works when the
failure is in dependency installation.
"""

import os

from .discord_failure_notifier import send_discord_message, summarize_error


def build_message(workflow_name: str, result: str, run_url: str, error: str) -> str:
	"""Build the Discord message for a failed renewal.

	Args:
		workflow_name: Name of the workflow.
		result: Result of the renewal job ('failure' or 'cancelled').
		run_url: Link to the current run.
		error: Error message of the renewal, if known.
	"""
	lines = [
		f'⚠️ {workflow_name} が失敗しました',
		'Gmail の watch は 7 日で切れます。切れると、臨海セミナーの入退室連絡が LINE に届かなくなります。',
		f'失敗した実行: <{run_url}>',
	]
	if result == 'cancelled':
		lines.append('今回の結果: キャンセル（タイムアウトを含む）')
	summary = summarize_error(error)
	if summary:
		lines.append(f'エラー: `{summary}`')
	return '\n'.join(lines)


def main() -> None:
	"""Notify Discord that the renewal job did not succeed."""
	webhook_url = os.environ.get('DISCORD_WEBHOOK_URL', '')
	if not webhook_url:
		print('::warning::DISCORD_WEBHOOK_URL is not set. Failure notifications are disabled.')
		return

	repo = os.environ.get('GITHUB_REPOSITORY', '')
	run_url = f'https://github.com/{repo}/actions/runs/{os.environ.get("GITHUB_RUN_ID", "")}'
	message = build_message(
		os.environ.get('GITHUB_WORKFLOW', ''),
		os.environ.get('JOB_RESULT', ''),
		run_url,
		os.environ.get('ERROR_SUMMARY', ''),
	)
	send_discord_message(webhook_url, message, repo)


if __name__ == '__main__':
	main()
