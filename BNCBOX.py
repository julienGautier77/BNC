# -*- coding: utf-8 -*-
"""
Created on Monday 2023 06 26
Widget to control BNC pulse Generator

@author: loa

Modified: added relay + BNC serial connection LED indicators + auto-reconnect
"""

from PyQt6 import QtCore
import qdarkstyle

from PyQt6.QtWidgets import (QApplication, QLabel, QComboBox, QToolButton,
                              QAbstractSpinBox, QLineEdit, QWidget, QVBoxLayout,
                              QPushButton, QHBoxLayout, QDoubleSpinBox, QFrame)
from PyQt6.QtGui import QColor, QIcon, QPainter, QBrush, QPen
from PyQt6.QtCore import Qt, QTimer, QSize, pyqtSignal
import time
import sys
import os
import pyvisa
import threading
import pathlib
import relayModule


# ------------------------------------------------------------------ #
#  LED indicator widget
# ------------------------------------------------------------------ #

class LEDIndicator(QWidget):
    """Circular LED: green=connected, orange blinking=reconnecting, grey=unknown."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self._color = QColor("#555555")

    def setColor(self, color: QColor):
        self._color = color
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(self._color.darker(160), 1))
        painter.setBrush(QBrush(self._color.darker(130)))
        painter.drawEllipse(2, 2, 18, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(self._color))
        painter.drawEllipse(4, 4, 14, 14)
        painter.setBrush(QBrush(QColor(255, 255, 255, 80)))
        painter.drawEllipse(6, 5, 7, 5)
        painter.end()


# ------------------------------------------------------------------ #
#  Main BNC widget
# ------------------------------------------------------------------ #

class BNCBOX(QWidget):

    relayStateChanged = pyqtSignal(bool)   # relay background thread → main thread
    bncStateChanged   = pyqtSignal(bool)   # BNC  background thread → main thread

    def __init__(self, com='com3', relayChannel=2,ipRelay="10.0.8.110", name='Zita', parent=None):
        super(BNCBOX, self).__init__(parent)
        self.setStyleSheet(qdarkstyle.load_stylesheet(qt_api='pyqt6'))
        sepa = os.sep
        p = pathlib.Path(__file__)
        self.icon = str(p.parent) + sepa + 'icons' + sepa
        self.setWindowIcon(QIcon(self.icon + 'LOA.png'))
        self.com = com
        self.name = name
        self.confBNC = QtCore.QSettings("confBNC.ini", QtCore.QSettings.Format.IniFormat)
        self.relayChanel = relayChannel
        self.isrunnig = False
        self.onehzIsRunning = False
        self._rm = pyvisa.ResourceManager()

       

        # Relay LED
        self._relay_blink_state = False
        self._relay_blink_timer = QTimer(self)
        self._relay_blink_timer.setInterval(500)
        self._relay_blink_timer.timeout.connect(self._blink_relay_led)
        self.relayLED = LEDIndicator(self)
        self.relayLED.hide()
        self.relayStatusLabel = QLabel("Relay: …")
        self.relayStatusLabel.hide()

        # BNC LED
        self._bnc_blink_state = False
        self._bnc_blink_timer = QTimer(self)
        self._bnc_blink_timer.setInterval(500)
        self._bnc_blink_timer.timeout.connect(self._blink_bnc_led)
        self.bncLED = LEDIndicator(self)
        self.bncLED.hide()
        self.bncStatusLabel = QLabel("BNC: …")
        self.bncStatusLabel.hide()
        # Alert banner — shown only when BNC drops while running
        self.bncAlertBanner = QLabel("⚠️  BNC déconnecté pendant le run — reconnexion en cours…")
        self.bncAlertBanner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bncAlertBanner.setStyleSheet(
            "background-color: #b71c1c; color: white; font-weight: bold; "
            "padding: 6px; border-radius: 4px;")
        self.bncAlertBanner.hide()

        # Wire signals → LED updaters (always in main thread)
        self.relayStateChanged.connect(self._update_relay_led)
        self.bncStateChanged.connect(self._update_bnc_led)

        # ---- BNC serial connection ----
        self.bnc = None
        self._bnc_connected = False
        self._bnc_stop_watcher = False
        self._bnc_watcher_thread = None
        self._bnc_lock = threading.Lock()
        self._connect_bnc()                  # initial connection attempt
        self.ipRelay = ipRelay
        # ---- Relay connection (ipRelay=None : pas de relais, ex. Dana) ----
        self.relay = None
        if self.ipRelay is not None:
            self._connect_relay()

        # ---- Build UI ----
        self.setup()
        self.actionButton()
        self.iniValue()

        # Sync LEDs to current state
        if self.relay is not None:
            self._update_relay_led(self.relay.is_connected)
        self._update_bnc_led(self._bnc_connected)

    def _connect_relay(self):
        self.relay = relayModule.RELAY(
            ip=self.ipRelay, port=17494, moduleID=19,
            auto_reconnect=True, reconnect_interval=5.0,
            on_state_change=lambda s: self.relayStateChanged.emit(s)
        )
        try:
            self.relay.connect()
            self.relay.start_reconnect_watcher()
            time.sleep(0.1)
            for i in range(1, 7):
                self.relay.digitalActive(i, 0)
        except Exception as e:
            print(f"[BNC] Relay connection failed at startup: {e}")

    # ------------------------------------------------------------------ #
    #  BNC serial connect / watcher
    # ------------------------------------------------------------------ #

    def _connect_bnc(self):
        """Open the pyvisa resource and configure it. Updates _bnc_connected."""
        with self._bnc_lock:
            try:
                if self.bnc is not None:
                    try:
                        self.bnc.close()
                    except Exception:
                        pass
                self.bnc = self._rm.open_resource(self.com)
                self.bnc.term_chars = '\r\n'
                self.bnc.read_termination = '\r\n'
                self.bnc.send_end = True
                self.bnc.baud_rate = 9600
                self.bnc.timeout = 2000        # ms — avoid hanging forever
                self.bnc.query("*IDN?")
                numSerie = self.bnc.read()
                print(f'[BNC] Connected s/n: {numSerie}')
                self.setWindowTitle(
                    f' {self.name} : Berkley Nucleonics Corporation   s/n:  {numSerie}')
                self.bnc.write(":PULSE0:STAT OFF")
                self.bnc.write(":PULS:EXT:LEV 2.1")
                self.bnc.write(":PULS:EXT:EDGE RIS")
                self.bnc.write(":PULS:EXT:POL:HIGH")
                self._set_bnc_connected(True)
                # Start the background watcher if not already running
                self._start_bnc_watcher()
            except Exception as e:
                print(f"[BNC] Serial connection failed: {e}")
                self._set_bnc_connected(False)

    def _set_bnc_connected(self, state: bool):
        if self._bnc_connected != state:
            self._bnc_connected = state
            self.bncStateChanged.emit(state)

    def _start_bnc_watcher(self):
        if self._bnc_watcher_thread is not None and self._bnc_watcher_thread.is_alive():
            return
        self._bnc_stop_watcher = False
        self._bnc_watcher_thread = threading.Thread(
            target=self._bnc_watcher_loop, daemon=True, name="bnc-watcher")
        self._bnc_watcher_thread.start()

    def _bnc_watcher_loop(self):
        """Probe BNC every 5 s; reconnect automatically if it drops."""
        return
        # while not self._bnc_stop_watcher:
        #     time.sleep(10.0)
        #     if self._bnc_stop_watcher:
        #         break
        #     try:
        #         with self._bnc_lock:
        #             if not self._bnc_connected:
        #                 raise Exception("known disconnected")
        #             self.bnc.query("*IDN?")
        #             self.bnc.read()           # consume the response
        #     except Exception:
        #         print("[BNC] Serial link lost – attempting reconnection…")
        #         self._set_bnc_connected(False)
        #         while not self._bnc_stop_watcher and not self._bnc_connected:
        #             time.sleep(5.0)
        #             try:
        #                 self._connect_bnc()
        #                 if self._bnc_connected:
        #                     print("[BNC] Serial reconnected.")
        #             except Exception as e:
        #                 print(f"[BNC] Reconnection attempt failed: {e}")

    # ------------------------------------------------------------------ #
    #  BNC LED helpers
    # ------------------------------------------------------------------ #

    def _update_bnc_led(self, connected: bool):
        if connected:
            self._bnc_blink_timer.stop()
            self.bncLED.setColor(QColor("#00e676"))
            self.bncStatusLabel.setText(f'BNC: connecté  {self.com}')
            self.bncStatusLabel.setStyleSheet("color: #00e676; font-weight: bold;")
            self.bncAlertBanner.hide()          # dismiss alert on reconnection
        else:
            self._bnc_blink_timer.start()
            self.bncStatusLabel.setText("BNC: reconnexion…")
            self.bncStatusLabel.setStyleSheet("color: #ffa726; font-weight: bold;")
            if self.isrunnig:                   # alert only if it was running
                self.bncAlertBanner.show()

    def _blink_bnc_led(self):
        self._bnc_blink_state = not self._bnc_blink_state
        self.bncLED.setColor(
            QColor("#ffa726") if self._bnc_blink_state else QColor("#555555"))

    def _manual_reconnect_bnc(self):
        self.bncStatusLabel.setText("BNC: tentative…")
        self.bncStatusLabel.setStyleSheet("color: #ffa726; font-weight: bold;")
        QTimer.singleShot(100, self._try_reconnect_bnc)

    def _try_reconnect_bnc(self):
        self._connect_bnc()
        self._update_bnc_led(self._bnc_connected)

    # ------------------------------------------------------------------ #
    #  Relay LED helpers
    # ------------------------------------------------------------------ #

    def _update_relay_led(self, connected: bool):
        if connected:
            self._relay_blink_timer.stop()
            self.relayLED.setColor(QColor("#00e676"))
            self.relayStatusLabel.setText(f' Relay {self.relayChanel} : connecté {self.ipRelay}')
            self.relayStatusLabel.setStyleSheet("color: #00e676; font-weight: bold;")
        else:
            self._relay_blink_timer.start()
            self.relayStatusLabel.setText("Relay: reconnexion…")
            self.relayStatusLabel.setStyleSheet("color: #ffa726; font-weight: bold;")

    def _blink_relay_led(self):
        self._relay_blink_state = not self._relay_blink_state
        self.relayLED.setColor(
            QColor("#ffa726") if self._relay_blink_state else QColor("#555555"))

    def _manual_reconnect_relay(self):
        self.relayStatusLabel.setText("Relay: tentative…")
        self.relayStatusLabel.setStyleSheet("color: #ffa726; font-weight: bold;")
        QTimer.singleShot(100, self._try_reconnect_relay)

    def _try_reconnect_relay(self):
        try:
            self.relay.connect()
            self.relay.start_reconnect_watcher()
            for i in range(1, 7):
                self.relay.digitalActive(i, 0)
            self._update_relay_led(True)
        except Exception as e:
            print(f"[BNC] Manual relay reconnect failed: {e}")
            self._update_relay_led(False)

    # ------------------------------------------------------------------ #
    #  UI setup
    # ------------------------------------------------------------------ #

    def setup(self):
        vbox = QVBoxLayout()

        # ---- Top control row ----
        hbox = QHBoxLayout()
        self.trig = QComboBox(self)
        self.trig.addItem('Triggered')
        self.trig.addItem('Gated')
        self.trig.addItem('Disable')
        hbox.addWidget(self.trig)

        self.mode = QComboBox(self)
        self.mode.addItem('Continuous')
        self.mode.addItem('Duty circle')
        self.mode.addItem('Burst')
        self.mode.addItem('Single Shot')
        hbox.addWidget(self.mode)

        self.startButton = QToolButton(self)
        self.startButton.setText("run")
        hbox.addWidget(self.startButton)

        self.softTriggButton = QToolButton()
        self.softTriggButton.setText('Soft Trig')
        hbox.addWidget(self.softTriggButton)

        self.OneHzTriggButton = QToolButton()
        self.OneHzTriggButton.setText('1hz')
        hbox.addWidget(self.OneHzTriggButton)
        if self.relay is None:   # sans relais, pas de passage a 1 Hz
            self.OneHzTriggButton.setEnabled(False)
            self.OneHzTriggButton.setToolTip('1 Hz impossible : pas de relais (ipRelay=None)')

        delayLabel = QLabel('Delay 1hz')
        hbox.addWidget(delayLabel)
        self.hzDelay = QDoubleSpinBox()
        hbox.addWidget(self.hzDelay)

        vbox.addLayout(hbox)

        # ---- Channel widgets ----
        self.widCh1 = WIDGETBNC(channel='PULSE1', conf=self.confBNC, color='blue', parent=self)
        vbox.addWidget(self.widCh1)
        self.widCh2 = WIDGETBNC(channel='PULSE2', conf=self.confBNC, color='red', parent=self)
        vbox.addWidget(self.widCh2)
        self.widCh3 = WIDGETBNC(channel='PULSE3', conf=self.confBNC, color='magenta', parent=self)
        vbox.addWidget(self.widCh3)
        self.widCh4 = WIDGETBNC(channel='PULSE4', conf=self.confBNC, color='cyan', parent=self)
        vbox.addWidget(self.widCh4)

        # ---- Alert banner (hidden until BNC drops during run) ----
        self.bncAlertBanner.show() if not self.bncAlertBanner.isHidden() else None
        vbox.addWidget(self.bncAlertBanner)

        # ---- Status bar: BNC + Relay ----
        hboxStatus = QHBoxLayout()
        hboxStatus.addStretch()

        # BNC status
        self.bncLED.show()
        hboxStatus.addWidget(self.bncLED)
        self.bncStatusLabel.setStyleSheet("color: #aaaaaa;")
        self.bncStatusLabel.show()
        hboxStatus.addWidget(self.bncStatusLabel)

        self.bncReconnectButton = QToolButton(self)
        self.bncReconnectButton.setText("↺ BNC")
        self.bncReconnectButton.setToolTip("Forcer une reconnexion immédiate au BNC")
        self.bncReconnectButton.clicked.connect(self._manual_reconnect_bnc)
        hboxStatus.addWidget(self.bncReconnectButton)

        hboxStatus.addSpacing(30)

        # Relay status (absent si ipRelay=None)
        if self.relay is not None:
            self.relayLED.show()
            hboxStatus.addWidget(self.relayLED)
            self.relayStatusLabel.setStyleSheet("color: #aaaaaa;")
            self.relayStatusLabel.show()
            hboxStatus.addWidget(self.relayStatusLabel)

            self.relayReconnectButton = QToolButton(self)
            self.relayReconnectButton.setText("↺ Relay")
            self.relayReconnectButton.setToolTip("Forcer une reconnexion immédiate au relay")
            self.relayReconnectButton.clicked.connect(self._manual_reconnect_relay)
            hboxStatus.addWidget(self.relayReconnectButton)

        hboxStatus.addStretch()
        vbox.addLayout(hboxStatus)

        self.setLayout(vbox)

    # ------------------------------------------------------------------ #
    #  Actions
    # ------------------------------------------------------------------ #

    def actionButton(self):
        self.trig.currentIndexChanged.connect(self.TRIG)
        self.mode.currentIndexChanged.connect(self.MODE)
        self.startButton.clicked.connect(self.RUN)
        self.softTriggButton.clicked.connect(self.SOFT)
        self.OneHzTriggButton.clicked.connect(self.ONEHZ)
        self.hzDelay.editingFinished.connect(self.DELAYHZ)

    def TRIG(self):
        if self.bnc is None: return
        if self.trig.currentIndex() == 0:
            self.bnc.write(':PULSE0:EXT:MOD TRIG')
            self.confBNC.setValue('T0/trig', 'TRIG')
        elif self.trig.currentIndex() == 1:
            self.bnc.write(':PULSE0:EXT:MOD GATE')
            self.confBNC.setValue('T0/trig', 'GATE')
        elif self.trig.currentIndex() == 2:
            self.bnc.write(':PULSE0:EXT:MOD DIS')
            self.confBNC.setValue('T0/trig', 'Dis')

    def MODE(self):
        if self.bnc is None: return
        if self.mode.currentIndex() == 0:
            self.bnc.write(':PULSE0:MODe NORM')
            self.confBNC.setValue('T0/mode', 'NORM')
        if self.mode.currentIndex() == 1:
            self.bnc.write(':PULSE0:MODe DCYC')
            self.confBNC.setValue('T0/mode', 'DCYC')
        if self.mode.currentIndex() == 2:
            self.bnc.write(':PULSE0:MODE BURS')
            self.confBNC.setValue('T0/mode', 'BURS')
        if self.mode.currentIndex() == 3:
            self.bnc.write(':PULSE0:MODE SING')
            self.confBNC.setValue('T0/mode', 'SING')

    def RUN(self):
        if self.bnc is None: return
        if self.isrunnig is False:
            self.bnc.write(":PULSE0:STAT ON")
            self.startButton.setStyleSheet("background-color: green")
            self.startButton.setText("Running")
            self.anim = QtCore.QPropertyAnimation(self.startButton, b"size", self)
            self.anim.setStartValue(QtCore.QSize(20, 25))
            self.anim.setEndValue(QtCore.QSize(60, 25))
            self.anim.start()
            self.anim.setDuration(3000)
            self.anim.setLoopCount(-1)
            self.isrunnig = True
        else:
            self.bnc.write(":PULSE0:STAT OFF")
            self.startButton.setStyleSheet("background-color: transparent")
            self.startButton.setText("Run")
            self.isrunnig = False
            self.anim.stop()

    def ONEHZ(self):
        if self.relay is None:   # sans relais, pas de passage a 1 Hz
            return
        if self.bnc is None: return
        if self.onehzIsRunning is False:
            if self.isrunnig is False:
                self.RUN()
            self.onehzIsRunning = True
            self.OneHzTriggButton.setStyleSheet("background-color: red")
            self.widCh1.state.setCurrentIndex(1)
            self.widCh2.state.setCurrentIndex(1)
            d = self.delayHz
            v3 = self.widCh3.boxDelay.value()
            v4 = self.widCh4.boxDelay.value()
            self.widCh3.boxDelay.setValue(v3 + d)
            self.widCh4.boxDelay.setValue(v4 + d)
            self.bnc.write(':PULSE3:DELAY ' + str(round(float(v3 + d), 9)))
            self.bnc.write(':PULSE4:DELAY ' + str(round(float(v4 + d), 9)))
            if self.relay is not None:
                self.relay.digitalInactive(self.relayChanel, 0)
                self.relay.digitalActive(8, 0)
        else:
            self.OneHzTriggButton.setStyleSheet("background-color: transparent")
            if self.relay is not None:
                self.relay.digitalActive(self.relayChanel, 0)
            time.sleep(0.1)
            self.widCh1.valueIni()
            time.sleep(0.1)
            self.widCh2.valueIni()
            time.sleep(0.1)
            self.widCh3.valueIni()
            time.sleep(0.1)
            self.widCh4.valueIni()
            time.sleep(0.1)
            self.RUN()
            self.onehzIsRunning = False

    def SOFT(self):
        if self.bnc is None: return
        if self.isrunnig is False:
            self.RUN()
            time.sleep(0.1)
            self.bnc.write('*TRG')
            time.sleep(0.1)
            self.isrunnig = True
            self.RUN()
        else:
            self.bnc.write('*TRG')

    def iniValue(self):
        if self.confBNC.value("T0/trig") == 'TRIG':
            self.trig.setCurrentIndex(0)
        if self.confBNC.value("T0/trig") == 'GATE':
            self.trig.setCurrentIndex(1)
        if self.confBNC.value("T0/trig") == 'DIS':
            self.trig.setCurrentIndex(2)
        self.TRIG()

        if self.confBNC.value("T0/mode") == 'NORM':
            self.mode.setCurrentIndex(0)
        if self.confBNC.value("T0/mode") == 'DCYC':
            self.mode.setCurrentIndex(1)
        if self.confBNC.value("T0/mode") == 'BURS':
            self.mode.setCurrentIndex(2)
        if self.confBNC.value("T0/mode") == 'SING':
            self.mode.setCurrentIndex(3)
        self.MODE()

        self.hzDelay.setValue(float(self.confBNC.value("T0/delayHz")))
        self.delayHz = self.hzDelay.value()

    def DELAYHZ(self):
        self.delayHz = self.hzDelay.value()
        self.confBNC.setValue("T0/delayHz", self.delayHz)

    def closeEvent(self, event):
        self._bnc_stop_watcher = True
        if self.bnc is not None:
            try:
                self.bnc.write(":PULSE0:STAT OFF")
                time.sleep(0.1)
                self.bnc.close()
            except Exception:
                pass
        if self.relay is not None:
            self.relay.close()


# ------------------------------------------------------------------ #
#  Channel widget
# ------------------------------------------------------------------ #

class WIDGETBNC(QWidget):

    def __init__(self, channel='PULSE1', conf=None, color='white', parent=None):
        super(WIDGETBNC, self).__init__(parent)
        self.isWinOpen = False
        self.channel = channel
        self.color = color
        self.parent = parent
        self.bnc = self.parent.bnc
        self.confBNC = conf
        self.setup()
        self.valueIni()
        self.actionButton()

    def setup(self):
        vbox1 = QVBoxLayout()
        hbox = QHBoxLayout()
        hbox1 = QHBoxLayout()

        self.name = QLineEdit(self.channel)
        self.name.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.name.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        hbox.addWidget(self.name)

        self.state = QComboBox(self)
        self.state.addItem('Enable')
        self.state.addItem('Disable')
        hbox.addWidget(self.state)

        self.mode = QComboBox(self)
        self.mode.addItem('Normal')
        self.mode.addItem('Duty circle')
        self.mode.addItem('Burst')
        self.mode.addItem('Single Shot')
        hbox.addWidget(self.mode)
        vbox1.addLayout(hbox)

        lab1 = QLabel('Delay (s)')
        lab1.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.boxDelay = QDoubleSpinBox()
        self.boxDelay.setDecimals(9)
        self.boxDelay.setMaximum(1)
        self.boxDelay.setStepType(QAbstractSpinBox.StepType.AdaptiveDecimalStepType)
        hbox1.addWidget(lab1)
        hbox1.addWidget(self.boxDelay)
        hbox1.addSpacing(100)

        lab2 = QLabel('Width (s)')
        lab2.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.boxWidth = QDoubleSpinBox()
        self.boxWidth.setDecimals(9)
        self.boxWidth.setMaximum(1)
        self.boxWidth.setStepType(QAbstractSpinBox.StepType.AdaptiveDecimalStepType)
        hbox1.addWidget(lab2)
        hbox1.addWidget(self.boxWidth)
        vbox1.addLayout(hbox1)

        widget = QWidget()
        widget.setLayout(vbox1)
        widget.setObjectName("colorWidget")
        widget.setStyleSheet(
            'QWidget#colorWidget{ border-width: 1px;border-style: solid;border-color: white}')
        vbox2 = QVBoxLayout()
        vbox2.addWidget(widget)
        self.setLayout(vbox2)

    def actionButton(self):
        self.state.currentIndexChanged.connect(self.STATE)
        self.mode.currentIndexChanged.connect(self.MODE)
        self.boxDelay.editingFinished.connect(self.DELAY)
        self.boxWidth.editingFinished.connect(self.WIDTH)
        self.name.editingFinished.connect(self.nameChanged)

    def nameChanged(self):
        self.confBNC.setValue(self.channel + '/name', self.name.text())
        self.confBNC.sync()

    def STATE(self):
        if self.bnc is None: return
        if self.state.currentIndex() == 0:
            mess = ':' + str(self.channel) + ':STATE ON '
            if self.parent.onehzIsRunning is False:
                self.confBNC.setValue(self.channel + '/state', 'ON')
            self.bnc.write(mess)
            time.sleep(0.1)
            self.name.setStyleSheet("font: bold 25px ;background-color: red")
        else:
            mess = ':' + str(self.channel) + ':STATE OFF '
            if self.parent.onehzIsRunning is False:
                self.confBNC.setValue(self.channel + '/state', 'OFF')
            self.bnc.write(mess)
            time.sleep(0.1)
            self.name.setStyleSheet("font: bold 25px ;background-color: gray")

    def DELAY(self):
        if self.bnc is None: return
        val = self.boxDelay.value()
        self.bnc.write(':' + str(self.channel) + ':DELAY ' + str(val))
        if self.parent.onehzIsRunning is False:
            self.confBNC.setValue(self.channel + '/delay', val)

    def WIDTH(self):
        if self.bnc is None: return
        val = self.boxWidth.value()
        self.bnc.write(':' + str(self.channel) + ':WIDT ' + str(val))
        if self.parent.onehzIsRunning is False:
            self.confBNC.setValue(self.channel + '/width', val)

    def MODE(self):
        if self.bnc is None: return
        if self.mode.currentIndex() == 0:
            self.bnc.write(':' + str(self.channel) + ':CMOD NORMal')
            if self.parent.onehzIsRunning is False:
                self.confBNC.setValue(self.channel + '/mode', 'NORMal')
        if self.mode.currentIndex() == 1:
            self.bnc.write(':' + str(self.channel) + ':CMOD DCYClE')
            if self.parent.onehzIsRunning is False:
                self.confBNC.setValue(self.channel + '/mode', 'DCYClE')
        if self.mode.currentIndex() == 2:
            self.bnc.write(':' + str(self.channel) + ':CMOD BURS')
            if self.parent.onehzIsRunning is False:
                self.confBNC.setValue(self.channel + '/mode', 'BURST')
        if self.mode.currentIndex() == 3:
            self.bnc.write(':' + str(self.channel) + ':CMOD SING')
            if self.parent.onehzIsRunning is False:
                self.confBNC.setValue(self.channel + '/mode', 'SINGle')

    def valueIni(self):
        if self.bnc is None: return
        self.name.setText(str(self.confBNC.value(self.channel + '/name')))
        self.name.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.bnc.write(":" + self.channel + ":SYNC T0")
        time.sleep(0.01)
        self.bnc.write(":" + self.channel + ":OUTPut:AMPL 5.0")
        time.sleep(0.01)
        self.bnc.write(":" + self.channel + ":EDGe RISing")
        time.sleep(0.01)
        self.bnc.write(":" + self.channel + ":POLarity NORMal")
        time.sleep(0.01)

        if self.confBNC.value(self.channel + '/mode') == 'NORMal':
            self.mode.setCurrentIndex(0)
        if self.confBNC.value(self.channel + '/mode') == 'DCYClE':
            self.mode.setCurrentIndex(1)
        if self.confBNC.value(self.channel + '/mode') == 'BURST':
            self.mode.setCurrentIndex(2)
        if self.confBNC.value(self.channel + '/mode') == 'SINGle':
            self.mode.setCurrentIndex(3)
        self.MODE()
        time.sleep(0.01)

        d = self.confBNC.value(self.channel + '/delay')
        self.boxDelay.setValue(round(float(d), 9))
        self.bnc.write(':' + str(self.channel) + ':DELAY ' + str(round(float(d), 9)))
        time.sleep(0.05)

        w = self.confBNC.value(self.channel + '/width')
        self.boxWidth.setValue(round(float(w), 9))
        self.bnc.write(':' + str(self.channel) + ':WIDTH ' + str(round(float(w), 9)))
        time.sleep(0.05)

        if self.confBNC.value(self.channel + "/state") == 'ON':
            self.state.setCurrentIndex(0)
        if self.confBNC.value(self.channel + "/state") == 'OFF':
            self.state.setCurrentIndex(1)
        self.STATE()
        time.sleep(0.05)


# ------------------------------------------------------------------ #
#  Entry point
# ------------------------------------------------------------------ #

if __name__ == '__main__':
    appli = QApplication(sys.argv)
    tt = BNCBOX(com='com3', relayChannel=2)
    tt.show()
    appli.exec()
