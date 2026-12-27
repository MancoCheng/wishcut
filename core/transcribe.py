#!/usr/bin/env python3
"""
跨平台全离线口播语音转写（词级时间戳 + 智能中文断句 + SRT）：
自动按本机硬件选择最快可用离线后端，不写死 Apple Silicon：
  1. mlx-whisper（Apple Silicon macOS 首选，极准）
  2. sherpa-onnx SenseVoice INT8（跨平台极速 CPU，几秒跑完长口播）
  3. faster-whisper（Windows / Linux / Intel Mac 通用高精度）
  4. whisper-cli（whisper.cpp 兜底）

用法：
  python3 core/transcribe.py --input 口播.mp4 --out-dir work/ [--engine auto] [--terms "AI,Skill,wishcut"]
"""
import argparse
import json
import platform
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

import sys as _sys
from pathlib import Path as _Path
if str(_Path(__file__).resolve().parent.parent) not in _sys.path:
    _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
from core import env

PUNCT = set("，。！？、；：,.!?;:")
STOP = set("，。！？；：,.!?;:")
LEAD = set("都就也还而但所因然再又才你我他她它这那在把被让给对和跟")


def _to_simplified(text: str) -> str:
    try:
        from opencc import OpenCC
        return OpenCC("t2s").convert(text)
    except Exception:
        return text


def extract_16k_wav(media_path: Path, out_wav: Path, start: float | None = None, end: float | None = None):
    ff = env.find_tool("ffmpeg")
    cmd = [ff, "-y", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if end is not None and start is not None:
        cmd += ["-t", f"{max(0.1, end - start):.3f}"]
    elif end is not None:
        cmd += ["-t", f"{end:.3f}"]
    cmd += ["-i", str(media_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"提取音频失败：{res.stderr[-500:]}")


def speech_groups(audio_f32: np.ndarray, gap_cs: int = 55, minlen_cs: int = 16, thresh_db: float = -43.0):
    n_cs = len(audio_f32) // 160
    if n_cs == 0:
        return []
    rms = np.sqrt((audio_f32[: n_cs * 160].reshape(-1, 160) ** 2).mean(axis=1))
    idx = np.flatnonzero(rms > 10.0 ** (thresh_db / 20.0))
    if not len(idx):
        return []
    chunks = np.split(idx, np.flatnonzero(np.diff(idx) > gap_cs) + 1)
    return [(max(0, int(c[0])), int(c[-1]) + 1) for c in chunks if c[-1] - c[0] > minlen_cs]


def split_sentences(words: list[dict], gap: float = 0.45, max_chars: int = 14, min_chars: int = 3) -> list[dict]:
    out, cur = [], []
    length = lambda ws: sum(len(x["text"]) for x in ws)

    def emit(ws):
        if not ws:
            return
        txt = "".join(x["text"] for x in ws).strip()
        if not txt:
            return
        out.append({
            "t0": round(ws[0]["t0"], 3),
            "t1": round(ws[-1]["t1"], 3),
            "text": txt,
            "_stop": any(ch in STOP for ch in ws[-1].get("punct", "")),
        })

    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if any(ch in STOP for ch in w.get("punct", "")) or nxt is None or (nxt["t0"] - w["t1"] > gap):
            emit(cur)
            cur = []
            continue
        while length(cur) > max_chars:
            best, score = None, -1e9
            for j in range(len(cur) - 1):
                a = length(cur[: j + 1])
                if a < min_chars or a > max_chars:
                    continue
                pause = cur[j + 1]["t0"] - cur[j]["t1"]
                nt = cur[j + 1]["text"]
                sc = pause * 10.0 + (len(nt) >= 2) + (nt[0] in LEAD) * 1.5 - abs(a - max_chars * 0.6) * 0.05
                if sc > score:
                    best, score = j, sc
            if best is None:
                break
            emit(cur[: best + 1])
            cur = cur[best + 1 :]

    merged = []
    for s in out:
        if (
            merged and len(s["text"]) < min_chars and not merged[-1]["_stop"]
            and (s["t0"] - merged[-1]["t1"] < 0.6)
            and (len(merged[-1]["text"]) + len(s["text"]) <= max_chars + 2)
        ):
            merged[-1]["t1"] = s["t1"]
            merged[-1]["text"] += s["text"]
            merged[-1]["_stop"] = s["_stop"]
        else:
            merged.append(s)
    return [{k: v for k, v in m.items() if k != "_stop"} for m in merged]


def format_srt(sentences: list[dict]) -> str:
    def ts(sec: float) -> str:
        ms = max(0, int(round(sec * 1000)))
        hh, rem = divmod(ms, 3600000)
        mm, rem = divmod(rem, 60000)
        ss, ms = divmod(rem, 1000)
        return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"

    return "\n".join(f"{i}\n{ts(s['t0'])} --> {ts(s['t1'])}\n{s['text']}\n" for i, s in enumerate(sentences, 1))


def _transcribe_mlx(audio_f32: np.ndarray, model_path: str, prompt: str, lang: str) -> list[dict]:
    import mlx_whisper as mw

    groups = speech_groups(audio_f32)
    merged = []
    for i, j in groups:
        if merged and j - merged[-1][0] < 2400:
            merged[-1][1] = j
        else:
            merged.append([i, j])
    total_cs = len(audio_f32) // 160
    words = []
    for i, j in merged:
        s0, s1 = max(0, i - 25), min(total_cs, j + 27)
        res = mw.transcribe(
            audio_f32[s0 * 160 : s1 * 160],
            language=lang,
            path_or_hf_repo=model_path,
            word_timestamps=True,
            temperature=0.0,
            condition_on_previous_text=False,
            verbose=None,
            initial_prompt=prompt or None,
        )
        for seg in res.get("segments", []):
            for w in seg.get("words", []):
                raw = _to_simplified(w["word"]).strip()
                if not raw:
                    continue
                punct = "".join(ch for ch in raw if ch in PUNCT)
                clean = "".join(ch for ch in raw if ch not in PUNCT).strip()
                if not clean:
                    if words:
                        words[-1]["punct"] = words[-1].get("punct", "") + punct
                    continue
                words.append({
                    "t0": round(float(w["start"]) + s0 / 100.0, 3),
                    "t1": round(float(w["end"]) + s0 / 100.0, 3),
                    "text": clean,
                    "punct": punct,
                })
    return words


def _transcribe_faster_whisper(wav_path: Path, model_name: str, prompt: str, lang: str) -> list[dict]:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_name, device="auto", compute_type="int8")
    segs, _ = model.transcribe(str(wav_path), language=lang, word_timestamps=True, initial_prompt=prompt or None)
    words = []
    for seg in segs:
        for w in seg.words or []:
            raw = _to_simplified(w.word).strip()
            punct = "".join(ch for ch in raw if ch in PUNCT)
            clean = "".join(ch for ch in raw if ch not in PUNCT).strip()
            if not clean:
                if words:
                    words[-1]["punct"] = words[-1].get("punct", "") + punct
                continue
            words.append({"t0": round(w.start, 3), "t1": round(w.end, 3), "text": clean, "punct": punct})
    return words


def _transcribe_sensevoice(audio_f32: np.ndarray, model_dir: Path, lang: str) -> list[dict]:
    import sherpa_onnx

    rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model_dir / "model.int8.onnx"),
        tokens=str(model_dir / "tokens.txt"),
        num_threads=min(4, env.recommended_workers()),
        language=lang,
        use_itn=False,
    )
    groups = speech_groups(audio_f32)
    total_cs = len(audio_f32) // 160
    words = []
    for i, j in groups:
        s0, s1 = max(0, i - 25), min(total_cs, j + 27)
        stream = rec.create_stream()
        stream.accept_waveform(16000, audio_f32[s0 * 160 : s1 * 160])
        rec.decode_stream(stream)
        ts = list(stream.result.timestamps)
        toks = list(stream.result.tokens)
        for k, (t, tok) in enumerate(zip(ts, toks)):
            clean = _to_simplified(tok).strip()
            if not clean:
                continue
            t0 = round(float(t) + s0 / 100.0, 3)
            t1 = round((float(ts[k + 1]) + s0 / 100.0) if k + 1 < len(ts) else (s1 / 100.0), 3)
            words.append({"t0": t0, "t1": max(t0 + 0.04, t1), "text": clean, "punct": ""})
    return words


def _transcribe_whisper_cpp(wav_path: Path, model_path: str, prompt: str, lang: str) -> list[dict]:
    cli = shutil.which("whisper-cli")
    if not cli:
        raise RuntimeError("未找到 whisper-cli")
    with tempfile.TemporaryDirectory(prefix="wishcut_wcpp_") as td:
        prefix = str(Path(td) / "out")
        cmd = [cli, "-m", model_path, "-f", str(wav_path), "-l", lang, "-ml", "1", "-oj", "-of", prefix, "-np"]
        if prompt:
            cmd += ["--prompt", prompt]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        data = json.loads(Path(prefix + ".json").read_text(encoding="utf-8"))
    words = []
    for s in data.get("transcription", []):
        raw = _to_simplified(s["text"]).strip()
        if not raw:
            continue
        a, b = s["offsets"]["from"] / 1000.0, s["offsets"]["to"] / 1000.0
        if all(ch in PUNCT for ch in raw):
            if words:
                words[-1]["punct"] = words[-1].get("punct", "") + raw
            continue
        words.append({"t0": round(a, 3), "t1": round(b, 3), "text": raw, "punct": ""})
    return words


def auto_pick_engine(requested: str, model_path: str | None) -> str:
    if requested != "auto":
        return requested
    is_apple_silicon = platform.system() == "Darwin" and platform.machine() == "arm64"
    if is_apple_silicon and env.has_module("mlx_whisper"):
        return "mlx"
    if env.has_module("faster_whisper"):
        return "faster-whisper"
    if env.has_module("sherpa_onnx") and model_path and Path(model_path).is_dir():
        return "sensevoice"
    if shutil.which("whisper-cli") and model_path:
        return "whisper-cpp"
    raise RuntimeError(
        "未检测到可用离线转写后端。请按平台任选其一安装：\n"
        "  - Apple Silicon Mac: pip install mlx-whisper\n"
        "  - Windows / Linux / Intel Mac: pip install faster-whisper"
    )


def main():
    ap = argparse.ArgumentParser(description="wishcut 跨平台离线语音转写")
    ap.add_argument("--input", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--engine", choices=["auto", "mlx", "faster-whisper", "sensevoice", "whisper-cpp"], default="auto")
    ap.add_argument("--model", default=None, help="本地模型目录/路径，或 HuggingFace 模型名（如 mlx-community/whisper-large-v3-turbo / small）")
    ap.add_argument("--lang", default="zh")
    ap.add_argument("--terms", default="", help="专有名词热词（逗号分隔）")
    ap.add_argument("--max-chars", type=int, default=14)
    ap.add_argument("--start", type=float, default=None)
    ap.add_argument("--end", type=float, default=None)
    args = ap.parse_args()

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    wav16 = out_dir / "asr_16k.wav"
    extract_16k_wav(Path(args.input).resolve(), wav16, start=args.start, end=args.end)

    with wave.open(str(wav16)) as wf:
        raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

    engine = auto_pick_engine(args.engine, args.model)
    prompt = f"以下是普通话口播，带标点。常见词：{args.terms}" if args.terms else ""
    print(f"[wishcut.transcribe] 使用离线引擎: {engine}", flush=True)

    if engine == "mlx":
        words = _transcribe_mlx(raw, args.model or "mlx-community/whisper-large-v3-turbo", prompt, args.lang)
    elif engine == "faster-whisper":
        words = _transcribe_faster_whisper(wav16, args.model or "large-v3-turbo", prompt, args.lang)
    elif engine == "sensevoice":
        if not args.model:
            raise RuntimeError("SenseVoice 需要通过 --model 指定包含 model.int8.onnx 与 tokens.txt 的目录")
        words = _transcribe_sensevoice(raw, Path(args.model), args.lang)
    else:
        if not args.model:
            raise RuntimeError("whisper-cpp 需要通过 --model 指定 ggml 模型文件路径")
        words = _transcribe_whisper_cpp(wav16, args.model, prompt, args.lang)

    sents = split_sentences(words, max_chars=args.max_chars)
    payload = {"engine": engine, "offset": args.start or 0.0, "words": words, "sentences": sents}
    (out_dir / "words.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "transcript.srt").write_text(format_srt(sents), encoding="utf-8")
    (out_dir / "transcript.txt").write_text(
        "\n".join(f"[{s['t0']:6.2f} - {s['t1']:6.2f}] {s['text']}" for s in sents) + "\n", encoding="utf-8"
    )
    print(f"完成：{len(words)} 词 / {len(sents)} 句 -> {out_dir / 'words.json'}")


if __name__ == "__main__":
    main()
