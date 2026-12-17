"""Azure Responses API compatibility for the LangChain OpenAI client."""
from langchain_openai import ChatOpenAI


class AzureResponsesChatModel(ChatOpenAI):
    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        for item in payload.get("input", []):
            # LangChain 0.3 omits the discriminator on plain message items.
            if isinstance(item, dict) and "role" in item and "content" in item:
                item.setdefault("type", "message")
        return payload
