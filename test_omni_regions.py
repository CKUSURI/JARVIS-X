from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtGui import QImage

from omni_regions import proposals


class RegionTests(unittest.TestCase):
    def test_explicit_file_only(self):
        model = Mock()
        with self.assertRaises(PermissionError):
            proposals("one.png", model)
        with self.assertRaises(ValueError):
            proposals("../one.png", model, allow_analysis=True)
        model.assert_not_called()

    def test_bounded_regions_and_invalid_heads(self):
        with tempfile.TemporaryDirectory() as tmp, patch("image_probe.INBOX", Path(tmp)):
            image = QImage(160, 80, QImage.Format_RGB32)
            image.fill(0xffffffff)
            self.assertTrue(image.save(str(Path(tmp) / "one.png")))
            heads = [np.zeros((1, c, g, g), np.float32) for g in (160, 80, 40) for c in (1, 4)]
            heads[0][0, 0, 0, 0] = 1
            heads[1].fill(2)
            model = Mock(return_value=heads)
            self.assertEqual(proposals("one.png", model, allow_analysis=True), [(0, 0, 3, 3)])
            self.assertEqual(model.call_args.args[0].shape, (1, 3, 1280, 1280))
            heads[0][0, 0, 0, :100] = 1
            self.assertEqual(len(proposals("one.png", model, allow_analysis=True)), 64)
            heads[5].fill(np.nan)
            with self.assertRaises(ValueError):
                proposals("one.png", model, allow_analysis=True)
