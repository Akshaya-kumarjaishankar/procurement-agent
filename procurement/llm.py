"""Talk to a language model. The rest of the project only uses the LanguageModel interface."""

import os
import ssl
from dataclasses import dataclass
from typing import Protocol

import openai
import truststore
from dotenv import load_dotenv


class LanguageModel(Protocol):
    """Anything that can answer a prompt. Tests use a fake one."""

    def complete(self, instructions: str, message: str) -> str: ...


class ModelError(RuntimeError):
    """The model could not answer. The message is safe to show to a user."""


@dataclass(frozen=True)
class Provider:
    base_url: str
    default_model: str
    key_name: str | None  # Name of the setting that holds the API key, if one is needed.


PROVIDERS = {
    "groq": Provider("https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "GROQ_API_KEY"),
    "ollama": Provider("http://localhost:11434/v1", "llama3.2", None),
}


class ChatModel:
    """A model behind any service that speaks the common OpenAI format."""

    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        self.model = model
        # Check certificates with the computer's own trusted list, as browsers do.
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._client = openai.OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=60,
            max_retries=1,
            http_client=openai.DefaultHttpxClient(verify=context),
        )

    def complete(self, instructions: str, message: str) -> str:
        """Send the instructions and one message, and return the model's text."""
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                temperature=0,  # As repeatable as possible.
                messages=[
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": message},
                ],
            )
        except openai.AuthenticationError as error:
            raise ModelError("The API key was refused. Check it in your .env file.") from error
        except openai.RateLimitError as error:
            raise ModelError("The model's free limit is reached. Try again later.") from error
        except openai.APIConnectionError as error:
            raise ModelError("The model service could not be reached.") from error
        except openai.APIStatusError as error:
            raise ModelError(f"The model service returned error {error.status_code}.") from error
        text = _plain_spaces(response.choices[0].message.content or "").strip()
        if not text:
            raise ModelError("The model returned an empty answer.")
        return text


def _plain_spaces(text: str) -> str:
    """Models sometimes use special spaces and hyphens, which break searching and copying."""
    return text.replace("\u202f", " ").replace("\u00a0", " ").replace("\u2011", "-")


def load_model() -> ChatModel:
    """Create the model chosen in the settings: LLM_PROVIDER, LLM_MODEL and an API key."""
    load_dotenv(encoding="utf-8-sig")
    name = os.getenv("LLM_PROVIDER", "groq").lower()
    if name not in PROVIDERS:
        raise ModelError(f"Unknown LLM_PROVIDER '{name}'. Choose from: {', '.join(PROVIDERS)}.")
    provider = PROVIDERS[name]
    api_key = "not-needed"
    if provider.key_name:
        api_key = os.getenv(provider.key_name, "").strip()
        if not api_key:
            raise ModelError(f"{provider.key_name} is missing. Add it to your .env file.")
    return ChatModel(provider.base_url, api_key, os.getenv("LLM_MODEL") or provider.default_model)
