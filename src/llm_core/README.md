# LLM Handling

This module centralizes model configuration, adapters and utilities for interacting with different LLM providers (OpenAI, Anthropic, Ollama, etc.).

The main files are:
- `config_llms_template.json`: template for model configuration (copy to `config_llms.json` and fill API keys/overrides).
- `__init__.py`: package entry points and shared configuration.
- `utils/`: utility functions for invoking model reliably and tracking usage/costs.

Setup:

```bash
cp src/llm_core/config_llms_template.json src/llm_core/config_llms.json
# edit src/llm_core/config_llms.json with your API keys and desired model entries
