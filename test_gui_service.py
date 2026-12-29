"""Offline checks for progress reporting and graceful cancellation."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from translate import TranslationService


class BatchControlTests(unittest.TestCase):
    def run_batch(self, cancel=False, fail=False):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "images"
            source.mkdir()
            for name in ("a.png", "b.png"):
                (source / name).write_bytes(b"placeholder")
            service = TranslationService(download_dir=folder)
            stop = threading.Event()
            progress = []

            def update(n, total, name, result):
                progress.append((n, total, name))
                if cancel:
                    stop.set()

            with patch.object(service, "open_translate_page"), patch.object(service, "reset_for_next_image"), patch.object(
                service, "_translate_single_image", side_effect=RuntimeError("failed") if fail else lambda image, output: output.with_suffix(".png")
            ):
                result = service.translate_images(str(source), str(Path(folder) / "out"), progress_callback=update, stop_event=stop)
            return result, progress

    def test_complete(self):
        result, progress = self.run_batch()
        self.assertEqual((result["processed"], result["success"], result["remaining"]), (2, 2, 0))
        self.assertEqual(progress, [(1, 2, "a.png"), (2, 2, "b.png")])

    def test_cancel_after_current_image(self):
        result, progress = self.run_batch(cancel=True)
        self.assertTrue(result["cancelled"])
        self.assertEqual((result["processed"], result["remaining"], len(progress)), (1, 1, 1))

    def test_failure_counts_as_processed(self):
        result, progress = self.run_batch(fail=True)
        self.assertEqual((result["failed"], result["processed"], result["remaining"]), (2, 2, 0))
        self.assertEqual(len(progress), 2)


if __name__ == "__main__":
    unittest.main()
