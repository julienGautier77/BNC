#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Thu Apr 18 
@author: juliengautier(LOA)
inspired from devantech pip install 
user = admin
password : password

Modified: added connection state tracking and auto-reconnect
"""

import socket
import time
import threading


class RELAY():

    def __init__(self, ip="10.0.1.79", port=17494, password=None, moduleID=18,
                 auto_reconnect=True, reconnect_interval=5.0,
                 on_state_change=None):
        """
        Parameters:
            ip (string): The IP address of the module
            port (int): The port number of the module
            password (string): The password used to unlock the module
            moduleID: 19 for ETH008
            auto_reconnect (bool): Enable automatic reconnection on failure
            reconnect_interval (float): Seconds between reconnection attempts
            on_state_change (callable): Callback(is_connected: bool) called on state change
        """
        self.module_id = moduleID
        self.ip = ip
        self.port = port
        self.password = password
        self.auto_reconnect = auto_reconnect
        self.reconnect_interval = reconnect_interval
        self.on_state_change = on_state_change

        self._connected = False
        self._stop_reconnect = False
        self._reconnect_thread = None
        self._lock = threading.Lock()

        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    # ------------------------------------------------------------------ #
    #  Connection state
    # ------------------------------------------------------------------ #

    @property
    def is_connected(self):
        return self._connected

    def _set_connected(self, state: bool):
        """Update connection flag and fire the callback if the state changed."""
        if self._connected != state:
            self._connected = state
            if self.on_state_change is not None:
                try:
                    self.on_state_change(state)
                except Exception:
                    pass

    # ------------------------------------------------------------------ #
    #  Public API
    # ------------------------------------------------------------------ #

    def connect(self):
        """
        Tries to connect to an ETH module.
        Raises an exception if the connection fails.
        """
        with self._lock:
            self._do_connect()

    def _do_connect(self):
        """Internal (lock must be held by caller)."""
        try:
            # Re-create socket in case it was closed
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.settimeout(3.0)
            self.socket.connect((self.ip, self.port))
            print(f'Connected to relay @ {self.ip} on port : {self.port}')
        except Exception as e:
            self._set_connected(False)
            raise

        if not self.checkModuleID():
            self._do_close()
            raise Exception("Received unexpected ID from module.")

        if self.isPasswordEnabled():
            if not self.sendPassword():
                self._do_close()
                raise Exception("Wrong password sent to module.")

        self._set_connected(True)

    def _do_close(self):
        """Internal socket close (lock must be held by caller)."""
        try:
            self.socket.close()
        except Exception:
            pass
        self._set_connected(False)

    def close(self):
        """Close the connection and stop the auto-reconnect loop."""
        self._stop_reconnect = True
        if self._reconnect_thread is not None:
            self._reconnect_thread.join(timeout=self.reconnect_interval + 1)
        with self._lock:
            self._do_close()

    # ------------------------------------------------------------------ #
    #  Auto-reconnect
    # ------------------------------------------------------------------ #

    def start_reconnect_watcher(self):
        """
        Start a background thread that monitors the connection and
        reconnects automatically when it drops.
        Call this once after a successful connect() if you want the feature.
        """
        if self._reconnect_thread is not None and self._reconnect_thread.is_alive():
            return  # already running
        self._stop_reconnect = False
        self._reconnect_thread = threading.Thread(
            target=self._reconnect_loop, daemon=True, name="relay-reconnect"
        )
        self._reconnect_thread.start()

    def _reconnect_loop(self):
        while not self._stop_reconnect:
            time.sleep(self.reconnect_interval)
            if self._stop_reconnect:
                break
            # Probe the connection with a lightweight command
            try:
                with self._lock:
                    if not self._connected:
                        raise Exception("known disconnected")
                    self.write(b'\x10')      # getModuleInfo command
                    d = self._read_raw(3)
                    if not d or d[0] != self.module_id:
                        raise Exception("bad probe response")
            except Exception:
                print(f"[relay] Connection lost – retrying in {self.reconnect_interval}s …")
                with self._lock:
                    self._set_connected(False)
                # Try to reconnect (outside the lock for the delay, inside for socket)
                while not self._stop_reconnect and not self._connected:
                    time.sleep(self.reconnect_interval)
                    try:
                        with self._lock:
                            self._do_connect()
                        print("[relay] Reconnected successfully.")
                    except Exception as e:
                        print(f"[relay] Reconnection attempt failed: {e}")

    # ------------------------------------------------------------------ #
    #  Low-level I/O
    # ------------------------------------------------------------------ #

    def write(self, message):
        """Write raw bytes to the module."""
        try:
            self.socket.sendall(message)
        except Exception:
            self._set_connected(False)
            raise

    def _read_raw(self, number):
        """Read *number* bytes; returns list of ints. Does NOT update state."""
        chunks = []
        bytes_received = 0
        while bytes_received < number:
            chunk = self.socket.recv(2048)
            if not chunk:
                raise Exception("Socket closed while reading")
            chunks.extend(chunk)
            bytes_received += len(chunk)
        return chunks

    def read(self, number):
        """Read *number* bytes; marks disconnected on error."""
        try:
            return self._read_raw(number)
        except Exception:
            self._set_connected(False)
            raise

    # ------------------------------------------------------------------ #
    #  Module commands
    # ------------------------------------------------------------------ #

    def checkModuleID(self):
        self.write(b'\x10')
        d = self.read(3)
        return d[0] == self.module_id

    def isPasswordEnabled(self):
        self.write(b'\x7a')
        d = self.read(1)
        return d[0] == 0

    def sendPassword(self):
        pw = b'\x79' + bytes(self.password, "ascii")
        self.write(pw)
        d = self.read(1)
        return d[0] == 1

    def getSerialNumber(self):
        self.write(b'\x77')
        return self.read(6)

    def getVolts(self):
        self.write(b'\x78')
        d = self.read(1)
        return d[0] / 10

    def getModuleInfo(self):
        self.write(b'\x10')
        return self.read(3)

    def getDigitalOutputs(self):
        self.write(b'\x24')
        return self.read(1)

    def getDO1State(self):
        d = self.getDigitalOutputs()
        return 1 if d[0] & 0b00000001 else 0

    def getDO2State(self):
        d = self.getDigitalOutputs()
        return 1 if d[0] & 0b00000010 else 0

    def digitalActive(self, port, pulse):
        message = "\x20" + chr(port) + chr(pulse)
        self.write(bytes(message, "utf-8"))
        self.read(1)

    def digitalInactive(self, port, pulse):
        message = "\x21" + chr(port) + chr(pulse)
        self.write(bytes(message, "utf-8"))
        self.read(1)

    def setDigitalState(self, port, pulse, state):
        if state == 0:
            self.digitalInactive(port, pulse)
        else:
            self.digitalActive(port, pulse)

    def setDO1Active(self):
        self.digitalActive(1, 0)

    def setDO2Active(self):
        self.digitalActive(2, 0)

    def setDO1Inactive(self):
        self.digitalInactive(1, 0)

    def setDO2Inactive(self):
        self.digitalInactive(2, 0)


# ------------------------------------------------------------------ #
#  Quick test
# ------------------------------------------------------------------ #
if __name__ == "__main__":
    def on_change(connected):
        print(f"[callback] Relay connected = {connected}")

    mod = RELAY(ip="10.0.8.110", port=17494, moduleID=19,
                auto_reconnect=True, reconnect_interval=5.0,
                on_state_change=on_change)
    mod.connect()
    mod.start_reconnect_watcher()

    print(mod.getModuleInfo())
    mod.digitalActive(1, 0)
    time.sleep(5)
    mod.digitalInactive(1, 0)

    mod.close()
