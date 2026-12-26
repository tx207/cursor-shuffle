"""QtWebEngine must be prepared before QApplication is created.

Qt aborts later (not at import) when the engine is initialised from the wrong
order, so the preparation step is pinned here: it must request the shared-GL
attribute, run the guarded probe, and never raise.
"""

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from cursor_shuffle.ui.shop import webengine

QT_CORE_SET = "PySide6.QtCore.QCoreApplication.setAttribute"


class PrepareBeforeApplicationTests(unittest.TestCase):
    def test_requests_shared_opengl_contexts_and_probes_the_engine(self) -> None:
        probe = Mock()
        with patch.object(webengine, "_probe", probe), patch(QT_CORE_SET) as set_attr:
            webengine.prepare_before_application()
        probe.assert_called_once_with()
        set_attr.assert_called_once()
        attribute, value = set_attr.call_args.args
        self.assertIs(value, True)
        self.assertEqual(attribute.name, "AA_ShareOpenGLContexts")

    def test_never_raises_even_if_the_attribute_cannot_be_set(self) -> None:
        with patch.object(webengine, "_probe", Mock()), \
                patch(QT_CORE_SET, side_effect=RuntimeError("too late")):
            webengine.prepare_before_application()  # must not raise

    def test_a_missing_engine_still_degrades_through_the_probe(self) -> None:
        # Real probe, real missing module: the result is a reason, not a crash.
        webengine.set_webengine_override(None)
        webengine.reset_webengine_probe()
        try:
            # A None entry makes the import raise ImportError, as on a build
            # without the component.
            with patch.dict("sys.modules", {"PySide6.QtWebEngineWidgets": None}):
                webengine.prepare_before_application()
                self.assertFalse(webengine.webengine_available())
                self.assertTrue(webengine.webengine_unavailable_reason())
        finally:
            webengine.reset_webengine_probe()


if __name__ == "__main__":
    unittest.main()
