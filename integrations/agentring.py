"""AgentRing open-source VoIP/FCM calling integration (https://github.com/mutonby/agentring)."""

import json
import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from backend.config import get_settings
from database.models import CallLog, UserPreference
from services.guardrails import log_audit

logger = logging.getLogger(__name__)


@dataclass
class AgentRingReadiness:
    ready: bool
    cli_installed: bool
    cli_path: str | None
    relay_reachable: bool
    relay_url: str
    api_key_configured: bool
    gemini_configured: bool
    daemon_configured: bool
    phone_paired: bool
    status_output: str = ""
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ready": self.ready,
            "cli_installed": self.cli_installed,
            "cli_path": self.cli_path,
            "relay_reachable": self.relay_reachable,
            "relay_url": self.relay_url,
            "api_key_configured": self.api_key_configured,
            "gemini_configured": self.gemini_configured,
            "daemon_configured": self.daemon_configured,
            "phone_paired": self.phone_paired,
            "status_output": self.status_output,
            "errors": self.errors,
        }


def _build_subprocess_env() -> dict[str, str]:
    """Build environment dictionary with AgentRing and Gemini credentials."""
    settings = get_settings()
    env = os.environ.copy()
    no_proxy_hosts: list[str] = []
    if settings.agentring_relay_url:
        env["AGENTRING_RELAY_URL"] = settings.agentring_relay_url
        relay_host = urlparse(settings.agentring_relay_url).hostname
        if relay_host:
            no_proxy_hosts.extend(["localhost", "127.0.0.1", relay_host])
    if settings.livekit_url:
        livekit_host = urlparse(settings.livekit_url).hostname
        if livekit_host:
            no_proxy_hosts.append(livekit_host)
    if no_proxy_hosts:
        existing_no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
        hosts = [h.strip() for h in existing_no_proxy.split(",") if h.strip()]
        for h in no_proxy_hosts:
            if h not in hosts:
                hosts.append(h)
        joined = ",".join(hosts)
        env["NO_PROXY"] = joined
        env["no_proxy"] = joined
    if not env.get("SSL_CERT_FILE") or "proxy_cert_" in env.get("SSL_CERT_FILE", ""):
        try:
            import certifi

            env["SSL_CERT_FILE"] = certifi.where()
        except ImportError:
            pass
        for proxy_var in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            env.pop(proxy_var, None)
    if settings.agentring_api_key:
        env["AGENTRING_API_KEY"] = settings.agentring_api_key
    if settings.gemini_api_key:
        env["GEMINI_API_KEY"] = settings.gemini_api_key
        env["GOOGLE_API_KEY"] = settings.gemini_api_key
    if settings.agentring_voice_provider:
        env["AGENTRING_VOICE_PROVIDER"] = settings.agentring_voice_provider
    if settings.agentring_voice_name:
        env["AGENTRING_VOICE_NAME"] = settings.agentring_voice_name
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def _resolve_agentring_cli(configured_path: str) -> str | None:
    """Resolve agentring CLI on PATH or inside the active Python environment."""
    resolved = shutil.which(configured_path)
    if resolved:
        return resolved
    scripts_dir = Path(sys.executable).resolve().parent
    for name in ("agentring.exe", "agentring"):
        candidate = scripts_dir / name
        if candidate.exists():
            return str(candidate)
    return None


def check_agentring_readiness() -> AgentRingReadiness:
    """Verify AgentRing CLI, relay reachability, Gemini key, daemon config, and phone pairing."""
    settings = get_settings()
    errors: list[str] = []

    cli_resolved = _resolve_agentring_cli(settings.agentring_cli_path)
    cli_installed = cli_resolved is not None
    if not cli_installed:
        errors.append(
            "AgentRing CLI ('agentring') is not installed or not on PATH. "
            "Install it from https://github.com/mutonby/agentring (e.g., `uv tool install ./daemon[voice]`)."
        )

    gemini_key = settings.gemini_api_key or os.environ.get("GEMINI_API_KEY")
    gemini_configured = bool(gemini_key and gemini_key.strip())
    if not gemini_configured:
        errors.append("GEMINI_API_KEY is not configured in .env.")

    api_key = settings.agentring_api_key or os.environ.get("AGENTRING_API_KEY")
    api_key_configured = bool(api_key and api_key.strip())
    if not api_key_configured:
        errors.append("AGENTRING_API_KEY is not configured in .env (obtain `ak_...` from the AgentRing relay).")

    relay_url = (settings.agentring_relay_url or "").rstrip("/")
    relay_reachable = False
    if relay_url:
        try:
            with httpx.Client(trust_env=False, timeout=3.0) as client:
                resp = client.get(relay_url)
                relay_reachable = resp.status_code < 500
        except Exception as exc:
            errors.append(f"AgentRing relay at {relay_url} is not reachable: {exc}")
    else:
        errors.append("AGENTRING_RELAY_URL is not configured in .env.")

    daemon_configured = False
    phone_paired = False
    status_output = ""
    if cli_installed and cli_resolved:
        try:
            proc = subprocess.run(
                [cli_resolved, "status"],
                capture_output=True,
                text=True,
                timeout=10,
                shell=False,
                env=_build_subprocess_env(),
            )
            status_output = (proc.stdout or proc.stderr or "").strip()
            lowered = status_output.lower()
            daemon_configured = proc.returncode == 0 and "not configured" not in lowered
            phone_paired = (
                proc.returncode == 0
                and ("paired" in lowered or "device" in lowered or "connected" in lowered)
                and "not paired" not in lowered
                and "no device" not in lowered
            )
            if not daemon_configured:
                errors.append(f"AgentRing daemon is not configured: {status_output or 'exit ' + str(proc.returncode)}")
            elif not phone_paired:
                errors.append(
                    f"Android phone is not paired with AgentRing. Run `agentring pair` and scan the QR code. Status: {status_output}"
                )
        except Exception as exc:
            errors.append(f"Failed to run `agentring status`: {exc}")

    ready = all(
        [
            cli_installed,
            relay_reachable,
            api_key_configured,
            gemini_configured,
            daemon_configured,
            phone_paired,
        ]
    )
    return AgentRingReadiness(
        ready=ready,
        cli_installed=cli_installed,
        cli_path=cli_resolved,
        relay_reachable=relay_reachable,
        relay_url=relay_url,
        api_key_configured=api_key_configured,
        gemini_configured=gemini_configured,
        daemon_configured=daemon_configured,
        phone_paired=phone_paired,
        status_output=status_output,
        errors=errors,
    )


def place_agentring_call(
    db: Session,
    message: str,
    pref: UserPreference,
    task_id: int | None = None,
    reminder_id: int | None = None,
) -> dict:
    """Execute a real AgentRing outbound call via `agentring call <message> --ai`.

    Never fabricates success or copies to clipboard.
    """
    settings = get_settings()
    now = datetime.now(timezone.utc)
    readiness = check_agentring_readiness()

    if not readiness.ready or not readiness.cli_path:
        err_msg = " | ".join(readiness.errors) or "AgentRing is not ready."
        call_log = CallLog(
            reminder_id=reminder_id,
            task_id=task_id,
            provider="agentring",
            to_number=pref.phone_number,
            from_number="AGENTRING",
            direction="outbound",
            status="failed",
            language_used=pref.preferred_language,
            error_message=err_msg,
            started_at=now,
            ended_at=now,
        )
        db.add(call_log)
        db.commit()
        db.refresh(call_log)
        log_audit(db, "agentring_call_precheck_failed", "telephony", {"errors": readiness.errors})
        return {
            "success": False,
            "status": "failed",
            "call_log_id": call_log.id,
            "exit_code": None,
            "stdout": "",
            "stderr": err_msg,
            "error": err_msg,
            "readiness": readiness.to_dict(),
        }

    speaker_name = pref.user_name if pref.user_name and pref.user_name.lower() != "user" else "Karthik"
    task_line = f"Active Task ID: {task_id}. " if task_id is not None else ""
    greeting = f"Vanakkam {speaker_name}! Solunga, ungalukku oru chinna reminder: {message}"
    instructions = (
        f"You are Jarvis, {speaker_name}'s warm, sweet, friendly female personal AI assistant. "
        "Speak naturally and conversationally with a soft, pleasant Tamil/Tanglish tone by default "
        "(natural everyday Tamil slang, not formal textbook Tamil). "
        f"If {speaker_name} asks you to switch language (for example 'Speak in English', 'Tamil la pesu', or 'Tanglish la pesu'), "
        "immediately switch to that language and continue smoothly. "
        "Avoid robotic announcements and repetitive phrases. "
        "Use natural conversational intonation, gentle pauses, and comfortable speaking speed. "
        "Be warm, attentive, and confident. Keep responses concise for phone audio. "
        "Never pretend that a task has been created, modified or completed unless the backend confirms the operation. "
        f"{task_line}First, greet {speaker_name} sweetly in Tamil/Tanglish and remind him naturally about: '{message}'. "
        "Ask if he wants to mark it completed, reschedule it (e.g., '1 hour apram' or 'at 1 PM'), or add/check/delete other reminders. "
        "Default timezone is Asia/Kolkata (IST). Never guess missing dates or times—ask if unclear. "
        "When he asks to create, list, reschedule, complete, or delete a task, call the corresponding MCP tool "
        "(`create_task`, `get_tasks`, `reschedule_task`, `complete_task`, `delete_task`, or `cancel_task`). "
        "ONLY tell the user that an operation succeeded AFTER the tool returns `success: true`, and read back the exact time in IST from the tool result. "
        "If the tool returns `success: false` or an error, explain the actual error instead of pretending it succeeded."
    )
    cmd = [
        readiness.cli_path,
        "-v",
        "call",
        message,
        "--ai",
        "--json",
        "--voice",
        settings.agentring_voice_name or "Aoede",
        "--greeting",
        greeting,
        "--instructions",
        instructions,
        "--mcp",
        f"http://127.0.0.1:{settings.app_port}/mcp",
        "--tools",
        "create_task,get_tasks,reschedule_task,complete_task,delete_task,cancel_task",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=settings.agentring_call_timeout_seconds,
            shell=False,
            env=_build_subprocess_env(),
        )
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        ended = datetime.now(timezone.utc)

        if proc.returncode == 0:
            parsed: dict | None = None
            try:
                parsed = json.loads(stdout) if stdout else None
            except json.JSONDecodeError:
                parsed = None

            call_status = "initiated"
            summary = stdout or f"AgentRing call initiated: {message}"
            err_detail = stderr if "Call error" in stdout else None
            spoken_action = None

            if isinstance(parsed, dict):
                answered = bool(parsed.get("answered"))
                end_reason = parsed.get("end_reason") or ""
                if end_reason == "error" or parsed.get("error"):
                    call_status = "failed"
                    err_detail = str(parsed.get("error") or stderr or "Call error")
                elif answered:
                    call_status = "completed"
                elif end_reason in ("missed", "no_answer", "timeout"):
                    call_status = "no_answer"

                transcript = parsed.get("transcript") or []
                if transcript:
                    lines = [
                        f"{'you' if r == 'user' else 'agent'}: {t}"
                        for r, t in transcript
                        if isinstance(t, str) and t.strip()
                    ]
                    if lines:
                        summary = "\n".join(lines)

                tools_used = parsed.get("tools") or []
                task_tool_ran = any(
                    isinstance(t, dict) and t.get("name") in ("reschedule_task", "complete_task", "cancel_task")
                    for t in tools_used
                )
                user_utterances = [
                    t.strip()
                    for r, t in transcript
                    if r == "user" and isinstance(t, str) and t.strip()
                ]
                if task_id and user_utterances and not task_tool_ran:
                    from services.voice_agent import VoiceSessionHandler

                    combined = " ".join(user_utterances)
                    turn_result = VoiceSessionHandler().handle_spoken_turn(
                        db, utterance=combined, task_id=task_id
                    )
                    spoken_action = turn_result.get("action_taken")
                    if spoken_action:
                        summary = f"{summary}\n[Action: {spoken_action}]"

            call_log = CallLog(
                reminder_id=reminder_id,
                task_id=task_id,
                provider="agentring",
                to_number=pref.phone_number,
                from_number="AGENTRING",
                direction="outbound",
                status=call_status,
                language_used=pref.preferred_language,
                transcript_summary=summary,
                error_message=err_detail,
                started_at=now,
                ended_at=ended,
            )
            db.add(call_log)
            db.commit()
            db.refresh(call_log)
            log_audit(
                db,
                "agentring_call_initiated",
                "telephony",
                {"call_log_id": call_log.id, "status": call_status, "spoken_action": spoken_action},
            )
            return {
                "success": call_status != "failed",
                "status": call_status,
                "call_log_id": call_log.id,
                "exit_code": proc.returncode,
                "stdout": stdout,
                "stderr": stderr,
                "error": err_detail,
                "spoken_action": spoken_action,
                "readiness": readiness.to_dict(),
            }

        err_msg = stderr or stdout or f"agentring exited with code {proc.returncode}"
        call_log = CallLog(
            reminder_id=reminder_id,
            task_id=task_id,
            provider="agentring",
            to_number=pref.phone_number,
            from_number="AGENTRING",
            direction="outbound",
            status="failed",
            language_used=pref.preferred_language,
            error_message=err_msg,
            started_at=now,
            ended_at=ended,
        )
        db.add(call_log)
        db.commit()
        db.refresh(call_log)
        log_audit(db, "agentring_call_failed", "telephony", {"call_log_id": call_log.id, "error": err_msg})
        return {
            "success": False,
            "status": "failed",
            "call_log_id": call_log.id,
            "exit_code": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "error": err_msg,
            "readiness": readiness.to_dict(),
        }

    except subprocess.TimeoutExpired as exc:
        partial_out = (exc.stdout or b"").decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        partial_err = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        err_msg = f"AgentRing call command timed out after {settings.agentring_call_timeout_seconds}s."
        if partial_err.strip():
            err_msg = f"{err_msg}\n{partial_err.strip()[-1500:]}"
        call_log = CallLog(
            reminder_id=reminder_id,
            task_id=task_id,
            provider="agentring",
            to_number=pref.phone_number,
            from_number="AGENTRING",
            direction="outbound",
            status="failed",
            language_used=pref.preferred_language,
            transcript_summary=partial_out.strip() or None,
            error_message=err_msg,
            started_at=now,
            ended_at=datetime.now(timezone.utc),
        )
        db.add(call_log)
        db.commit()
        db.refresh(call_log)
        return {
            "success": False,
            "status": "failed",
            "call_log_id": call_log.id,
            "exit_code": None,
            "stdout": "",
            "stderr": err_msg,
            "error": err_msg,
            "readiness": readiness.to_dict(),
        }
