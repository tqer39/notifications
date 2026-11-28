#!/usr/bin/env python3
"""OAuth 2.0 setup script for Gmail API."""

import base64
import json
import pickle

from google_auth_oauthlib.flow import InstalledAppFlow

TOKEN_FILE = 'token.pickle'


def setup_oauth_credentials(oauth_json_path: str) -> str:
	"""Setup OAuth 2.0 credentials and return encoded token."""
	scopes = ['https://www.googleapis.com/auth/gmail.modify']

	# Load OAuth client configuration
	with open(oauth_json_path) as f:
		client_config = json.load(f)

	# from_client_config passes autogenerate_code_verifier=None unless set, which disables PKCE.
	flow = InstalledAppFlow.from_client_config(client_config, scopes, autogenerate_code_verifier=True)

	# OOB (urn:ietf:wg:oauth:2.0:oob) is blocked by Google, so use the loopback redirect flow.
	# access_type='offline' + prompt='consent' is required to always get a refresh token.
	flow.run_local_server(port=0, prompt='consent', access_type='offline')
	creds = flow.credentials

	# Without a refresh token GitHub Actions cannot renew the access token, so do not save it.
	if not creds.refresh_token:
		raise ValueError(
			'No refresh_token was returned. Remove the app access at '
			'https://myaccount.google.com/permissions and run this script again.'
		)

	with open(TOKEN_FILE, 'wb') as token:
		pickle.dump(creds, token)

	# The encoded token contains the refresh token and client secret, so never print it.
	print('OAuth setup completed successfully!')
	print(f'Credentials saved to {TOKEN_FILE}')
	print('Update the GitHub Secret with:')
	print(f'  base64 -i {TOKEN_FILE} | gh secret set GOOGLE_OAUTH_TOKEN -R tqer39/notifications')

	return base64.b64encode(pickle.dumps(creds)).decode('utf-8')


if __name__ == '__main__':
	import sys

	if len(sys.argv) != 2:
		print('Usage: python setup_oauth.py <oauth_credentials.json>')
		sys.exit(1)

	oauth_json_path = sys.argv[1]
	setup_oauth_credentials(oauth_json_path)
