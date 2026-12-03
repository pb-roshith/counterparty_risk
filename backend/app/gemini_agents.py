"""Gemini counterpart of mistral_agents: stateless agents defined by system instruction and tools."""
from __future__ import annotations

import os

from google import genai
from google.genai import types


def model_name() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")


def client() -> genai.Client:
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    return genai.Client(api_key=key)


def config(system: str, tools: list[types.Tool] | None = None) -> types.GenerateContentConfig:
    return types.GenerateContentConfig(
        system_instruction=system, temperature=0, tools=tools,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))


def generate(system: str, user_input: str) -> str:
    gemini = client()
    try:
        response = gemini.models.generate_content(model=model_name(), contents=user_input, config=config(system))
    except genai.errors.APIError as error:
        raise RuntimeError(f"Gemini request failed: {error}") from error
    if not response.text:
        raise ValueError("Gemini returned no report text")
    return response.text


def function_tools(specs: list[dict]) -> list[types.Tool]:
    """Convert the OpenAI-style tool specs used for Mistral into Gemini function declarations."""
    return [types.Tool(function_declarations=[
        types.FunctionDeclaration(
            name=spec["function"]["name"], description=spec["function"]["description"],
            parameters=types.Schema(type="OBJECT", required=["entity_id"],
                                    properties={"entity_id": types.Schema(type="STRING")}))
        for spec in specs])]
