import json
from io import BytesIO
import unittest
from unittest.mock import patch

from backend import llm


class ModelRequestTests(unittest.TestCase):
    def test_deepseek_flash_disables_thinking_without_changing_other_requests(self):
        for model in ("deepseek-v4.1-flash", "deepseek-v4.1-flash-1017", "custom-model"):
            with self.subTest(model=model), patch.object(llm, "urlopen") as open_request:
                open_request.return_value = BytesIO(b'{"choices":[{"message":{"content":"{}"}}]}')
                self.assertEqual(llm.complete_json("https://model.test", "fixture", model, "prompt", {}), {})
                body = json.loads(open_request.call_args.args[0].data)
                if model == "custom-model":
                    self.assertNotIn("enable_thinking", body)
                else:
                    self.assertIs(body["enable_thinking"], False)
