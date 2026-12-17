import unittest

from kmai_scanner.code_scanner import scan_code_snippet


class RequestsToolChecksTests(unittest.TestCase):
    def test_default_open_and_required_optin_are_distinct(self):
        prefix = ("from langchain_community.utilities.requests import GenericRequestsWrapper as Wrapper\n"
                  "class BaseRequestsTool:\n    requests_wrapper: Wrapper\n")
        suffix = ("class RequestsGetTool(BaseRequestsTool):\n    def _run(self, url):\n"
                  "        return self.requests_wrapper.get(url)\n")
        optin = ("    def __init__(self, **kwargs):\n"
                 "        if not kwargs.get('allow_dangerous_requests', False):\n"
                 "            raise ValueError('disabled')\n        super().__init__(**kwargs)\n")
        rule = "KMA-AI-REQUESTS-TOOL-OPTIN"
        self.assertIn(rule, {f["rule_id"] for f in scan_code_snippet(prefix + suffix)["findings"]})
        self.assertNotIn(rule, {f["rule_id"] for f in scan_code_snippet(prefix + optin + suffix)["findings"]})

    def test_oauth_public_url_and_prompt_prose_are_not_misclassified(self):
        code = ('client.register(access_token_url="https://example.org/oauth/access_token")\n'
                'feedback = f"Select another agent from: {agents}."\n'
                'selector_prompt = f"You are in a game. Select the next role from {roles}. Return only a name."\n')
        self.assertEqual(scan_code_snippet(code)["findings"], [])
