#!/usr/bin/env bash
set -u

CARD="alsa_card.usb-SEEED_ReSpeaker_4_Mic_Array__UAC1.0_-00"
RAW_SRC="alsa_input.usb-SEEED_ReSpeaker_4_Mic_Array__UAC1.0_-00.multichannel-input"
RAW_SNK="alsa_output.usb-SEEED_ReSpeaker_4_Mic_Array__UAC1.0_-00.analog-stereo"
TUNE="python3 $HOME/usb_4_mic_array/tuning.py"

# 1. Wait up to 20s for ReSpeaker USB audio interface to appear
for i in $(seq 1 20); do
    if arecord -l 2>/dev/null | grep -q "ArrayUAC10"; then
        sleep 1
        break
    fi
    sleep 1
done

# 2. Apply balanced hardware tuning (higher voice gain, no double noise suppression)
$TUNE AGCONOFF 0
$TUNE AGCGAIN 4.5            # +13 dB fixed boost (raise to 6.0 if still quiet)
$TUNE AECFREEZEONOFF 0
$TUNE FREEZEONOFF 0
$TUNE ECHOONOFF 1
$TUNE NLATTENONOFF 1
$TUNE RT60ONOFF 1
$TUNE TRANSIENTONOFF 1
$TUNE GAMMA_E 1.8            # Relaxed from 2.5 since WebRTC runs next
$TUNE GAMMA_ETAIL 1.8
$TUNE GAMMA_ENL 2.5
$TUNE STATNOISEONOFF_SR 0    # Let PulseAudio WebRTC handle noise suppression once
$TUNE NONSTATNOISEONOFF_SR 0
$TUNE GAMMAVAD_SR 4.0

# 3. Wait up to 20s for PulseAudio to be ready
for i in $(seq 1 20); do
    if pactl info >/dev/null 2>&1; then
        break
    fi
    pulseaudio --start >/dev/null 2>&1 || true
    sleep 1
done

# 4. Unload suspend-on-idle (prevents AEC freeze) and any stale AEC/remap modules
for mod in $(pactl list short modules | awk '/module-echo-cancel|module-remap-source|module-suspend-on-idle/ {print $1}'); do
    pactl unload-module "$mod" 2>/dev/null || true
done

# 5. Force ReSpeaker duplex profile (speaker + 6ch mic)
pactl set-card-profile "$CARD" output:analog-stereo+input:multichannel-input
sleep 1

# 6. Isolate Channel 0 and load WebRTC AEC with digital gain enabled
pactl load-module module-remap-source \
    master="$RAW_SRC" \
    source_name=respeaker_ch0_pa \
    channels=1 \
    master_channel_map=front-left \
    channel_map=mono \
    remix=no

pactl load-module module-echo-cancel \
    use_master_format=1 \
    aec_method=webrtc \
    aec_args='"analog_gain_control=0 digital_gain_control=1 noise_suppression=1 extended_filter=1 high_pass_filter=1"' \
    source_master=respeaker_ch0_pa \
    sink_master="$RAW_SNK" \
    source_name=aec_mic \
    sink_name=aec_spk

# 7. Set defaults and boost capture volume cleanly
pactl set-default-source aec_mic
pactl set-default-sink aec_spk
pactl set-source-mute respeaker_ch0_pa 0
pactl set-source-volume respeaker_ch0_pa 100%
pactl set-source-mute aec_mic 0
pactl set-source-volume aec_mic 125%
pactl set-sink-mute aec_spk 0
