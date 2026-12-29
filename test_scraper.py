import unittest

from scraper import extension_for, listing_url, parse_gallery, parse_image_url


GALLERY_HTML = """
<html><body>
  <div id="gdd"><table>
    <tr><td class="gdt1">Length:</td><td class="gdt2">3 pages</td></tr>
  </table></div>
  <div id="gdt" class="gt200">
    <a href="/s/hash-a/123-1"><div title="Page 1"></div></a>
    <a href="https://example.test/s/hash-b/123-2"><div title="Page 2"></div></a>
  </div>
</body></html>
"""


class ScraperParsingTests(unittest.TestCase):
    def test_parse_gallery(self):
        length, links = parse_gallery(GALLERY_HTML, "https://example.test/g/123/token")
        self.assertEqual(length, 3)
        self.assertEqual(
            links,
            [
                "https://example.test/s/hash-a/123-1",
                "https://example.test/s/hash-b/123-2",
            ],
        )

    def test_parse_image(self):
        html = '<a onclick="return load_image(2, \'x\')"><img id="img" src="/image/a.webp"></a>'
        self.assertEqual(
            parse_image_url(html, "https://example.test/s/hash/123-1"),
            "https://example.test/image/a.webp",
        )

    def test_listing_url_preserves_query(self):
        self.assertEqual(
            listing_url("https://example.test/g/123/token?foo=bar", 2),
            "https://example.test/g/123/token?foo=bar&p=2",
        )

    def test_extension_prefers_content_type(self):
        self.assertEqual(extension_for("https://example.test/no-extension", "image/jpeg"), ".jpg")


if __name__ == "__main__":
    unittest.main()
