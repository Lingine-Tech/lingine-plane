# Administrator-provisioned accounts

The external API endpoint `POST /api/v1/users/import/` accepts an instance administrator’s API key and up to ten new email addresses. It does not add users to a workspace or make them instance administrators. An already registered email rejects the batch without changing any existing account.

## Email generated credentials

Send a JSON body such as:

```json
{
  "send_credentials": true,
  "users": [{ "email": "new.user@example.com" }]
}
```

Do not supply `password` when `send_credentials` is enabled. Plane generates a strong, unique temporary password per account. It returns `temporary_password` to the administrator **only in the creation response** and sends the login email, login URL, and temporary password to the address being provisioned. At first password sign-in, the member must replace that password before receiving a normal session. Knowing the temporary password does not verify the member’s mailbox.

Use this mode only if your organization permits temporary credentials in email. It requires an instance URL and SMTP configured for TLS or SSL. Neither request nor response bodies for this API are written to the API activity log, and passwords are not queued in Celery. Do not save successful response bodies to bulk import logs or share them in chat.

Check `email_sent` for each account in the creation response. `false` means there was no confirmed SMTP handoff for that account; the account is still created and the administrator receives its temporary password in the same response. Do not retry the import with the same address. Use a secure channel to hand over the password, or have the member use the existing reset-password flow.

The regular import contract remains unchanged: omit `send_credentials` and supply a strong `password` for each entry. That mode sends no email and does not return the supplied password.
