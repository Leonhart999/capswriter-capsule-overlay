import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "overlay"))

import install as installer
import recording_overlay as ro


class TestOverlayRendering(unittest.TestCase):
    def test_default_starburst_normalized(self):
        pts = ro._build_default_starburst()
        self.assertGreaterEqual(len(pts), 36)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.assertGreaterEqual(min(xs), -1.05)
        self.assertLessEqual(max(xs), 1.05)
        self.assertGreaterEqual(min(ys), -1.05)
        self.assertLessEqual(max(ys), 1.05)

    def test_svg_polygon_parser(self):
        path = "M0 0 L24 0 l0 24 H0 v-12 a2 2 0 010-12 z"
        pts = ro.parse_svg_polygon(path)
        self.assertGreaterEqual(len(pts), 5)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.assertAlmostEqual(min(xs), -1.0, places=2)
        self.assertAlmostEqual(max(xs), 1.0, places=2)
        self.assertAlmostEqual(min(ys), -1.0, places=2)
        self.assertAlmostEqual(max(ys), 1.0, places=2)

    def test_render_all_states(self):
        ro.RecordingOverlay._instance = None
        ov = ro.RecordingOverlay(start_thread=False)
        now = time.monotonic()
        ov._start_time = now - 1.5
        ov._smooth_rms = 0.65

        # 1. Compact recording
        ov._mode = "recording"
        ov._preview_text = ""
        img1 = ov._render_frame(now)
        self.assertEqual(img1.mode, "RGBA")
        self.assertGreater(img1.width, 100)

        # 2. Recording with live preview
        ov._preview_text = "Testing live streaming preview inside the capsule"
        img2 = ov._render_frame(now)
        self.assertGreater(img2.width, img1.width)

        # 3. Recognizing
        ov._mode = "recognizing"
        img3 = ov._render_frame(now)
        self.assertEqual(img3.mode, "RGBA")

        # 4. Done
        ov._mode = "done"
        ov._final_text = "Final committed transcript."
        img4 = ov._render_frame(now)
        self.assertEqual(img4.mode, "RGBA")


class TestInstallerRoundTrip(unittest.TestCase):
    def _make_mock_target(self, base: Path) -> dict[str, str]:
        files = {
            "config_client.py": (
                "class ClientConfig:\n"
                "    enable_tray = True          # 客户端默认启用托盘图标功能\n"
            ),
            "core/server/connection/ws_recv.py": (
                "    try:\n"
                "        # base64 解码音频数据（float32, 16kHz, mono）\n"
                "        data = b64decode(msg.data)\n"
                "        cache.chunks += data\n"
                "        cache.byte_count += len(data)\n"
            ),
            "core/client/shortcut/task.py": (
                "from . import logger\n"
                "from core.tools.my_status import Status\n"
                "class ShortcutTask:\n"
                "    def __init__(self):\n"
                "        # 录音状态动画\n"
                "        self._status = Status('开始录音', spinner='point')\n"
                "    def launch(self):\n"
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
                "        self._status.stop()\n"
            ),
            "core/client/audio/recorder.py": (
                "import asyncio\nimport base64\nimport uuid\n"
                "from core.protocol import AudioMessage\nfrom . import logger\n"
                "class AudioRecorder:\n"
                "    async def record_and_send(self):\n"
                "        try:\n"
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
                "                    asyncio.create_task(self._send_message(message))\n"
                "        except Exception:\n"
                "            pass\n"
            ),
            "core/client/output/result_processor.py": (
                "from core.client.audio.file_manager import AudioFileManager\n"
                "from core.client.llm.llm_write_md import write_llm_md\n"
                "class ResultProcessor:\n"
                "    async def _handle_message(self, message):\n"
                "        # 如果非最终结果，继续等待\n"
                "        if not message.is_final:\n"
                "            return\n"
                "        # 保存录音与写入 md 文件\n"
                "        file_audio = None\n"
            ),
        }
        for rel, content in files.items():
            p = base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        return files

    def test_install_idempotent_and_uninstall(self):
        tmp = Path(tempfile.mkdtemp(prefix="cw_overlay_test_"))
        try:
            originals = self._make_mock_target(tmp)
            installer.install(tmp)
            self.assertTrue((tmp / "core/ui/recording_overlay.py").is_file())
            self.assertTrue((tmp / installer.BACKUP_DIR_NAME).is_dir())

            # Re-running install must be idempotent
            patched_snapshot = {
                rel: (tmp / rel).read_text(encoding="utf-8")
                for rel in originals
            }
            installer.install(tmp)
            for rel, snap in patched_snapshot.items():
                self.assertEqual((tmp / rel).read_text(encoding="utf-8"), snap)

            # Uninstall restores byte-for-byte originals
            installer.uninstall(tmp)
            self.assertFalse((tmp / "core/ui/recording_overlay.py").exists())
            self.assertFalse((tmp / installer.BACKUP_DIR_NAME).exists())
            for rel, orig in originals.items():
                self.assertEqual((tmp / rel).read_text(encoding="utf-8"), orig)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
