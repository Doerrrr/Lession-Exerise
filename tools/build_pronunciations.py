"""Build the optional US English pronunciation pack from the built-in vocabulary."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import lameenc
import numpy as np
import onnxruntime
from piper import PiperVoice
from piper.config import PiperConfig, SynthesisConfig


WORD_KEY = re.compile(r"[a-z0-9][a-z0-9'-]{0,63}")


def load_voice(model: Path) -> PiperVoice:
    config = json.loads(model.with_suffix(".onnx.json").read_text(encoding="utf-8"))
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    session = onnxruntime.InferenceSession(
        str(model), sess_options=options, providers=["CPUExecutionProvider"],
    )
    return PiperVoice(session=session, config=PiperConfig.from_dict(config))


def encode_word(voice: PiperVoice, word: str) -> bytes:
    config = SynthesisConfig(noise_scale=0.3, noise_w_scale=0.45, volume=0.85)
    samples = [chunk.audio_int16_array for chunk in voice.synthesize(word, config)]
    if not samples:
        raise ValueError(f"No audio for {word!r}")
    pcm = np.concatenate(samples)
    spoken = np.flatnonzero(np.abs(pcm.astype(np.int32)) >= 330)
    if not spoken.size:
        raise ValueError(f"Only silence for {word!r}")
    rate = voice.config.sample_rate
    start = max(0, spoken[0] - rate // 40)
    stop = min(len(pcm), spoken[-1] + rate // 16 + 1)
    encoder = lameenc.Encoder()
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(1)
    encoder.set_bit_rate(48)
    encoder.set_quality(5)
    return bytes(encoder.encode(pcm[start:stop].astype("<i2", copy=False).tobytes()) + encoder.flush())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--words", type=Path, default=Path("data/words.json"))
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("web/pronunciation/us-v1"))
    args = parser.parse_args()
    vocab = json.loads(args.words.read_text(encoding="utf-8"))["words"]
    words = dict.fromkeys(entry["word"].strip().lower().replace("’", "'") for entry in vocab)
    valid = [word for word in words if WORD_KEY.fullmatch(word)]
    voice = load_voice(args.model)
    args.output.mkdir(parents=True, exist_ok=True)
    for number, word in enumerate(valid, 1):
        path = args.output / f"{word}.mp3"
        if not path.exists():
            clip = encode_word(voice, word)
            temporary = path.with_suffix(".tmp")
            temporary.write_bytes(clip)
            temporary.replace(path)
        if number % 250 == 0:
            print(f"{number}/{len(valid)}", flush=True)
    print(f"Prepared {len(valid)} clips in {args.output}")


if __name__ == "__main__":
    main()
