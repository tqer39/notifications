"""Start or renew the Gmail push notification watch (users.watch).

A watch expires after 7 days, so this runs once a day from GitHub Actions. Calling watch
again while a watch is active only extends it.
"""

import os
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


def renew_watch(service: Any, topic_name: str, label_name: str, user_id: str = 'me') -> datetime:
	"""Call users.watch for one label.

	Args:
		service: Gmail API service.
		topic_name: Pub/Sub topic, as 'projects/<project>/topics/<topic>'.
		label_name: Only changes of emails with this label are published.
		user_id: Gmail user ID.

	Returns:
		When the watch expires.
	"""
	body = {
		'topicName': topic_name,
		'labelIds': [find_label_id(service, label_name, user_id)],
		'labelFilterBehavior': 'include',
	}
	response = service.users().watch(userId=user_id, body=body).execute()
	return datetime.fromtimestamp(int(response['expiration']) / 1000, tz=UTC)


def main() -> None:
	"""Renew the watch. On failure, pass the error to the Discord notification and fail."""
	try:
		topic_name = os.environ.get('GMAIL_PUSH_TOPIC')
		if not topic_name:
			raise ValueError('Environment variable GMAIL_PUSH_TOPIC is required')
		gmail = GmailNotifier(oauth_token=GoogleConfig.from_env().oauth_token)
		expiration = renew_watch(gmail.service, topic_name, RINKAI_GMAIL_LABEL)
		print(f'Gmail watch renewed. It expires at {expiration.isoformat()}')
	except Exception as e:
		print(f'Error renewing Gmail watch: {str(e)}')
		# One line, so it cannot add other outputs.
		error_summary = ' '.join(f'{type(e).__name__}: {e}'.split())
		with open(os.environ.get('GITHUB_OUTPUT', '/dev/null'), 'a') as f:
			f.write(f'error={error_summary}\n')
		raise


if __name__ == '__main__':
	main()
