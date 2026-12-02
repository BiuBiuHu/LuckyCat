"""LLM 默认指向 DeepSeek 最强档；不触网、不读真实密钥。"""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from luckycat import llm_client


class TestLlmConfig(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.copy()
        # 运行机的 .env / Secrets 里可能有真实 Key；不清掉会让断言失败并把 Key 打进测试输出
        for k in list(os.environ):
            if k.startswith(("LLM_", "DEEPSEEK_", "DASHSCOPE_")):
                os.environ.pop(k, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_defaults_are_deepseek_v4_pro(self):
        for k in list(os.environ):
            if k.startswith("LLM_") or k in (
                "DEEPSEEK_API_KEY",
                "DASHSCOPE_API_KEY",
                "LLM_API_KEY_QWen",
            ):
                os.environ.pop(k, None)
        cfg = llm_client.llm_config()
        self.assertEqual(cfg["base_url"], "https://api.deepseek.com")
        self.assertEqual(cfg["model"], "deepseek-v4-pro")
        self.assertEqual(cfg["provider"], "deepseek")
        self.assertFalse(cfg["ready"])

    def test_deepseek_key_preferred(self):
        os.environ["LLM_BASE_URL"] = "https://api.deepseek.com"
        os.environ["DEEPSEEK_API_KEY"] = "sk-test-deepseek"
        os.environ["DASHSCOPE_API_KEY"] = "sk-test-qwen"
        cfg = llm_client.llm_config()
        self.assertTrue(cfg["ready"])
        self.assertEqual(cfg["api_key"], "sk-test-deepseek")
        self.assertEqual(cfg["provider"], "deepseek")

    def test_llm_api_key_ds_preferred(self):
        os.environ["LLM_BASE_URL"] = "https://api.deepseek.com"
        os.environ["LLM_API_KEY_DS"] = "sk-from-cursor-secret"
        os.environ["DEEPSEEK_API_KEY"] = "sk-legacy-name"
        cfg = llm_client.llm_config()
        self.assertTrue(cfg["ready"])
        self.assertEqual(cfg["api_key"], "sk-from-cursor-secret")

    def test_deepseek_does_not_use_dashscope_key(self):
        os.environ["LLM_BASE_URL"] = "https://api.deepseek.com"
        os.environ.pop("DEEPSEEK_API_KEY", None)
        os.environ["LLM_API_KEY"] = "sk-test-qwen"
        os.environ["DASHSCOPE_API_KEY"] = "sk-test-qwen"
        os.environ["LLM_API_KEY_QWen"] = "sk-test-qwen"
        cfg = llm_client.llm_config()
        self.assertFalse(cfg["ready"])
        self.assertEqual(cfg["provider"], "deepseek")

    def test_deepseek_accepts_distinct_llm_api_key(self):
        os.environ["LLM_BASE_URL"] = "https://api.deepseek.com"
        os.environ.pop("DEEPSEEK_API_KEY", None)
        os.environ["LLM_API_KEY"] = "sk-deepseek-only"
        os.environ["DASHSCOPE_API_KEY"] = "sk-test-qwen"
        cfg = llm_client.llm_config()
        self.assertTrue(cfg["ready"])
        self.assertEqual(cfg["api_key"], "sk-deepseek-only")

    def test_model_env_override(self):
        os.environ["LLM_BASE_URL"] = "https://api.deepseek.com"
        os.environ["LLM_MODEL"] = "deepseek-flash"
        os.environ["DEEPSEEK_API_KEY"] = "sk-x"
        cfg = llm_client.llm_config()
        self.assertEqual(cfg["model"], "deepseek-flash")

    def test_constants(self):
        self.assertEqual(llm_client.DEFAULT_MODEL, "deepseek-v4-pro")
        self.assertEqual(llm_client.DEFAULT_BASE, "https://api.deepseek.com")


if __name__ == "__main__":
    unittest.main()
