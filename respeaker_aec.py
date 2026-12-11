#!/usr/bin/env python3
"""
respeaker_aec.py — Self-contained Hardware + PulseAudio WebRTC AEC/NS Feature Module.
"""

import re
import struct
import subprocess
import time
from typing import Dict, Optional, Tuple, Union

import usb.core
import usb.util


class ReSpeakerAEC:
    VENDOR_ID = 0x2886
    PRODUCT_ID = 0x0018
    USB_TIMEOUT_MS = 100000

    PARAMETERS: Dict[str, Tuple[int, int, str]] = {
        "AECFREEZEONOFF": (18, 7, "int"),
        "RT60": (18, 26, "float"),
        "RT60ONOFF": (18, 28, "int"),
        "AGCONOFF": (19, 0, "int"),
        "AGCGAIN": (19, 3, "float"),
        "FREEZEONOFF": (19, 6, "int"),
        "ECHOONOFF": (19, 14, "int"),
        "GAMMA_E": (19, 15, "float"),
        "GAMMA_ETAIL": (19, 16, "float"),
        "GAMMA_ENL": (19, 17, "float"),
        "NLATTENONOFF": (19, 18, "int"),
        "SPEECHDETECTED": (19, 22, "int"),
        "TRANSIENTONOFF": (19, 29, "int"),
        "VOICEACTIVITY": (19, 32, "int"),
        "STATNOISEONOFF_SR": (19, 33, "int"),
        "NONSTATNOISEONOFF_SR": (19, 34, "int"),
        "GAMMAVAD_SR": (19, 39, "float"),
        "DOAANGLE": (21, 0, "int"),
    }

    DEFAULT_HW_PROFILE: Dict[str, Union[int, float]] = {
        "AGCONOFF": 0,
        "AGCGAIN": 4.5,
        "AECFREEZEONOFF": 0,
        "FREEZEONOFF": 0,
        "ECHOONOFF": 1,
        "NLATTENONOFF": 1,
        "RT60ONOFF": 1,
        "TRANSIENTONOFF": 1,
        "GAMMA_E": 1.8,
        "GAMMA_ETAIL": 1.8,
        "GAMMA_ENL": 2.5,
        "STATNOISEONOFF_SR": 0,
        "NONSTATNOISEONOFF_SR": 0,
        "GAMMAVAD_SR": 4.0,
    }

    def __init__(
        self,
        source_name: str = "aec_mic",
        sink_name: str = "aec_spk",
        mic_volume_pct: int = 125,
        hw_profile: Optional[Dict[str, Union[int, float]]] = None,
    ):
        self.source_name = source_name
        self.sink_name = sink_name
        self.mic_volume_pct = mic_volume_pct
        self.hw_profile = dict(self.DEFAULT_HW_PROFILE)
        if hw_profile:
            self.hw_profile.update(hw_profile)
        self._dev = None

    def _ensure_usb(self):
        if self._dev is None:
            dev = usb.core.find(idVendor=self.VENDOR_ID, idProduct=self.PRODUCT_ID)
            if dev is None:
                raise RuntimeError(
                    "ReSpeaker 4-Mic Array (2886:0018) not found over USB."
                )
            self._dev = dev
        return self._dev

    def write_param(self, name: str, value: Union[int, float]) -> None:
        dev = self._ensure_usb()
        param_id, offset, ptype = self.PARAMETERS[name]
        if ptype == "int":
            payload = struct.pack(b"iii", offset, int(value), 1)
        else:
            payload = struct.pack(b"ifi", offset, float(value), 0)

        dev.ctrl_transfer(
            usb.util.CTRL_OUT
            | usb.util.CTRL_TYPE_VENDOR
            | usb.util.CTRL_RECIPIENT_DEVICE,
            0,
            0,
            param_id,
            payload,
            self.USB_TIMEOUT_MS,
        )

    def read_param(self, name: str) -> Union[int, float]:
        dev = self._ensure_usb()
        param_id, offset, ptype = self.PARAMETERS[name]
        cmd = 0x80 | offset
        if ptype == "int":
            cmd |= 0x40

        response = dev.ctrl_transfer(
            usb.util.CTRL_IN
            | usb.util.CTRL_TYPE_VENDOR
            | usb.util.CTRL_RECIPIENT_DEVICE,
            0,
            cmd,
            param_id,
            8,
            self.USB_TIMEOUT_MS,
        )
        raw = struct.unpack(b"ii", response.tobytes())
        if ptype == "int":
            return raw[0]
        return raw[0] * (2.0 ** raw[1])

    def is_voice(self) -> bool:
        return bool(self.read_param("VOICEACTIVITY"))

    def is_speech_detected(self) -> bool:
        return bool(self.read_param("SPEECHDETECTED"))

    def get_doa(self) -> int:
        return int(self.read_param("DOAANGLE"))

    def get_rt60(self) -> float:
        return float(self.read_param("RT60"))

    def close(self) -> None:
        if self._dev is not None:
            usb.util.dispose_resources(self._dev)
            self._dev = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    @staticmethod
    def _run(cmd, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(cmd, text=True, capture_output=True, check=check)

    def _wait_for_respeaker_audio(self, timeout_s: int = 20) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            res = self._run(["arecord", "-l"], check=False)
            if "ArrayUAC10" in res.stdout:
                time.sleep(1.0)
                return
            time.sleep(1.0)
        raise RuntimeError("Timed out waiting for ReSpeaker ALSA device (ArrayUAC10).")

    def _wait_for_pulseaudio(self, timeout_s: int = 20) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            res = self._run(["pactl", "info"], check=False)
            if res.returncode == 0:
                return
            self._run(["pulseaudio", "--start"], check=False)
            time.sleep(1.0)
        raise RuntimeError("Timed out waiting for PulseAudio server.")

    def _find_pa_name(self, kind: str, pattern: str, exclude: str = "") -> str:
        res = self._run(["pactl", "list", "short", kind])
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            name = parts[1]
            if exclude and exclude in name:
                continue
            if re.search(pattern, name, re.IGNORECASE):
                return name
        raise RuntimeError(f"Could not find PulseAudio {kind} matching '{pattern}'.")

    def _unload_stale_modules(self) -> None:
        res = self._run(["pactl", "list", "short", "modules"])
        targets = (
            "module-echo-cancel",
            "module-remap-source",
            "module-suspend-on-idle",
        )
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and any(t in parts[1] for t in targets):
                self._run(["pactl", "unload-module", parts[0]], check=False)

    def apply_hardware_tuning(self) -> None:
        for param, value in self.hw_profile.items():
            self.write_param(param, value)

    def setup_pulseaudio_webrtc(self) -> None:
        self._wait_for_pulseaudio()
        self._unload_stale_modules()

        card = self._find_pa_name("cards", r"SEEED|ReSpeaker|ArrayUAC10|2886")
        self._run(
            [
                "pactl",
                "set-card-profile",
                card,
                "output:analog-stereo+input:multichannel-input",
            ]
        )
        time.sleep(1.0)

        raw_src = self._find_pa_name(
            "sources",
            r"(SEEED|ReSpeaker|ArrayUAC10|2886).*multichannel",
            exclude=".monitor",
        )
        raw_snk = self._find_pa_name("sinks", r"SEEED|ReSpeaker|ArrayUAC10|2886")

        remap_src = "respeaker_ch0_pa"
        self._run(
            [
                "pactl",
                "load-module",
                "module-remap-source",
                f"master={raw_src}",
                f"source_name={remap_src}",
                "channels=1",
                "master_channel_map=front-left",
                "channel_map=mono",
                "remix=no",
            ]
        )

        aec_args = (
            'aec_args="analog_gain_control=0 digital_gain_control=1 '
            'noise_suppression=1 extended_filter=1 high_pass_filter=1"'
        )
        self._run(
            [
                "pactl",
                "load-module",
                "module-echo-cancel",
                "use_master_format=1",
                "aec_method=webrtc",
                aec_args,
                f"source_master={remap_src}",
                f"sink_master={raw_snk}",
                f"source_name={self.source_name}",
                f"sink_name={self.sink_name}",
            ]
        )

        self._run(["pactl", "set-default-source", self.source_name])
        self._run(["pactl", "set-default-sink", self.sink_name])
        self._run(["pactl", "set-source-mute", remap_src, "0"])
        self._run(["pactl", "set-source-volume", remap_src, "100%"])
        self._run(["pactl", "set-source-mute", self.source_name, "0"])
        self._run(
            ["pactl", "set-source-volume", self.source_name, f"{self.mic_volume_pct}%"]
        )
        self._run(["pactl", "set-sink-mute", self.sink_name, "0"])

    def setup(self, wait_timeout_s: int = 20) -> None:
        self._wait_for_respeaker_audio(timeout_s=wait_timeout_s)
        self.apply_hardware_tuning()
        self.setup_pulseaudio_webrtc()


if __name__ == "__main__":
    with ReSpeakerAEC() as aec:
        print("[AEC] Initializing ReSpeaker XVF-3000 + PulseAudio WebRTC...")
        aec.setup()
        print(
            f"[AEC] Ready! Default mic='{aec.source_name}', speaker='{aec.sink_name}' | "
            f"RT60={aec.get_rt60():.2f}s | DOA={aec.get_doa()} deg | VAD={int(aec.is_voice())}"
        )
