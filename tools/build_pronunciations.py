"""Build static US English pronunciation clips from the built-in vocabulary."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape

import lameenc
import numpy as np

if TYPE_CHECKING:
    from piper import PiperVoice


WORD_KEY = re.compile(r"[a-z0-9][a-z0-9'-]{0,63}")
JENNY_VOICE = "en-US-JennyNeural"
JENNY_SAMPLE_RATE = 24000
JENNY_BATCH_SIZE = 96


def vocabulary(path: Path) -> list[str]:
    entries = json.loads(path.read_text(encoding="utf-8"))["words"]
    words = dict.fromkeys(entry["word"].strip().lower().replace("’", "'") for entry in entries)
    return [word for word in words if WORD_KEY.fullmatch(word)]


def load_voice(model: Path) -> PiperVoice:
    import onnxruntime
    from piper import PiperVoice
    from piper.config import PiperConfig

    config = json.loads(model.with_suffix(".onnx.json").read_text(encoding="utf-8"))
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    session = onnxruntime.InferenceSession(
        str(model), sess_options=options, providers=["CPUExecutionProvider"],
    )
    return PiperVoice(session=session, config=PiperConfig.from_dict(config))


def encode_word(pcm: np.ndarray, rate: int, word: str) -> bytes:
    spoken = np.flatnonzero(np.abs(pcm.astype(np.int32)) >= 330)
    if not spoken.size:
        raise ValueError(f"Only silence for {word!r}")
    start = max(0, spoken[0] - rate // 40)
    stop = min(len(pcm), spoken[-1] + rate // 16 + 1)
    encoder = lameenc.Encoder()
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(1)
    encoder.set_bit_rate(48)
    encoder.set_quality(5)
    return bytes(encoder.encode(pcm[start:stop].astype("<i2", copy=False).tobytes()) + encoder.flush())


def write_clip(output: Path, word: str, clip: bytes) -> None:
    path = output / f"{word}.mp3"
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(clip)
    temporary.replace(path)


def build_piper(model: Path, words: list[str], output: Path) -> None:
    from piper.config import SynthesisConfig

    voice = load_voice(model)
    config = SynthesisConfig(noise_scale=0.3, noise_w_scale=0.45, volume=0.85)
    for number, word in enumerate(words, 1):
        if not (output / f"{word}.mp3").is_file():
            samples = [chunk.audio_int16_array for chunk in voice.synthesize(word, config)]
            if not samples:
                raise ValueError(f"No audio for {word!r}")
            clip = encode_word(np.concatenate(samples), voice.config.sample_rate, word)
            write_clip(output, word, clip)
        if number % 250 == 0:
            print(f"{number}/{len(words)}", flush=True)


def speech_config(path: Path | None) -> tuple[str, str]:
    config = {}
    if path is not None:
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise SystemExit("Unable to read the Azure Speech configuration JSON.") from None
        if not isinstance(config, dict):
            raise SystemExit("Azure Speech configuration must be a JSON object.")
    key = config.get("key") or os.getenv("AZURE_SPEECH_KEY") or os.getenv("SPEECH_KEY")
    region = config.get("region") or os.getenv("AZURE_SPEECH_REGION") or os.getenv("SPEECH_REGION")
    if not isinstance(key, str) or not key.strip() or not isinstance(region, str) or not region.strip():
        raise SystemExit("Jenny requires an Azure Speech key and region. Use --speech-config or environment variables.")
    return key.strip(), region.strip()


def jenny_ssml(words: list[str]) -> str:
    segments = "".join(
        f'<bookmark mark="{index}" /><s>{escape(word)}</s><break time="180ms" />'
        for index, word in enumerate(words)
    )
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
        f'<voice name="{JENNY_VOICE}">{segments}</voice></speak>'
    )


def split_jenny_audio(audio: bytes, marks: dict[str, int], words: list[str]) -> list[bytes]:
    pcm = np.frombuffer(audio, dtype="<i2")
    try:
        offsets = [marks[str(index)] * JENNY_SAMPLE_RATE // 10_000_000 for index in range(len(words))]
    except KeyError:
        raise RuntimeError("Azure did not return all word bookmarks.") from None
    offsets.append(len(pcm))
    if offsets[0] < 0 or any(start >= stop for start, stop in zip(offsets, offsets[1:])):
        raise RuntimeError("Azure returned invalid word bookmarks.")
    return [
        encode_word(pcm[start:stop], JENNY_SAMPLE_RATE, word)
        for word, start, stop in zip(words, offsets, offsets[1:])
    ]


def build_jenny(key: str, region: str, words: list[str], output: Path) -> None:
    import azure.cognitiveservices.speech as speechsdk

    config = speechsdk.SpeechConfig(subscription=key, region=region)
    config.set_speech_synthesis_output_format(speechsdk.SpeechSynthesisOutputFormat.Raw24Khz16BitMonoPcm)
    synthesizer = speechsdk.SpeechSynthesizer(speech_config=config, audio_config=None)
    marks: dict[str, int] = {}
    synthesizer.bookmark_reached.connect(lambda event: marks.update({event.text: event.audio_offset}))
    pending = [word for word in words if not (output / f"{word}.mp3").is_file()]
    done = len(words) - len(pending)
    retryable = {"TooManyRequests", "ConnectionFailure", "ServiceTimeout", "ServiceUnavailable"}
    next_request = 0.0
    for start in range(0, len(pending), JENNY_BATCH_SIZE):
        batch = pending[start:start + JENNY_BATCH_SIZE]
        for attempt in range(3):
            time.sleep(max(0, next_request - time.monotonic()))
            next_request = time.monotonic() + 3.2
            marks.clear()
            result = synthesizer.speak_ssml_async(jenny_ssml(batch)).get()
            if result.reason == speechsdk.ResultReason.SynthesizingAudioCompleted:
                break
            details = result.cancellation_details
            code = details.error_code.name if details else result.reason.name
            if code not in retryable or attempt == 2:
                raise RuntimeError(f"Azure Jenny synthesis failed ({code}).")
            time.sleep(4 * 2 ** attempt)
        clips = split_jenny_audio(result.audio_data, marks, batch)
        for word, clip in zip(batch, clips):
            write_clip(output, word, clip)
        done += len(batch)
        print(f"{done}/{len(words)}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--words", type=Path, default=Path("data/words.json"))
    voice = parser.add_mutually_exclusive_group(required=True)
    voice.add_argument("--model", type=Path, help="Piper ONNX model")
    voice.add_argument("--jenny", action="store_true", help=f"Synthesize with Azure {JENNY_VOICE}")
    parser.add_argument("--speech-config", type=Path, help="Private JSON with Azure Speech key and region")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    words = vocabulary(args.words)
    if not words:
        parser.error("The vocabulary contains no supported words.")
    pack = "jenny-v1" if args.jenny else "us-v1"
    output = args.output or Path("web/pronunciation") / pack
    if args.jenny:
        key, region = speech_config(args.speech_config)
        output.mkdir(parents=True, exist_ok=True)
        build_jenny(key, region, words, output)
        manifest = output / "manifest.json"
        temporary = manifest.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"voice": JENNY_VOICE, "clips": len(words)}) + "\n", encoding="utf-8",
        )
        temporary.replace(manifest)
    else:
        output.mkdir(parents=True, exist_ok=True)
        build_piper(args.model, words, output)
    print(f"Prepared {len(words)} clips in {output}")


if __name__ == "__main__":
    main()
