"""Gmail to LINE notification module."""

import base64
import json
import os
import pickle
from typing import Any

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from .config import AppConfig


class GmailNotifier:
	"""Gmail notification handler."""

	def __init__(
		self,
		oauth_credentials_json: str | None = None,
		token_file: str = 'token.pickle',
		oauth_token: str | None = None,
	):
		"""Initialize Gmail service with OAuth 2.0 credentials."""
		if oauth_token:
			# Use pre-generated token (for GitHub Actions)
			self.credentials = self._load_token_from_string(oauth_token)
		else:
			# Use interactive OAuth flow (for local development)
			self.credentials = self._get_oauth_credentials(oauth_credentials_json, token_file)
		self.service = build('gmail', 'v1', credentials=self.credentials)

	def _load_token_from_string(self, token_string: str) -> Credentials:
		"""Load credentials from base64 encoded token string."""
		import base64

		# Add padding if needed
		missing_padding = len(token_string) % 4
		if missing_padding:
			token_string += '=' * (4 - missing_padding)
		token_data = base64.b64decode(token_string.encode('utf-8'))
		creds = pickle.loads(token_data)  # type: Credentials

		# Check if credentials are expired and refresh if possible
		if not creds.valid:
			if creds.expired and creds.refresh_token:
				print('Token expired, attempting to refresh...')
				try:
					creds.refresh(Request())
					print('Token refreshed successfully')
				except Exception as e:
					raise ValueError(f'Failed to refresh token: {str(e)}. Please regenerate GOOGLE_OAUTH_TOKEN.') from e
			else:
				error_msg = 'Token is expired and cannot be refreshed.'
				if not creds.refresh_token:
					error_msg += ' No refresh_token available.'
				error_msg += ' Please regenerate GOOGLE_OAUTH_TOKEN with offline access.'
				raise ValueError(error_msg)

		return creds

	def _get_oauth_credentials(self, oauth_credentials_json: str | None, token_file: str) -> Credentials:
		"""Get or refresh OAuth 2.0 credentials."""
		creds = None
		scopes = ['https://www.googleapis.com/auth/gmail.modify']

		# Load existing token
		if os.path.exists(token_file):
			with open(token_file, 'rb') as token:
				creds = pickle.load(token)

		# If there are no (valid) credentials available, let the user log in.
		if not creds or not creds.valid:
			if creds and creds.expired and creds.refresh_token:
				creds.refresh(Request())
			else:
				# Parse OAuth credentials from JSON string or file path
				if not oauth_credentials_json:
					raise ValueError('oauth_credentials_json is required for initial authentication')

				if oauth_credentials_json.startswith('{'):
					# Direct JSON string
					creds_info = json.loads(oauth_credentials_json)
				else:
					# File path
					with open(oauth_credentials_json) as f:
						creds_info = json.load(f)

				# from_client_config passes autogenerate_code_verifier=None unless set, which disables PKCE.
				flow = InstalledAppFlow.from_client_config(creds_info, scopes, autogenerate_code_verifier=True)

				# OOB (urn:ietf:wg:oauth:2.0:oob) is blocked by Google, so use the loopback redirect flow.
				# access_type='offline' + prompt='consent' is required to always get a refresh token.
				flow.run_local_server(port=0, prompt='consent', access_type='offline')
				creds = flow.credentials

				# Without a refresh token the saved credentials cannot be renewed, so do not save them.
				if not creds.refresh_token:
					raise ValueError(
						'No refresh_token was returned. Remove the app access at '
						'https://myaccount.google.com/permissions and authorize again.'
					)

			# Save the credentials for the next run
			with open(token_file, 'wb') as token:
				pickle.dump(creds, token)

		return creds  # type: ignore[no-any-return]

	def get_unread_family_package_emails(
		self, user_id: str = 'me', label: str = 'Family/お荷物滞留お知らせメール'
	) -> dict[str, Any] | None:
		"""Fetch unread emails with specified label."""
		try:
			query = f'label:"{label}" is:unread'
			results = self.service.users().messages().list(userId=user_id, q=query, maxResults=1).execute()

			messages = results.get('messages', [])
			if not messages:
				print(f"No unread emails with '{label}' label found.")
				return None

			# Get details of the first message
			msg_id = messages[0]['id']
			message = self.service.users().messages().get(userId=user_id, id=msg_id).execute()

			return message  # type: ignore[no-any-return]

		except Exception as e:
			print(f'Error fetching emails: {str(e)}')
			raise

	def get_unread_emails(self, label: str, user_id: str = 'me') -> list[dict[str, Any]]:
		"""Fetch all unread emails with the specified label.

		Args:
			label: Gmail label name.
			user_id: Gmail user ID.

		Returns:
			The messages, oldest first, so that notifications are sent in the order of arrival.
		"""
		query = f'label:"{label}" is:unread'
		message_ids: list[str] = []
		page_token = None
		while True:
			results = self.service.users().messages().list(userId=user_id, q=query, pageToken=page_token).execute()
			message_ids += [m['id'] for m in results.get('messages', [])]
			page_token = results.get('nextPageToken')
			if not page_token:
				break

		# messages.list returns the newest message first.
		return [
			self.service.users().messages().get(userId=user_id, id=msg_id).execute() for msg_id in reversed(message_ids)
		]

	def extract_email_content(self, message: dict[str, Any]) -> dict[str, str]:
		"""Extract email content from message."""
		headers = message['payload'].get('headers', [])
		subject = next((h['value'] for h in headers if h['name'] == 'Subject'), 'No Subject')
		from_email = next((h['value'] for h in headers if h['name'] == 'From'), 'Unknown Sender')

		body = self._extract_body(message['payload'])

		return {
			'id': message['id'],
			'subject': subject,
			'from': from_email,
			'body': body[:500] if body else 'No body content',  # First 500 characters
		}

	def _extract_body(self, payload: dict[str, Any]) -> str:
		"""Extract body text from email payload."""
		body = ''

		if 'parts' in payload:
			for part in payload['parts']:
				if part['mimeType'] == 'text/plain':
					data = part['body']['data']
					body += base64.urlsafe_b64decode(data).decode('utf-8', errors='ignore')
		elif payload['body'].get('data'):
			body = base64.urlsafe_b64decode(payload['body']['data']).decode('utf-8', errors='ignore')

		return body.strip()

	def mark_as_read(self, msg_id: str, user_id: str = 'me') -> None:
		"""Mark email as read."""
		try:
			self.service.users().messages().modify(
				userId=user_id, id=msg_id, body={'removeLabelIds': ['UNREAD']}
			).execute()
			print(f'Email {msg_id} marked as read')
		except Exception as e:
			print(f'Error marking email as read: {str(e)}')


class LineNotifier:
	"""LINE notification handler."""

	def __init__(self, channel_access_token: str, user_id: str, timeout: float | None = None):
		"""Initialize LINE notifier.

		Args:
			channel_access_token: LINE channel access token.
			user_id: LINE user ID to send to.
			timeout: Timeout in seconds for the request to LINE. None waits without limit.
		"""
		self.channel_access_token = channel_access_token
		self.user_id = user_id
		self.timeout = timeout

	def send_notification(self, email_content: dict[str, str], title: str = 'お荷物滞留お知らせ') -> None:
		"""Send email notification to LINE.

		Args:
			email_content: Email content from GmailNotifier.extract_email_content.
			title: Kind of the email, shown in the first line of the message.
		"""
		url = 'https://api.line.me/v2/bot/message/push'
		headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {self.channel_access_token}'}

		message_text = f'📧 新着メール ({title})\n\n'
		message_text += f'件名: {email_content["subject"]}\n'
		message_text += f'差出人: {email_content["from"]}\n\n'
		message_text += f'本文:\n{email_content["body"]}'

		data = {'to': self.user_id, 'messages': [{'type': 'text', 'text': message_text}]}

		response = requests.post(url, headers=headers, json=data, timeout=self.timeout)
		response.raise_for_status()
		print(f'LINE notification sent successfully for email: {email_content["id"]}')


def main() -> None:
	"""Main function to process Gmail notifications."""
	try:
		# Load configuration
		config = AppConfig.from_env()
		print(config.get_mode_display())

		# Initialize services
		gmail_notifier = GmailNotifier(
			oauth_credentials_json=config.google.oauth_credentials, oauth_token=config.google.oauth_token
		)
		line_notifier = LineNotifier(config.line.channel_access_token, config.line.user_id)

		# Check for unread emails
		message = gmail_notifier.get_unread_family_package_emails(label=config.gmail_label)

		if message:
			email_content = gmail_notifier.extract_email_content(message)

			# Add sandbox prefix to notification if in sandbox mode
			if config.sandbox_mode:
				email_content['subject'] = f'[SANDBOX] {email_content["subject"]}'

			line_notifier.send_notification(email_content)
			print(f'Attempting to mark email {email_content["id"]} as read...')
			gmail_notifier.mark_as_read(email_content['id'])

			status_msg = f'success{config.get_status_suffix()}'
			with open(config.github_output_file, 'a') as f:
				f.write(f'status={status_msg}\n')
		else:
			print('No new emails to process')
			status_msg = f'no_emails{config.get_status_suffix()}'
			with open(config.github_output_file, 'a') as f:
				f.write(f'status={status_msg}\n')

	except Exception as e:
		print(f'Error in main process: {str(e)}')
		# Passed to the Discord failure notification. One line, so it cannot add other outputs.
		error_summary = ' '.join(f'{type(e).__name__}: {e}'.split())
		try:
			config = AppConfig.from_env()
			status_msg = f'failed{config.get_status_suffix()}'
			with open(config.github_output_file, 'a') as f:
				f.write(f'status={status_msg}\n')
				f.write(f'error={error_summary}\n')
		except Exception:
			# Fallback if config loading fails
			with open(os.environ.get('GITHUB_OUTPUT', '/dev/null'), 'a') as f:
				f.write('status=failed\n')
				f.write(f'error={error_summary}\n')
		raise


if __name__ == '__main__':
	main()
