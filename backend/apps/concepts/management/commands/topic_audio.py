"""개념 카드의 소리를 만들어 버킷에 올리고 audio.json 에 적는다(audio.py 머리 참고).

    railway bucket credentials --bucket devvoca-audio --json |
        python manage.py topic_audio --azure-env <키 파일> --work <작업 폴더> [A16 B05 ...]

번호를 안 주면 모든 글이다. 지문이 그대로인 카드는 건너뛴다. 장면 하나씩 Azure 에 읽혀 앞뒤 빈소리를
자르고, 장면마다 앞뒤로 0.35초를 두어 이은 뒤 ffmpeg 로 mp3 를 만든다. 장면 소리는 작업 폴더에 남겨,
다시 돌릴 때 안 바뀐 자막은 Azure 에 다시 묻지 않는다.

버킷 열쇠는 표준 입력의 JSON 으로 받는다. 키가 명령줄과 화면에 남지 않게 하려는 것이다. --no-upload 면
작업 폴더에 mp3 만 만들고 audio.json 은 고치지 않는다. 버킷의 옛 파일은 지우지 않는다(작다).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from array import array
from pathlib import Path
from xml.sax.saxutils import escape

from django.core.management.base import BaseCommand, CommandError, CommandParser
from dotenv import dotenv_values

from apps.concepts import audio, schema

RATE = 24000
# 장면 사이는 0.7초다. 장면마다 앞뒤로 반씩 두어, 장면이 바뀌는 때가 말이 끊긴 한가운데가 된다.
HALF_GAP = b"\0\0" * int(RATE * 0.35)
# 16비트 진폭. 이보다 작으면 빈소리로 보고 앞뒤에서 자른다(-40dBFS 쯤).
QUIET = 300
TRIES = 5


class Command(BaseCommand):
    help = "개념 카드 자막을 읽은 소리를 만들어 버킷에 올립니다."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("codes", nargs="*", help="주제 번호(A16 ...). 없으면 모두.")
        parser.add_argument(
            "--azure-env", required=True, help="AZURE_SPEECH_KEY 와 REGION 이 든 파일"
        )
        parser.add_argument("--work", required=True, help="장면 소리와 mp3 를 남길 폴더")
        parser.add_argument("--no-upload", action="store_true")

    def handle(self, *args, **options) -> None:
        self.ffmpeg = shutil.which("ffmpeg")
        if not self.ffmpeg:
            raise CommandError("ffmpeg 가 없습니다.")
        env = dotenv_values(options["azure_env"])
        self.key, region = env.get("AZURE_SPEECH_KEY"), env.get("AZURE_SPEECH_REGION")
        if not self.key or not region:
            raise CommandError(
                "키 파일에 AZURE_SPEECH_KEY 와 AZURE_SPEECH_REGION 이 있어야 합니다."
            )
        self.url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
        self.work = Path(options["work"])
        (self.work / "scenes").mkdir(parents=True, exist_ok=True)
        (self.work / "mp3").mkdir(exist_ok=True)

        bucket = None
        if not options["no_upload"]:
            names = ("endpoint", "bucketName", "accessKeyId", "secretAccessKey")
            try:
                creds = json.load(sys.stdin)
                values = [creds[name] for name in names]
            except (ValueError, KeyError, TypeError) as exc:
                raise CommandError("표준 입력으로 버킷 열쇠 JSON 을 받지 못했습니다.") from exc
            if not all(isinstance(value, str) and value for value in values):
                raise CommandError("버킷 열쇠 JSON 의 네 값이 모두 글자여야 합니다.")
            bucket = audio.Bucket(*values)

        files = schema.read_files()
        if problems := schema.check_files(files):
            raise CommandError("글에 문제가 있습니다.\n" + "\n".join(problems))
        by_code = {data["code"]: data for data in files.values()}
        if unknown := sorted(set(options["codes"]) - by_code.keys()):
            raise CommandError(f"파일이 없는 번호입니다: {' '.join(unknown)}")

        index = dict(audio.index())
        for code in options["codes"] or sorted(by_code, key=schema.order_of):
            data = by_code[code]
            index[data["slug"]] = self._topic(code, data, index.get(data["slug"]) or [], bucket)
            if bucket:
                # 주제마다 쓴다. 중간에 실패해도 이미 올린 주제는 적혀 남는다.
                write_index(index)
        if bucket:
            self.stdout.write(f"audio.json 을 고쳤습니다({len(index)}주제).")

    def _topic(self, code: str, data: dict, entries: list, bucket: audio.Bucket | None) -> list:
        voice = audio.voice_for(code)
        result = []
        for number, card in enumerate(data["cards"], start=1):
            card_digest = audio.digest(voice, card)
            old = entries[number - 1] if number <= len(entries) else None
            if old and old["digest"] == card_digest:
                result.append(old)
                continue
            pcm, scenes = b"", []
            for scene in card["figure"]["scenes"]:
                scenes.append(round(len(pcm) / 2 / RATE, 2))
                pcm += HALF_GAP + self._speak(voice, audio.spoken(scene)) + HALF_GAP
            scenes.append(round(len(pcm) / 2 / RATE, 2))
            mp3 = self._encode(pcm)
            (self.work / "mp3" / f"{data['slug']}-{number}-{card_digest}.mp3").write_bytes(mp3)
            if bucket:
                bucket.put(audio.object_key(data["slug"], number, card_digest), mp3, "audio/mpeg")
            result.append({"voice": voice, "digest": card_digest, "scenes": scenes})
            self.stdout.write(f"{code} 카드 {number}: {scenes[-1]:.1f}초, {len(mp3) // 1024}KB")
        return result

    def _speak(self, voice: str, text: str) -> bytes:
        """장면 하나의 읽는 말을 읽은 소리(24kHz 16비트 PCM). 앞뒤 빈소리는 자른다."""
        name = hashlib.sha256(f"{voice}\n{text}".encode()).hexdigest()[:16]
        path = self.work / "scenes" / f"{name}.pcm"
        if path.exists():
            return path.read_bytes()
        ssml = (
            "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='ko-KR'>"
            f"<voice name='{voice}'><lang xml:lang='ko-KR'>{escape(text)}</lang></voice></speak>"
        )
        request = urllib.request.Request(
            self.url,
            data=ssml.encode(),
            headers={
                "Ocp-Apim-Subscription-Key": self.key,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "raw-24khz-16bit-mono-pcm",
                "User-Agent": "devvoca-topic-audio",
            },
        )
        for attempt in range(TRIES):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    raw = response.read()
                break
            except urllib.error.HTTPError as exc:
                # 무료 등급은 1분에 부를 수 있는 수가 정해져 있다. 429 면 기다렸다 다시 부른다.
                if exc.code != 429 or attempt == TRIES - 1:
                    raise CommandError(f"Azure 가 {exc.code} 를 줬습니다: {text}") from exc
                wait = exc.headers.get("Retry-After") or ""
                time.sleep(int(wait) if wait.isdigit() else 10)
            except (OSError, http.client.HTTPException) as exc:
                # 연결이 끊긴 것은 다시 부르지 않고 멈춘다. 만든 장면과 끝낸 주제는 남아 다시 돌리면 이어진다.
                raise CommandError(f"Azure 에 닿지 못했습니다({exc}): {text}") from exc
        # 16비트라 2바이트씩 읽는다. 끝에 1바이트가 남으면 버린다.
        samples = array("h", raw[: len(raw) // 2 * 2])
        loud = [i for i, sample in enumerate(samples) if abs(sample) > QUIET]
        if not loud:
            raise CommandError(f"Azure 가 빈소리를 줬습니다: {text}")
        pad = RATE // 20
        pcm = samples[max(loud[0] - pad, 0) : loud[-1] + pad].tobytes()
        path.write_bytes(pcm)
        return pcm

    def _encode(self, pcm: bytes) -> bytes:
        command = [
            self.ffmpeg, "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-",
            "-af", "loudnorm=I=-17:TP=-1.5:LRA=11", "-ar", str(RATE), "-ac", "1",
            "-c:a", "libmp3lame", "-b:a", "32k", "-f", "mp3", "-",
        ]  # fmt: skip
        done = subprocess.run(command, input=pcm, capture_output=True)
        if done.returncode:
            raise CommandError("ffmpeg 가 실패했습니다: " + done.stderr.decode(errors="replace"))
        return done.stdout


def write_index(index: dict) -> None:
    """주제 하나를 한 줄로 쓴다. 소리를 다시 만든 주제만 diff 에 나온다."""
    lines = [f"{json.dumps(slug)}: {json.dumps(value)}" for slug, value in sorted(index.items())]
    audio.INDEX_PATH.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
