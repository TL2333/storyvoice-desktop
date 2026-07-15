from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
import wave
from collections import deque
from copy import deepcopy
from enum import Enum
from pathlib import Path
from typing import Any

from backend.config import Settings
from backend.providers.base import AudioResult, BaseProvider, ProviderError, ProviderStatus


class CosyVoiceStatus(str, Enum):
    READY = "READY"
    SOURCE_MISSING = "SOURCE_MISSING"
    MODEL_MISSING = "MODEL_MISSING"
    MODEL_INCOMPLETE = "MODEL_INCOMPLETE"
    DEPENDENCY_MISSING = "DEPENDENCY_MISSING"
    CUDA_UNAVAILABLE = "CUDA_UNAVAILABLE"
    REFERENCE_AUDIO_INVALID = "REFERENCE_AUDIO_INVALID"
    INFERENCE_FAILED = "INFERENCE_FAILED"


class _WorkerTransportError(RuntimeError):
    def __init__(self, subtype: str, detail: str, *, restartable: bool = False) -> None:
        super().__init__(detail)
        self.subtype = subtype
        self.detail = detail
        self.restartable = restartable


class CosyVoice2Provider(BaseProvider):
    name = "cosyvoice2"
    version = "local"
    device = "cuda:0"
    required_files = (
        "cosyvoice2.yaml",
        "llm.pt",
        "flow.pt",
        "hift.pt",
        "speech_tokenizer_v2.onnx",
        "campplus.onnx",
        "CosyVoice-BlankEN/config.json",
        "CosyVoice-BlankEN/generation_config.json",
        "CosyVoice-BlankEN/merges.txt",
        "CosyVoice-BlankEN/tokenizer_config.json",
        "CosyVoice-BlankEN/vocab.json",
    )
    required_source_files = (
        "cosyvoice/cli/cosyvoice.py",
        "cosyvoice/cli/frontend.py",
        "third_party/Matcha-TTS/matcha/__init__.py",
    )

    def __init__(self, settings: Settings) -> None:
        super().__init__(timeout_seconds=600, retries=1)
        self.settings = settings
        self.startup_timeout_seconds = 180
        self.shutdown_timeout_seconds = 5
        self.probe_cache_ttl_seconds = 30.0
        self._probe_cache: dict[str, Any] | None = None
        self._probe_cached_at = 0.0
        self._probe_runner_identity: object | None = None
        self._process: subprocess.Popen[str] | None = None
        self._stdout_queue: queue.Queue[str | None] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=100)
        self._reader_threads: list[threading.Thread] = []
        self._process_lock = threading.RLock()
        self._request_sequence = 0

    def preflight(
        self,
        *,
        reference_audio: str | Path | None = None,
        reference_transcript: str | None = None,
    ) -> dict[str, Any]:
        repo = self.settings.cosyvoice_repo
        model = self.settings.cosyvoice_model
        python = self.settings.cosyvoice_python

        missing_source = [
            relative for relative in self.required_source_files if not (repo / relative).is_file()
        ]
        source_check: dict[str, Any] = {
            "ok": repo.is_dir() and not missing_source,
            "path": str(repo),
            "missing": missing_source,
            "revision_known": (repo / ".git").exists(),
        }

        model_exists = model.is_dir()
        missing_model = [
            relative for relative in self.required_files if not (model / relative).is_file()
        ] if model_exists else list(self.required_files)
        empty_model = [
            relative
            for relative in self.required_files
            if (model / relative).is_file() and (model / relative).stat().st_size == 0
        ] if model_exists else []
        temporary_files: list[str] = []
        if model_exists:
            for candidate in model.rglob("*"):
                if not candidate.is_file():
                    continue
                relative = candidate.relative_to(model)
                if any(part.startswith(".") and "temp" in part.lower() for part in relative.parts):
                    temporary_files.append(relative.as_posix())
        model_check: dict[str, Any] = {
            "ok": model_exists and not missing_model and not empty_model,
            "path": str(model),
            "exists": model_exists,
            "missing": missing_model,
            "empty": empty_model,
            "temporary_files": sorted(temporary_files),
        }

        python_ok = python.is_file() and os.access(python, os.X_OK)
        python_check: dict[str, Any] = {
            "ok": python_ok,
            "path": str(python),
            "executable": python_ok,
        }
        dependencies_check: dict[str, Any] = {
            "checked": False,
            "ok": False,
            "missing": [],
            "items": {},
        }
        cuda_check: dict[str, Any] = {
            "checked": False,
            "ok": False,
            "available": False,
        }
        probe_warnings: list[str] = []
        if python_ok:
            probe = self._get_environment_probe()
            dependencies_check = probe["dependencies"]
            cuda_check = probe["cuda"]
            probe_python = probe.get("python", {})
            python_check["version"] = probe_python.get("version")
            python_check["reported_executable"] = probe_python.get("executable")
            probe_warnings = list(probe.get("warnings", []))
        else:
            dependencies_check["error"] = "配置的 CosyVoice Python 不存在或不可执行"

        reference_check = self._check_reference_audio(reference_audio, reference_transcript)
        inference_check: dict[str, Any] = {
            "attempted": False,
            "ok": None,
        }
        checks = {
            "source": source_check,
            "model": model_check,
            "python": python_check,
            "dependencies": dependencies_check,
            "cuda": cuda_check,
            "reference_audio": reference_check,
            "inference": inference_check,
        }

        errors: list[dict[str, Any]] = []
        if not source_check["ok"]:
            errors.append(
                {
                    "status": CosyVoiceStatus.SOURCE_MISSING.value,
                    "message": "CosyVoice2 源码不完整",
                    "items": missing_source,
                }
            )
        if not model_exists:
            errors.append(
                {
                    "status": CosyVoiceStatus.MODEL_MISSING.value,
                    "message": "CosyVoice2 模型目录不存在",
                    "items": [str(model)],
                }
            )
        elif missing_model or empty_model:
            errors.append(
                {
                    "status": CosyVoiceStatus.MODEL_INCOMPLETE.value,
                    "message": "CosyVoice2 模型文件不完整",
                    "items": missing_model + empty_model,
                }
            )
        if not dependencies_check.get("ok", False):
            items = list(dependencies_check.get("missing", []))
            error = dependencies_check.get("error")
            errors.append(
                {
                    "status": CosyVoiceStatus.DEPENDENCY_MISSING.value,
                    "message": str(error or "CosyVoice2 独立环境缺少运行依赖"),
                    "items": items,
                }
            )
        if dependencies_check.get("ok", False) and not cuda_check.get("ok", False):
            errors.append(
                {
                    "status": CosyVoiceStatus.CUDA_UNAVAILABLE.value,
                    "message": str(cuda_check.get("error") or "CosyVoice2 CUDA 不可用"),
                    "items": [],
                }
            )
        if reference_check.get("checked") and not reference_check.get("ok"):
            errors.append(
                {
                    "status": CosyVoiceStatus.REFERENCE_AUDIO_INVALID.value,
                    "message": "CosyVoice2 参考音频或参考文本无效",
                    "items": list(reference_check.get("errors", [])),
                }
            )

        warnings = probe_warnings
        if temporary_files:
            warnings.append("模型目录存在下载临时文件，不能将其视为正式模型文件")
        if not source_check["revision_known"]:
            warnings.append("CosyVoice 源码缺少 Git 元数据，无法确认源码版本")
        status = errors[0]["status"] if errors else CosyVoiceStatus.READY.value
        return {
            "provider": self.name,
            "status": status,
            "ready": status == CosyVoiceStatus.READY.value,
            "checks": checks,
            "errors": errors,
            "warnings": warnings,
        }

    def health_check(self) -> ProviderStatus:
        result = self.preflight()
        detail = self._format_errors(result["errors"])
        return ProviderStatus(
            self.name,
            result["ready"],
            self.loaded,
            self.version,
            self.device,
            detail,
            status=result["status"],
            checks=result["checks"],
            errors=result["errors"],
            warnings=result["warnings"],
        )

    def _get_environment_probe(self) -> dict[str, Any]:
        """Cache only the expensive child-environment probe.

        Source/model paths and reference audio are intentionally checked on every
        preflight. In particular, a health check must never make a later reference
        sample validation stale.
        """

        runner = self._run_environment_probe
        runner_identity = getattr(runner, "__func__", runner)
        now = time.monotonic()
        if (
            self._probe_cache is not None
            and self._probe_runner_identity is runner_identity
            and now - self._probe_cached_at < self.probe_cache_ttl_seconds
        ):
            return deepcopy(self._probe_cache)
        result = runner()
        self._probe_cache = deepcopy(result)
        self._probe_cached_at = now
        self._probe_runner_identity = runner_identity
        return result

    def clear_probe_cache(self) -> None:
        self._probe_cache = None
        self._probe_cached_at = 0.0
        self._probe_runner_identity = None

    def _run_environment_probe(self) -> dict[str, Any]:
        script = Path(__file__).resolve().parents[3] / "ai_services" / "cosyvoice2" / "probe.py"
        command = [
            str(self.settings.cosyvoice_python),
            str(script),
            "--repo",
            str(self.settings.cosyvoice_repo),
        ]
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=self._child_environment(),
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return self._failed_probe(f"CosyVoice 环境探测失败: {exc}")
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[-2000:]
            return self._failed_probe(detail or "CosyVoice 环境探测子进程失败")
        try:
            payload = self._last_json_object(proc.stdout)
            if not isinstance(payload.get("dependencies"), dict) or not isinstance(
                payload.get("cuda"), dict
            ):
                raise ValueError("探测结果缺少 dependencies 或 cuda")
            return payload
        except (json.JSONDecodeError, ValueError) as exc:
            return self._failed_probe(f"CosyVoice 环境探测结果无效: {exc}")

    @staticmethod
    def _failed_probe(detail: str) -> dict[str, Any]:
        return {
            "dependencies": {
                "checked": True,
                "ok": False,
                "missing": [],
                "items": {},
                "error": detail,
            },
            "cuda": {
                "checked": False,
                "ok": False,
                "available": False,
            },
            "warnings": [],
        }

    @staticmethod
    def _last_json_object(output: str) -> dict[str, Any]:
        for line in reversed(output.splitlines()):
            stripped = line.strip()
            if not stripped:
                continue
            value = json.loads(stripped)
            if not isinstance(value, dict):
                raise ValueError("最后一行 JSON 不是对象")
            return value
        raise ValueError("子进程没有输出 JSON")

    @staticmethod
    def _check_reference_audio(
        reference_audio: str | Path | None,
        reference_transcript: str | None,
    ) -> dict[str, Any]:
        checked = reference_audio is not None or reference_transcript is not None
        result: dict[str, Any] = {"checked": checked, "ok": None, "errors": []}
        if not checked:
            return result
        transcript = (reference_transcript or "").strip()
        if not transcript:
            result["errors"].append("参考文本不能为空")
        if reference_audio is None:
            result["errors"].append("参考音频路径不能为空")
            result["ok"] = False
            return result
        path = Path(reference_audio)
        result["path"] = str(path)
        if not path.is_file():
            result["errors"].append("参考音频不存在")
            result["ok"] = False
            return result
        if path.suffix.lower() != ".wav":
            result["errors"].append("参考音频必须先转换为 WAV")
            result["ok"] = False
            return result
        try:
            with wave.open(str(path), "rb") as handle:
                channels = handle.getnchannels()
                sample_rate = handle.getframerate()
                frames = handle.getnframes()
                duration_ms = round(frames / sample_rate * 1000) if sample_rate else 0
                result.update(
                    {
                        "channels": channels,
                        "sample_rate": sample_rate,
                        "duration_ms": duration_ms,
                    }
                )
                if channels != 1:
                    result["errors"].append("参考 WAV 必须为单声道")
                if sample_rate < 16_000:
                    result["errors"].append("参考 WAV 采样率不得低于 16000 Hz")
                if frames <= 0 or duration_ms <= 0:
                    result["errors"].append("参考 WAV 没有可用音频帧")
                if duration_ms > 30_000:
                    result["errors"].append("参考 WAV 时长不得超过 30 秒")
        except (OSError, EOFError, wave.Error) as exc:
            result["errors"].append(f"参考 WAV 无法读取: {exc}")
        result["ok"] = not result["errors"]
        return result

    def infer(self, **kwargs: Any) -> AudioResult:
        return self.synthesize(**kwargs)

    def synthesize(
        self,
        *,
        text: str,
        voice_profile_id: str,
        emotion: str,
        emotion_intensity: float,
        speed: float,
        language: str,
        output_path: str | Path,
        reference_audio: str | Path | None = None,
        reference_transcript: str | None = None,
        authorization_confirmed: bool = False,
        **_: Any,
    ) -> AudioResult:
        if not authorization_confirmed:
            raise ProviderError(
                "声音授权尚未确认，CosyVoice2 已拒绝生成", code="VOICE_UNAUTHORIZED"
            )
        if self._cancel_event.is_set():
            self._raise_cancelled()
        process = self._process
        worker_is_ready = self.loaded and process is not None and process.poll() is None
        if worker_is_ready:
            reference_check = self._check_reference_audio(
                reference_audio, reference_transcript
            )
            if not reference_check.get("ok"):
                raise ProviderError(
                    "; ".join(reference_check.get("errors", [])),
                    code=CosyVoiceStatus.REFERENCE_AUDIO_INVALID.value,
                )
        else:
            preflight = self.preflight(
                reference_audio=reference_audio,
                reference_transcript=reference_transcript,
            )
            if not preflight["ready"]:
                detail = self._format_errors(preflight["errors"])
                raise ProviderError(detail, code=preflight["status"])

        output = Path(output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output_existed = output.exists()
        request = {
            "text": text,
            "output_path": str(output),
            "reference_audio": str(reference_audio),
            "reference_transcript": reference_transcript,
            "speed": speed,
        }
        succeeded = False
        try:
            result = self._request_inference(request)
            if result.get("status") != CosyVoiceStatus.READY.value:
                subtype = str(result.get("subtype") or "RUNTIME_ERROR")
                detail = str(result.get("detail") or "CosyVoice2 推理失败")
                raise ProviderError(
                    f"{subtype}: {detail}",
                    code=CosyVoiceStatus.INFERENCE_FAILED.value,
                    subtype=subtype,
                    retryable=subtype not in {"CUDA_OOM", "INVALID_REQUEST"},
                )
            try:
                duration_ms = int(result["duration_ms"])
                sample_rate = int(result["sample_rate"])
                if duration_ms <= 0 or sample_rate <= 0:
                    raise ValueError("输出时长或采样率无效")
                if not output.is_file() or output.stat().st_size == 0:
                    raise ValueError("子进程没有生成有效输出文件")
            except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as exc:
                raise ProviderError(
                    f"INVALID_RESULT: {exc}",
                    code=CosyVoiceStatus.INFERENCE_FAILED.value,
                    subtype="INVALID_RESULT",
                ) from exc
            succeeded = True
            return AudioResult(
                output_path=output,
                duration_ms=duration_ms,
                sample_rate=sample_rate,
                provider=self.name,
                model_name="CosyVoice2-0.5B",
                model_version=result.get("model_version", self.version),
                gpu_peak_mb=result.get("gpu_peak_mb"),
            )
        finally:
            if not succeeded and not output_existed:
                output.unlink(missing_ok=True)

    def _request_inference(self, request: dict[str, Any]) -> dict[str, Any]:
        with self._process_lock:
            last_error: _WorkerTransportError | None = None
            for attempt in range(self.retries + 1):
                if self._cancel_event.is_set():
                    self._raise_cancelled()
                try:
                    self._start_worker()
                    if self._cancel_event.is_set():
                        self._stop_worker(graceful=False)
                        self._raise_cancelled()
                    result = self._send_worker_request(request)
                    if self._cancel_event.is_set():
                        self._raise_cancelled()
                    return result
                except _WorkerTransportError as exc:
                    last_error = exc
                    self._stop_worker(graceful=False)
                    if self._cancel_event.is_set():
                        self._raise_cancelled()
                    if not exc.restartable or attempt >= self.retries:
                        break
            assert last_error is not None
            raise ProviderError(
                f"{last_error.subtype}: {last_error.detail}",
                code=CosyVoiceStatus.INFERENCE_FAILED.value,
                subtype=last_error.subtype,
                retryable=last_error.subtype not in {"CUDA_OOM", "INVALID_REQUEST"},
            ) from last_error

    @staticmethod
    def _raise_cancelled() -> None:
        raise ProviderError(
            "CosyVoice2 推理已取消",
            code="GENERATION_CANCELLED",
            subtype="CANCELLED",
            retryable=False,
        )

    def _inference_script(self) -> Path:
        return Path(__file__).resolve().parents[3] / "ai_services" / "cosyvoice2" / "infer.py"

    @staticmethod
    def _child_environment() -> dict[str, str]:
        environment = os.environ.copy()
        environment.update(
            {
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
                "HF_HUB_OFFLINE": "1",
                "HF_DATASETS_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "MODELSCOPE_OFFLINE": "1",
            }
        )
        return environment

    def _start_worker(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        self._stop_worker(graceful=False)
        command = [
            str(self.settings.cosyvoice_python),
            str(self._inference_script()),
            "--server",
            "--repo",
            str(self.settings.cosyvoice_repo),
            "--model",
            str(self.settings.cosyvoice_model),
        ]
        stdout_queue: queue.Queue[str | None] = queue.Queue()
        self._stderr_tail.clear()
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=self._child_environment(),
            )
        except OSError as exc:
            raise _WorkerTransportError(
                "PROCESS_ERROR", f"无法启动 CosyVoice2 子进程: {exc}"
            ) from exc
        self._process = process
        self._stdout_queue = stdout_queue
        assert process.stdout is not None
        assert process.stderr is not None
        stdout_thread = threading.Thread(
            target=self._drain_stdout,
            args=(process.stdout, stdout_queue),
            name="cosyvoice2-stdout",
            daemon=True,
        )
        stderr_thread = threading.Thread(
            target=self._drain_stderr,
            args=(process.stderr,),
            name="cosyvoice2-stderr",
            daemon=True,
        )
        self._reader_threads = [stdout_thread, stderr_thread]
        stdout_thread.start()
        stderr_thread.start()
        try:
            startup = self._read_worker_message(
                expected_id=None,
                timeout_seconds=self.startup_timeout_seconds,
            )
        except _WorkerTransportError:
            self._stop_worker(graceful=False)
            raise
        if startup.get("status") != CosyVoiceStatus.READY.value:
            subtype = str(startup.get("subtype") or "STARTUP_FAILED")
            detail = str(startup.get("detail") or "CosyVoice2 模型加载失败")
            self._stop_worker(graceful=False)
            raise _WorkerTransportError(subtype, detail)
        self.loaded = True

    @staticmethod
    def _drain_stdout(
        stream: Any,
        stdout_queue: queue.Queue[str | None],
    ) -> None:
        try:
            for line in stream:
                stdout_queue.put(line)
        finally:
            stdout_queue.put(None)

    def _drain_stderr(self, stream: Any) -> None:
        try:
            for line in stream:
                self._stderr_tail.append(line.rstrip())
        except (OSError, ValueError):
            return

    def _read_worker_message(
        self,
        *,
        expected_id: str | None,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        stdout_queue = self._stdout_queue
        if stdout_queue is None:
            raise _WorkerTransportError(
                "PROCESS_CRASH", "CosyVoice2 子进程未运行", restartable=True
            )
        deadline = time.monotonic() + timeout_seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                phase = "模型启动" if expected_id is None else "推理请求"
                raise _WorkerTransportError("TIMEOUT", f"CosyVoice2 {phase}超时")
            try:
                line = stdout_queue.get(timeout=remaining)
            except queue.Empty as exc:
                phase = "模型启动" if expected_id is None else "推理请求"
                raise _WorkerTransportError("TIMEOUT", f"CosyVoice2 {phase}超时") from exc
            if line is None:
                detail = "\n".join(self._stderr_tail).strip()[-2000:]
                failure = self._parse_inference_failure(detail)
                if failure["subtype"] == "PROCESS_ERROR":
                    failure["subtype"] = "PROCESS_CRASH"
                raise _WorkerTransportError(
                    failure["subtype"],
                    failure["detail"] or "CosyVoice2 子进程意外退出",
                    restartable=failure["subtype"] in {"PROCESS_CRASH", "BROKEN_PIPE"},
                )
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                self._stderr_tail.append(f"stdout: {line.rstrip()}")
                continue
            if not isinstance(payload, dict):
                self._stderr_tail.append(f"stdout JSON 非对象: {line.rstrip()}")
                continue
            if expected_id is None:
                if payload.get("type") == "startup":
                    return payload
                self._stderr_tail.append(f"启动阶段收到无关消息: {line.rstrip()}")
                continue
            if payload.get("id") == expected_id:
                return payload
            self._stderr_tail.append(f"收到不匹配的请求响应: {line.rstrip()}")

    def _send_worker_request(self, request: dict[str, Any]) -> dict[str, Any]:
        process = self._process
        if process is None or process.poll() is not None or process.stdin is None:
            raise _WorkerTransportError(
                "PROCESS_CRASH", "CosyVoice2 子进程意外退出", restartable=True
            )
        self._request_sequence += 1
        request_id = str(self._request_sequence)
        message = {**request, "id": request_id, "action": "infer"}
        try:
            process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise _WorkerTransportError(
                "BROKEN_PIPE", f"无法向 CosyVoice2 子进程发送请求: {exc}", restartable=True
            ) from exc
        return self._read_worker_message(
            expected_id=request_id,
            timeout_seconds=self.timeout_seconds,
        )

    def _stop_worker(self, *, graceful: bool) -> None:
        process = self._process
        self._process = None
        self.loaded = False
        if process is None:
            self._stdout_queue = None
            self._reader_threads = []
            return
        if graceful and process.poll() is None and process.stdin is not None:
            self._request_sequence += 1
            try:
                process.stdin.write(
                    json.dumps({"id": str(self._request_sequence), "action": "close"}) + "\n"
                )
                process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
        try:
            process.wait(timeout=self.shutdown_timeout_seconds if graceful else 0.2)
        except subprocess.TimeoutExpired:
            try:
                process.terminate()
            except OSError:
                pass
            try:
                process.wait(timeout=self.shutdown_timeout_seconds)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except OSError:
                    pass
                try:
                    process.wait(timeout=self.shutdown_timeout_seconds)
                except subprocess.TimeoutExpired:
                    pass
        except OSError:
            pass
        for thread in self._reader_threads:
            thread.join(timeout=0.5)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        self._stdout_queue = None
        self._reader_threads = []

    def unload(self) -> None:
        with self._process_lock:
            self._stop_worker(graceful=True)
            super().unload()

    def cancel(self) -> None:
        """Interrupt an in-flight child without waiting for the request lock."""

        super().cancel()
        process = self._process
        if process is None or process.poll() is not None:
            return
        try:
            process.terminate()
        except OSError:
            return
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            except OSError:
                return

    close = unload

    @classmethod
    def _parse_inference_failure(cls, output: str) -> dict[str, str]:
        try:
            payload = cls._last_json_object(output)
            subtype = str(payload.get("subtype") or "PROCESS_ERROR")
            detail = str(payload.get("detail") or "CosyVoice2 子进程失败")
            return {"subtype": subtype, "detail": detail}
        except (json.JSONDecodeError, ValueError):
            detail = output.strip()[-2000:] or "CosyVoice2 子进程失败"
            subtype = "CUDA_OOM" if "out of memory" in detail.lower() else "PROCESS_ERROR"
            return {"subtype": subtype, "detail": detail}

    @staticmethod
    def _format_errors(errors: list[dict[str, Any]]) -> str:
        return "; ".join(
            error["message"]
            + (": " + ", ".join(error["items"]) if error.get("items") else "")
            for error in errors
        )
