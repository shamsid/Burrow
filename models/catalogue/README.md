# Model catalogue

Signed JSON catalogue shipped with each app version (M1-12). Each entry: name, role (chat, embedding, reranker, vision), download URL per format (GGUF, plus MLX for chat models on Apple silicon), SHA-256, size, context length, memory needed and licence.

First defaults:

| Role | 8 GB | 16 GB |
| --- | --- | --- |
| Chat | Qwen 3.5 4B | Qwen 3.5 9B |
| Embedding | Qwen3-Embedding-0.6B | Qwen3-Embedding-0.6B |
| Reranker | Qwen3-Reranker-0.6B | Qwen3-Reranker-0.6B |

Models are never bundled in the installer; they download on first run and are checked against the hash.
