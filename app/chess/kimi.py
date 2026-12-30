"""Kimi（Moonshot 开放平台）最小客户端：查询账户余额 + 单轮对话。

- API Key 只从环境变量 ``MOONSHOT_API_KEY`` 读取（本机为「用户级环境变量」，桌面启动的
  助手进程也能看到），不写进运行时配置、不写进仓库、不落日志。
- 余额接口 ``GET /v1/users/me/balance``：不消耗 token 额度，可用于界面常驻显示；
- 对话接口 ``POST /v1/chat/completions``：kimi-k3 系列只接受 ``temperature=1``，
  且会先消耗 reasoning tokens，所以 ``max_tokens`` 要留够（默认 500）。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

ENV_API_KEY = "MOONSHOT_API_KEY"
ENV_BASE_URL = "MOONSHOT_BASE_URL"
DEFAULT_BASE_URL = "https://api.moonshot.cn/v1"
DEFAULT_MODEL = "kimi-k3.2-flash"


class KimiError(Exception):
    """Kimi 接口调用失败（未配置 / 网络 / HTTP 错误 / 返回格式异常）。"""


def api_key_from_env() -> str:
    return (os.environ.get(ENV_API_KEY) or "").strip()


class KimiClient:
    """线程安全的最小客户端（无共享可变状态，可每次调用临时创建）。"""

    def __init__(self, api_key=None, base_url=None, timeout=20.0, opener=None):
        raw = api_key_from_env() if api_key is None else api_key
        self.api_key = (raw or "").strip()
        base = base_url or os.environ.get(ENV_BASE_URL) or DEFAULT_BASE_URL
        self.base_url = str(base).rstrip("/")
        self.timeout = float(timeout)
        self._opener = opener or urllib.request.urlopen

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _request(self, method: str, path: str, payload=None) -> dict:
        if not self.configured:
            raise KimiError(f"未配置 {ENV_API_KEY}")
        url = self.base_url + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            raise KimiError(f"HTTP {e.code}: {detail or e.reason}") from e
        except Exception as e:  # 网络错误 / 超时
            raise KimiError(f"请求失败: {e}") from e
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise KimiError(f"返回不是合法 JSON: {e}") from e
        if not isinstance(parsed, dict):
            raise KimiError("返回格式异常（顶层不是对象）")
        return parsed

    def balance(self) -> dict:
        """查询账户余额：返回 ``{'available': 可用, 'voucher': 代金券, 'cash': 现金}``（单位：元）。"""
        data = self._request("GET", "/users/me/balance")
        info = data.get("data") if isinstance(data.get("data"), dict) else {}

        def _f(key: str) -> float:
            try:
                return float(info.get(key, 0.0) or 0.0)
            except (TypeError, ValueError):
                return 0.0

        return {
            "available": _f("available_balance"),
            "voucher": _f("voucher_balance"),
            "cash": _f("cash_balance"),
        }

    def chat(self, messages, *, model=None, max_tokens=500, temperature=1,
             reasoning_effort=None) -> str:
        """单轮/多轮对话，返回 assistant 文本（可能为空字符串）。

        ``reasoning_effort``：k3 系列是推理模型，默认 effort=max 会先花较多 reasoning
        tokens；巡检等轻量场景传 ``"low"`` 可显著减少 token 消耗（实测 2026-12-30 有效）。
        """
        if not messages:
            raise KimiError("messages 不能为空")
        payload = {
            "model": model or DEFAULT_MODEL,
            "messages": list(messages),
            "max_tokens": int(max_tokens),
            "temperature": temperature,
        }
        if reasoning_effort:
            payload["reasoning_effort"] = str(reasoning_effort)
        data = self._request("POST", "/chat/completions", payload)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise KimiError("对话接口返回缺少 choices")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise KimiError("对话接口返回缺少 message")
        return str(message.get("content") or "")

    def analyze_image(self, prompt: str, image_bytes: bytes, *, mime="image/jpeg",
                      model=None, max_tokens=320, temperature=1,
                      reasoning_effort="low") -> str:
        """把一张图片（base64 data URL）连同文字提示发给视觉模型，返回文本回复。

        kimi-k3 系列支持 ``image_url`` 多模态输入（2026-12-30 实测 kimi-k3.2-flash 可用）。
        """
        if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
            raise KimiError("image_bytes 不能为空")
        import base64

        data_url = f"data:{mime};base64,{base64.b64encode(bytes(image_bytes)).decode('ascii')}"
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": str(prompt)},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }]
        return self.chat(
            messages,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )


def format_balance(info: dict) -> str:
    """把 ``balance()`` 的结果格式化成界面文案，例如 ``¥42.52``。"""
    if not isinstance(info, dict):
        return "--"
    try:
        return f"¥{float(info.get('available', 0.0)):.2f}"
    except (TypeError, ValueError):
        return "--"
