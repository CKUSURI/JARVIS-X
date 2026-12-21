import unittest

from hud_placement import place


class PlacementTests(unittest.TestCase):
    def test_first_launch_centers_in_primary_work_area(self):
        primary = (0, 40, 1920, 1000)
        self.assertEqual(place(None, (760, 650), [primary], primary), (580, 215, 760, 650))

    def test_remembers_valid_position_on_left_monitor(self):
        primary = (0, 0, 1920, 1040)
        left = (-1280, 0, 1280, 720)
        self.assertEqual(place((-1000, 30), (760, 650), [primary, left], primary), (-1000, 30, 760, 650))

    def test_disconnected_monitor_recenters_window(self):
        primary = (0, 0, 1920, 1040)
        self.assertEqual(place((-1000, 30), (760, 650), [primary], primary), (580, 195, 760, 650))

    def test_smaller_resolution_clamps_position_and_size(self):
        primary = (0, 0, 640, 480)
        self.assertEqual(place((600, 450), (760, 650), [primary], primary), (0, 0, 640, 480))
