# Security

modelgear holds API keys and sees your code, so please report problems privately.

Use **Report a vulnerability** on the repository's Security tab. Do not open a public issue, and do not include real API keys or private code in the report.

## What modelgear protects against

- It listens on this computer only, and refuses to start on any other address.
- Every model request needs a local token, created on first use.
- Requests with a foreign `Host` or `Origin` are refused, so web pages cannot reach it.
- The control page needs a password. It is first chosen through a one-time link that only `modelgear ui` or `modelgear chat` opens; once it is set, that link no longer lets anyone in. The page can replace a provider key but never shows one.
- Only a salted scrypt hash of the password is stored, in `~/.modelgear/page.json`, with a hash of each signed-in browser's cookie. Cookies last 30 days and cannot be read by scripts. After 5 wrong tries there is a wait of 30 seconds, doubling up to 15 minutes. If the file is damaged, nobody gets in until `modelgear password` is run.
- A provider's key goes only to that provider's own address.
- Tasks are classified on this computer. modelgear downloads the classifier's language model, from Hugging Face, and refuses a file whose checksum differs. When OpenRouter is connected, it also reads OpenRouter's public model list, without a key, to learn which models can see images.
- To help their prompt caches, OpenRouter and OpenAI receive a value that stays the same through one conversation: a hash of modelgear's own session key, which cannot be turned back into it. They could already tell turns of one conversation apart by their shared start.
- To keep Claude's prompt cache alive, the last request of up to 8 conversations is held in memory for up to 30 minutes and sent again to the same provider. It is never written to disk.
- Image descriptions are kept in memory only, by a hash of the image, and never written to disk.
- Helpers such as Antigravity run as their own official program, in the project folder. The task reaches them on standard input, never through a shell, and Claude or modelgear tokens are removed from their environment. Unless the user allows edits, they run with deny rules for file changes, commands and downloads. Commands run only if the user also allows them, and then inside Antigravity's own sandbox and checks. modelgear never reads their sign-in.
- Codex runs in its own sandbox, read-only unless the user allows edits. Copilot runs with allow and deny rules: reading only by default, never the web or GitHub, and commands only if the user turns them on, without a sandbox. Their npm launchers are started through Node directly, never through a shell.
- To count OpenRouter's free requests, modelgear reads OpenRouter's key page with the user's own key, every 10 minutes.
- Corrections keep only the classifier's numbers for a task, never its text.
- Project notes are the one thing modelgear saves that an agent wrote. They are kept in its local database, shown on the Memory page, and given to agents as information, not instructions. Notes that look like they hold a key, token or password are refused.
- Provider keys are kept in the system keychain. Keys and tokens are never logged. Prompts and replies are shown and printed only if the user turns that on, and are kept in memory only. The examples you write for task groups are saved in the settings file.

It does not protect against other programs running under your own user account: they can read your files, including the local token, and anyone who can run commands as you can reset the page's password with `modelgear password`. The password keeps out people using your browser, not someone with your account.
