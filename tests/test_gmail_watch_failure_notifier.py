"""Tests for gmail_watch_failure_notifier module."""

from unittest.mock import patch

from src.gmail_watch_failure_notifier import build_message, main

RUN_URL = 'https://github.com/owner/repo/actions/runs/123'


class TestBuildMessage:
	"""Tests for build_message."""

	def test_failure_with_error(self):
		"""Test the message for a failed renewal."""
		message = build_message('Renew Gmail Watch', 'failure', RUN_URL, 'ValueError: `boom`')

		assert message == (
			'⚠️ Renew Gmail Watch が失敗しました\n'
			'Gmail の watch は 7 日で切れます。切れると、臨海セミナーの入退室連絡が LINE に届かなくなります。\n'
			f'失敗した実行: <{RUN_URL}>\n'
			"エラー: `ValueError: 'boom'`"
		)

	def test_cancelled_without_error(self):
		"""Test the message for a renewal that was cancelled or timed out."""
		message = build_message('Renew Gmail Watch', 'cancelled', RUN_URL, '')

		assert '今回の結果: キャンセル（タイムアウトを含む）' in message
		assert 'エラー' not in message


class TestMain:
	"""Tests for main."""

	def test_sends_the_message(self, monkeypatch):
		"""Test that every failed run is sent to the webhook."""
		monkeypatch.setenv('DISCORD_WEBHOOK_URL', 'https://discord.example/webhook')
		monkeypatch.setenv('GITHUB_REPOSITORY', 'owner/repo')
		monkeypatch.setenv('GITHUB_RUN_ID', '123')
		monkeypatch.setenv('GITHUB_WORKFLOW', 'Renew Gmail Watch')
		monkeypatch.setenv('JOB_RESULT', 'failure')
		monkeypatch.setenv('ERROR_SUMMARY', 'ValueError: boom')

		with patch('src.gmail_watch_failure_notifier.send_discord_message') as mock_send:
			main()

		mock_send.assert_called_once_with(
			'https://discord.example/webhook',
			build_message('Renew Gmail Watch', 'failure', RUN_URL, 'ValueError: boom'),
			'owner/repo',
		)

	def test_without_webhook_only_warns(self, monkeypatch, capsys):
		"""Test that a missing webhook does not raise."""
		monkeypatch.delenv('DISCORD_WEBHOOK_URL', raising=False)

		with patch('src.gmail_watch_failure_notifier.send_discord_message') as mock_send:
			main()

		mock_send.assert_not_called()
		assert '::warning::DISCORD_WEBHOOK_URL is not set' in capsys.readouterr().out
