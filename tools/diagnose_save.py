"""Find where BCSFE misreads a save from a new game version.

Run on the bot server, against a backup the bot made:
    .venv/bin/python tools/diagnose_save.py save-backups/order-68-*.bin

It loads the save, writes it back, and finds the first byte where the copy differs from the
original. It then reports which BCSFE code read and wrote that byte, plus a few bytes around
it. It prints no account details (no codes, names or IDs). The save file never leaves the
server.
"""
from __future__ import annotations

import os
import sys
import traceback

from bcsfe import core

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "editor"))
if os.environ.get("DIAG_RAW") != "1":  # DIAG_RAW=1 checks BCSFE without the shop's fixes
    import save_fixes
    save_fixes.install(core)

PKG = os.path.dirname(core.__file__).rsplit(os.sep, 1)[0]  # .../site-packages/bcsfe


def short(filename: str) -> str:
    return filename.split("bcsfe" + os.sep, 1)[-1]


def source(filename: str, lineno: int) -> str:
    try:
        with open(filename, encoding="utf-8") as fh:
            return fh.read().splitlines()[lineno - 1].strip()
    except (OSError, IndexError):
        return "?"


class Tracer:
    """Follows every BCSFE line, watching one Data object's position, and remembers where
    the position first went past `target` (the line that read or wrote that byte)."""

    def __init__(self, target: int, data_of) -> None:
        self.target, self.data_of = target, data_of
        self.last = None  # (frame, lineno)
        self.hit: list[str] | None = None
        self.before = False  # the position has been at or before target (skips earlier seeks)

    def __call__(self, frame, event, arg):
        if not frame.f_code.co_filename.startswith(PKG):
            return None
        return self.local

    def local(self, frame, event, arg):
        if event != "line" or self.hit is not None:
            return self.local
        data = self.data_of(frame)
        if data is not None and data.pos <= self.target:
            self.before = True
        elif data is not None and self.before and self.last is not None:
            stack, f, line = [], self.last[0], self.last[1]
            while f is not None and f.f_code.co_filename.startswith(PKG):
                stack.append(f"{short(f.f_code.co_filename)}:{line}  {source(f.f_code.co_filename, line)}")
                f = f.f_back
                line = f.f_lineno if f is not None else 0
            self.hit = stack
        self.last = (frame, frame.f_lineno)
        return self.local


def editor_version() -> str:
    """Installed BCSFE version and, when installed from a commit, that commit."""
    import json
    from importlib import metadata
    try:
        dist = metadata.distribution("bcsfe")
    except metadata.PackageNotFoundError:
        return "?"
    commit = ""
    try:
        info = json.loads(dist.read_text("direct_url.json") or "{}")
        commit = (info.get("vcs_info") or {}).get("commit_id") or info.get("url", "").rsplit("/", 1)[-1]
    except ValueError:
        pass
    return f"{dist.version} {commit[:12]}".strip()


def hexdump(data: bytes, at: int, around: int = 16) -> str:
    start = max(0, at - around)
    chunk = data[start:at + around]
    marks = " ".join(("[" + f"{b:02x}" + "]") if start + i == at else f"{b:02x}" for i, b in enumerate(chunk))
    return f"@{start}: {marks}"


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("사용법: .venv/bin/python tools/diagnose_save.py <세이브 백업 파일> [국가코드=kr]")
    path, cc_code = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "kr")
    target_override = int(os.environ["DIAG_OFFSET"]) if os.environ.get("DIAG_OFFSET") else None
    original = open(path, "rb").read()
    core.core_data.init_data()
    cc = core.CountryCode.from_code(cc_code)

    print(f"에디터: bcsfe {editor_version()}")
    print(f"파일: {len(original):,} bytes")
    try:
        save = core.SaveFile(core.Data(original), cc)
    except Exception:
        print("❌ 읽는 중 오류 (아래 마지막 줄들을 보내 주세요):")
        traceback.print_exc(limit=-6)
        return
    print(f"게임 버전: {save.game_version.to_string()} ({save.game_version.game_version})")
    copy = save.to_data().to_bytes()
    print(f"다시 쓴 크기: {len(copy):,} bytes (차이 {len(copy) - len(original):+,})")

    diff = next((i for i, (a, b) in enumerate(zip(original, copy)) if a != b), None)
    if diff is None and len(copy) != len(original):
        diff = min(len(copy), len(original))
    if target_override is not None:
        diff = target_override
    if diff is None:
        print("✅ 이 세이브는 정확히 다시 써져요 (문제 없음).")
        return
    print(f"처음 달라지는 위치: {diff:,} (전체의 {diff * 100 // max(1, len(original))}%)")
    print("원본 :", hexdump(original, diff))
    print("복사본:", hexdump(copy, diff))

    # Which code read that byte?
    data_holder = {"data": core.Data(original), "armed": False}

    def reader_data(frame):
        # Only count reads made while parsing (SaveFile.load), not the hash/country checks.
        if not data_holder["armed"] and frame.f_code.co_name == "load" \
                and isinstance(frame.f_locals.get("self"), core.SaveFile):
            data_holder["armed"] = True
        return data_holder["data"] if data_holder["armed"] else None

    reader = Tracer(diff, reader_data)
    sys.settrace(reader)
    try:
        core.SaveFile(data_holder["data"], cc)
    except Exception:
        pass
    finally:
        sys.settrace(None)
    print("\n▶ 이 위치를 읽은 코드 (안쪽 → 바깥쪽):")
    for line in (reader.hit or ["(찾지 못함)"])[:8]:
        print("  ", line)

    # Which code wrote it?
    writer_holder: dict = {"data": None}

    def writer_data(frame):
        if frame.f_code.co_name == "save" and "self" in frame.f_locals:
            obj = frame.f_locals["self"]
            if isinstance(obj, core.SaveFile) and isinstance(getattr(obj, "data", None), core.Data):
                writer_holder["data"] = obj.data
        return writer_holder["data"]

    writer = Tracer(diff, writer_data)
    sys.settrace(writer)
    try:
        save.to_data()
    finally:
        sys.settrace(None)
    print("\n▶ 이 위치를 쓴 코드 (안쪽 → 바깥쪽):")
    for line in (writer.hit or ["(찾지 못함)"])[:8]:
        print("  ", line)


if __name__ == "__main__":
    main()
