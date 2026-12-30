import os
import tempfile
import unittest

from media_paths import resolve_audio_path


class MediaPathTests(unittest.TestCase):
    def test_mp3_request_finds_existing_wav_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            wav = os.path.join(folder, "voice.wav")
            with open(wav, "wb") as handle:
                handle.write(b"w" * 1500)
            self.assertEqual(resolve_audio_path(os.path.join(folder, "voice.mp3")), wav)

    def test_wav_request_finds_existing_mp3_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            mp3 = os.path.join(folder, "voice.mp3")
            with open(mp3, "wb") as handle:
                handle.write(b"m" * 1500)
            self.assertEqual(resolve_audio_path(os.path.join(folder, "voice.wav")), mp3)

    def test_missing_audio_normalizes_new_tts_target_to_mp3(self):
        with tempfile.TemporaryDirectory() as folder:
            expected = os.path.join(folder, "voice.mp3")
            self.assertEqual(
                resolve_audio_path(os.path.join(folder, "voice.wav"), allow_missing=True),
                expected,
            )

    def test_missing_audio_without_allow_missing_raises(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                resolve_audio_path(os.path.join(folder, "voice.mp3"))


if __name__ == "__main__":
    unittest.main()
