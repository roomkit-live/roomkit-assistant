# Wake word lab

This standalone tool compares wake detectors on the same microphone blocks.
It never starts a conversation, changes player volume, saves audio or sends sound
to a service. `roomkit-assistant` and the lab share the stereo echo filter and the residual
suppression pass. The lab also tests denoising the residual signal.

## Run a comparison

Use a checkout with the wake word dependencies installed. Download the Kroko
wake word model and DPDFNet in Settings first. Close the assistant so saying the
phrase cannot start Live. In a terminal at the project root, run the following.

```bash
uv run --no-sync python -m roomkit_assistant.wakeword.lab --visual --output wake-results.json
```

The lab asks for Enter before opening devices for each condition. Enter **q** between
conditions to finish early. Escape in the cue window or Ctrl+C in the terminal
stops an active test. The test uses your first configured wake phrase, balanced sensitivity, the
default microphone and DPDFNet. Use `--phrase`, `--sensitivity`, `--input-device`
or `--denoise` to change them. `--denoise none` runs without a denoiser.

| Condition | What to do | Inputs |
| --- | --- | --- |
| quiet | Pause music | Microphone |
| room | Play music on a separate device, with the Mac silent | Microphone |
| mac | Play the same passage on the Mac speakers | Microphone and stereo system output |

The Mac condition needs roomkit-devices on an Apple silicon Mac running macOS 14.2
or later. Allow System Audio Recording if prompted. The tap includes sound from
other applications, including calls. It closes between conditions.

Keep the Mac, your speaking level and the music passage consistent. Test near the Mac
and then about three metres away. Each round begins with two seconds of warmup
and five seconds of quiet. Say the phrase **once** when it appears in green.
Do not add a request. The screen prompts every five seconds. Stay quiet during
the final five seconds. Five prompts take 37 seconds altogether.

Use `--interval` to set the length of each prompt and quiet window from four
to ten seconds. The following 30-second run uses four-second windows.

```bash
uv run --no-sync python -m roomkit_assistant.wakeword.lab --visual --scenario mac --distance far --trials 5 --interval 4
```

## Read the results

- **Hits** counts prompts with at least one match. The tool assumes you spoke on
  each cue. Skipping one counts as a miss. Duplicate detections count once.
- **False** counts quiet windows containing a match, out of two. A short run
  cannot establish a false activation rate for an entire day.
- **Cue to hit** is the median time from each visual cue to the first match.
  It includes the speaker's reaction time.
- **Ambient** is RMS level during quiet controls in dBFS. Check the raw microphone
  level for room music and Mac music. The report flags differences over 3 dB.
- In version 3 reports, **current** combines the microphone, the stereo echo
  filter, their noise-reduced variants and the residual filter. The residual
  filter estimates remaining music from the signal removed by echo cancellation.
  It adds 20 ms of delay. **stereo_only** omits the residual filter.
  **mono_baseline** uses mono cancellation and no residual filter.
  **with_extra_denoise** also denoises the residual signal in the lab.
  **all_paths** includes the mono baseline as well. Compare hits and false wakes
  together. Each combination counts the first match across its decoders. The
  decoders reset between windows so a previous phrase cannot satisfy the next
  prompt. The acoustic estimate stays warm within a condition.
- Repeat a run with clipping, missing playback or timing gaps. A track with
  identical left and right channels may show little difference between filters.

The optional JSON file contains the measurements, per-prompt offsets and test
conditions. The `window_dbfs` entries follow the run in order, including both quiet
controls. Each reports mean power for the available paths over that window.
The report omits audio, transcriptions, the phrase and device identifiers.
Choose a fresh filename. An existing report is never overwritten.
Check the report version before comparing older runs. Version 1 used mono as
the default. Version 2 used stereo before the residual pass was enabled.

## Reproduce without devices

Supply an existing mono PCM16 WAV of a single short phrase, up to three seconds
at 8–48 kHz. The lab mixes it into deterministic synthetic speaker signals.
Near and far use different speech gains. These simulations check the pipeline
and cannot predict detection rates in a physical room.

```bash
uv run --no-sync python -m roomkit_assistant.wakeword.lab --simulate phrase.wav --trials 2
```

## RoomKit integration boundary

The listener and lab each pair a 20 ms mono microphone block with a mono or
stereo speaker block in memory. Both use 16 kHz PCM16. `PlaybackPath` owns one
stream's state. Capture and clock matching stay outside the numerical filter.

The pipeline contract in RFC §§12.3.1 and 12.3.4 (RK-12.3.1-014 and
RK-12.3.4-016) requires the reference and capture to have the same channel count.
The lab therefore uses a local paired filter. Reusing this operation in RoomKit
would require specifying how a capture-side filter accepts different channel
counts, preserves microphone format and handles gaps. Cover those rules with
shared scenarios for Python and Rust while keeping the existing AEC conversion
and single reference source (§12.3.4) intact.

### Proposed shared checks before moving the filter

| Scenario | Expected outcome in Python and Rust |
| --- | --- |
| Mono capture and two speaker channels | A capture-side filter consumes both channels and emits a mono microphone block with the original timestamp. |
| A pipeline already owns playback | Its AEC receives the reference once in the capture format. |
| A system block is missing or the clock jumps | No stale reference or decoder state crosses the gap. Other streams keep their own state. |
| A filter fails or permission is denied | The original microphone remains available. No additional tap is opened on denial. |
| A filtered match precedes a request | The replay compensates for the filter delay, keeps the final microphone samples and leaves other subscribers' audio intact. |

Keep hardware capture, permissions and any player controls in the host. Use
deterministic PCM fixtures for stream isolation, format and timing in both
implementations. Use the local lab for acoustic effectiveness across songs,
levels and distances. Recognition counts depend on the actual microphone,
room and wake model.
