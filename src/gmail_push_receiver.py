"""Cloud Run endpoint that turns a Gmail push notification into LINE notifications.

Gmail (users.watch) publishes to a Cloud Pub/Sub topic whenever the watched label changes,
and a push subscription calls this endpoint. The content of the push is not used: every push
only triggers a search for unread emails with the label. An email is marked as read after it
was sent to LINE, so no other state is needed and a repeated push sends nothing twice.

Requests are handled one at a time. Cloud Run must be deployed with concurrency 1 and at most
one instance, otherwise two pushes at the same time could send the same email twice. Cloud Run
can briefly run a second instance (during a deployment, for example), so a duplicate is
unlikely but not impossible.

Cloud Run rejects unauthenticated calls (IAM), so this code does not check the caller.

The logs get the type of an exception and the stage that failed, never its message: the
message of an OAuth error can contain the refresh token, and other messages can contain
parts of an email.
"""

import html
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer

from .config import RINKAI_GMAIL_LABEL, GoogleConfig, LineConfig
from .gmail_notifier import GmailNotifier, LineNotifier

LINE_TITLE = '臨海セミナー入退室連絡'
# Without a timeout a stalled connection would block the only worker forever.
TIMEOUT_SECONDS = 30
NO_BODY = 'No body content'

_notifiers: tuple[GmailNotifier, LineNotifier] | None = None


def get_notifiers() -> tuple[GmailNotifier, LineNotifier]:
	"""Create the Gmail and LINE clients on first use and keep them for later requests.

	They are not created at startup, so that a broken secret shows up as a failed request
	in the logs and not as a container that cannot start.
	"""
	global _notifiers
	if _notifiers is None:
		line_config = LineConfig.from_env()
		gmail = GmailNotifier(oauth_token=GoogleConfig.from_env().oauth_token)
		line = LineNotifier(line_config.channel_access_token, line_config.user_id, timeout=TIMEOUT_SECONDS)
		_notifiers = (gmail, line)
	return _notifiers


def notify_unread_emails(gmail: GmailNotifier, line: LineNotifier) -> int:
	"""Send every unread email with the label to LINE and mark the sent ones as read.

	Args:
		gmail: Gmail client.
		line: LINE client.

	Returns:
		The number of emails that could not be sent. They stay unread for the next push.
	"""
	messages = gmail.get_unread_emails(RINKAI_GMAIL_LABEL)
	failed = 0
	for message in messages:
		stage = 'read_email'
		try:
			try:
				content = gmail.extract_email_content(message)
			except KeyError:
				# A text/plain part without inline data (Gmail keeps it as an attachment) makes the
				# shared extraction fail. Read the headers only, so that the email is still notified.
				content = gmail.extract_email_content({**message, 'payload': {**message['payload'], 'parts': []}})
			# The layout of these emails is not known yet. When no plain text part is found
			# (HTML only, nested parts), Gmail's own summary of the email is sent.
			if content['body'] == NO_BODY and message.get('snippet'):
				# The snippet comes with HTML entities (&#39; and so on).
				content['body'] = html.unescape(message['snippet'])
			stage = 'line_send'
			line.send_notification(content, title=LINE_TITLE)
		except Exception as e:
			failed += 1
			print(f'Failed to notify email {message.get("id")}: stage={stage} type={type(e).__name__}')
			continue
		mark_as_read(gmail, content['id'])
	print(f'unread={len(messages)} sent={len(messages) - failed} failed={failed}')
	return failed


def mark_as_read(gmail: GmailNotifier, msg_id: str) -> None:
	"""Mark an email as read. A failure is only logged: the email is sent again on the next push.

	Asking Pub/Sub to retry instead would send the email again every few minutes.
	GmailNotifier.mark_as_read is not used, because it prints the message of the exception.

	Args:
		gmail: Gmail client.
		msg_id: Gmail message ID.
	"""
	try:
		gmail.service.users().messages().modify(userId='me', id=msg_id, body={'removeLabelIds': ['UNREAD']}).execute()
		print(f'Email {msg_id} marked as read')
	except Exception as e:
		print(f'Failed to mark email {msg_id} as read: stage=mark_read type={type(e).__name__}')


class PushHandler(BaseHTTPRequestHandler):
	"""HTTP handler for the Pub/Sub push subscription."""

	timeout = TIMEOUT_SECONDS

	def do_POST(self) -> None:  # noqa: N802
		"""Handle one push. Any status other than 2xx makes Pub/Sub send the push again."""
		self.rfile.read(int(self.headers.get('Content-Length') or 0))
		if self.path != '/':
			self._respond(HTTPStatus.NOT_FOUND)
			return
		stage = 'init'
		try:
			gmail, line = get_notifiers()
			# Errors of single emails are handled inside, so only the search can fail here.
			stage = 'gmail_list'
			failed = notify_unread_emails(gmail, line)
		except Exception as e:
			print(f'Error handling push: stage={stage} type={type(e).__name__}')
			failed = 1
		# Outside the except block: if the response cannot be written (the caller is gone), that error
		# must not be printed together with the exception handled above, message included.
		self._respond(HTTPStatus.INTERNAL_SERVER_ERROR if failed else HTTPStatus.NO_CONTENT)

	def _respond(self, status: HTTPStatus) -> None:
		"""Send a response without a body."""
		self.send_response(status)
		self.send_header('Content-Length', '0')
		self.end_headers()


def main() -> None:
	"""Serve on the port given by Cloud Run."""
	server = HTTPServer(('', int(os.environ.get('PORT', '8080'))), PushHandler)
	print(f'Listening on port {server.server_port}')
	server.serve_forever()


if __name__ == '__main__':
	main()
