"""Where a person may be sent after approving. Runs without a site or a database."""

import unittest

from shopreme_aiconnect.signin.claude import may_return_to

APPS = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CODE = "https://claude.ai/oauth/claude-code-client-metadata"


class ReturnAddress(unittest.TestCase):
    def test_allowed(self):
        for client, uri in (
            (APPS, "https://claude.ai/api/mcp/auth_callback"), (CODE, "http://localhost/callback"),
            (CODE, "http://localhost:3118/callback"), (CODE, "http://127.0.0.1:50000/callback"),
        ):
            self.assertTrue(may_return_to(client, uri), uri)

    def test_refused(self):
        for client, uri in (
            (APPS, "https://claude.ai/api/mcp/auth_callback/"), (APPS, "https://claude.ai/api/mcp/auth_callback?x=1"),
            (APPS, "https://claude.ai:444/api/mcp/auth_callback"), (APPS, "http://localhost:3118/callback"),
            (APPS, "https://claude.ai.evil.test/api/mcp/auth_callback"), (APPS, None), (None, None),
            (CODE, "https://claude.ai/api/mcp/auth_callback"), (CODE, "http://localhost:80@evil.test/callback"),
            (CODE, "http://a@localhost:80/callback"), (CODE, "http://localhost:80/callback#x"),
            (CODE, "http://localhost:80/other"), (CODE, "http://localhost:99999/callback"), (CODE, "http://localhost:x/callback"),
            (CODE, "https://localhost:80/callback"), ("https://evil.test/doc", "https://evil.test/callback"),
        ):
            self.assertFalse(may_return_to(client, uri), uri)


if __name__ == "__main__":
    unittest.main()
