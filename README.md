# Gmail to LINE Notification System

A GitHub Actions workflow that monitors Gmail for specific labeled emails and sends notifications to LINE Messaging API.

[日本語版](docs/README.ja.md)

## Features

- **Gmail Monitoring**: Automatically checks for unread emails with "Family/お荷物滞留お知らせメール" label
- **LINE Notifications**: Sends email content to LINE when new messages are found
- **Email Management**: Marks processed emails as read to avoid duplicate notifications
- **Error Handling**: Sends a Discord notification when scheduled runs keep failing, and when they recover
- **Flexible Execution**: Runs at scheduled times (7:00, 12:00, 17:00 JST) or can be triggered manually
- **Push Notifications**: Emails with "Family/臨海セミナー入退室連絡" label are sent to LINE within seconds of arrival,
  using Gmail push notifications and Cloud Run (see [Gmail Push Notifications](#gmail-push-notifications))

## Quick Start

### Prerequisites

- Google account with Gmail API enabled
- LINE Developers account with Messaging API channel
- Discord server where you can create a webhook (for failure notifications)
- GitHub repository with Actions enabled

### Setup

1. **Clone the repository**

   ```bash
   git clone https://github.com/your-username/notifications.git
   cd notifications
   ```

2. **Configure GitHub Secrets**

   Add the following secrets to your GitHub repository:

   | Secret Name | Description |
   |------------|-------------|
   | `GOOGLE_OAUTH_TOKEN` | Google OAuth 2.0 credentials token (base64 encoded) |
   | `LINE_CHANNEL_ACCESS_TOKEN` | LINE Messaging API channel token |
   | `LINE_USER_ID` | Target LINE user ID |
   | `DISCORD_WEBHOOK_URL` | Discord webhook URL for failure notifications (see [Discord Setup](#discord-setup-failure-notifications)) |
   | `LINE_CHANNEL_ACCESS_TOKEN_SANDBOX` | LINE channel token used in sandbox mode |
   | `LINE_USER_ID_SANDBOX` | Target LINE user ID used in sandbox mode |

   Sandbox mode sends notifications to the sandbox LINE channel and prefixes the subject with `[SANDBOX]`.
   Manual runs use sandbox mode by default, and fail if the two sandbox secrets are missing.
   Set the `sandbox` input to `false` to send a manual run to the production LINE channel.
   Scheduled runs never use sandbox mode.

   Sandbox mode reads the same Gmail account as production. It picks one unread email with the label
   and marks it as read, and you cannot choose which one. If a real unread email is waiting, a sandbox run can
   take it, and the production channel is never notified about it.

   Keep production emails out of the search for the whole sandbox run, not only before it.
   A check before the run is not enough, because a real email can arrive between the check and the search.
   Use a mailbox that receives no production email, for example a test-only Gmail account.
   The label is fixed in `src/config.py`, so a test-only label needs a code change first.
   Do not run sandbox mode against a shared production mailbox that you cannot isolate.

   A run still succeeds when marking the email as read fails. Check the run log for `marked as read`.
   If it is missing, mark the test email as read yourself, or the next production run sends it to the production channel.

3. **Deploy**

   The workflow will automatically run at 7:00, 12:00, and 17:00 JST once deployed.

## Configuration

### Google OAuth Setup

1. **Create OAuth 2.0 Credentials**
   - Go to [Google Cloud Console](https://console.cloud.google.com)
   - Navigate to APIs & Services > Credentials
   - Click "Create Credentials" > "OAuth 2.0 Client ID"
   - Choose "Desktop application" type
   - Download the JSON credentials file

2. **Enable Gmail API**
   - Go to APIs & Services > Library
   - Search for "Gmail API"
   - Enable the API

3. **Generate OAuth Token**

   ```bash
   # Install dependencies first
   uv sync --frozen

   # Run the setup script
   uv run python scripts/setup_oauth.py <path_to_oauth_credentials.json>
   ```

   - Follow the authorization flow in your browser
   - Grant permissions for reading and modifying Gmail messages
   - After you approve, the browser is redirected to `localhost` and the script finishes on its own. There is no authorization code to enter
   - The credentials are saved to `token.pickle`. The token is not printed

4. **Verify Token Permissions**

   ```bash
   # Check that the token has the correct permissions
   uv run python scripts/check_local_token.py
   ```

   You should see:

   ```
   ✅ Token has gmail.modify scope - can mark emails as read
   ```

5. **Add Token to GitHub Secrets**

   Register `token.pickle` as the `GOOGLE_OAUTH_TOKEN` secret. There is no token to copy and paste:

   ```bash
   # macOS
   base64 -i token.pickle | gh secret set GOOGLE_OAUTH_TOKEN -R tqer39/notifications

   # Linux
   base64 token.pickle | gh secret set GOOGLE_OAUTH_TOKEN -R tqer39/notifications
   ```

   `token.pickle` contains the refresh token and the client secret. Do not share or commit it.

   **Note**: The token allows reading emails and marking them as read. This is required for the workflow to function properly.

### LINE Messaging API Setup

1. **Create a Channel**
   - Go to [LINE Developers Console](https://developers.line.biz)
   - Create a new provider or use existing one
   - Create a Messaging API channel

2. **Get Credentials**
   - Channel access token: Found in the Messaging API tab
   - User ID: Use LINE Official Account Manager or API to get your user ID

### Discord Setup (Failure Notifications)

Failures of scheduled runs are reported to a Discord channel through a webhook.

1. **Create a Webhook**
   - In Discord, open the server and choose **Server Settings** → **Integrations** → **Webhooks**
     (you need the "Manage Webhooks" permission)
   - Click **New Webhook**, then choose a name and the channel that should receive the notifications
   - Click **Copy Webhook URL**

2. **Register the GitHub Secret**
   - In the GitHub repository, open **Settings** → **Secrets and variables** → **Actions**
   - Click **New repository secret**
   - Name: `DISCORD_WEBHOOK_URL`, Secret: the copied webhook URL

   Or with the GitHub CLI (paste the URL when prompted, so it is not left in the shell history):

   ```bash
   gh secret set DISCORD_WEBHOOK_URL
   ```

Anyone who knows the webhook URL can post to the channel. Do not commit it or paste it into logs.
If it leaks, delete the webhook in Discord, create a new one and update the `DISCORD_WEBHOOK_URL` secret with the new URL.

If the secret is empty, the workflow only prints a warning and no notification is sent.

To check that notifications arrive, run the workflow manually with the `discord_test` input set to `true`
(**Actions** → **Gmail to LINE Notification** → **Run workflow**, or
`gh workflow run gmail-to-line-notification.yml -f discord_test=true`).
That run skips the Gmail check and LINE, and only sends one message marked as a test to the Discord channel.
It fails if the secret is empty or Discord rejects the message. The `sandbox` input is ignored in that run.

## Development

### Local Setup

```bash
# Install development environment
make setup

# Run all tests
make all-tests

# Run in development mode
make dev
```

### Shared Development Standards

This repository adopts [tqer39/dev-standards](https://github.com/tqer39/dev-standards).
Install [mise](https://mise.jdx.dev/) first, review `mise.toml`, and then run:

```bash
mise trust
mise run bootstrap
mise run check
```

`mise run bootstrap` also installs the dev-standards CLI recorded in `.standards/lock.json` into the untracked
`.standards/cache/`. The `standards:*` tasks and agent hooks use that CLI.

Generated files such as `mise.toml` and `.gitignore` are managed from `.standards/`. Do not edit them directly.

### Git Hooks

[lefthook](https://lefthook.dev/) runs the checks in `lefthook.yml` before each commit.
`make setup` installs the tools with mise and registers the hook. To run every hook on all files:

```bash
make lefthook
```

### Project Structure

```
notifications/
├── .github/workflows/       # GitHub Actions workflows
│   ├── gmail-to-line-notification.yml
│   ├── renew-gmail-watch.yml  # Daily renewal of the Gmail watch
│   └── test.yml
├── src/                     # Source code
│   ├── __init__.py
│   ├── gmail_notifier.py    # Gmail and LINE notification logic
│   ├── discord_failure_notifier.py  # Failure and recovery notifications to Discord
│   ├── gmail_push_receiver.py  # Cloud Run endpoint for Gmail push notifications
│   ├── gmail_watch.py       # Renewal of the Gmail watch
│   └── gmail_watch_failure_notifier.py  # Discord notification for a failed renewal
├── tests/                   # Test files
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_gmail_notifier.py
│   └── test_discord_failure_notifier.py
├── scripts/                 # Development scripts
│   ├── setup_oauth.py       # OAuth token generation
│   ├── check_local_token.py # Token permissions checker
│   ├── test_local.py
│   └── run_tests.sh
├── docs/                    # Documentation
├── Dockerfile               # Cloud Run image of the push receiver
├── Makefile                 # Development tasks
├── pyproject.toml          # Python project configuration
└── README.md               # This file
```

### Testing

The project includes comprehensive test coverage:

- **Unit Tests**: Test individual components with pytest
- **Integration Tests**: Test the complete workflow with mocks
- **Static Analysis**: Code quality checks with ruff and mypy

For detailed testing instructions, see [TESTING.md](TESTING.md).

## Workflow Details

### Execution Schedule

- **Automatic**: Runs 3 times daily at 7:00, 12:00, and 17:00 JST
- **Manual**: Can be triggered via GitHub Actions UI

### Email Processing Flow

1. Connect to Gmail API using OAuth 2.0 credentials
2. Search for unread emails with "Family/お荷物滞留お知らせメール" label
3. Retrieve the first unread email (if any)
4. Extract email content (subject, sender, body)
5. Send notification to LINE
6. Mark email as read
7. Report status to GitHub Actions

### Error Handling

If any step fails:

1. The workflow reports failure
2. Email remains unread for next execution
3. A Discord notification is sent only when the failure repeats (see below)

Discord notifications are deliberately rare, so that they are not ignored:

| Situation (scheduled runs on `main`) | Notification |
|--------------------------------------|--------------|
| First failure after a success | None (often transient) |
| 2nd consecutive failure | Failure notification |
| Failure continues | None, except a reminder every 21 runs (about a week) |
| Success after 2 or more consecutive failures | Recovery notification, once |

The failure notification contains the number of consecutive failures, a link to the failed run,
the failed step and a summary of the error.

A run that ended without success counts as a failure, in the history and for the current run alike.
This includes `cancelled`, because a run that hits the job timeout ends as `cancelled`.
The notification runs in a separate job (`notify-failure`), so it also runs after a cancelled or timed-out run.

Re-runs are handled as follows:

- A re-run is compared with the previous attempt of the same run. If the result is the same, nothing is sent.
  If a notified failure is fixed by a successful re-run, the recovery is notified.
- A re-run of an old run (a newer scheduled run exists) is never notified, because the newer runs decide the current state.

Exception: if the run history cannot be read from the GitHub API, every failed run is notified
without the number of consecutive failures (even the first one), because staying silent is worse.
Manual runs (`workflow_dispatch`, including sandbox mode) are neither counted nor notified.

## Gmail Push Notifications

Emails with the label "Family/臨海セミナー入退室連絡" do not wait for the scheduled run.
Gmail notifies a Cloud Pub/Sub topic when such an email arrives (`users.watch`), a push subscription calls
a Cloud Run service (`src/gmail_push_receiver.py`), and the service sends every unread email with the label to LINE
and marks it as read. The scheduled workflow above is not affected.

| Item | Value |
|------|-------|
| Delay from arrival to LINE | Usually a few seconds to about 15 seconds. In rare cases Gmail delays or drops a notification; a dropped one is made up for by the next push, at the latest by the daily renewal |
| Cost | Expected to stay within the Google Cloud free tier (0 yen a month) |
| Duplicates | Prevented in the same way as the scheduled run: only unread emails are sent, and a sent email is marked as read. Rare exceptions are listed in the setup document |
| LINE failure | The email stays unread and Pub/Sub sends the push again |
| Watch renewal | The workflow `Renew Gmail Watch` calls `users.watch` once a day (a watch expires after 7 days). Every failed scheduled renewal is notified to Discord |
| Secrets on Cloud Run | Passed from Secret Manager. They are not part of the repository or the image |
| Deployment | Manual, with `gcloud run deploy --source .` |

The Google Cloud setup (APIs, Pub/Sub, service accounts, Secret Manager, Cloud Run), the cost estimate and
the operations are described in [docs/gmail-push.md](docs/gmail-push.md).

## Monitoring

### GitHub Actions

- View workflow runs in the Actions tab
- Check logs for detailed execution information
- Monitor success/failure rates

### Notifications

- **Success**: LINE message with email content
- **Repeated failure / recovery**: Discord message with the number of consecutive failures, error summary and workflow link

## Troubleshooting

### Common Issues

| Issue | Solution |
|-------|----------|
| Gmail API authentication fails | Regenerate token with `uv run python scripts/setup_oauth.py` |
| "Request had insufficient authentication scopes" error | Token has readonly scope. Regenerate with modify scope |
| LINE notification not received | Verify channel access token and user ID |
| Discord notification not received | Check the warnings of the "Notify to Discord" step. Confirm `DISCORD_WEBHOOK_URL` is set and the webhook still exists in Discord |
| No emails found | Ensure emails have "Family/お荷物滞留お知らせメール" label and are unread |

### Debug Steps

1. Check GitHub Actions logs
2. Verify all secrets are correctly set
3. Test with `make local-test` for local debugging
4. Review error messages in Discord notifications
5. Regenerate OAuth token if authentication fails

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Run tests with `make all-tests`
5. Submit a pull request

## Security

- Never commit credentials to the repository
- Use GitHub Secrets for all sensitive data
- Regularly rotate access tokens
- Review OAuth application permissions
- Keep OAuth credentials JSON file secure

## License

ISC License - see [LICENSE](LICENSE) file for details

## Support

- Create an issue for bug reports or feature requests
- Check [existing issues](https://github.com/your-username/notifications/issues) before creating new ones
- See [AGENTS.md](AGENTS.md) for AI assistant guidance
