"""Start or renew the Gmail push notification watch (users.watch).

A watch expires after 7 days, so this runs once a day from GitHub Actions. Calling watch
again while a watch is active only extends it.
"""

import os
import sys
from datetime import UTC, datetime
from typing import Any

from .config import RINKAI_GMAIL_LABEL, GoogleConfig
from .gmail_notifier import GmailNotifier


def find_label_id(service: Any, label_name: str, user_id: str = 'me') -> str:
	"""Return the ID of a Gmail label. users.watch takes label IDs, not names.

	Args:
		service: Gmail API service.
		label_name: Gmail label name.
		user_id: Gmail user ID.

	Raises:
		ValueError: When the label does not exist.
	"""
	labels = service.users().labels().list(userId=user_id).execute().get('labels', [])
	for label in labels:
		if label['name'] == label_name:
			return str(label['id'])
	raise ValueError(f'Gmail label not found: {label_name}')


def renew_watch(service: Any, topic_name: str, label_id: str, user_id: str = 'me') -> datetime:
	"""Call users.watch for one label.

	Args:
		service: Gmail API service.
		topic_name: Pub/Sub topic, as 'projects/<project>/topics/<topic>'.
		label_id: Only changes of emails with this label are published.
		user_id: Gmail user ID.

	Returns:
		When the watch expires.
	"""
	body = {'topicName': topic_name, 'labelIds': [label_id], 'labelFilterBehavior': 'include'}
	response = service.users().watch(userId=user_id, body=body).execute()
	return datetime.fromtimestamp(int(response['expiration']) / 1000, tz=UTC)


def main() -> None:
	"""Renew the watch. On failure, pass the failed stage to the Discord notification and exit with 1.

	Only the stage and the type of the exception are reported, never its message: the message of
	an OAuth error can contain the refresh token. The exception is not raised again for the same
	reason, because the traceback would print the message.
	"""
	stage = 'config'
	try:
		topic_name = os.environ.get('GMAIL_PUSH_TOPIC')
		if not topic_name:
			raise ValueError('Environment variable GMAIL_PUSH_TOPIC is required')
		stage = 'gmail_auth'
		gmail = GmailNotifier(oauth_token=GoogleConfig.from_env().oauth_token)
		stage = 'label_lookup'
		label_id = find_label_id(gmail.service, RINKAI_GMAIL_LABEL)
		stage = 'watch_call'
		expiration = renew_watch(gmail.service, topic_name, label_id)
	except Exception as e:
		error_summary = f'stage={stage} type={type(e).__name__}'
		print(f'Error renewing Gmail watch: {error_summary}')
		# An exception raised here would be printed together with the one being handled, message included.
		try:
			with open(os.environ.get('GITHUB_OUTPUT', '/dev/null'), 'a') as f:
				f.write(f'error={error_summary}\n')
		except OSError as output_error:
			print(f'Error writing GITHUB_OUTPUT: type={type(output_error).__name__}')
		sys.exit(1)
	print(f'Gmail watch renewed. It expires at {expiration.isoformat()}')


if __name__ == '__main__':
	main()
