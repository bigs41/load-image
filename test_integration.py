import unittest
from unittest.mock import Mock

from gui import LoadImageApp


class WorkflowTests(unittest.TestCase):
    def app(self, automatic=True, links_only=False, busy=False):
        app = LoadImageApp.__new__(LoadImageApp)
        app.closing = False
        app.auto_translate = Mock(get=Mock(return_value=automatic))
        app.downloader = Mock()
        app.downloader.links_only.get.return_value = links_only
        app.downloader.output.get.return_value = "downloads"
        app.translator = Mock()
        app.translator.worker.is_alive.return_value = busy
        app.tabs = Mock()
        app.translation_frame = Mock()
        return app

    def test_download_then_translate(self):
        app = self.app()
        app.download_completed()
        app.translator.source.set.assert_called_once_with("downloads")
        app.translator.start.assert_called_once()

    def test_skip_translation_for_links_only_disabled_busy_or_closing(self):
        for options in ({"links_only": True}, {"automatic": False}, {"busy": True}):
            app = self.app(**options)
            app.download_completed()
            app.translator.start.assert_not_called()
        app = self.app()
        app.closing = True
        app.download_completed()
        app.translator.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
