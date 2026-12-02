"""Optional generative answers through any OpenAI-compatible chat API.

Off by default (the assistant answers extractively). To turn it on, set:
    LLM_API_KEY   your key
    LLM_BASE_URL  e.g. https://api.openai.com/v1  or
                  https://generativelanguage.googleapis.com/v1beta/openai  (Gemini)
    LLM_MODEL     e.g. gpt-4o-mini  or  gemini-2.0-flash
The model only sees the retrieved notes and must cite them; the assistant then
scores the answer's groundedness (every number must appear in a cited note).
"""
from __future__ import annotations

import json
import os
import urllib.request

SYSTEM = ("You answer questions about synthetic patient records. Use ONLY the numbered notes provided. "
          "Cite every fact with its note number like [1]. If the notes do not contain the answer, reply exactly: "
          "\"I couldn't find this in the available records.\" Never give diagnoses, dosing or treatment advice.")


class OpenAICompatibleLLM:
    def __init__(self, api_key: str, base_url: str, model: str, timeout: float = 20.0):
        self.api_key, self.base_url, self.model, self.timeout = api_key, base_url.rstrip("/"), model, timeout

    def generate(self, question: str, citations: list[dict]) -> str:
        context = "\n".join(f"[{c['n']}] ({c['date']}, {c['patient_id']}) {c['text']}" for c in citations)
        body = {"model": self.model, "temperature": 0,
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": f"Notes:\n{context}\n\nQuestion: {question}"}]}
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {self.api_key}",
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read())["choices"][0]["message"]["content"].strip()


def from_env() -> OpenAICompatibleLLM | None:
    key = os.getenv("LLM_API_KEY")
    if not key:
        return None
    return OpenAICompatibleLLM(key, os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
                               os.getenv("LLM_MODEL", "gpt-4o-mini"))
