# check-prompt-secrets

## 1. Name and localization
- **English name:** check-prompt-secrets (UserPromptSubmit Hook)
- **Translation / Gist:**

```text
A secret in the prompt of a person: the person gets the advice to replace the key, and the model is told not to repeat it in answers, commands, and files.
```
## 2. Full description
The model gets a key that a person pasted into a prompt, and the key stays in the log of the session. The hook warns about it and names a replacement: put the value into [`.env`](../getting-started/settings/secrets.md) and name only the variable in the prompt.

**The hook does not stop the prompt.** A stop would erase the whole typed text, and sometimes a person passes a key on purpose, so that the model writes it to `.env`.

**What counts as a secret:**

- a key of a known form: a GitHub token, an AWS key, a private SSH key;
- a password in the address of a remote machine, for example in the connection string of a database;
- a password that is named in words: "database password: …", `DB_PASSWORD=…`.

An example key from documentation, a placeholder such as `your-api-key`, the name of a variable, and a reference to a setting do not count as a secret.

The hook warns about the same prompt once per session. The harness records neither the prompt nor the key: the [decision journal](../reference/hooks.md#decision-journal) keeps only the fact of the warning, and the hook recognizes a repetition by the digest of the prompt.
## 3. Contracts
- **Input (Input/Brief):** The JSON of the event through stdin with the text of the prompt. The event is called `UserPromptSubmit` in Claude Code and Codex, `BeforeAgent` in Gemini CLI, and `PreInvocation` in Antigravity. The rule is not wired in Grok Build: it shows the answer of a hook to a prompt only when the hook stopped that prompt.
- **Output (Output/Report):** code `0`. A found secret gives the verdict `warn` with the `reason_code` `secret-in-prompt`. The message shows `<секрет>` instead of the value.
## Source

[prompt_secrets.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/prompt_secrets.py), [secret_patterns.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/secret_patterns.py)

## See also {#see-also}

- [Secrets and tokens](../getting-started/settings/secrets.md): where to put a key instead of the prompt.
- [protect-secrets](protect-secrets.md): what does not let the model read and send a key.
- [Hook policy and profiles](../reference/hooks.md): what gets into the decision journal and what does not.
- [Hooks and profiles](../concepts/hooks.md): which AIs report the prompt of a person.
