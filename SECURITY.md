# Security

modelgear holds API keys and sees your code, so please report problems privately.

Use **Report a vulnerability** on the repository's Security tab. Do not open a public issue, and do not include real API keys or private code in the report.

## What modelgear protects against

- It listens on this computer only, and refuses to start on any other address.
- Every model request needs a local token, created on first use.
- Requests with a foreign `Host` or `Origin` are refused, so web pages cannot reach it.
- Tasks are classified on this computer. The only thing modelgear downloads is the classifier's language model, from Hugging Face, and it refuses a file whose checksum differs.
- Provider keys are kept in the system keychain. Keys, tokens and prompts are never logged.

It does not protect against other programs running under your own user account: they can read your files, including the local token.
