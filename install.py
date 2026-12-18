#!/usr/bin/env python3
"""
Installer and uninstaller for capswriter-capsule-overlay.

Applies reversible patches to a CapsWriter-Offline (v2.6+) directory and copies
overlay/recording_overlay.py into core/ui/recording_overlay.py.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

BACKUP_DIR_NAME = ".capsule_overlay_backup"

PATCHED_FILES = [
    "config_client.py",
    "core/server/connection/ws_recv.py",
    "core/client/shortcut/task.py",
    "core/client/audio/recorder.py",
    "core/client/output/result_processor.py",
]


def _backup_if_needed(target: Path, rel_path: str) -> None:
    backup_root = target / BACKUP_DIR_NAME
    dst = backup_root / rel_path
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target / rel_path, dst)


def _replace_once(content: str, old: str, new: str, marker: str, label: str) -> str:
    if marker in content:
        return content
    if old not in content:
        raise RuntimeError(f"Expected anchor not found in {label}")
    return content.replace(old, new, 1)


def _patch_config_client(target: Path) -> None:
    rel = "config_client.py"
    p = target / rel
    _backup_if_needed(target, rel)
    text = p.read_text(encoding="utf-8")
    text = _replace_once(
        text,
        "    enable_tray = True          # 客户端默认启用托盘图标功能",
        (
            "    enable_tray = True          # 客户端默认启用托盘图标功能\n"
            "    show_recording_overlay = True   # Show non-focus-stealing capsule overlay\n"
            "    live_preview = True             # Stream live preview inside the capsule\n"
            "    live_preview_interval = 1.0     # Preview refresh interval in seconds\n"
            "    overlay_icon_svg = ''           # Optional local SVG icon path"
        ),
        marker="show_recording_overlay",
        label=rel,
    )
    p.write_text(text, encoding="utf-8")


def _patch_ws_recv(target: Path) -> None:
    rel = "core/server/connection/ws_recv.py"
    p = target / rel
    _backup_if_needed(target, rel)
    text = p.read_text(encoding="utf-8")
    text = _replace_once(
        text,
        (
            "        # base64 解码音频数据（float32, 16kHz, mono）\n"
            "        data = b64decode(msg.data)\n"
            "        cache.chunks += data\n"
            "        cache.byte_count += len(data)"
        ),
        (
            "        # base64 解码音频数据（float32, 16kHz, mono）\n"
            "        data = b64decode(msg.data)\n\n"
            "        # Live preview task: submit independently without polluting main cache\n"
            "        if msg.task_id.startswith('preview-'):\n"
            "            if data:\n"
            "                task = Task(\n"
            "                    type=msg.source,\n"
            "                    data=data,\n"
            "                    offset=0.0,\n"
            "                    task_id=msg.task_id,\n"
            "                    socket_id=socket_id,\n"
            "                    overlap=0.0,\n"
            "                    is_final=True,\n"
            "                    time_start=msg.time_start,\n"
            "                    time_submit=time.time(),\n"
            "                    context=msg.context,\n"
            "                    language=msg.language,\n"
            "                )\n"
            "                queue_in.put(task)\n"
            "            return\n\n"
            "        cache.chunks += data\n"
            "        cache.byte_count += len(data)"
        ),
        marker="msg.task_id.startswith('preview-')",
        label=rel,
    )
    p.write_text(text, encoding="utf-8")


def _patch_task(target: Path) -> None:
    rel = "core/client/shortcut/task.py"
    p = target / rel
    _backup_if_needed(target, rel)
    text = p.read_text(encoding="utf-8")
    text = _replace_once(
        text,
        "from . import logger\nfrom core.tools.my_status import Status",
        (
            "from . import logger\n"
            "from config_client import ClientConfig as Config\n"
            "from core.tools.my_status import Status\n"
            "from core.ui.recording_overlay import get_recording_overlay"
        ),
        marker="get_recording_overlay",
        label=f"{rel} (imports)",
    )
    text = _replace_once(
        text,
        "        # 录音状态动画\n        self._status = Status('开始录音', spinner='point')",
        (
            "        # 录音状态动画\n"
            "        self._status = Status('开始录音', spinner='point')\n"
            "        self._overlay_session_id: int = 0"
        ),
        marker="_overlay_session_id",
        label=f"{rel} (init)",
    )
    text = _replace_once(
        text,
        (
            "        # 打印动画：正在录音\n"
            "        self._status.start()\n\n"
            "        # 启动识别任务\n"
            "        recorder = self._get_recorder()\n"
            "        self.task = asyncio.run_coroutine_threadsafe(\n"
            "            recorder.record_and_send(),\n"
            "            self.app.loop,\n"
            "        )\n\n"
            "    def cancel(self) -> None:\n"
            "        \"\"\"取消录音任务（时间过短）\"\"\"\n"
            "        logger.debug(f\"[{self.shortcut.key}] 取消录音任务（时间过短）\")\n\n"
            "        self.is_recording = False\n"
            "        self.state.stop_recording()\n"
            "        self._status.stop()\n\n"
            "        self.task.cancel()\n"
            "        self.task = None\n\n"
            "    def finish(self) -> None:\n"
            "        \"\"\"完成录音任务\"\"\"\n"
            "        logger.info(f\"[{self.shortcut.key}] 释放：完成录音\")\n\n"
            "        self.is_recording = False\n"
            "        self.state.stop_recording()\n"
            "        self._status.stop()"
        ),
        (
            "        # 打印动画：正在录音\n"
            "        self._status.start()\n\n"
            "        if getattr(Config, 'show_recording_overlay', False):\n"
            "            self._overlay_session_id = get_recording_overlay().start_recording()\n"
            "            self.state.overlay_session_id = self._overlay_session_id\n"
            "            self.state.preview_in_flight = False\n\n"
            "        # 启动识别任务\n"
            "        recorder = self._get_recorder()\n"
            "        self.task = asyncio.run_coroutine_threadsafe(\n"
            "            recorder.record_and_send(),\n"
            "            self.app.loop,\n"
            "        )\n\n"
            "    def cancel(self) -> None:\n"
            "        \"\"\"取消录音任务（时间过短）\"\"\"\n"
            "        logger.debug(f\"[{self.shortcut.key}] 取消录音任务（时间过短）\")\n\n"
            "        self.is_recording = False\n"
            "        self.state.stop_recording()\n"
            "        self._status.stop()\n"
            "        if getattr(Config, 'show_recording_overlay', False):\n"
            "            get_recording_overlay().hide()\n\n"
            "        self.task.cancel()\n"
            "        self.task = None\n\n"
            "    def finish(self) -> None:\n"
            "        \"\"\"完成录音任务\"\"\"\n"
            "        logger.info(f\"[{self.shortcut.key}] 释放：完成录音\")\n\n"
            "        self.is_recording = False\n"
            "        self.state.stop_recording()\n"
            "        self._status.stop()\n"
            "        if getattr(Config, 'show_recording_overlay', False):\n"
            "            get_recording_overlay().set_recognizing(self._overlay_session_id)"
        ),
        marker="get_recording_overlay().start_recording()",
        label=f"{rel} (lifecycle)",
    )
    p.write_text(text, encoding="utf-8")


def _patch_recorder(target: Path) -> None:
    rel = "core/client/audio/recorder.py"
    p = target / rel
    _backup_if_needed(target, rel)
    text = p.read_text(encoding="utf-8")
    text = _replace_once(
        text,
        "import asyncio\nimport base64\nimport uuid",
        "import asyncio\nimport base64\nimport time\nimport uuid",
        marker="import time",
        label=f"{rel} (time import)",
    )
    text = _replace_once(
        text,
        "from core.protocol import AudioMessage\nfrom . import logger",
        (
            "from core.protocol import AudioMessage\n"
            "from core.ui.recording_overlay import get_recording_overlay\n"
            "from . import logger"
        ),
        marker="get_recording_overlay",
        label=f"{rel} (overlay import)",
    )
    text = _replace_once(
        text,
        (
            "            self._start_time = 0.0\n"
            "            self._duration = 0.0\n"
            "            self._cache = []\n"
            "            \n"
            "            # 音频文件管理\n"
            "            file_path = None\n"
            "            if Config.save_audio:\n"
            "                self._file_manager = AudioFileManager()\n"
            "            \n"
            "            # 从队列读取数据\n"
            "            while task := await self.state.queue_in.get():\n"
            "                self.state.queue_in.task_done()\n"
            "                \n"
            "                if task['type'] == 'begin':\n"
            "                    self._start_time = task['time']\n"
            "                    logger.debug(f\"录音开始，时间戳: {self._start_time}\")\n"
            "                    \n"
            "                elif task['type'] == 'data':\n"
            "                    # 在阈值之前积攒音频数据\n"
            "                    if task['time'] - self._start_time < Config.threshold:\n"
            "                        self._cache.append(task['data'])\n"
            "                        continue\n"
            "                    \n"
            "                    # 创建音频文件\n"
            "                    if Config.save_audio and self._file_manager and file_path is None:\n"
            "                        file_path, _ = self._file_manager.create(\n"
            "                            task['data'].shape[1],\n"
            "                            self._start_time\n"
            "                        )\n"
            "                        self.state.register_audio_file(self.task_id, file_path)\n"
            "                        logger.debug(f\"创建音频文件: {file_path}\")\n"
            "                    \n"
            "                    # 获取音频数据\n"
            "                    if self._cache:\n"
            "                        data = np.concatenate(self._cache)\n"
            "                        self._cache.clear()\n"
            "                    else:\n"
            "                        data = task['data']\n"
            "                    \n"
            "                    # 保存音频至本地文件\n"
            "                    self._duration += len(data) / 48000\n"
            "                    if Config.save_audio and self._file_manager:\n"
            "                        self._file_manager.write(data)\n"
            "                    \n"
            "                    # 发送音频数据用于识别\n"
            "                    message = AudioMessage(\n"
            "                        task_id=self.task_id,\n"
            "                        source='mic',\n"
            "                        data=base64.b64encode(\n"
            "                            np.mean(data[::3], axis=1).tobytes()\n"
            "                        ).decode('utf-8'),\n"
            "                        is_final=False,\n"
            "                        time_start=self._start_time,\n"
            "                        seg_duration=Config.mic_seg_duration,\n"
            "                        seg_overlap=Config.mic_seg_overlap,\n"
            "                        context=Config.context,\n"
            "                        language=Config.language,\n"
            "                    )\n"
            "                    asyncio.create_task(self._send_message(message))"
        ),
        (
            "            self._start_time = 0.0\n"
            "            self._duration = 0.0\n"
            "            self._cache = []\n"
            "            show_overlay = getattr(Config, 'show_recording_overlay', False)\n"
            "            live_preview = show_overlay and getattr(Config, 'live_preview', False)\n"
            "            preview_interval = float(getattr(Config, 'live_preview_interval', 1.0))\n"
            "            overlay = get_recording_overlay() if show_overlay else None\n"
            "            preview_pcm = bytearray()\n"
            "            max_preview_bytes = 20 * 16000 * 4\n"
            "            last_preview_ts = 0.0\n\n"
            "            # 音频文件管理\n"
            "            file_path = None\n"
            "            if Config.save_audio:\n"
            "                self._file_manager = AudioFileManager()\n\n"
            "            # 从队列读取数据\n"
            "            while task := await self.state.queue_in.get():\n"
            "                self.state.queue_in.task_done()\n\n"
            "                if task['type'] == 'begin':\n"
            "                    self._start_time = task['time']\n"
            "                    last_preview_ts = time.monotonic()\n"
            "                    logger.debug(f\"录音开始，时间戳: {self._start_time}\")\n\n"
            "                elif task['type'] == 'data':\n"
            "                    if overlay is not None:\n"
            "                        rms = float(np.sqrt(np.mean(np.square(task['data']))))\n"
            "                        overlay.update_level(rms)\n\n"
            "                    # 在阈值之前积攒音频数据\n"
            "                    if task['time'] - self._start_time < Config.threshold:\n"
            "                        self._cache.append(task['data'])\n"
            "                        continue\n\n"
            "                    # 创建音频文件\n"
            "                    if Config.save_audio and self._file_manager and file_path is None:\n"
            "                        file_path, _ = self._file_manager.create(\n"
            "                            task['data'].shape[1],\n"
            "                            self._start_time\n"
            "                        )\n"
            "                        self.state.register_audio_file(self.task_id, file_path)\n"
            "                        logger.debug(f\"创建音频文件: {file_path}\")\n\n"
            "                    # 获取音频数据\n"
            "                    if self._cache:\n"
            "                        data = np.concatenate(self._cache)\n"
            "                        self._cache.clear()\n"
            "                    else:\n"
            "                        data = task['data']\n\n"
            "                    # 保存音频至本地文件\n"
            "                    self._duration += len(data) / 48000\n"
            "                    if Config.save_audio and self._file_manager:\n"
            "                        self._file_manager.write(data)\n\n"
            "                    mono_16k_bytes = np.mean(data[::3], axis=1).tobytes()\n\n"
            "                    # 发送音频数据用于识别\n"
            "                    message = AudioMessage(\n"
            "                        task_id=self.task_id,\n"
            "                        source='mic',\n"
            "                        data=base64.b64encode(mono_16k_bytes).decode('utf-8'),\n"
            "                        is_final=False,\n"
            "                        time_start=self._start_time,\n"
            "                        seg_duration=Config.mic_seg_duration,\n"
            "                        seg_overlap=Config.mic_seg_overlap,\n"
            "                        context=Config.context,\n"
            "                        language=Config.language,\n"
            "                    )\n"
            "                    asyncio.create_task(self._send_message(message))\n\n"
            "                    if live_preview:\n"
            "                        preview_pcm.extend(mono_16k_bytes)\n"
            "                        if len(preview_pcm) > max_preview_bytes:\n"
            "                            del preview_pcm[:len(preview_pcm) - max_preview_bytes]\n"
            "                        now_mono = time.monotonic()\n"
            "                        if (\n"
            "                            not getattr(self.state, 'preview_in_flight', False)\n"
            "                            and now_mono - last_preview_ts >= preview_interval\n"
            "                            and len(preview_pcm) >= int(0.6 * 16000 * 4)\n"
            "                        ):\n"
            "                            self.state.preview_in_flight = True\n"
            "                            last_preview_ts = now_mono\n"
            "                            sid = getattr(self.state, 'overlay_session_id', 0)\n"
            "                            preview_msg = AudioMessage(\n"
            "                                task_id=f\"preview-{sid}-{uuid.uuid4().hex[:8]}\",\n"
            "                                source='mic',\n"
            "                                data=base64.b64encode(bytes(preview_pcm)).decode('utf-8'),\n"
            "                                is_final=True,\n"
            "                                time_start=self._start_time,\n"
            "                                seg_duration=Config.mic_seg_duration,\n"
            "                                seg_overlap=0.0,\n"
            "                                context=Config.context,\n"
            "                                language=Config.language,\n"
            "                            )\n"
            "                            asyncio.create_task(self._send_message(preview_msg))"
        ),
        marker="preview_pcm = bytearray()",
        label=f"{rel} (record loop)",
    )
    p.write_text(text, encoding="utf-8")


def _patch_result_processor(target: Path) -> None:
    rel = "core/client/output/result_processor.py"
    p = target / rel
    _backup_if_needed(target, rel)
    text = p.read_text(encoding="utf-8")
    text = _replace_once(
        text,
        "from core.client.audio.file_manager import AudioFileManager\nfrom core.client.llm.llm_write_md import write_llm_md",
        (
            "from core.client.audio.file_manager import AudioFileManager\n"
            "from core.client.llm.llm_write_md import write_llm_md\n"
            "from core.ui.recording_overlay import get_recording_overlay"
        ),
        marker="get_recording_overlay",
        label=f"{rel} (import)",
    )
    text = _replace_once(
        text,
        "        # 如果非最终结果，继续等待\n        if not message.is_final:\n            return",
        (
            "        # 如果非最终结果，继续等待\n"
            "        if not message.is_final:\n"
            "            return\n\n"
            "        if message.task_id.startswith('preview-'):\n"
            "            self.state.preview_in_flight = False\n"
            "            if getattr(Config, 'show_recording_overlay', False):\n"
            "                try:\n"
            "                    sid = int(message.task_id.split('-')[1])\n"
            "                except (IndexError, ValueError):\n"
            "                    sid = 0\n"
            "                preview_text = TextOutput.strip_punc(text)\n"
            "                get_recording_overlay().update_preview(sid, preview_text)\n"
            "            return"
        ),
        marker="message.task_id.startswith('preview-')",
        label=f"{rel} (preview handler)",
    )
    text = _replace_once(
        text,
        "        # 保存录音与写入 md 文件\n        file_audio = None",
        (
            "        if getattr(Config, 'show_recording_overlay', False):\n"
            "            final_display = (\n"
            "                llm_result.result\n"
            "                if (Config.llm_enabled and llm_result and llm_result.processed)\n"
            "                else text\n"
            "            )\n"
            "            get_recording_overlay().show_final(final_display)\n\n"
            "        # 保存录音与写入 md 文件\n"
            "        file_audio = None"
        ),
        marker="get_recording_overlay().show_final(",
        label=f"{rel} (final handler)",
    )
    p.write_text(text, encoding="utf-8")


def install(target: Path) -> None:
    for rel in PATCHED_FILES:
        if not (target / rel).is_file():
            raise FileNotFoundError(f"Missing expected CapsWriter-Offline file: {target / rel}")

    src_overlay = Path(__file__).resolve().parent / "overlay" / "recording_overlay.py"
    dst_overlay = target / "core" / "ui" / "recording_overlay.py"
    dst_overlay.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_overlay, dst_overlay)

    _patch_config_client(target)
    _patch_ws_recv(target)
    _patch_task(target)
    _patch_recorder(target)
    _patch_result_processor(target)


def uninstall(target: Path) -> None:
    backup_root = target / BACKUP_DIR_NAME
    if not backup_root.is_dir():
        raise FileNotFoundError(f"Backup directory not found: {backup_root}")

    for rel in PATCHED_FILES:
        bak = backup_root / rel
        if bak.is_file():
            shutil.copy2(bak, target / rel)

    overlay_file = target / "core" / "ui" / "recording_overlay.py"
    if overlay_file.exists():
        overlay_file.unlink()

    shutil.rmtree(backup_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install or uninstall CapsWriter-Offline floating capsule overlay."
    )
    parser.add_argument(
        "--target",
        required=True,
        help="Path to the CapsWriter-Offline root directory.",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Restore original files from backup and remove the overlay.",
    )
    args = parser.parse_args(argv)
    target = Path(args.target).resolve()

    if args.uninstall:
        uninstall(target)
        print(f"Uninstalled capsule overlay from {target}. Restart server and client to apply.")
    else:
        install(target)
        print(f"Installed capsule overlay into {target}. Restart server and client to apply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
