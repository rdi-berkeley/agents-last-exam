# Configure the LLM judge

Tasks marked "LLM judge" in the [task list](tasks.md) use a language model to grade part of the submission. They need judge access even when you run the oracle.

Save your settings as `judge.toml`, for example:

```toml
[verification.llm]
provider = "openai"
dialect = "openai-responses"
model = "gpt-6-astra"
reasoning_effort = "high"
```

Put the provider key in Orbit's local `.env` and pass the file with `--config judge.toml`. A different judge can change scores, so report which one you used. See [Orbit's judge configuration](https://github.com/AgentsLastExam/orbit/blob/main/docs/specs/verification.md) for other providers.
