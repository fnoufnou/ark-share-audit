"""What happens when your own node does not answer."""
import unittest
from unittest import mock

from ark_share_audit import chain

NODE = "http://127.0.0.1:4003/api"


class OwnNode(unittest.TestCase):
    def connect(self, node_height):
        def get(self, url, tries=6):
            if url.startswith(NODE) and node_height is None:
                raise RuntimeError("no answer")
            return {"data": {"block": {"height": node_height if url.startswith(NODE) else 1000}}}
        with mock.patch.object(chain.Client, "get", get), mock.patch.object(chain, "log"):
            return chain.connect(NODE, 900)

    def test_node_in_sync_is_used_and_counts_stay_public(self):
        client, counts = self.connect(998)
        self.assertEqual((client.api, counts.api), (NODE, chain.PUBLIC_API))

    def test_node_that_is_behind_or_silent_is_not_used(self):
        for height in (500, None):
            self.assertEqual(self.connect(height)[0].api, chain.PUBLIC_API)

    def test_request_that_fails_twice_goes_to_the_public_api(self):
        backup = mock.Mock(api=chain.PUBLIC_API)
        backup.get.return_value = {"data": 1}
        client = chain.Client(NODE, 60000, backup=backup)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")), mock.patch("time.sleep"), mock.patch.object(chain, "log"):
            self.assertEqual(client.get(f"{NODE}/wallets/A"), {"data": 1})
        backup.get.assert_called_once_with(f"{chain.PUBLIC_API}/wallets/A")


if __name__ == "__main__":
    unittest.main()
