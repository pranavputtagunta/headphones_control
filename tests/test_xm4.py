# SPDX-License-Identifier: AGPL-3.0-or-later
import asyncio
import http.client
import json
import math
import threading
import unittest

from xm4 import airpods, audio, autoeq
from xm4 import protocol as p
from xm4.demo import FakeAudio, FakeSocket
from xm4.device import Headphones
from xm4.server import Controller, make_server


class FramingTest(unittest.TestCase):
    def test_init_frame_bytes(self):
        self.assertEqual(p.encode_frame(p.COMMAND_1, 0, b"\x00\x00"),
                         bytes.fromhex("3e 0c 00 00000002 0000 0e 3c"))

    def test_special_bytes_are_escaped(self):
        payload = bytes([0x3C, 0x3D, 0x3E])
        frame = p.encode_frame(p.COMMAND_1, 0, payload)
        self.assertIn(bytes.fromhex("3d2c 3d2d 3d2e"), frame)
        self.assertEqual(p.decode_frame(frame), (p.COMMAND_1, 0, payload))

    def test_bad_checksum_rejected(self):
        frame = bytearray(p.encode_frame(p.COMMAND_1, 0, b"\x00\x00"))
        frame[-2] ^= 1
        with self.assertRaises(ValueError):
            p.decode_frame(bytes(frame))

    def test_splitter_handles_fragments_and_noise(self):
        a = p.encode_frame(p.ACK, 1)
        b = p.encode_frame(p.COMMAND_1, 0, b"\x10\x00")
        splitter = p.FrameSplitter()
        stream = b"junk" + a + b
        frames = [f for i in range(len(stream)) for f in splitter.feed(stream[i:i + 1])]
        self.assertEqual(frames, [a, b])


class CommandTest(unittest.TestCase):
    # Expected bytes follow Gadgetbridge's SonyProtocolImplV1.
    def test_ambient(self):
        self.assertEqual(p.set_ambient("noise_cancelling", 10, False)[1].hex(), "6802110202010000")
        self.assertEqual(p.set_ambient("ambient", 15, True)[1].hex(), "680211020001010f")
        self.assertEqual(p.set_ambient("off", 5, False)[1].hex(), "6802000200010005")

    def test_equalizer_is_offset_by_ten(self):
        self.assertEqual(p.set_eq_bands(-10, [0, 1, 2, 3, 10])[1].hex(), "5801ff06000a0b0c0d14")

    def test_bad_values_rejected(self):
        for call in (lambda: p.set_eq_bands(11, [0] * 5), lambda: p.set_eq_bands(0, [0] * 4),
                     lambda: p.set_ambient("loud", 1, False), lambda: p.set_ambient("ambient", 21, False),
                     lambda: p.set_dsee("yes"), lambda: p.set_eq_preset(["off"])):
            with self.assertRaises(ValueError):
                call()

    def test_speak_to_chat_reply_from_real_headphones(self):
        self.assertEqual(p.parse(p.COMMAND_1, bytes.fromhex("f7050001")), {"speak_to_chat": True})
        self.assertEqual(p.parse(p.COMMAND_1, bytes.fromhex("f9050200")), {})

    def test_unexpected_reply_is_ignored(self):
        self.assertEqual(p.parse(p.COMMAND_1, b""), {})
        self.assertEqual(p.parse(p.COMMAND_1, b"\x67\x02"), {})
        self.assertEqual(p.parse(p.COMMAND_1, b"\x99\x00\x00"), {})


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.headphones = Headphones(FakeSocket())
        self.addCleanup(self.headphones.close)
        self.headphones.start()

    def settle(self, check):
        for _ in range(100):
            if check(self.headphones.state()):
                return
            threading.Event().wait(0.02)
        self.fail(f"state never matched: {self.headphones.state()}")

    def test_start_reads_every_setting(self):
        self.settle(lambda s: set(p.QUERIES) - {"speak_to_chat_config"} <= set(s)
                    and "speak_to_chat_config" in s)

    def test_changes_are_read_back(self):
        self.headphones.apply("eq_bands", {"clear_bass": 3, "bands": [1, 2, 3, 4, 5]})
        self.settle(lambda s: s["equalizer"]["bands"] == [1, 2, 3, 4, 5])
        self.headphones.apply("ambient", {"mode": "ambient", "level": 7, "voice": True})
        self.settle(lambda s: s["ambient"] == {"mode": "ambient", "level": 7, "voice": True})
        self.headphones.apply("ambient", {"mode": "noise_cancelling", "level": 7, "voice": False})
        self.settle(lambda s: s["ambient"]["mode"] == "noise_cancelling"
                    and s["ambient"]["level"] == 7)

    def test_bad_setting(self):
        with self.assertRaises(ValueError):
            self.headphones.apply("nope", 1)
        with self.assertRaises(ValueError):
            self.headphones.apply("ambient", {})


class AnalysisTest(unittest.TestCase):
    def tone(self, hz):
        return [math.sin(2 * math.pi * hz * i / 48000) for i in range(autoeq.BLOCK)]

    def test_tone_lands_in_its_band(self):
        for band, hz in enumerate([100, 400, 1000, 2500, 6300, 14000]):
            powers = autoeq.band_powers(self.tone(hz), 48000)
            self.assertEqual(powers.index(max(powers)), band, hz)

    def test_offsets_are_limited_and_oppose_the_excess(self):
        bass_heavy = autoeq.wanted_offsets([1000, 1, 1, 1, 1, 1], 2)
        self.assertLess(bass_heavy[0], 0)
        self.assertTrue(all(-2 <= v <= 2 for v in bass_heavy))
        typical = [10 ** (db / 10) for db in autoeq.REFERENCE]
        self.assertTrue(all(abs(v) < 0.01 for v in autoeq.wanted_offsets(typical, 3)))

    def test_one_step_at_a_time(self):
        self.assertEqual(autoeq.step_towards([0, 0, 0, 1, -1, 0], [2, -2, 0.4, 1.5, 0, 0]),
                         [1, -1, 0, 1, 0, 0])

    def test_volume_rule(self):
        self.assertEqual(autoeq.loudness_offsets(0.6, 2), [0] * 6)
        self.assertEqual(autoeq.loudness_offsets(1.0, 2), [0] * 6)
        self.assertEqual(autoeq.loudness_offsets(0.1, 2), [2, 0, 0, 0, 1, 2])
        middle = autoeq.loudness_offsets(0.375, 2)
        self.assertAlmostEqual(middle[0], 1.0)
        # small wobbles around a step do not flip the value back and forth
        self.assertEqual(autoeq.settle([1], [1.55]), [1])
        self.assertEqual(autoeq.settle([1], [1.7]), [2])

    def test_hands_free_output_is_not_preferred(self):
        names = ["Speakers", "Headset (WH-1000XM4 Hands-Free)", "Headphones (WH-1000XM4)"]
        self.assertEqual(audio.pick_output(names), 2)
        self.assertIsNone(audio.pick_output(["Speakers"]))


class AirPodsTest(unittest.TestCase):
    # Start of a broadcast captured from real AirPods Pro 2, both buds worn.
    real = bytes.fromhex("07190114200baa8f100004")

    def test_real_broadcast(self):
        r = airpods.parse(self.real)
        self.assertEqual(r["model"], "AirPods Pro 2 (Lightning)")
        for side in ("left", "right"):
            self.assertEqual(r[side], {"battery": 100, "charging": False, "in_ear": True})
        self.assertEqual(r["case"], {"battery": None, "charging": False})
        self.assertEqual(r["activity"], "Idle")

    def test_sides_follow_the_reporting_bud(self):
        data = bytearray(self.real)
        data[5], data[6], data[7] = 0x02, 0x73, 0x15    # flipped, one bud worn
        r = airpods.parse(bytes(data))
        self.assertEqual((r["left"]["battery"], r["right"]["battery"]), (70, 30))
        self.assertEqual((r["left"]["charging"], r["right"]["charging"]), (False, True))
        self.assertEqual(r["case"]["battery"], 50)
        self.assertFalse(r["right"]["in_ear"])      # charging, so not worn
        data[7] = 0x05
        r = airpods.parse(bytes(data))
        self.assertEqual((r["left"]["in_ear"], r["right"]["in_ear"]), (False, True))

    def test_other_messages_ignored(self):
        for data in (b"", b"\x10\x05" + bytes(9), self.real[:8],
                     bytes.fromhex("0719010220") + bytes(6)):
            self.assertIsNone(airpods.parse(data))

    def test_weak_signal_does_not_replace_strong(self):
        monitor = airpods.Monitor()
        monitor.heard(self.real, -50)
        other = bytearray(self.real)
        other[6] = 0x11
        monitor.heard(bytes(other), -70)
        monitor.heard(bytes(other), -90)
        self.assertEqual(monitor._best[2]["left"]["battery"], 100)


class FakeMedia:
    def __init__(self):
        self.calls = []

    async def pause(self):
        self.calls.append("pause")
        return ["player"]

    async def play(self, apps):
        self.calls.append(("play", apps))


class EarDetectionTest(unittest.TestCase):
    @staticmethod
    def worn(left, right):
        return {"left": {"in_ear": left}, "right": {"in_ear": right}}

    def run_readings(self, *readings):
        media = FakeMedia()
        ear = airpods.EarDetection(media)
        for reading in readings:
            asyncio.run(ear.update(self.worn(*reading)))
        return media.calls

    def test_pause_then_resume_once(self):
        calls = self.run_readings((True, True), (False, True), (False, False),
                                  (True, False), (True, True), (True, True))
        self.assertEqual(calls, ["pause", ("play", ["player"])])

    def test_starting_state_does_nothing(self):
        self.assertEqual(self.run_readings((False, False), (False, False), (True, True)), [])

    def test_ignored_when_airpods_are_not_the_output(self):
        media, output = FakeMedia(), [True]
        monitor = airpods.Monitor(is_output=lambda: output[0], media=lambda: media)
        monitor._ensure_scanning = lambda: None
        monitor.set_ear_detection(True)
        both = bytes.fromhex("07190114200baa8f100004")
        none = bytearray(both)
        none[5] = 0x01
        monitor.heard(both, -50)
        asyncio.run(monitor.tick())
        output[0] = False
        monitor.heard(bytes(none), -50)
        asyncio.run(monitor.tick())
        self.assertEqual(media.calls, [])


class AutoEqTest(unittest.TestCase):
    base = [2, 4, 7, 2, 2, 0]

    def setUp(self):
        self.headphones = Headphones(FakeSocket())
        self.addCleanup(self.headphones.close)
        self.headphones.start()
        self.headphones.apply("eq_preset", "custom_2")
        self.wait(lambda: self.headphones.state()["equalizer"]["preset"] == "custom_2")
        self.auto = autoeq.AutoEq(self.headphones, FakeAudio, interval=0.3)
        self.addCleanup(self.auto.stop, False)

    def wait(self, check):
        for _ in range(300):
            if check():
                return
            threading.Event().wait(0.02)
        self.fail("timed out")

    def test_adjusts_around_the_base_then_restores(self):
        self.auto.start(self.base, 2)
        self.wait(lambda: any(self.auto.offsets))
        eq = self.headphones.state()["equalizer"]
        self.assertEqual(eq["preset"], "manual")
        for value, base in zip([eq["clear_bass"], *eq["bands"]], self.base):
            self.assertLessEqual(abs(value - base), 2)
        self.auto.stop()
        self.wait(lambda: self.headphones.state()["equalizer"]["preset"] == "custom_2")
        self.assertFalse(self.auto.running)

    def test_volume_follows_the_slider_and_stays_within_the_limit(self):
        level = [0.1]

        class Source(FakeAudio):
            def read(self):
                return []

            def volume(self):
                return level[0]

        auto = autoeq.AutoEq(self.headphones, Source, interval=0.1)
        self.addCleanup(auto.stop, False)
        auto.start(self.base, 2, song=False, volume=True)
        self.wait(lambda: auto.offsets == [2, 0, 0, 0, 1, 2])
        self.wait(lambda: self.headphones.state()["equalizer"]["clear_bass"] == self.base[0] + 2)
        level[0] = None                      # muted: leave things as they are
        threading.Event().wait(0.3)
        self.assertEqual(auto.offsets, [2, 0, 0, 0, 1, 2])
        level[0] = 0.9
        self.wait(lambda: auto.offsets == [0] * 6)
        auto._song_offsets = [2] * 6         # both rules together still obey the limit
        auto._loud_offsets = [2] * 6
        self.assertEqual(auto.offsets, [2] * 6)

    def test_bad_curve_and_missing_output(self):
        with self.assertRaises(ValueError):
            self.auto.start([0] * 5, 2)

        def no_output():
            raise OSError("no output")

        with self.assertRaises(OSError):
            autoeq.AutoEq(self.headphones, no_output).start(self.base, 2)
        self.assertEqual(self.headphones.state()["equalizer"]["preset"], "custom_2")


class ServerTest(unittest.TestCase):
    def setUp(self):
        controller = Controller(use_demo=True)
        self.server = make_server(controller, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(controller.disconnect)

    def call(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=15)
        self.addCleanup(conn.close)
        if headers is None:
            headers = {"Content-Type": "application/json"}
        conn.request(method, path, None if body is None else json.dumps(body), headers)
        response = conn.getresponse()
        return response.status, response.read()

    def test_page_connect_and_set(self):
        self.assertEqual(self.call("GET", "/")[0], 200)
        self.assertEqual(self.call("GET", "/model.js")[0], 200)
        self.assertEqual(self.call("POST", "/api/set", {"setting": "dsee", "value": True})[0], 503)
        status, body = self.call("POST", "/api/connect", {})
        self.assertEqual((status, json.loads(body)["connected"]), (200, True))
        self.assertEqual(self.call("POST", "/api/set", {"setting": "dsee", "value": False})[0], 200)
        self.assertEqual(self.call("POST", "/api/set", {"setting": "dsee", "value": 7})[0], 400)

    def test_auto_equalizer_and_manual_override(self):
        self.call("POST", "/api/connect", {})
        status, body = self.call("POST", "/api/auto", {"song": False, "volume": True, "base": [0] * 6})
        self.assertEqual((status, json.loads(body)["auto"]["enabled"]), (200, True))
        status, body = self.call("POST", "/api/set", {"setting": "eq_preset", "value": "off"})
        self.assertEqual((status, json.loads(body)["auto"]["enabled"]), (200, False))

    def test_quit_stops_the_server(self):
        self.assertEqual(self.call("POST", "/api/quit", {})[0], 200)
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())

    def test_other_sites_are_refused(self):
        self.assertEqual(self.call("GET", "/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.call("POST", "/api/connect", {}, {"Content-Type": "text/plain"})[0], 415)


if __name__ == "__main__":
    unittest.main()
