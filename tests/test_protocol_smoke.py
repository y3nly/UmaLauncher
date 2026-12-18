from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

import msgpack
from Cryptodome.Cipher import AES


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "umalauncher"))

import carrotjuicer


def frame(message_type: int, payload: bytes) -> bytes:
    return bytes((message_type,)) + len(payload).to_bytes(2, "big") + payload


class CarrotBlenderProtocolFunctionalTests(unittest.TestCase):
    def test_encrypted_multipart_response_and_request_are_dispatched(self):
        response_payload = {"data": {"chara_info": {"turn": 3}}}
        plaintext = b"\0\0\0\0" + msgpack.packb(response_payload)
        plaintext += b"\0" * (-len(plaintext) % AES.block_size)
        key = bytes(range(16))
        iv = bytes(range(16, 32))
        encrypted = AES.new(key, AES.MODE_CBC, iv=iv).encrypt(plaintext)

        juicer = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        juicer.encrypted_data = None
        juicer.key = None
        juicer.iv = None
        juicer._multipart_chunks = None
        juicer.handle_response = mock.Mock()
        juicer.handle_request = mock.Mock()

        split_at = len(encrypted) // 2
        chunks_left = juicer.process_carrotblender_datagram(bytes((4, 2)))
        chunks_left = juicer.process_carrotblender_datagram(
            frame(5, encrypted[:split_at]), chunks_left
        )
        chunks_left = juicer.process_carrotblender_datagram(
            frame(5, encrypted[split_at:]), chunks_left
        )
        juicer.process_carrotblender_datagram(frame(1, key), chunks_left)
        juicer.process_carrotblender_datagram(frame(2, iv), chunks_left)

        self.assertEqual(chunks_left, 0)
        juicer.handle_response.assert_called_once_with(
            response_payload, is_json=True
        )

        request_payload = b"\0\0\0\0" + msgpack.packb({"current_turn": 4})
        juicer.process_carrotblender_datagram(frame(3, request_payload))
        juicer.handle_request.assert_called_once_with(
            request_payload, is_json=True
        )

    @mock.patch.object(carrotjuicer.util, "show_error_box")
    def test_grandmasters_scenario_only_response_refreshes_current_helper(self, error_box):
        juicer = carrotjuicer.CarrotJuicer.__new__(carrotjuicer.CarrotJuicer)
        juicer.threader = SimpleNamespace(settings=defaultdict(bool))
        juicer.grand_live_suggester = carrotjuicer.grand_live.GrandLiveSuggester()
        juicer.runtime_extensions = mock.Mock()
        juicer.training_tracker = mock.Mock()
        render = mock.Mock(return_value=None)
        juicer.helper_table = SimpleNamespace(create_helper_elements=render)
        previous = {
            "chara_info": {"scenario_id": 5, "turn": 15},
            "home_info": {"command_info_array": []},
            "venus_data_set": {
                "spirit_info_array": [{"spirit_num": 1, "spirit_id": 2}],
                "venus_chara_command_info_array": [{"spirit_id": 2}],
            },
        }
        juicer.last_helper_data = previous
        # An explicit empty board clears it. A previous offer must not resurface.
        update = {"spirit_info_array": []}
        juicer.handle_response({"data": {"venus_data_set": update}})
        expected = dict(previous, venus_data_set=update)
        render.assert_called_once_with(expected, previous)
        self.assertEqual(juicer.last_helper_data, expected)
        render.reset_mock()

        home = {"command_info_array": [{"command_id": 101, "training_partner_array": [109]}]}
        placement = {"evaluation_info_array": [{"target_id": 109, "chara_id": 9041}]}
        juicer.handle_response({"data": {"venus_data_set": placement, "home_info": home}})
        render.assert_called_once_with(dict(expected, home_info=home, venus_data_set=placement), expected)
        render.reset_mock()

        for empty in (None, {}, {"spirit_info_array": None}, {"race_scenario": "race"}):
            juicer.handle_response({"data": {"venus_data_set": empty}})
        juicer.last_helper_data = dict(previous, chara_info={"scenario_id": 3})
        juicer.handle_response({"data": {"venus_data_set": update}})
        juicer.last_helper_data = previous
        juicer.training_tracker = None
        juicer.handle_response({"data": {"venus_data_set": update}})
        render.assert_not_called()
        error_box.assert_not_called()


if __name__ == "__main__":
    unittest.main()
