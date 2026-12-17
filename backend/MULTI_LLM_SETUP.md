# ChangeRadar — Multi-LLM setup

## What changed

The backend now has a role-based model router. Agents request a capability
(`coding`, `reasoning`, `general`, or `vision`) and the router creates the
configured LangChain chat model. Agent files do not hard-code provider/model
names.

Supported providers:
- `openrouter` — OpenRouter hosted chat models through LangChain's OpenAI-compatible chat integration.
- `ollama` — local Ollama models.
- `openai` / `openai_compatible` — OpenAI API or compatible hosted endpoints.
- `huggingface` — Hugging Face Inference Endpoints through `langchain-huggingface`.

The `/api/v1/ai/models` endpoint returns configured model metadata. It never
returns API keys.

## Keep your existing setup working first

Copy the variables from `.env.example` into your existing `backend/.env`,
or keep your existing `.env`. All role-specific settings can initially use
your installed `llama-3.2-3b-it:latest`.

Install the additional dependency:

```powershell
cd backend
python -m pip install -r requirements.txt
```

Check that the existing model is available:

```powershell
ollama list
```

If it is not listed:

```powershell
ollama pull llama-3.2-3b-it:latest
```

Start the backend using your existing command.

## Enable separate local models

Once the basic app works, download models appropriate for your machine.
These are examples; choose model sizes that fit your available RAM/VRAM.

```powershell
ollama pull qwen2.5-coder:7b
ollama pull deepseek-r1:8b
ollama pull llama3.2:3b
```

Then set the role variables in `backend/.env`:

```dotenv
CODING_LLM_PROVIDER=ollama
CODING_LLM_MODEL=qwen2.5-coder:7b
CODING_LLM_BASE_URL=http://localhost:11434

REASONING_LLM_PROVIDER=ollama
REASONING_LLM_MODEL=deepseek-r1:8b
REASONING_LLM_BASE_URL=http://localhost:11434

GENERAL_LLM_PROVIDER=ollama
GENERAL_LLM_MODEL=llama3.2:3b
GENERAL_LLM_BASE_URL=http://localhost:11434
```

Restart the backend after editing `.env`. The application reads environment
configuration at process startup.

## OpenAI-compatible endpoint

```dotenv
CODING_LLM_PROVIDER=openai_compatible
CODING_LLM_MODEL=provider-model-id
CODING_LLM_BASE_URL=https://provider.example/v1
CODING_LLM_API_KEY=your-secret
```

Use the exact base URL and model identifier supplied by your provider. Do not
commit `.env` or share API keys.

## Hugging Face Inference

```dotenv
REASONING_LLM_PROVIDER=huggingface
REASONING_LLM_MODEL=organization/model-id
HUGGINGFACE_API_TOKEN=hf_your_token
```

The selected model must support text generation and be available to your
Hugging Face account.

## Verify the registry

Open:

`http://127.0.0.1:8000/api/v1/ai/models`

Expected response shape:

```json
{
  "models": {
    "coding": {
      "provider": "ollama",
      "model": "qwen2.5-coder:7b",
      "configured": true
    },
    "reasoning": {
      "provider": "ollama",
      "model": "deepseek-r1:8b",
      "configured": true
    }
  }
}
```

The response also includes general and vision roles, base URLs, temperature,
and whether credentials are configured. It never includes credential values.

## Important implementation notes

- Role configuration is resolved from environment variables. Restart the API
  after changing model settings.
- Model objects are cached per role/configuration for the process lifetime.
- The coding and reasoning agents currently use the existing ChangeRadar tool
  registry. Before adding write-capable tools, put human approval and audit
  logging in front of those operations.
- The vision role is a configuration slot. A vision-capable model must be
  selected before image/diagram analysis can work.
- A configured model is not necessarily reachable. The endpoint reports
  configuration, not live inference health. Model connectivity should be
  tested separately.
- Model output is untrusted. Validate proposed code, SQL, commands and release
  actions with deterministic checks and human approval.
