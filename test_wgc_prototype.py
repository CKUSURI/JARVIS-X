"""No OS bindings. Every selection, WGC object and pixel is synthetic."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wgc_prototype import Bridge, Target, WgcPrototype, WindowState


class WgcTests(unittest.TestCase):
    def setUp(self):
        self.guard = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.addCleanup(self.guard.assert_not_called)
        self.bridge = Mock(spec=Bridge)
        self.bridge.is_supported.return_value = self.bridge.cancel.return_value = True
        self.target = Target(17, 42, 123, "Example", "instance-1")
        self.state = WindowState(self.target, True, False, False, True)
        self.bridge.inspect.return_value = self.state
        self.item = self.bridge.create_for_window.return_value
        self.item.size = SimpleNamespace(width=2, height=1)
        self.pool = self.bridge.create_free_threaded.return_value
        self.session = self.pool.create_capture_session.return_value
        self.frame = self.pool.try_get_next_frame.return_value
        self.frame.content_size = self.item.size
        self.item.remove_closed.return_value = None
        self.frame.close.return_value = self.session.close.return_value = self.pool.close.return_value = None
        self.bridge.packed_bgra.return_value = bytes([0, 0, 0, 255, 255, 255, 255, 255])
        def create(*args, request):
            self.frame.request = request
            return self.pool
        self.bridge.create_free_threaded.side_effect = create
        self.source = WgcPrototype(self.bridge, "test-device", 87)
        self.addCleanup(self.source.cancel)

    def select(self):
        request = object()
        self.source.pick(request)
        self.bridge.selection.return_value = request, self.target
        self.assertEqual(self.source.poll(), (request, self.target))

    def test_selection_is_not_capture(self):
        self.select()
        self.bridge.create_for_window.assert_called_once_with(17)
        self.bridge.create_free_threaded.assert_not_called()
        token = object()
        self.source.capture_once(self.target, token)
        self.bridge.create_free_threaded.assert_called_once_with("test-device", 87, 1, self.item.size, request=token)
        result, frame = self.source.poll()
        self.assertIs(result, token)
        self.assertEqual(frame.gray, bytes([0, 255]))
        self.assertIsNone(self.source.poll())
        self.assertRaises(PermissionError, self.source.capture_once, self.target, object())
        self.frame.close.assert_called_once()
        self.session.close.assert_called_once()
        self.pool.close.assert_called_once()

    def test_unavailable_and_stale_pick(self):
        self.bridge.is_supported.return_value = False
        self.assertRaises(PermissionError, self.source.pick, object())
        self.source.cancel()
        self.bridge.is_supported.return_value = True
        self.source.pick(object())
        self.bridge.selection.return_value = object(), self.target
        self.assertRaises(PermissionError, self.source.poll)
        self.bridge.create_for_window.assert_not_called()

    def test_loss_or_reuse_during_capture(self):
        for state in (None, replace(self.state, protected=True), replace(self.state, isolated=None),
                      replace(self.state, minimized=True), replace(self.state, visible=False),
                      replace(self.state, identity=replace(self.target, token="instance-2")),
                      replace(self.state, identity=replace(self.target, pid=41))):
            self.bridge.inspect.return_value = self.state
            self.select()
            self.source.capture_once(self.target, object())
            self.bridge.inspect.return_value = state
            self.assertRaises(PermissionError, self.source.poll)
            self.assertIsNone(self.source.pool)
        self.bridge.packed_bgra.assert_not_called()

    def test_late_closed_callback_and_cancel(self):
        self.select()
        late = self.item.add_closed.call_args.args[0]
        self.source.capture_once(self.target, object())
        self.assertTrue(self.source.cancel())
        self.session.close.assert_called_once()
        self.assertIsNone(self.source.poll())
        self.select()
        late()
        self.assertEqual(self.source.current(self.target), self.target)
        self.item.add_closed.call_args.args[0]()
        self.assertRaises(PermissionError, self.source.current, self.target)

    def test_limits_and_timeout(self):
        self.select()
        self.item.size = SimpleNamespace(width=4096, height=1025)
        self.assertRaises(ValueError, self.source.capture_once, self.target, object())
        self.bridge.create_free_threaded.assert_not_called()
        self.item.size = self.frame.content_size
        self.select()
        self.source.capture_once(self.target, object())
        self.source.deadline = 0
        self.assertRaises(TimeoutError, self.source.poll)
        self.session.close.assert_called_once()
        self.bridge.packed_bgra.assert_not_called()

    def test_changed_during_copy_and_failed_close(self):
        self.select()
        self.source.capture_once(self.target, object())
        def copy(*args):
            self.bridge.inspect.return_value = None
            return b"ab"
        self.bridge.packed_bgra.side_effect = copy
        self.assertRaises(PermissionError, self.source.poll)
        self.bridge.inspect.return_value = self.state
        self.select()
        self.source.capture_once(self.target, object())
        self.session.close.side_effect = OSError
        self.assertFalse(self.source.cancel())
        self.assertRaises(PermissionError, self.source.pick, object())

    def test_late_frame_from_cancelled_pool(self):
        self.select()
        old = object()
        self.source.capture_once(self.target, old)
        self.source.cancel()
        self.select()
        self.source.capture_once(self.target, object())
        self.frame.request = old
        self.assertRaises(ValueError, self.source.poll)
        self.bridge.packed_bgra.assert_not_called()
        self.frame.close.assert_called_once()

    def test_wrong_stride_or_transparency(self):
        for data in (bytes(9), bytes(8)):
            self.select()
            self.source.capture_once(self.target, object())
            self.bridge.packed_bgra.return_value = data
            self.assertRaises((ValueError, PermissionError), self.source.poll)
            self.assertIsNone(self.source.pool)

    def test_pick_exception_and_unconfirmed_cancel(self):
        self.bridge.pick.side_effect = OSError
        self.bridge.cancel.return_value = False
        self.assertRaises(OSError, self.source.pick, object())
        self.bridge.cancel.assert_called_once()
        self.assertTrue(self.source.disabled)
        self.assertRaises(PermissionError, self.source.pick, object())

    def test_deadline_during_support_or_pick(self):
        def expire(*args):
            self.source.deadline = 0
            return True
        self.bridge.is_supported.side_effect = expire
        self.assertRaises(TimeoutError, self.source.pick, object())
        self.bridge.pick.assert_not_called()
        self.bridge.is_supported.side_effect = None
        self.bridge.pick.side_effect = expire
        self.assertRaises(TimeoutError, self.source.pick, object())
        self.assertEqual(self.bridge.cancel.call_count, 2)

    def test_inspection_error_releases_selection(self):
        for operation in (lambda: self.source.current(self.target),
                          lambda: self.source.capture_once(self.target, object())):
            self.select()
            self.bridge.inspect.side_effect = OSError
            self.assertRaises(OSError, operation)
            self.assertIsNone(self.source.request)
            self.bridge.inspect.side_effect = None
        self.assertEqual(self.item.remove_closed.call_count, 2)
        self.bridge.create_free_threaded.assert_not_called()

    def test_late_pool_never_creates_session(self):
        self.select()
        def late(*args, **kwargs):
            self.source.deadline = 0
            return self.pool
        self.bridge.create_free_threaded.side_effect = late
        self.assertRaises(TimeoutError, self.source.capture_once, self.target, object())
        self.pool.create_capture_session.assert_not_called()
        self.pool.close.assert_called_once()

    def test_resize_before_copy(self):
        self.select()
        self.source.capture_once(self.target, object())
        self.item.size = SimpleNamespace(width=1, height=2)
        self.assertRaises(ValueError, self.source.poll)
        self.bridge.packed_bgra.assert_not_called()
        self.session.close.assert_called_once()

    def test_resize_during_copy(self):
        for obj, attr in ((self.item, "size"), (self.frame, "content_size")):
            self.select()
            self.source.capture_once(self.target, object())
            def resize(*args):
                setattr(obj, attr, SimpleNamespace(width=1, height=2))
                return bytes([255] * 8)
            self.bridge.packed_bgra.side_effect = resize
            self.assertRaises(ValueError, self.source.poll)
            setattr(obj, attr, SimpleNamespace(width=2, height=1))
        self.assertEqual(self.frame.close.call_count, 2)

    def test_unconfirmed_close_disables_source(self):
        self.select()
        self.source.capture_once(self.target, object())
        self.session.close.return_value = False
        self.assertRaises(RuntimeError, self.source.poll)
        self.assertTrue(self.source.disabled)
        self.pool.close.assert_called_once()
        self.item.remove_closed.assert_called_once()

    def test_capture_budget_includes_initial_inspection(self):
        with patch("wgc_prototype.monotonic", return_value=10) as clock:
            self.select()
            def slow(hwnd):
                clock.return_value = 13
                return self.state
            self.bridge.inspect.side_effect = slow
            self.assertRaises(TimeoutError, self.source.capture_once, self.target, object())
            self.bridge.create_free_threaded.assert_not_called()
            self.item.remove_closed.assert_called_once()
