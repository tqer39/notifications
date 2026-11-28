#!/usr/bin/env python3
"""OAuth 2.0 setup script for Gmail API."""

import base64
import json
import pickle

from google_auth_oauthlib.flow import InstalledAppFlow


def setup_oauth_credentials(oauth_json_path: str) -> str:
	"""Setup OAuth 2.0 credentials and return encoded token."""
	scopes = ['https://www.googleapis.com/auth/gmail.modify']

	# Load OAuth client configuration
	with open(oauth_json_path) as f:
		client_config = json.load(f)

	flow = InstalledAppFlow.from_client_config(client_config, scopes)

	# OOB (urn:ietf:wg:oauth:2.0:oob) is blocked by Google, so use the loopback redirect flow.
	# access_type='offline' + prompt='consent' is required to always get a refresh token.
	flow.run_local_server(port=0, prompt='consent', access_type='offline')
	creds = flow.credentials

	# Serialize credentials
	token_data = pickle.dumps(creds)
	encoded_token = base64.b64encode(token_data).decode('utf-8')

	print('OAuth setup completed successfully!')
	print("Add this token to your GitHub Secrets as 'GOOGLE_OAUTH_TOKEN':")
	print(f'{encoded_token}')

	# Also save locally for testing
	with open('token.pickle', 'wb') as token:
		pickle.dump(creds, token)

	return encoded_token


if __name__ == '__main__':
	import sys

	if len(sys.argv) != 2:
		print('Usage: python setup_oauth.py <oauth_credentials.json>')
		sys.exit(1)

	oauth_json_path = sys.argv[1]
	setup_oauth_credentials(oauth_json_path)
