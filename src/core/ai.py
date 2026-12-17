"""Camada compartilhada de acesso aos provedores de IA (Gemini, OpenAI, Anthropic).

O provedor é escolhido pela variável de ambiente ``AI_PROVIDER`` e o modelo pode ser
sobrescrito por ``AI_MODEL``. Cada domínio (fatura de cartão, inbox, ...) monta o próprio
prompt e reaproveita esta camada para conversar com o provedor configurado.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_AI_PROVIDER = "gemini"

RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})

SUPPORTED_MIME_TYPES = frozenset(
    {
        "application/pdf",
        "image/png",
        "image/jpeg",
        "image/webp",
    }
)


class AIError(Exception):
    """Erro genérico ao conversar com o provedor de IA."""


class AIConfigurationError(AIError):
    """Provedor ausente, desconhecido ou sem credencial configurada."""


class AIUnavailableError(AIError):
    """Falha temporária do provedor (rede, rate limit, indisponibilidade)."""


class AIResponseError(AIError):
    """O provedor respondeu, mas o conteúdo não pôde ser interpretado."""


@dataclass(frozen=True)
class AIAttachment:
    """Arquivo enviado junto com o prompt."""

    data: bytes
    mime_type: str
    filename: str = "arquivo"

    @property
    def is_pdf(self) -> bool:
        return self.mime_type == "application/pdf"

    @property
    def base64_data(self) -> str:
        return base64.b64encode(self.data).decode("ascii")


class BaseAIProvider:
    provider_label = "IA"
    provider_name = ""
    default_model = ""

    def __init__(self, api_key: str, model_name: str = ""):
        if not api_key:
            raise AIConfigurationError(
                f"Configure a chave da API do provedor {self.provider_label}."
            )
        self.api_key = api_key
        self.model_name = model_name or self.default_model

    def generate_text(
        self,
        *,
        prompt: str,
        attachments: list[AIAttachment] | None = None,
    ) -> str:
        """Envia prompt (com anexos opcionais) e devolve o texto da resposta."""
        return self._generate(prompt=prompt, attachments=attachments or [], schema=None)

    def generate_json(
        self,
        *,
        prompt: str,
        attachments: list[AIAttachment] | None = None,
        schema: dict[str, Any] | None = None,
        schema_name: str = "resultado",
    ) -> Any:
        """Envia prompt pedindo resposta estruturada e devolve o JSON já decodificado."""
        raw_text = self._generate(
            prompt=prompt,
            attachments=attachments or [],
            schema=schema,
            schema_name=schema_name,
        )
        return parse_json_response(raw_text, provider_label=self.provider_label)

    # -- API interna dos provedores -------------------------------------------------
    def _generate(
        self,
        *,
        prompt: str,
        attachments: list[AIAttachment],
        schema: dict[str, Any] | None,
        schema_name: str = "resultado",
    ) -> str:
        raise NotImplementedError

    def _unavailable(self, exc: Exception) -> AIUnavailableError:
        return AIUnavailableError(
            f"API {self.provider_label} indisponivel, aguarde ..."
        )


def parse_json_response(raw_text: str, *, provider_label: str = "IA") -> Any:
    cleaned = (raw_text or "").replace("```json", "").replace("```", "").strip()
    if not cleaned:
        raise AIResponseError(f"O {provider_label} não retornou conteúdo.")
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AIResponseError(f"O {provider_label} retornou JSON inválido.") from exc


class GeminiProvider(BaseAIProvider):
    provider_label = "Gemini"
    provider_name = "gemini"
    default_model = "gemini-2.5-flash"

    def __init__(self, api_key: str, model_name: str = ""):
        from google import genai

        super().__init__(api_key, model_name)
        self.client = genai.Client(api_key=api_key)

    def _generate(
        self,
        *,
        prompt: str,
        attachments: list[AIAttachment],
        schema: dict[str, Any] | None,
        schema_name: str = "resultado",
    ) -> str:
        from google.genai import errors as genai_errors
        from google.genai import types

        contents = [
            types.Part.from_bytes(data=item.data, mime_type=item.mime_type)
            for item in attachments
        ]
        contents.append(types.Part.from_text(text=prompt))

        config: dict[str, Any] | None = None
        if schema is not None:
            # response_json_schema aceita JSON Schema padrão; response_schema usa um
            # dialeto próprio que não suporta "type" em lista (ex.: ["string", "null"]).
            config = {
                "response_mime_type": "application/json",
                "response_json_schema": schema,
            }

        try:
            response = self._call(contents=contents, config=config)
        except genai_errors.ServerError as exc:
            raise self._unavailable(exc) from exc
        except genai_errors.APIError as exc:
            if getattr(exc, "code", None) in RETRYABLE_STATUS_CODES:
                raise self._unavailable(exc) from exc
            raise AIError(str(exc)) from exc
        return response.text or ""

    def _call(self, *, contents: list[Any], config: dict[str, Any] | None):
        if config is None:
            return self.client.models.generate_content(
                model=self.model_name,
                contents=contents,
            )
        try:
            return self.client.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=config,
            )
        except (AttributeError, TypeError, ValueError) as exc:
            # Schemas com construções não suportadas pelo SDK: repete pedindo apenas JSON.
            logger.warning("Gemini rejeitou o schema (%s); usando JSON simples.", exc)
            return self.client.models.generate_content(
                model=self.model_name,
                contents=contents,
                config={"response_mime_type": "application/json"},
            )


class OpenAIProvider(BaseAIProvider):
    provider_label = "OpenAI"
    provider_name = "openai"
    default_model = "gpt-4.1"

    def __init__(self, api_key: str, model_name: str = ""):
        from openai import OpenAI

        super().__init__(api_key, model_name)
        self.client = OpenAI(api_key=api_key)

    def _generate(
        self,
        *,
        prompt: str,
        attachments: list[AIAttachment],
        schema: dict[str, Any] | None,
        schema_name: str = "resultado",
    ) -> str:
        import openai

        content: list[dict[str, Any]] = []
        for item in attachments:
            data_url = f"data:{item.mime_type};base64,{item.base64_data}"
            if item.is_pdf:
                content.append(
                    {
                        "type": "input_file",
                        "filename": item.filename,
                        "file_data": data_url,
                    }
                )
            else:
                content.append({"type": "input_image", "image_url": data_url})
        content.append({"type": "input_text", "text": prompt})

        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "input": [{"role": "user", "content": content}],
        }
        if schema is not None:
            kwargs["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "strict": True,
                    "schema": schema,
                }
            }

        try:
            response = self.client.responses.create(**kwargs)
        except openai.APIConnectionError as exc:
            raise self._unavailable(exc) from exc
        except openai.APIStatusError as exc:
            if getattr(exc, "status_code", None) in RETRYABLE_STATUS_CODES:
                raise self._unavailable(exc) from exc
            raise AIError(str(exc)) from exc
        return response.output_text or ""


class AnthropicProvider(BaseAIProvider):
    provider_label = "Claude"
    provider_name = "anthropic"
    default_model = "claude-sonnet-5"

    def __init__(self, api_key: str, model_name: str = ""):
        from anthropic import Anthropic

        super().__init__(api_key, model_name)
        self.client = Anthropic(api_key=api_key)

    def _generate(
        self,
        *,
        prompt: str,
        attachments: list[AIAttachment],
        schema: dict[str, Any] | None,
        schema_name: str = "resultado",
    ) -> str:
        import anthropic

        content: list[dict[str, Any]] = []
        for item in attachments:
            block_type = "document" if item.is_pdf else "image"
            content.append(
                {
                    "type": block_type,
                    "source": {
                        "type": "base64",
                        "media_type": item.mime_type,
                        "data": item.base64_data,
                    },
                }
            )
        text_prompt = prompt
        if schema is not None:
            # A API de mensagens não possui structured outputs nativo: o schema vai no prompt.
            text_prompt = (
                f"{prompt}\n\nResponda apenas com um JSON válido que siga este JSON Schema:\n"
                f"{json.dumps(schema, ensure_ascii=False)}"
            )
        content.append({"type": "text", "text": text_prompt})

        try:
            message = self.client.messages.create(
                model=self.model_name,
                max_tokens=8192,
                messages=[{"role": "user", "content": content}],
            )
        except anthropic.APIConnectionError as exc:
            raise self._unavailable(exc) from exc
        except anthropic.APIStatusError as exc:
            if getattr(exc, "status_code", None) in RETRYABLE_STATUS_CODES:
                raise self._unavailable(exc) from exc
            raise AIError(str(exc)) from exc
        return "".join(
            block.text for block in message.content if getattr(block, "type", "") == "text"
        )


PROVIDER_ALIASES = {
    "claude": "anthropic",
    "claude-code": "anthropic",
    "google": "gemini",
    "gpt": "openai",
}

PROVIDERS: dict[str, tuple[type[BaseAIProvider], tuple[str, ...]]] = {
    "gemini": (GeminiProvider, ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
    "openai": (OpenAIProvider, ("OPENAI_API_KEY",)),
    "anthropic": (AnthropicProvider, ("ANTHROPIC_API_KEY",)),
}


def resolve_provider_name(provider: str = "") -> str:
    name = (provider or os.getenv("AI_PROVIDER") or DEFAULT_AI_PROVIDER).strip().lower()
    return PROVIDER_ALIASES.get(name, name)


def build_provider(provider: str = "", model_name: str = "") -> BaseAIProvider:
    """Instancia o provedor definido em AI_PROVIDER (ou o informado explicitamente)."""
    name = resolve_provider_name(provider)
    entry = PROVIDERS.get(name)
    if entry is None:
        options = ", ".join(sorted(PROVIDERS))
        raise AIConfigurationError(
            f"Provedor de IA desconhecido em AI_PROVIDER: '{name}'. Use um de: {options}."
        )
    provider_class, key_names = entry
    api_key = next((os.getenv(key, "") for key in key_names if os.getenv(key)), "")
    model = model_name or os.getenv("AI_MODEL", "").strip()
    return provider_class(api_key, model)
