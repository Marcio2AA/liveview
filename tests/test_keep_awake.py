"""Com algo tocando, o sistema não pode ligar o protetor de tela; parado ou pausado, pode."""

import os
import subprocess
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview import keep_awake
from liveview.multiview import MultiViewWidget
from liveview.platform_support import IS_LINUX, IS_MACOS, IS_WINDOWS

_APP = QApplication.instance() or QApplication([])


class KeepAwakeTests(unittest.TestCase):
    def test_segue_o_estado_das_telas(self) -> None:
        view = MultiViewWidget({})
        self.addCleanup(view.deleteLater)
        slot = view.slots[1]
        with mock.patch.object(keep_awake, "set_active") as call:
            def step(paused: bool, status: str) -> bool:
                slot.player.paused = paused
                slot.set_status(status, "")
                return call.call_args.args[0]

            slot.occupied = True
            self.assertFalse(step(True, "resolving"))
            self.assertTrue(step(False, "playing"))
            slot.player.paused = True
            slot.player.pauseChanged.emit(True)
            self.assertFalse(call.call_args.args[0])
            self.assertTrue(step(False, "playing"))
            self.assertFalse(step(False, "ended"))
            step(False, "playing")
            view.shutdown()
            self.assertFalse(call.call_args.args[0])

    @unittest.skipUnless(IS_LINUX, "só no Linux")
    def test_pedido_ao_ambiente_grafico_no_linux(self) -> None:
        self.addCleanup(setattr, keep_awake, "_active", False)
        with mock.patch("PySide6.QtDBus.QDBusConnection") as dbus:
            bus = dbus.connectToBus.return_value
            bus.isConnected.return_value = False           # sem D-Bus: tenta de novo na próxima vez
            keep_awake.set_active(True)
            bus.asyncCall.assert_not_called()
            bus.isConnected.return_value = True
            keep_awake.set_active(True)
            keep_awake.set_active(True)
            bus.asyncCall.assert_called_once()
            msg = bus.asyncCall.call_args.args[0]
            self.assertEqual((msg.service(), msg.path(), msg.member()),
                             ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver", "Inhibit"))
            self.assertEqual(len(msg.arguments()), 2)
            dbus.disconnectFromBus.reset_mock()
            keep_awake.set_active(False)
            dbus.disconnectFromBus.assert_called_once()    # fechar a conexão retira o pedido

    @unittest.skipUnless(IS_MACOS, "só no macOS")
    def test_pedido_aparece_no_macos(self) -> None:
        def held() -> bool:
            out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True, timeout=20).stdout
            return any(f"pid {os.getpid()}(" in line and "PreventUserIdleDisplaySleep" in line
                       for line in out.splitlines())

        self.addCleanup(keep_awake.set_active, False)
        keep_awake.set_active(True)
        self.assertTrue(held())
        keep_awake.set_active(False)
        self.assertFalse(held())

    @unittest.skipUnless(IS_WINDOWS, "só no Windows")
    def test_pedido_aceito_no_windows(self) -> None:
        self.assertTrue(keep_awake._windows(True))
        import ctypes
        previous = ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        self.assertEqual(previous & 0x3, 0x3)      # o estado anterior tinha tela e sistema acordados


if __name__ == "__main__":
    unittest.main()
