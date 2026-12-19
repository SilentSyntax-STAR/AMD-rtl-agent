"""LLM backend: one OpenAI-compatible endpoint, plus a mock for dry runs.

Thinking settings come only from ``manifest.json -> generation``; the baseline
reads the same block, so both sides run the model in the same mode.
"""

from __future__ import annotations

import json
import os
import re
import time


class LLMError(RuntimeError):
    pass


def _generation() -> dict:
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "manifest.json")
    try:
        with open(path, encoding="utf-8") as fh:
            gen = json.load(fh).get("generation") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    out = {}
    kwargs = gen.get("chat_template_kwargs")
    if isinstance(kwargs, dict):
        kwargs = {k: v for k, v in kwargs.items()
                  if isinstance(k, str) and isinstance(v, (bool, int, float, str))}
        if kwargs:
            out["chat_template_kwargs"] = kwargs
    effort = gen.get("reasoning_effort")
    if isinstance(effort, str) and effort:
        out["reasoning_effort"] = effort
    return out


class LLMResult:
    def __init__(self, text: str, tokens_in: int = 0, tokens_out: int = 0,
                 finish_reason: str = "", tool_calls: list | None = None,
                 message: dict | None = None):
        self.text = text
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out
        self.finish_reason = finish_reason
        self.tool_calls = tool_calls or []      # OpenAI tool_calls（原样）
        self.message = message or {}            # 原始 assistant message，可原样回填


class LLM:
    def __init__(self) -> None:
        self.backend = os.environ.get("LLM_BACKEND", "mock").strip().lower()
        self.model = os.environ.get("LLM_MODEL", "mock-model")
        self.base_url = os.environ.get("LLM_BASE_URL", "").rstrip("/")
        self.api_key = os.environ.get("LLM_API_KEY", "")
        # 16384 与基线一致：推理模型先输出思考，上限过小会在写出代码前被截断
        self.max_tokens = int(os.environ.get("LLM_MAX_TOKENS", "16384"))
        self.temperature = float(os.environ.get("LLM_TEMPERATURE", "0.2"))
        self.timeout_s = float(os.environ.get("LLM_TIMEOUT_S", "600"))
        self.retries = int(os.environ.get("LLM_RETRIES", "1"))
        self.generation = _generation()
        if self.backend == "openai" and not self.base_url:
            raise LLMError("LLM_BACKEND=openai requires LLM_BASE_URL")

    def describe(self) -> dict:
        return {"backend": self.backend, "model": self.model,
                "base_url": self.base_url or None, "max_tokens": self.max_tokens,
                "temperature": self.temperature, "generation": self.generation}

    def chat(self, messages: list[dict], timeout_s: float | None = None,
             deadline: float | None = None, max_tokens: int | None = None,
             temperature: float | None = None, role: str = "",
             tools: list | None = None, tool_choice: str | None = None) -> LLMResult:
        if self.backend == "mock":
            return self._mock(messages, role)
        if self.backend != "openai":
            raise LLMError("unknown LLM_BACKEND: %r" % self.backend)
        return self._openai(messages, timeout_s, deadline, max_tokens, temperature,
                            tools, tool_choice)

    # ---------------------------------------------------------------- openai

    def _openai(self, messages, timeout_s, deadline, max_tokens, temperature,
                tools=None, tool_choice=None) -> LLMResult:
        import requests

        payload = {"model": self.model, "messages": messages,
                   "max_tokens": max_tokens or self.max_tokens,
                   "temperature": self.temperature if temperature is None else temperature,
                   "stream": False}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"
        payload.update(self.generation)
        timeout = timeout_s or self.timeout_s
        last: Exception | None = None
        for _ in range(self.retries + 1):
            if deadline is not None and time.monotonic() > deadline:
                break
            try:
                resp = requests.post(self.base_url + "/chat/completions",
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": "Bearer " + self.api_key}
                                                 if self.api_key else {})},
                                     data=json.dumps(payload), timeout=timeout)
            except Exception as exc:
                last = LLMError("%s: %s" % (type(exc).__name__, exc))
                continue
            if resp.status_code in (429, 500, 502, 503, 504):
                last = LLMError("HTTP %d: %s" % (resp.status_code, resp.text[:300]))
                continue
            if resp.status_code != 200:
                raise LLMError("HTTP %d: %s" % (resp.status_code, resp.text[:500]))
            try:
                return self._parse(resp.json())
            except LLMError:
                raise
            except Exception as exc:
                last = LLMError("unexpected response: %s" % exc)
        raise last or LLMError("LLM 调用未发出：截止时间已到")

    @staticmethod
    def _parse(body: dict) -> LLMResult:
        try:
            choice = body["choices"][0]
            message = choice["message"] or {}
            text = message.get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("unexpected response shape: %s" % str(body)[:400]) from exc
        usage = body.get("usage") or {}
        return LLMResult(text, int(usage.get("prompt_tokens", 0) or 0),
                         int(usage.get("completion_tokens", 0) or 0),
                         choice.get("finish_reason") or "",
                         message.get("tool_calls") or [], message)

    # ------------------------------------------------------------------ mock

    def _mock(self, messages: list[dict], role: str = "") -> LLMResult:
        """Exercise the same path without a model; ``role`` picks the stub."""
        user = "\n".join(m.get("content") or "" for m in messages if m["role"] == "user")
        return LLMResult("```verilog\n" + _mock_dut(user) + "```\n")


def _mock_dut(user: str) -> str:
    from .tools import ports_from_prompt

    name, ports = ports_from_prompt(user)
    name = name or "TopModule"
    if not ports:
        return "// MOCK: 题面里没有可解析的端口表\n"
    decls = ["  %s%s %s" % (d, "" if w <= 1 else " [%d:0]" % (w - 1), n)
             for d, w, n in ports]
    drives = ["  assign %s = %s;  // MOCK placeholder" % (n, "1'b0" if w <= 1 else "%d'b0" % w)
              for d, w, n in ports if d == "output"]
    return "module %s (\n%s\n);\n%s\nendmodule\n" % (name, ",\n".join(decls),
                                                     "\n".join(drives))


def strip_think(text: str) -> str:
    """Drop an inline <think> block, if the server did not split it out."""
    text = text or ""
    if "</think>" in text:
        return text.rsplit("</think>", 1)[1]
    return text.split("<think>", 1)[0] if "<think>" in text else text


def extract_code(text: str) -> str:
    """Longest fenced block, else the whole reply when it looks like Verilog."""
    text = strip_think(text)
    blocks = re.findall(r"```(?:systemverilog|verilog|sv|v|)\s*\n(.*?)```", text, re.S)
    if blocks:
        # 取最长的代码块：模型常先回显接口。
        return max(blocks, key=len).strip() + "\n"
    return text.strip() + "\n" if "module" in text and "endmodule" in text else ""
