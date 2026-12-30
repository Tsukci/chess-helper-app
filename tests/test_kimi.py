"""Kimi 客户端（余额查询 / 单轮对话 / 视觉诊断）单元测试。"""
import json
import unittest

from app.chess.kimi import KimiClient, KimiError, format_balance


class FakeResponse:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, payload):
        self.payload = payload
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append((req, timeout))
        return FakeResponse(self.payload)


class TestKimiClient(unittest.TestCase):
    def test_balance_parsing(self):
        body = {"data": {"available_balance": 42.52137, "voucher_balance": 3.76, "cash_balance": 38.76}}
        opener = FakeOpener(body)
        c = KimiClient(api_key="test-key", opener=opener, timeout=5)
        info = c.balance()
        self.assertEqual(info["available"], 42.52137)
        self.assertEqual(info["voucher"], 3.76)
        self.assertEqual(info["cash"], 38.76)
        req, timeout = opener.requests[0]
        self.assertEqual(req.get_method(), "GET")
        self.assertTrue(req.full_url.endswith("/users/me/balance"))
        self.assertEqual(req.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(timeout, 5.0)

    def test_format_balance(self):
        self.assertEqual(format_balance({"available": 42.52137}), "¥42.52")
        self.assertEqual(format_balance({"available": 0}), "¥0.00")
        self.assertEqual(format_balance({}), "¥0.00")
        self.assertEqual(format_balance({"available": "bad"}), "--")
        self.assertEqual(format_balance(None), "--")

    def test_unconfigured_raises(self):
        c = KimiClient(api_key="")
        self.assertFalse(c.configured)
        with self.assertRaises(KimiError):
            c.balance()

    def test_chat_payload_and_reply(self):
        body = {"choices": [{"message": {"content": "hello"}}]}
        opener = FakeOpener(body)
        c = KimiClient(api_key="k", opener=opener)
        out = c.chat([{"role": "user", "content": "hi"}], max_tokens=123, reasoning_effort="low")
        self.assertEqual(out, "hello")
        req, _ = opener.requests[0]
        sent = json.loads(req.data.decode("utf-8"))
        self.assertEqual(sent["model"], "kimi-k3.2-flash")
        self.assertEqual(sent["max_tokens"], 123)
        self.assertEqual(sent["temperature"], 1)
        self.assertEqual(sent["reasoning_effort"], "low")
        self.assertEqual(sent["messages"], [{"role": "user", "content": "hi"}])
        self.assertEqual(req.get_method(), "POST")
        self.assertTrue(req.full_url.endswith("/chat/completions"))

    def test_chat_without_reasoning_effort_omits_field(self):
        opener = FakeOpener({"choices": [{"message": {"content": ""}}]})
        c = KimiClient(api_key="k", opener=opener)
        self.assertEqual(c.chat([{"role": "user", "content": "x"}]), "")
        sent = json.loads(opener.requests[0][0].data.decode("utf-8"))
        self.assertNotIn("reasoning_effort", sent)

    def test_chat_bad_reply_raises(self):
        opened = FakeOpener({"choices": []})
        c = KimiClient(api_key="k", opener=opened)
        with self.assertRaises(KimiError):
            c.chat([{"role": "user", "content": "x"}])
        c2 = KimiClient(api_key="k", opener=FakeOpener({}))
        with self.assertRaises(KimiError):
            c2.chat([{"role": "user", "content": "x"}])

    def test_analyze_image_builds_multimodal_payload(self):
        body = {"choices": [{"message": {"content": '{"cause":"x"}'}}]}
        opener = FakeOpener(body)
        c = KimiClient(api_key="k", opener=opener)
        out = c.analyze_image("看图", b"\xff\xd8\xffabc", mime="image/jpeg", max_tokens=200)
        self.assertEqual(out, '{"cause":"x"}')
        sent = json.loads(opener.requests[0][0].data.decode("utf-8"))
        content = sent["messages"][0]["content"]
        self.assertEqual(content[0], {"type": "text", "text": "看图"})
        self.assertEqual(content[1]["type"], "image_url")
        url = content[1]["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))
        self.assertEqual(sent["reasoning_effort"], "low")
        self.assertEqual(sent["max_tokens"], 200)

    def test_analyze_image_empty_bytes_raises(self):
        c = KimiClient(api_key="k", opener=FakeOpener({}))
        with self.assertRaises(KimiError):
            c.analyze_image("p", b"")

    def test_network_error_wrapped(self):
        def boom(req, timeout=None):
            raise OSError("connection refused")

        c = KimiClient(api_key="k", opener=boom)
        with self.assertRaises(KimiError) as ctx:
            c.balance()
        self.assertIn("请求失败", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
